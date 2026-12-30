"""功能一：从产品图到成片。swap 里“别人的视频”照结构重拍，也从 film() 往下走。"""
import math
import re
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import yaml
from PIL import Image

from app import db, policy, settings
from app.media import assemble, captions, ffmpeg, grid, joins, polish
from app.pipelines import looks as portraits
from app.pipelines import music, own_prompt, own_script, planner, quality, script
from app.pipelines.looks import Looks, photo_of
from app.pipelines.quality import SAME_VIEW, fitting, joined, lineup, mend, spell, wrong
from app.pipelines.run import Job, Pause, Run, digest
from app.providers.common import ProviderError, log_detail
from app.providers.registry import STORAGE, MissingInfo
from app.schemas import (Brief, Keyframe, Outline, Pictures, ProductCard, PromptPart, RawNumbers, Script, ScriptShot, Shot, Storyboard, Suggestions, TakePlan, TakeShot, VideoCaps, VideoMode,
                         VideoRequest)

PER_SHEET = 9             # 一张分镜图最多几格
VIDEO = [{"multi_shot"}, {"first_frame"}]       # 先找一段里能有好几个镜头的，没有就一个镜头一段
JOINED = ("extend", "shared_frame")             # 这两种接法，画面跟上一段是连着的
LANGUAGES = {"zh": "中文", "en": "英文", "ja": "日文", "ko": "韩文", "es": "西班牙文", "fr": "法文", "de": "德文", "pt": "葡萄牙文", "id": "印尼文", "th": "泰文", "vi": "越南文"}


def straight(brief: Brief) -> bool:
    """用户的提示词直接交给视频模型，不写分镜。"""
    return brief.mode == "raw" and brief.raw_target == "video"


def needs(direct: bool) -> dict[str, list[set[str]]]:
    """要用到哪几个位置，各要什么能力。一开始就全挑好，免得前面花了钱才发现缺东西。direct：提示词直接交给视频模型的，不用画图。"""
    if direct:
        return {"vision": [{"sees_images"}], "writer": [set()], "video": [{"reference"}, {"first_frame"}]}
    return {"vision": [{"sees_images"}], "writer": [set()], "image": [set()], "video": VIDEO}


def check_config(app: dict) -> None:
    """还没做的、找不到文件的，一开始就说，免得花了钱才停在最后一步。"""
    if app["create"]["strategy"] not in ("smooth", "per_shot"):
        raise MissingInfo(f"生成方式 {app['create']['strategy']} 还没做，只留了位置。它想解决的问题 smooth 已经包含了，在 config/app.yaml 里改成 smooth 或 per_shot")
    if app["edit"]["voice"]:
        raise MissingInfo("配音还没做，只留了位置。先把 config/app.yaml 的 edit.voice 改回 false")
    for key, name in (("bgm", "背景音乐"), ("logo", "Logo")):
        if (path := app["edit"][key]) and (key, path) != ("bgm", "auto") and not (settings.ROOT / path).is_file():
            raise MissingInfo(f"找不到{name} {path}。放进 data/brand/，再在 config/app.yaml 的 edit.{key} 里写上路径（INFO-13）")


def start(r: Run) -> None:
    brief = Brief(**r.project["brief"])
    check_config(r.app)
    for role, wanted in needs(straight(brief)).items():
        r.choose(role, wanted)
    card, brief, head, answers, mine = settle(r, product_card(r), brief)
    if straight(brief):
        return raw_video(r, brief)
    for role, wanted in needs(False).items():   # 本来说直接生视频、后来改成先写分镜的，还要挑一个画图的
        r.choose(role, wanted)
    film(r, card, brief, storyboard(r, card, brief, head, answers, [s.seconds for s in mine.shots] if mine else None, mine))


def film(r: Run, card: ProductCard, brief: Brief, board: Storyboard) -> None:
    """有了分镜以后的部分。"""
    looks = portraits.make(r, card, brief, board)
    frames = keyframes(r, card, brief, board, looks, *sheets(r, brief, board, looks))
    finish(r, card, brief, board, frames, clips(r, brief, board, frames, looks))


# ---------- 1. 认产品 ----------
def product_card(r: Run) -> ProductCard:
    def work():
        card = r.ask("product_card", settings.prompt("analysis/product_card.md", schema=ProductCard), ProductCard, r.images, role="vision")
        card.price, card.selling_points = None, []          # 这两样只能由用户填
        return r.data("product.json", card, notes=[f"没看清，要你确认：{joined(card.unsure)}"] if card.unsure else [])

    return ProductCard(**r.step("product_card", r.images, work)["data"])


# ---------- 2. 定要求 ----------
def suggest(r: Run, card: ProductCard, again: bool = False) -> dict:
    """引导模式里要按产品现写的选项。"""
    old = db.step(r.pid, "brief", "suggestions")
    count = ((old["outputs"] or {}).get("count", 0) if old else 0) + (1 if again else 0)

    def work():
        got = r.ask("brief", settings.prompt("brief/suggestions.md", product_card=card.model_dump_json(indent=1), schema=Suggestions), Suggestions, item="suggestions")
        return r.data("suggestions.json", got, count=count)

    return r.step("brief", [card, count], work, item="suggestions")["data"]


def apply_answers(brief: Brief, card: ProductCard, app: dict, form: dict, fast: bool = False) -> tuple[Brief, ProductCard]:
    """把引导模式的回答落到各个参数上，再算出最多能硬切几次。fast：用户自己说了要快切，就不限制。"""
    brief, card = brief.model_copy(deep=True), card.model_copy(deep=True)
    get = brief.answers.get                     # 用户后来改了拼好的提示词，画幅和价格也还是按回答来
    for q in form["questions"]:
        if ratio := q.get("sets_ratio", {}).get(get(q["id"], "")):
            brief.ratio = ratio
    brief.platform = get("platform") or brief.platform
    brief.style = get("style") or brief.style
    card.price = get("price") or card.price
    if get("key_message"):
        card.selling_points = [brief.answers["key_message"]]
    limit = app["create"]["strategy"] == "smooth" and not fast
    brief.max_cuts = math.floor(brief.duration_s / app["create"]["cut_every_s"]) if limit else None
    return brief, card


def sheet_grid(count: int) -> str:
    side = grid.layout(min(count, PER_SHEET))
    return f"{side}x{side}"


def wording(brief: Brief, form: dict) -> tuple[str, str]:
    """创作要求，和用户补充的要求。几种模式最后都变成这两段。"""
    if brief.mode in ("raw", "script") and not brief.free:
        return (brief.raw_prompt if brief.mode == "raw" else brief.script) or "", "没有"
    if not re.fullmatch(r"[A-Za-z0-9]\w*", brief.template_id) or not (settings.ROOT / "prompts/storyboard" / f"{brief.template_id}.md").exists():
        raise ValueError(f"没有 {brief.template_id} 这个模板")
    head = settings.prompt(f"storyboard/{brief.template_id}.md", duration_s=f"{brief.duration_s:g}", style=brief.style, shot_count=brief.shot_count,
                           grid=sheet_grid(brief.shot_count), ratio=brief.ratio)
    if brief.mode == "raw":
        return head, brief.raw_prompt
    answers = [f"- {q['ask']}：{brief.answers[q['id']]}" for q in form["questions"] if brief.answers.get(q["id"])]
    return head, "\n".join(answers) or "没有"


def preview(brief: Brief, form: dict) -> str:
    """给用户看的提示词，他可以直接改。改过的就按 raw 走。"""
    head, answers = wording(brief, form)
    return head if answers == "没有" else f"{head}\n\n用户补充的要求：\n{answers}"


def settle(r: Run, card: ProductCard, brief: Brief) -> tuple[ProductCard, Brief, str, str, Script | None]:
    """最后一样是拆好的脚本，只有用户自带脚本时才有。"""
    if brief.mode == "guided" and not brief.answers:
        suggest(r, card)
        db.save_step(r.pid, "brief", status="needs_confirm", note="回答几个问题再继续")
        raise Pause("brief")

    def work():
        mine, notes, fast, more = brief.model_copy(deep=True), [], False, {}
        if brief.mode == "script":
            got, notes = own_script.read(r, brief)
            mine.shot_count, mine.duration_s, fast, more = len(got.shots), round(sum(s.seconds for s in got.shots), 2), got.fast_cuts, {"script": got.model_dump()}
        if brief.mode == "raw":
            got = r.ask("brief", settings.prompt("brief/raw_numbers.md", raw_prompt=brief.raw_prompt, schema=RawNumbers), RawNumbers)
            mine.shot_count, mine.duration_s, fast = got.shot_count or mine.shot_count, got.duration_s or mine.duration_s, got.fast_cuts
            if mine.duration_s > (most := r.app["limits"]["max_s"]):
                raise ValueError(f"你的提示词里写了 {mine.duration_s:g} 秒，现在一条最长 {most:g} 秒。分成几条做，或者把提示词里的时长改短")
            if got.kind == "idea":
                mine.raw_target = "idea"
            elif got.kind == "task":
                mine.raw_target = "storyboard"
            if straight(brief) and not straight(mine):          # 要求当成画面直接拿去拍，拍出来的东西没法看
                notes.append("你写的是要求，不是现成的画面。所以由 AI 照着它写好分镜，再拍")
            if (mine.shot_count, mine.duration_s) != (brief.shot_count, brief.duration_s):
                notes.append(f"按你写的提示词来：{mine.duration_s:g} 秒" + ("" if straight(mine) else f"，{mine.shot_count} 个镜头"))
        mine, facts = apply_answers(mine, card, r.app, r.cfg.form, fast)
        if brief.mode == "script" and not fast:                 # 场景是用户定的，换几次就切几次；但还是要写清靠什么接
            mine.max_cuts = max(0, mine.shot_count - 1)
        r.path("prompt.md").write_text(preview(mine, r.cfg.form), encoding="utf-8")
        out = r.data("brief.json", mine, notes=notes)
        return out | {"card": facts.model_dump(), "files": out["files"] | {"prompt.md": "prompt.md"}, **more}

    more = [r.app["script"]] if brief.mode == "script" else ["先认是提示词还是要求"] if straight(brief) else []      # 后面这一句是后来加的：以前停在半路的，接着做时会重新认一次
    out = r.step("brief", [brief, card, r.app["create"], *more], work)
    card, brief = ProductCard(**out["card"]), Brief(**out["data"])
    if brief.mode != "script":
        return card, brief, *wording(brief, r.cfg.form), None
    mine = Script(**out["script"])
    shots = "\n".join(f"第 {n} 个镜头，{s.seconds:g} 秒。{s.text}" for n, s in enumerate(mine.shots, 1))
    return card, brief, settings.prompt("storyboard/script.md", style=brief.style, ratio=brief.ratio, shots=shots), mine.notes or "没有", mine


# ---------- 3. 写分镜 ----------
def storyboard(r: Run, card: ProductCard, brief: Brief, head: str, answers: str, lengths: list[float] | None = None, mine: Script | None = None) -> Storyboard:
    """lengths：每个镜头的时长已经定了（照别人的视频重拍、用户自带脚本），不听模型的。mine：用户自带的脚本，台词和字幕照抄它的。"""
    talk = brief.talks and mine is None         # 旁白要 AI 来写
    room = room_of(r)
    parts = planner.cells(lengths or [brief.duration_s / brief.shot_count] * brief.shot_count, room, [own_script.talk_s(s.line, r.app["script"]) + 0.6 if s.line else 0.0 for s in mine.shots] if mine and brief.talks else [])
    long = len(parts) > brief.shot_count        # 有的镜头一段视频放不下，要占好几格
    opens = [n == 0 or not parts[n - 1].goes_on for n in range(len(parts))]        # 每个镜头从哪一格开始
    if long:
        brief, lengths = brief.model_copy(update={"shot_count": len(parts)}), lengths and [c.seconds for c in parts]
    said = [mine.shots[c.shot - 1] if first else ScriptShot(text="") for c, first in zip(parts, opens)] if mine else []        # 台词和字幕放在镜头的第一格

    def settled(b: Outline) -> Outline:
        """程序定得了的先定好：每一格几秒，哪几格是同一个镜头。"""
        if len(b.shots) != len(parts):
            return b
        if lengths:
            tidy(b, lengths)
        for a, after, c in zip(b.shots, b.shots[1:], parts):
            if c.goes_on:
                a.flows_into_next, after.scene = True, a.scene
        return b

    def work():
        # 分两次写。有的中转站一次最多等一分钟，一口气写完会被掐断；先定节奏再写画面，想得也更细
        facts = {"product_card": card.model_dump_json(indent=1), "answers": answers, "shot_count": brief.shot_count}
        images = r.images if r.entry("writer").get("sees_images") else []
        rules = settings.prompt("storyboard/_output.md", **facts, schema=Outline, duration_s=f"{brief.duration_s:g}", language=LANGUAGES.get(brief.language, brief.language),
                                max_cuts="不限，按上面的创作要求来" if brief.max_cuts is None else f"{brief.max_cuts} 次", speech=settings.prompt("storyboard/speech.md") if talk else "",
                                scene_rule=f"最多 {brief.most_scenes} 个，换得越多越散" if brief.most_scenes else "照上面的创作要求来，能少就少", person_rule=person_rule(brief, told=bool(lengths) or not brief.free))
        if long:
            rows = [f"第 {n} 格：上面的第 {c.shot} 个镜头" if first else f"第 {n} 格：接着第 {n - 1} 格，还是第 {c.shot} 个镜头" for n, (c, first) in enumerate(zip(parts, opens), 1)]
            rules += "\n" + settings.prompt("storyboard/long.md", cells="\n".join(f"{x}，{c.seconds:g} 秒" if lengths else x for x, c in zip(rows, parts)))
        plan = r.ask("storyboard", f"{head}\n\n{rules}", Outline, images, check=lambda b: settled(b).problems(brief) + (unsaid(b, r.app["script"]) if talk else []))
        if len(plan.shots) != brief.shot_count:
            raise ValueError(f"写分镜的模型给了 {len(plan.shots)} 个镜头，要 {brief.shot_count} 个。重做一次，或者换一个写分镜的模型")
        capped(settled(tidy(plan, lengths or _scaled([s.duration_s for s in plan.shots], brief.duration_s))), room)
        for s, x in zip(plan.shots, said):
            s.voiceover, s.speaker, s.on_screen_text = x.line, x.speaker, x.caption
        rules = settings.prompt("storyboard/pictures.md", **facts, storyboard=plan.model_dump_json(indent=1), schema=Pictures, grid=sheet_grid(brief.shot_count), ratio=brief.ratio, photo_count=len(r.images))
        drawn = r.ask("storyboard", f"{head}\n\n{rules}", Pictures, images, check=lambda p: [f"{k} 要正好 {brief.shot_count} 个" for k in ("pictures", "photos") if len(getattr(p, k)) != brief.shot_count]
                      + ([f"photos 只能写 1 到 {len(r.images)}"] if any(not 1 <= x <= len(r.images) for x in p.photos) else []), item="pictures")
        if len(drawn.pictures) != brief.shot_count:
            raise ValueError(f"写分镜的模型只写了 {len(drawn.pictures)} 格画面，要 {brief.shot_count} 格。重做一次，或者换一个写分镜的模型")
        for n, s in enumerate(plan.shots):
            s.picture, s.photo = drawn.pictures[n], drawn.photos[n] if n < len(drawn.photos) and 1 <= drawn.photos[n] <= len(r.images) else 1
        board = Storyboard(**plan.model_dump(), sheet_prompt=drawn.sheet_prompt)
        notes = [f"第 {c.shot} 个镜头太长，一段视频放不下，分成 {sum(x.shot == c.shot for x in parts)} 格接着拍，中间不切" for c, first in zip(parts, opens) if first and c.goes_on]
        return save_board(r.path, board, notes + ([f"模型改了两次还有问题：{'；'.join(bad)}"] if (bad := board.problems(brief)) else []))

    return capped(Storyboard(**r.step("storyboard", [card, brief, head, answers, lengths, *([mine] if mine else [])], work)["data"]), room)


def room_of(r: Run) -> planner.Room:
    """选的视频模型，一段放得下几秒。"""
    return planner.room(usable_caps(r, r.models["video"])[0], r.app["create"]["strategy"], r.app["create"]["max_take_s"])


def capped(board: Outline, room: planner.Room) -> Outline:
    """有的镜头长得一段视频放不下，就压到放得下，多出来的时间分给别的镜头。后来换了一段更短的视频模型，也在这里压。"""
    lengths, most = [s.duration_s for s in board.shots], [room.first, *[room.later] * (len(board.shots) - 1)]
    if sum(lengths) > room.take + 1e-6 and any(x > y + 1e-6 for x, y in zip(lengths, most)) and sum(most) >= sum(lengths):
        tidy(board, planner.fitted(lengths, sum(lengths), most))
    return board


def person_rule(brief: Brief, told: bool) -> str:
    """要不要人物出镜。told：照用户的脚本、提示词或者别人的视频来的，里面有什么人就是什么人。"""
    return settings.table("storyboard/person.yaml")["told" if told and brief.person is None else brief.person]


def unsaid(board: Outline, rules: dict) -> list[str]:
    """旁白有没有写够、念不念得完。"""
    out = [f"镜头 {s.index} 的旁白太长，{s.duration_s:g} 秒念不完，缩到 {max(2, math.floor(s.duration_s * rules['chars_per_s']))} 个字以内"
           for s in board.shots if own_script.talk_s(s.voiceover, rules) > s.duration_s * rules["hurry"]]
    quiet = [str(s.index) for s in board.shots if not s.voiceover.strip()]
    return out + ([f"镜头 {'、'.join(quiet)} 没有旁白，太多了。最多空 {max(1, len(board.shots) // 4)} 个"] if len(quiet) > max(1, len(board.shots) // 4) or len(quiet) == len(board.shots) else [])


def _scaled(lengths: list[float], total: float) -> list[float]:
    out = [round(x * total / sum(lengths), 2) for x in lengths]
    return [*out[:-1], round(total - sum(out[:-1]), 2)]


def tidy(board: Outline, lengths: list[float] | None = None) -> Outline:
    """序号、总时长、最后一个镜头的接法，这种小毛病程序直接改正，不为它们再花钱重写。"""
    for n, s in enumerate(board.shots):
        s.index, s.duration_s = n + 1, lengths[n] if lengths else s.duration_s
    last = board.shots[-1]
    last.flows_into_next, last.joint_to_next, last.bridge = False, "end", ""
    return board


def save_board(path, board: Storyboard, notes: list[str] = [], **more) -> dict:
    """存成两份：程序读的，和给人看的表格。path 是“这个项目里叫某个名字的文件放哪”。"""
    cuts = [str(run[-1].index) for run in board.runs()[:-1]]
    how = f"硬切 {len(cuts)} 次，在第 {'、'.join(cuts)} 个镜头后面。其余的镜头之间不切，用运镜连过去。" if cuts else "全片一个长镜头，中间不切。"
    path("storyboard.json").write_text(board.model_dump_json(indent=2), encoding="utf-8")
    path("storyboard.md").write_text(f"# {board.title}\n\n{board.concept}\n\n{board.to_markdown()}\n\n{how}\n", encoding="utf-8")
    return {"files": {"storyboard.json": "storyboard.json", "storyboard.md": "storyboard.md"}, "data": board.model_dump(mode="json"), "notes": notes, **more}


# ---------- 4. 九宫格 ----------
def sheets(r: Run, brief: Brief, board: Storyboard, looks: Looks) -> tuple[list[Path], list[list[str]]]:
    """返回分镜图，和图上每一格画的是什么。只改了几格时九宫格照旧，后面单独重画那几格。"""
    row = db.step(r.pid, "storyboard")
    edited = bool(row and row["outputs"].get("edited"))
    look, old = [[s.shot_size, s.picture] for s in board.shots], db.step(r.pid, "sheet") or {}
    drawn = old.get("outputs") or {}
    if old.get("status") in ("done", "stale") and drawn["nonce"] == r.nonce("sheet") and len(drawn["look"]) == len(look):
        if sum(a != b for a, b in zip(drawn["look"], look)) <= max(1, len(look) // 3):
            look = drawn["look"]

    def work():
        files = {}
        for n in range(0, len(board.shots), PER_SHEET):
            group, name = board.shots[n:n + PER_SHEET], "sheet.png" if n == 0 else f"sheet-{n // PER_SHEET + 1}.png"
            text = board.sheet_prompt
            if edited or len(board.shots) > PER_SHEET:          # 用户改过分镜，或者一张放不下，就重写这段提示词
                lines = [f"第 {i} 格：{s.shot_size} / {s.camera}。{s.picture}" + ("（和下一格是同一个连续镜头）" if s.flows_into_next and s is not group[-1] else "") for i, s in enumerate(group, 1)]
                before = "图片 1 是这条片子的前面几格，光线、色调、人物和场景都照着它；其余的是产品图" if n else "都是产品图"
                text = r.write("sheet", settings.prompt("storyboard/sheet_prompt.md", grid=sheet_grid(len(group)), ratio=brief.ratio, style=brief.style, shot_count=len(group), shots="\n".join(lines),
                                                        reference="光线和参考图不用写，程序会加在后面。" if looks.files else f"参考图：{before}。把这一点也写进提示词。"), item=name)
            refs = [*([r.path("sheet.png")] if n else []), *r.images]
            if looks.files:
                given = fitting(r, [*([(refs[0], quality.spoken("before"))] if n else []), *portraits.whole(looks), *((p, quality.spoken("photo")) for p in r.images)], 0)
                text = settings.prompt("looks/sheet.md", sheet_prompt=text, setting=portraits.setting(board, group)) + spell(given, 1, "sheet")
                refs = [p for p, _ in given]
            r.draw("sheet", text, tuple(r.entry("image")["sheet"][brief.ratio]), r.path(name), refs, item=name)
            files[name] = name
        return {"files": files, "look": look, "nonce": r.nonce("sheet")}

    # 只有画面和景别算数。只改动作、运镜、旁白、字幕、时长，不用重新出图
    out = r.step("sheet", [look, brief.ratio, brief.style, r.images, board.sheet_prompt] + ([looks.files] if looks.files else []), work, gate=lambda o: r.app["gates"]["sheet"])
    return [r.dir / f for f in out["files"].values()], out["look"]


# ---------- 5. 切成每个镜头的画面 ----------
def keyframes(r: Run, card: ProductCard, brief: Brief, board: Storyboard, looks: Looks, pages: list[Path], look: list[list[str]]) -> dict[int, Path]:
    keep = "；".join(card.must_keep) or "照产品图"
    again = {s.index: r.nonce(f"keyframes:{s.index}") for s in board.shots if r.nonce(f"keyframes:{s.index}")}      # 用户点了重画的
    changed = {s.index: [s.shot_size, s.picture] for s, was in zip(board.shots, look) if [s.shot_size, s.picture] != was}      # 用户改了描述的
    size, around = assemble.out_size(brief.ratio, 1080), {s.index: portraits.near(r, looks, board, s) for s in board.shots}

    def redraw(s: Shot, frame: Path) -> Path:
        name = "reframe" if s.index in changed else "enlarge" if tiny(r, frame) else "redraw"
        extras = fitting(r, around[s.index], 2)
        prompt = settings.prompt(f"image/{name}.md", shot_size=s.shot_size, picture=s.picture, must_keep=keep) + ("" if name == "reframe" else wrong(r, s.index)) + spell(extras, 3, "draw")
        refs = [photo_of(r, s), *(p for p, _ in extras)] if extras else r.images

        def work():
            name = f"frames/{s.index:02d}-new.png"
            out = r.draw("keyframes", prompt, size, r.path(name), [frame, *refs], item=f"redraw-{s.index}")
            if s.index not in changed and grid.alike(frame, out) < SAME_VIEW:       # 取景变了，跟前后两格就接不上，视频到这里会跳一下。再画一次，留更像的那张
                second = r.draw("keyframes", f"{prompt}\n\n{settings.prompt('image/_same_view.md')}", size, r.path(f"frames/{s.index:02d}-again.png"), [frame, *refs], item=f"redraw-{s.index}")
                if grid.alike(frame, second) > grid.alike(frame, out):
                    second.replace(out)
            return {"files": {"frame": name}}

        return r.dir / r.step("keyframes", [frame, refs, prompt, again.get(s.index, 0)], work, item=f"redraw-{s.index}")["files"]["frame"]

    def work():
        frames = {}
        for n, page in enumerate(pages):
            group = board.shots[n * PER_SHEET:(n + 1) * PER_SHEET]
            outs = [r.path(f"frames/{s.index:02d}.png") for s in group]
            grid.split(page, len(group), brief.ratio, outs)
            frames |= {s.index: p for s, p in zip(group, outs)}
        redrawn = [s for s in board.shots if s.index in again or s.index in changed]
        larger = [s for s in board.shots if s not in redrawn and tiny(r, frames[s.index])]
        frames |= dict(zip([s.index for s in redrawn + larger], r.each(lambda s: redraw(s, frames[s.index]), redrawn + larger)))
        marks, last = {i: digest(p, looks.files) for i, p in frames.items()}, ((db.step(r.pid, "keyframes") or {}).get("outputs") or {}).get("apart", {})
        with ThreadPoolExecutor(1) as side:     # 一格一格看的同时，也放在一起比，两边挑出来的毛病一次改掉
            odd = side.submit(lineup, r, "keyframes", sorted(frames.items()), portraits.setting(board), portraits.whole(looks), brief.ratio == "9:16") if looks.files else None

            def apart(i: int) -> list[str]:
                """跟别的格放在一起比，这一格哪里对不上。图没变就照上次的说法：只重画一格的时候，不能把别的格也带着改了。"""
                was = last.get(str(i))
                return was[1] if was and was[0] == marks[i] else odd.result().get(i, []) if odd else []

            found = dict(zip([s.index for s in board.shots], r.each(lambda s: mend(r, card, s.index, frames[s.index], size, picture=s.picture, photo=photo_of(r, s) if looks.files else None, around=around[s.index],
                                                                                   more=lambda: apart(s.index)), board.shots)))
            seen = {i: [marks[i], apart(i)] for i in frames}
        frames = {i: got[0] for i, got in found.items()}
        flagged, fixed = {i: got[1] for i, got in found.items() if got[1]}, {i: got[2] for i, got in found.items() if got[2]}
        notes = [f"第 {'、'.join(str(s.index) for s in larger)} 格单独画了大图，视频会照着它们走，先看一眼"] if larger else []
        notes += [f"第 {s.index} 格是单独重画的" for s in redrawn]
        notes += [f"第 {i} 格画错了，已经自动重画：{joined(diffs)}" for i, diffs in fixed.items()]
        notes += [f"第 {i} 格可能还有问题：{joined(diffs)}。可以重画这一格，也可以直接确认" for i, diffs in flagged.items()]
        return {"files": {f"{i:02d}": str(p.relative_to(r.dir)) for i, p in frames.items()}, "flagged": list(flagged), "apart": seen, "redrawn": sorted({s.index for s in redrawn + larger} | set(fixed)), "notes": notes}

    out = r.step("keyframes", [pages, brief.ratio, again, changed, card.must_keep] + ([looks.files] if looks.files else []), work, gate=lambda o: r.app["gates"]["frames"] and bool(o["flagged"] or o["redrawn"]))
    return {int(i): r.dir / f for i, f in out["files"].items()}


def tiny(r: Run, frame: Path) -> bool:
    """有的模型画的九宫格不大，切开以后一格比视频还小，钉进视频会糊。这种要每格单独画一张大的。"""
    with Image.open(frame) as img:
        return min(img.size) < r.short_side * 0.9


def usable_caps(r: Run, name: str) -> tuple[VideoCaps, list[str]]:
    """续拍要把上一段视频传上去。没有对象存储就用不了，免得生成到一半才发现。"""
    caps = r.caps(name)
    if VideoMode.extend in caps.modes and caps.video_input_needs_public_url and not all(r.cfg.env.get(k) for k in STORAGE):
        return caps.model_copy(update={"modes": caps.modes - {VideoMode.extend}}), ["没有对象存储（INFO-05），片子要分段时不能接着上一段拍，只能硬切过去"]
    return caps, []


def runs_of(plan: TakePlan) -> list[list[TakeShot]]:
    out: list[list[TakeShot]] = []
    for t in plan.shots:
        if t.cut_in or not out:
            out.append([])
        out[-1].append(t)
    return out


def clips(r: Run, brief: Brief, board: Storyboard, frames: dict[int, Path], looks: Looks) -> dict:
    """默认能一段出完就一段出完。以后只改了其中几个镜头，就只补拍那几个连续镜头，盖在原来的上面。"""
    main, rules = r.models["video"], r.app["create"]
    caps, notes = usable_caps(r, main)
    shots = {s.index: s for s in board.shots}

    def plan_of(part: Storyboard, limits: VideoCaps) -> list[TakePlan]:
        return planner.plan_takes(part, limits, rules["strategy"], r.edit["head_s"], r.edit["tail_s"], rules["max_take_s"])

    plans = plan_of(board, caps)
    look = [main, r.resolution, brief.ratio, rules["strategy"]]
    other = {s.index: r.shot_model(s.index, VIDEO) for s in board.shots}
    talking = [s for s in board.shots if s.voiceover.strip()] if brief.talks else []
    if talking and not (caps.speaks and VideoMode.multi_shot in caps.modes and rules["strategy"] == "smooth"):
        notes.append(f"{r.title(main)} 不会念台词" + ("，先只打了字幕" if brief.subtitled else "，台词没有声音"))
    marks = {str(s.index): digest(script.brief_of(s), s.duration_s, s.flows_into_next, frames[s.index], r.nonce(f"clips:{s.index}"), other[s.index],
                                  *([s.voiceover, s.speaker, brief.voice] if s in talking else [])) for s in board.shots}

    def keep_of(p: TakePlan) -> dict:
        return {"patch": p.model_dump(), "marks": {str(t.shot): marks[str(t.shot)] for t in p.shots}}

    def ready(p: TakePlan) -> bool:
        """这一小段以前就是照现在的样子补拍的，不用再花钱。"""
        row = db.step(r.pid, "clips", f"patch-{p.shots[0].shot}")
        return bool(row) and row["status"] == "done" and r.whole(row) and all(row["outputs"][k] == v for k, v in keep_of(p).items())

    def patches_for(plan: TakePlan, row: dict | None, shape: str, after: TakePlan | None) -> list[TakePlan] | None:
        """这一段已经有了，只差几个镜头：返回要补拍哪几小段。接不上或不划算，就返回 None，整段重做。"""
        if not row or row["status"] != "done" or not r.whole(row) or row["outputs"]["shape"] != shape:
            return None
        parts = runs_of(plan)
        changed = [n for n, p in enumerate(parts) if any(row["outputs"]["marks"][str(t.shot)] != marks[str(t.shot)] for t in p)]
        tied = {0} if plan.seam_in in JOINED else set()         # 头或尾跟邻段的画面是连着的，单独补拍就接不上了
        tied |= {len(parts) - 1} if after and after.seam_in in JOINED else set()
        if tied & set(changed):
            return None
        out = []
        for n in changed:
            small = Storyboard(title="", concept="", sheet_prompt="", shots=[shots[t.shot].model_copy(update={"duration_s": t.duration_s}) for t in parts[n]])
            made = plan_of(tidy_run(small), usable_caps(r, other[parts[n][0].shot] or main)[0])
            if len(made) > 1:
                return None
            out += made
        return out if sum(p.generate_s for p in out if not ready(p)) < plan.generate_s else None

    def work():
        jobs, takes, patches, redone, lengths = [], {}, [], set(), []
        for n, plan in enumerate(plans):
            item, shape = f"take-{plan.take}", digest(plan, look, r.nonce("clips"))
            row = db.step(r.pid, "clips", item)
            before = plans[n - 1] if plan.seam_in == "extend" else None
            extra = None if before and before.take in redone else patches_for(plan, row, shape, plans[n + 1] if n + 1 < len(plans) else None)
            if extra is None:
                redone.add(plan.take)
                lengths.append(plan.generate_s)
                keep = {"shape": shape, "marks": {str(t.shot): marks[str(t.shot)] for t in plan.shots}}
                jobs.append(take_job(r, brief, board, frames, looks, plan, item, main, keep, before, wait=bool(before) and before.take in redone))
                continue
            takes[item] = row["outputs"]
            lengths += [p.generate_s for p in extra if not ready(p)]
            for p in extra:
                first = p.shots[0].shot
                jobs.append(take_job(r, brief, board, frames, looks, p, f"patch-{first}", other[first] or main, keep_of(p)))
                patches.append(f"patch-{first}")
        r.say(f"  这次要生成 {len(lengths)} 段，一共 {sum(lengths):g} 秒")
        got = r.film("clips", jobs)
        takes |= {k: v for k, v in got.items() if k.startswith("take-")}
        if r.edit.get("tame_light"):
            takes = {k: v | {"file": evened(r, next(p for p in plans if k == f"take-{p.take}"), v["file"], frames)} for k, v in takes.items() if any(k == f"take-{p.take}" for p in plans)}
            got = got | {k: got[k] | {"file": evened(r, TakePlan(**got[k]["patch"]), got[k]["file"], frames)} for k in patches}
        shot_in = {f"take-{p.take}": takes[f"take-{p.take}"]["file"] for p in plans}
        rough = bumps(r, plans, shot_in, {p: got[p] for p in patches}) + drifts(r, brief, board, looks, plans, shot_in, {p: got[p] for p in patches})
        out = r.data("plan.json", {"takes": [p.model_dump() for p in plans], "patches": [got[p]["patch"] for p in patches]}, notes=notes + rough)
        files = {f"take-{p.take}": takes[f"take-{p.take}"]["file"] for p in plans} | {p: got[p]["file"] for p in patches}
        return out | {"files": out["files"] | files, "clips": files}

    return r.step("clips", [plans, look, marks], work, gate=lambda o: r.app["gates"]["clips"])


def evened(r: Run, plan: TakePlan, file: str, frames: dict[int, Path]) -> str:
    """拍出来忽然闪白的地方，照分镜图压回去。没有闪白就用原来的。"""
    clip = r.dir / file
    how = joins.tame(ffmpeg.read(clip), ffmpeg.probe(clip).fps, [[(t.at_s, joins.white(joins.small(frames[t.shot]))) for t in part] for part in runs_of(plan)])
    if how.min() > 0.9:
        return file
    return str(ffmpeg.press(clip, r.path(file.replace(".mp4", "-even.mp4")), how, joins.KNEE).relative_to(r.dir))


def bumps(r: Run, plans: list[TakePlan], takes: dict[str, str], patches: dict[str, dict]) -> list[str]:
    """没打算切、画面却跳了一下，叠了影，或者忽亮忽暗的地方。视频模型偶尔会这样，数出来告诉用户，由他决定要不要重拍。"""
    begin, small = {t.shot: t.start_s for p in plans for t in p.shots}, {n: TakePlan(**p["patch"]) for n, p in patches.items()}
    covered = {t.shot for p in small.values() for t in p.shots}
    found = []
    for name, plan, file in [*((n, p, f) for p, (n, f) in zip(plans, takes.items())), *((n, p, patches[n]["file"]) for n, p in small.items())]:
        clip, cuts = r.dir / file, [t.at_s for t in plan.shots if t.cut_in]
        info = ffmpeg.probe(clip)
        big = ffmpeg.read(clip, 360 if info.width < info.height else 640, every=2)
        whole = ffmpeg.read(clip)
        for what, times in (("多跳了一下", joins.jumps(whole, info.fps)), ("忽亮忽暗", joins.flares(whole, info.fps)), ("叠了影", joins.doubles(big, info.fps / 2))):
            for t in times:
                if plan.use_from + 0.1 < t < plan.use_to - 0.1 and all(abs(t - c) > 0.25 for c in cuts):
                    at = begin[plan.shots[0].shot] + t - plan.use_from
                    shot = max((n for n, b in begin.items() if b <= at + 0.05), key=begin.get)
                    found += [(at, shot, what)] if name in small or shot not in covered else []
    if not found:
        return []
    where = "；".join(f"第 {'、'.join(f'{at:.1f}' for at, _, w in sorted(found) if w == what)} 秒，画面{what}" for what in dict.fromkeys(w for _, _, w in sorted(found)))
    return [f"{where}。看着不顺，就点开第 {'、'.join(map(str, sorted({n for _, n, _ in found})))} 个镜头重拍"]


def drifts(r: Run, brief: Brief, board: Storyboard, looks: Looks, plans: list[TakePlan], takes: dict[str, str], patches: dict[str, dict]) -> list[str]:
    """拍出来以后，每个镜头的前半和后半各看一眼，跟标准像和别的镜头比。对不上的只提醒，要不要重拍由用户定。"""
    if not looks.files:
        return []
    views: dict[int, list[Path]] = {}
    for name, plan, file in [*((f"take-{p.take}", p, takes[f"take-{p.take}"]) for p in plans), *((n, TakePlan(**p["patch"]), p["file"]) for n, p in patches.items())]:       # 补拍的在后面，盖掉原来的
        ends = [*(t.at_s for t in plan.shots[1:]), plan.use_to]
        views |= {t.shot: [ffmpeg.frame(r.dir / file, t.at_s + (end - t.at_s) * x, r.path(f"clips/look-{t.shot}-{n}.png")) for n, x in enumerate((0.2, 0.8), 1)] for t, end in zip(plan.shots, ends)}
    try:
        odd = lineup(r, "clips", [(i, p) for i in sorted(views) for p in views[i]], portraits.setting(board), portraits.whole(looks), brief.ratio == "9:16")
    except ProviderError:                       # 只是提醒，问不成就算了，片子已经拍好了
        return []
    return [f"第 {i} 个镜头：{joined(what)}。看着别扭，就点开它重拍" for i, what in sorted(odd.items())]


def tidy_run(board: Storyboard) -> Storyboard:
    """从整条分镜里拿出来的几个镜头，最后一个不再连着后面。序号不能动。"""
    last = board.shots[-1]
    last.flows_into_next, last.joint_to_next = False, "end"
    return board


def take_job(r: Run, brief: Brief, board: Storyboard, frames: dict[int, Path], looks: Looks, plan: TakePlan, item: str, name: str, keep: dict, before: TakePlan | None = None,
             wait: bool = False) -> Job:
    """before：要接着它往下拍的上一段。wait：上一段这次也要重做，得等它做完。"""
    previous = f"take-{before.take}" if before else None

    def last_clip() -> Path:
        return r.dir / db.step(r.pid, "clips", previous)["outputs"]["file"]

    def request() -> VideoRequest:
        return take_request(r, brief, board, frames, looks, plan, item, name, tail_of(r, last_clip(), before, plan, name) if before else None)

    return Job(item=item, inputs=lambda: [plan, keep, name, r.nonce("clips"), r.resolution, brief.ratio, last_clip() if before else None],
               request=request, out=r.path(f"clips/{item}.mp4"), model=name, least_s=plan.use_to, keep=keep, after=previous if wait else None)


def tail_of(r: Run, clip: Path, before: TakePlan, plan: TakePlan, name: str) -> Path:
    """上一段用到的最后一小截，给下一段接着拍。没规定多长的，给 5 秒，让模型看清运动。"""
    lead = r.caps(name).lead_in_s or min(5.0, before.use_to)
    return ffmpeg.cut(clip, r.path(f"clips/lead-{plan.take}.mp4"), before.use_to - lead, before.use_to)


def take_request(r: Run, brief: Brief, board: Storyboard, frames: dict[int, Path], looks: Looks, plan: TakePlan, item: str, name: str, lead: Path | None) -> VideoRequest:
    caps, style = r.caps(name), r.entry("video", name)["prompt"]
    common = {"duration_s": plan.generate_s, "resolution": r.resolution, "ratio": brief.ratio, "audio": True}
    following = frames.get(plan.shots[-1].shot + 1) if plan.pin_end else None
    if lead is None and (r.app["create"]["strategy"] == "per_shot" or VideoMode.multi_shot not in caps.modes):      # 一个镜头一段：首帧，或者首尾帧
        shot = next(s for s in board.shots if s.index == plan.shots[0].shot)
        mode = VideoMode.first_last if following else VideoMode.first_frame
        text = r.write("clips", settings.prompt(f"video/{style}.md", shot=script.brief_of(shot)), item=item)
        return VideoRequest(mode=mode, prompt=first_line(style, mode, plan.generate_s) + text, first_frame=frames[shot.index], last_frame=following, **common)

    mode = VideoMode.extend if lead else VideoMode.multi_shot
    layout, items = script.Layout(f"video/{style}.take.yaml"), script.spans(plan, board, caps.lead_in_s)
    if brief.talks and caps.speaks:
        script.give_lines(items, board, lambda text: own_script.talk_s(text, r.app["script"]))
    voices = r.app["voices"]
    pins = [(t.at_s, frames[t.shot], t.shot) for t in plan.shots] + ([(plan.use_to, following, plan.shots[-1].shot + 1)] if following else [])
    real = portraits.filming(r, looks, [s for s in board.shots if s.index in {t.shot for t in plan.shots}])
    if caps.pins_keyframes:                     # 分镜图钉在时间点上，提示词里看不见它们，只提产品和人的标准像
        chosen, real = [], real[:caps.max_ref_images]
    else:                                       # 分镜图只能按顺序当参考图给，至少留一张的位置给产品
        room = caps.max_ref_images - 1
        starts = {s.marks[0][0] for s in items}
        chosen = pins if len(pins) <= room else [p for p in pins if p[0] in starts][:room]
        real = real[:caps.max_ref_images - len(chosen)]
    refs = [p[1] for p in chosen] + [p for _, p in real]
    names = [f"{layout.picture(n)}：第 {shot} 格，也就是 {layout.clock(at)} 那一刻的画面" for n, (at, _, shot) in enumerate(chosen, 1)]
    names += [f"{layout.picture(n)}：{what}" for n, (what, _) in enumerate(real, len(chosen) + 1)]
    names += [f"{layout.rules['video'].format(n=1)}：上一段的结尾，接着它往下拍"] if lead else []
    # 画面可能重画过，跟分镜的文字对不上。写提示词的模型得看着真正要用的画面写，不然视频走到那一格会跳一下
    seen = [p for _, p, _ in pins] if r.entry("writer").get("sees_images") else []
    told = settings.prompt("video/_look.md", which="，".join(f"第 {n} 张是第 {shot} 格" for n, (_, _, shot) in enumerate(pins, 1))) if seen else ""
    written = script.ask_script(lambda p, s, check=None: r.ask("clips", p, s, seen, check=check, item=item), f"video/{style}.take.md", layout, items, names, look=told, setting=portraits.setting(board) or "照每一格写的来")
    return VideoRequest(mode=mode, prompt=layout.compose(written, items, mode, [(n, at) for n, (at, _, _) in enumerate(chosen, 1)], voice=voices.get(brief.voice) or next(iter(voices.values()))),
                        ref_images=refs, lead_in=lead,
                        keyframes=[Keyframe(at_s=at, image=p) for at, p, _ in pins] if caps.pins_keyframes else [], **common)


def first_line(style: str, mode: str, seconds: float) -> str:
    """有的模型要在提示词最前面用固定的一句话，说明参考图对应视频的哪个时间。"""
    path = settings.ROOT / "prompts/video" / f"{style}.first_line.yaml"
    rules = yaml.safe_load(path.read_text(encoding="utf-8")) if path.exists() else {}
    if mode not in rules:
        return ""
    f = rules["frames"]
    count = f["plus"] + max(0, math.ceil((seconds * f["fps"] - f["plus"]) / f["step"] - 1e-6)) * f["step"]
    return settings.fill(rules[mode], {"end": f"{count / f['fps']:.2f}"}) + "\n\n"


def raw_video(r: Run, brief: Brief) -> None:
    """用户的提示词直接交给视频模型。一段拍得完的，一个字不改；拍不完的，按时间分成几段拍，再接成一条。"""
    name = r.models["video"]
    caps, notes = usable_caps(r, name)
    room = planner.room(caps.model_copy(update={"cut_step_s": 0.0}), max_take_s=r.app["create"]["max_take_s"])
    cells = planner.cells([brief.duration_s], room)
    mode = VideoMode.reference if VideoMode.reference in caps.modes else VideoMode.first_frame
    pictures = {"ref_images": r.images[:caps.max_ref_images]} if mode == VideoMode.reference else {"first_frame": r.images[0]}
    inputs = [brief, r.images, name, r.resolution]
    if len(cells) > 1:
        return raw_parts(r, brief, caps, room, cells, inputs, pictures, notes)

    def request() -> VideoRequest:
        return VideoRequest(mode=mode, prompt=brief.raw_prompt, duration_s=caps.fit(brief.duration_s), resolution=r.resolution, ratio=brief.ratio, audio=True, **pictures)

    def work():
        got = r.film("clips", [Job("take-1", lambda: [inputs, r.nonce("clips")], request, r.path("clips/take-1.mp4"), name, brief.duration_s)])
        return {"files": {"take-1": got["take-1"]["file"]}}

    clip = r.dir / r.step("clips", inputs, work, gate=lambda o: r.app["gates"]["clips"])["files"]["take-1"]

    def cutting():
        length = min(brief.duration_s, ffmpeg.probe(clip).duration_s)
        return export(r, brief, [assemble.Piece(clip, 0, 0, length)], length, [], [], brief.raw_prompt)

    r.step("assemble", [clip, r.edit, r.resolution, brief.ratio, policy.ai_label(r.app)], cutting)


def raw_parts(r: Run, brief: Brief, caps: VideoCaps, room: planner.Room, cells: list[planner.Cell], inputs: list, pictures: dict, notes: list[str]) -> None:
    """一段拍不完的：先把提示词按时间分开，再一段接一段地拍。后一段看得到前一段的结尾，和前面拍好的几张画面，人和地方才不会变。"""
    name, layout = r.models["video"], script.Layout(f"video/{r.entry('video')['prompt']}.take.yaml")

    def divide():
        parts, more = own_prompt.split(r, brief, cells, room, caps, layout)
        return r.data("clips/parts.json", [p.model_dump() for p in parts], notes=more)

    def file_of(take: int) -> Path:
        return r.dir / db.step(r.pid, "clips", f"take-{take}")["outputs"]["file"]

    def request(plan: TakePlan, text: str, before: TakePlan | None) -> VideoRequest:
        common = {"prompt": text, "duration_s": plan.generate_s, "resolution": r.resolution, "ratio": brief.ratio, "audio": True}
        if before is None:
            return VideoRequest(mode=VideoMode.reference if "ref_images" in pictures else VideoMode.first_frame, **common, **pictures)
        if "ref_images" not in pictures:        # 只认首帧的，就从上一段停下的那一帧接着拍
            return VideoRequest(mode=VideoMode.first_frame, first_frame=ffmpeg.frame(file_of(before.take), before.use_to - 0.05, r.path(f"clips/end-{before.take}.png")), **common)
        # 前面拍好的画面：第一段定下了人和地方，上一段是最近的样子
        looks = [(1, 0.15), (1, 0.4), (1, 0.65), (1, 0.9)] if before.take == 1 else [(1, 0.25), (1, 0.75), (before.take, 0.4), (before.take, 0.85)]
        count = len([x for x in own_prompt.still_names(r, caps, layout).split(layout.rules["parts"]["join"]) if x])
        stills = [ffmpeg.frame(file_of(t), plans[t - 1].use_from + (plans[t - 1].use_to - plans[t - 1].use_from) * x, r.path(f"clips/still-{plan.take}-{n}.png")) for n, (t, x) in enumerate(looks[-count:] if count else [], 1)]
        lead = tail_of(r, file_of(before.take), before, plan, name) if plan.seam_in == "extend" else None
        return VideoRequest(mode=VideoMode.extend if lead else VideoMode.reference, ref_images=[*pictures["ref_images"], *stills], lead_in=lead, **common)

    def job(plan: TakePlan, text: str, before: TakePlan | None) -> Job:
        item, previous = f"take-{plan.take}", f"take-{before.take}" if before else None
        return Job(item=item, inputs=lambda: [plan, text, r.images, name, r.resolution, brief.ratio, r.nonce("clips"), *([file_of(1), file_of(before.take)] if before else [])],
                   request=lambda: request(plan, text, before), out=r.path(f"clips/{item}.mp4"), model=name, least_s=plan.use_to, after=previous)

    plans: list[TakePlan] = []

    def work():
        got = r.step("clips", [brief.raw_prompt, brief.duration_s, [c.seconds for c in cells], name, r.images, r.nonce("clips")], divide, item="split")
        parts = [PromptPart(**x) for x in got["data"]]
        plans[:] = planner.plan_parts([p.seconds for p in parts], [p.goes_on for p in parts], caps, room.take, r.edit["tail_s"])
        r.say(f"  要生成 {len(plans)} 段，一共 {sum(p.generate_s for p in plans):g} 秒")
        made = r.film("clips", [job(plan, part.prompt, plans[n - 1] if n else None) for n, (plan, part) in enumerate(zip(plans, parts))])
        files = {k: v["file"] for k, v in made.items()}
        out = r.data("plan.json", {"takes": [p.model_dump() for p in plans], "patches": []}, notes=[f"{brief.duration_s:g} 秒一段拍不完，按时间分成了 {len(plans)} 段接着拍，再接成一条", *notes, *got["notes"]])
        return out | {"files": out["files"] | files, "clips": files}

    made = r.step("clips", [*inputs, [c.seconds for c in cells]], work, gate=lambda o: r.app["gates"]["clips"])
    takes, clips = [TakePlan(**p) for p in made["data"]["takes"]], [r.dir / made["clips"][f"take-{p['take']}"] for p in made["data"]["takes"]]

    def cutting():
        pieces, cuts, odd = seamed(r, takes, clips)
        out = export(r, brief, pieces, brief.duration_s, [], cuts, brief.raw_prompt)
        return out | {"notes": odd + out["notes"]}

    r.step("assemble", [clips, takes, r.edit, r.resolution, brief.ratio, policy.ai_label(r.app)], cutting)


def seamed(r: Run, plans: list[TakePlan], clips: list[Path]) -> tuple[list[assemble.Piece], list[float], list[str]]:
    """把接着拍的几段接起来。重放的那一截跟上一段是同一个画面：拿它对颜色，再淡化过去。对不上就说明没接住，按硬切处理。返回时间线、哪几处是硬切、要告诉用户的话。"""
    pieces, cuts, notes, at = [], [], [], 0.0
    for n, (plan, clip) in enumerate(zip(plans, clips)):
        piece = assemble.Piece(clip, round(at, 3), plan.use_from, plan.use_to)
        if plan.seam_in == "extend":
            before, ends = pieces[-1], [r.path(f"clips/seam-{plan.take}-{x}.png") for x in ("a", "b")]
            ffmpeg.frame(before.file, before.use_to - 0.05, ends[0]), ffmpeg.frame(clip, max(0.0, plan.use_from - 0.05), ends[1])
            if grid.alike(*ends) >= SAME_VIEW:
                piece.blend_s = min(r.edit["blend_s"], plan.use_from)
                piece.gain = tuple(a * b for a, b in zip(before.gain, joins.gain([joins.small(ends[1])], [joins.small(ends[0])]))) if r.edit["color_match"] else before.gain
            else:
                cuts.append(piece.start_s)
                notes.append(f"第 {plan.take} 段没有接住上一段，第 {at:.1f} 秒那里画面会换一下。看着不顺，就重拍一次")
        elif n:
            cuts.append(piece.start_s)
        pieces.append(piece)
        at += plan.use_to - plan.use_from
    return pieces, cuts, notes


# ---------- 7. 剪辑 ----------
def finish(r: Run, card: ProductCard, brief: Brief, board: Storyboard, frames: dict[int, Path], made: dict) -> None:
    plans, patches = [TakePlan(**p) for p in made["data"]["takes"]], {p["shots"][0]["shot"]: TakePlan(**p) for p in made["data"]["patches"]}

    def work():
        times = {t.shot: (t.start_s, t.start_s + t.duration_s) for p in plans for t in p.shots}
        quiet = {s.index for s in board.shots if not (brief.talks and s.voiceover.strip())}
        size, parts, texts = assemble.out_size(brief.ratio, r.short_side), timeline(r, plans, patches, made["clips"], frames, quiet), []
        cuts = [times[b.index][0] for a, b in zip(board.shots, board.shots[1:]) if not a.flows_into_next]
        for s in board.shots:
            (at, end), said = times[s.index], captions.phrases(s.voiceover, size) if brief.subtitled else []
            big = "title" if said else "hero" if s is board.shots[-1] and end - at >= 1.5 else "caption"        # 片尾定版的字大一号
            words = [(title, big, at, end)] if (title := captions.tidy(s.on_screen_text)) else []
            if card.price and s is board.shots[-1]:             # 价格放在最后一个镜头
                words.append((card.price, "price", at, end))
            lasts = min(end - at, own_script.talk_s(s.voiceover, r.app["script"]) * 1.3 + 0.6)       # 台词的字幕跟着话走：话说完以后画面还长的，字幕早一点收
            for text, share in said:
                words.append((text, "line", at, at + lasts * share))
                at += lasts * share
            with tempfile.TemporaryDirectory() as side:         # 看着拍出来的真画面挑地方，不然字会压在产品上
                under, taken = glimpses(parts, *times[s.index], Path(side)) if words else [], []
                for text, kind, a, b in words:
                    got = captions.place(text, size, kind, under, [x for x, _ in said] if kind == "line" else [], taken)
                    got.start_s, got.end_s = a + (0.2 if a in cuts and kind != "line" else 0.05), b - 0.05        # 切口上先让转场走完，字再出来
                    texts.append(got)
                    taken += [got.box] if kind != "line" else []        # 几条台词是轮流出现的，不用互相躲
        return export(r, brief, parts, max(b for _, b in times.values()), texts, cuts, f"{board.title}。{board.concept}")

    files = [r.dir / f for f in made["clips"].values()]
    texts = [[s.index, s.on_screen_text, *([s.voiceover] if brief.subtitled else [])] for s in board.shots]
    r.step("assemble", [made["data"], files, frames, texts, card.price, r.edit, r.resolution, brief.ratio, policy.ai_label(r.app)], work)


def glimpses(parts: list[assemble.Piece], a: float, b: float, side: Path) -> list[Path]:
    """成片的 a 到 b 秒之间，画面是什么样：从头到尾看五眼。"""
    out = []
    for t in (a + 0.1 + (b - a - 0.2) * n / 4 for n in range(5)):
        p = next(p for p in reversed(parts) if p.start_s <= t)
        out.append(ffmpeg.frame(p.file, p.use_from + t - p.start_s, side / f"{round(t * 1000)}.png"))
    return out


def timeline(r: Run, plans: list[TakePlan], patches: dict[int, TakePlan], files: dict[str, str], frames: dict[int, Path], quiet: set[int]) -> list[assemble.Piece]:
    """把每一段放到时间线上：补拍的盖掉原来的，剪点挑两边运动接得上的，颜色对着分镜图校。quiet：没人说话的镜头，只有它们的剪点能挪，不然会剪掉半个字。"""
    items = []
    for i, plan in enumerate(plans):
        clip, offset, parts = r.dir / files[f"take-{plan.take}"], plan.use_from - plan.shots[0].start_s, runs_of(plan)
        # 接着上一段拍的，和本来连着、没办法才断开的，淡化过去。续拍只返回新内容的模型没有重叠的画面，直接接上
        overlap = min(r.edit["blend_s"], plan.use_from) if plan.seam_in == "extend" or plan.seam_in == "cut" and not plan.shots[0].cut_in else 0.0
        fixed = plan.seam_in in JOINED or i + 1 < len(plans) and plans[i + 1].seam_in in JOINED
        for n, part in enumerate(parts):
            start, end = part[0].start_s, part[-1].start_s + part[-1].duration_s
            still = all(t.shot in quiet for t in part)
            if patch := patches.get(part[0].shot):
                items.append({"file": r.dir / files[f"patch-{part[0].shot}"], "plan": patch, "start": start, "use_from": patch.use_from, "use_to": patch.use_to,
                              "blend": 0.0, "loose": still, "cut": True})
            elif items and n and items[-1]["file"] == clip:         # 跟前一截本来就是连着的，不用断开
                items[-1]["use_to"] = end + offset
            else:                               # 只有一个连续镜头、两头又都是硬切的，才能前后挪；里面有切点的，挪了会跟字幕对不上
                items.append({"file": clip, "plan": plan, "start": start, "use_from": start + offset, "use_to": end + offset, "blend": overlap if n == 0 else 0.0,
                              "loose": still and len(parts) == 1 and overlap == 0 and not fixed, "cut": n > 0 or overlap == 0})
    seen = {x["file"]: ffmpeg.read(x["file"]) for x in items}
    if len(items) > 1:
        moves = {f: joins.motion(v) for f, v in seen.items()}
        rates = {ffmpeg.probe(f).fps for f in seen}
        if len(rates) == 1:                     # 帧率不一样的几段没法逐帧比，就按原来的剪点
            for x, move in zip(items, joins.slip([x | {"motion": moves[x["file"]]} for x in items], rates.pop(), r.edit["slip_s"])):
                x["use_from"], x["use_to"] = x["use_from"] + move, x["use_to"] + move
    for x in items:
        x["gain"] = (1.0, 1.0, 1.0)
        if r.edit["color_match"]:
            rate = ffmpeg.probe(x["file"]).fps
            x["gain"] = joins.gain([joins.at(seen[x["file"]], t.at_s, rate) for t in x["plan"].shots], [joins.small(frames[t.shot]) for t in x["plan"].shots])
    return [assemble.Piece(x["file"], x["start"], x["use_from"], x["use_to"], x["blend"], x["gain"]) for x in items]


def export(r: Run, brief: Brief, parts: list[assemble.Piece], total: float, texts: list[captions.Words], cuts: list[float], about: str) -> dict:
    """先剪出一条没有字的底片，声音都在里面；再加动态字幕和转场。cuts 是哪几处硬切，about 是这条片子讲什么，配乐用。"""
    edit, notes, plates = r.edit, [], []
    size = assemble.out_size(brief.ratio, r.short_side)
    if policy.ai_label(r.app):
        captions.draw("AI 生成", size, r.path("captions/label.png"), "label")
        plates.append(r.path("captions/label.png"))
    if edit["logo"]:
        plates.append(captions.logo(settings.ROOT / edit["logo"], size, r.path("captions/logo.png")))
    bgm = music.score(r, brief, about, total, cuts, notes)
    # 有人说话时，声音不能压低，硬切处也不能早进晚走，不然两句话会叠在一起
    sound = assemble.Sound(clip_volume=edit["clip_sfx_volume"] if bgm and not brief.talks else 1.0, overlap_s=0.05 if brief.talks else edit["sound_overlap_s"], bgm=bgm, loudest=edit["loudest"])
    final, base = r.path("final.mp4"), r.path("edit/base.mp4")
    done = False
    if edit["motion"]:
        try:
            assemble.compose(base, size, edit["fps"], total, parts, sound=sound, quality=ffmpeg.CLEAN)
            polish.film(base, final, texts, polish.cuts_for(base, cuts, total), plates, r.path("edit/page"))
            done = True
        except ffmpeg.MediaError as e:
            notes.append(f"动态字幕和转场这次没做成，先用了普通字幕。{log_detail('polish', str(e))}")
        finally:
            base.unlink(missing_ok=True)
    if not done:
        if texts and not captions.find_font(20)[1]:
            notes.append("字幕用的是电脑自带的字体，正式发布前要换成有商用授权的")
        overlays = [assemble.Overlay(captions.paint(x, size, r.path(f"captions/{n:02d}.png")), x.start_s, x.end_s) for n, x in enumerate(texts, 1)]
        assemble.compose(final, size, edit["fps"], total, parts, [*overlays, *(assemble.Overlay(p, 0, total) for p in plates)], sound=sound)
    return {"files": {"final.mp4": "final.mp4"}, "seconds": total, "notes": notes,
            "parts": [{"file": p.file.name, "from": round(p.start_s, 3), "to": round(p.end_s, 3)} for p in parts]}
