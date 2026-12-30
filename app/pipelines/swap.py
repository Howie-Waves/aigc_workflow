"""功能二：把参考视频里的产品换成自己的。

自己的或有授权的视频：只动有产品的镜头，先给一张静态图看，再用视频编辑换整段，贴回原来的位置。
别人的视频：只取结构，写成新的分镜，照 create 的后半段重拍。
"""
import shutil
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from pydantic import create_model

from app import db, policy, settings
from app.media import assemble, captions, ffmpeg, joins, shots
from app.pipelines import create, planner, quality, script
from app.pipelines.run import Job, Run, digest
from app.schemas import (Brief, Keyframe, ProductCard, SegmentPlan, SourceAnalysis, SourceOverview, SourceShot, Storyboard, VideoCaps, VideoMode,
                         VideoRequest)

BY_PROGRAM = {"index", "start_s", "end_s", "plan"}       # 这几项由程序填，不问模型
SourceShotLook = create_model("SourceShotLook", **{k: (f.annotation, f) for k, f in SourceShot.model_fields.items() if k not in BY_PROGRAM})
VIDEO = [{"video_input"}]                                # 能看着原片改的都行，谁排在前面就用谁。有 edit 的真的在原片上改；没有的，把原片当参考视频给它，写明是在改这一段


def needs(rights: str) -> dict[str, list[set[str]]]:
    """要用到哪几个位置，各要什么能力。一开始就全挑好，免得前面花了钱才发现缺东西。"""
    return {"vision": [{"sees_images"}], "writer": [set()], "image": [set()], "video": VIDEO if policy.may_swap(rights) else create.VIDEO}


def start(r: Run) -> None:
    rights = r.project["source_rights"]
    own = policy.may_swap(rights)
    if not own:
        create.check_config(r.app)
    for role, wanted in needs(rights).items():
        r.choose(role, wanted)
    card = create.product_card(r)
    source = ingest(r)
    analysis = plan(r, analyze(r, card, source, cut(r, source)), own)
    if not own:
        brief = remake_brief(r, analysis)
        return create.film(r, card, brief, remake(r, card, brief, analysis))
    mode = mode_of(r.caps(r.models["video"]))
    segments = planner.plan_segments(analysis.shots, r.caps(r.models["video"]).for_mode(mode), analysis.duration_s, blend=r.edit["blend_s"], whole=mode == VideoMode.reference)
    made = swap_clips(r, card, analysis, segments, source, proof(r, card, analysis, segments, source))
    finish(r, analysis, segments, source, *conform(r, analysis, segments, source, made))


def mode_of(caps: VideoCaps) -> VideoMode:
    return VideoMode.edit if VideoMode.edit in caps.modes else VideoMode.reference


# ---------- 1. 整理 ----------
def ingest(r: Run) -> Path:
    def work():
        raw, most = r.videos[0], r.app["swap"]["max_source_s"]
        info = ffmpeg.probe(raw)
        if info.duration_s > most:
            raise ValueError(f"参考视频 {info.duration_s:.0f} 秒，最长 {most} 秒，先剪短再传。上限在 config/app.yaml 的 swap.max_source_s")
        shrink = min(1.0, 1080 / min(info.width, info.height))
        size = (round(info.width * shrink / 2) * 2, round(info.height * shrink / 2) * 2)
        fps = min(60, max(24, round(info.fps, 3)))              # 改视频的模型只收 24～60 帧
        out = ffmpeg.cut(raw, r.path("source.mp4"), 0, info.duration_s, fps=fps, size=size)
        ffmpeg.run(["-i", out, "-vn", "-ac", 2, "-ar", 48000, r.path("audio.wav")])
        return {"files": {"source.mp4": "source.mp4", "audio.wav": "audio.wav"}}

    r.step("ingest", [r.videos[:1], r.app["swap"]["max_source_s"]], work)
    return r.dir / "source.mp4"


# ---------- 2. 找切点 ----------
def cut(r: Run, source: Path) -> list[tuple[float, float]]:
    marks = r.step("cut", [source], lambda: r.data("shots.json", [list(x) for x in shots.find_shots(source)]))["data"]
    return [(a, b) for a, b in marks]


# ---------- 3. 看懂 ----------
def analyze(r: Run, card: ProductCard, source: Path, marks: list[tuple[float, float]]) -> SourceAnalysis:
    mine, again = r.choices.get("old_product"), r.nonce("analyze")      # 用户改过旧产品的说法，以他说的为准
    total = marks[-1][1]

    def overview() -> dict:
        sheet = shots.contact(source, shots.moments(0, total, min(24, max(6, round(total)))), r.path("analysis/overview.jpg"), columns=6, width=320)
        return r.ask("analyze", settings.prompt("analysis/source_overview.md", schema=SourceOverview), SourceOverview, [sheet], role="vision", item="overview").model_dump()

    def work():
        whole = r.step("analyze", [source, again], overview, item="overview")
        old = mine or whole["old_product"]

        def look(n: int) -> SourceShot:
            a, b = marks[n]
            text = settings.prompt("analysis/source_shot.md", index=n + 1, old_product=old, product_card=f"{card.name}，{card.look}", schema=SourceShotLook)

            def ask() -> dict:
                strip = shots.contact(source, shots.moments(a, b), r.path(f"analysis/{n + 1:02d}.jpg"), columns=5)
                return {"look": r.ask("analyze", text, SourceShotLook, [strip], role="vision", item=f"shot-{n + 1}").model_dump()}

            return SourceShot(index=n + 1, start_s=a, end_s=b, **r.step("analyze", [source, a, b, text, again], ask, item=f"shot-{n + 1}")["look"])

        info = ffmpeg.probe(source)
        return r.data("analysis.json", SourceAnalysis(rights=r.project["source_rights"], duration_s=total, fps=info.fps, width=info.width, height=info.height, old_product=old,
                                                      style=whole["style"], rhythm=shots.rhythm(marks), shots=r.each(look, list(range(len(marks))))))

    return SourceAnalysis(**r.step("analyze", [source, marks, mine, card.name, card.look], work)["data"])


# ---------- 4. 每个镜头怎么处理 ----------
def plan(r: Run, analysis: SourceAnalysis, own: bool) -> SourceAnalysis:
    mine = r.choices.get("plan", {})

    def decide(s: SourceShot) -> str:
        if not own:
            return "remake"
        if str(s.index) in mine:
            return mine[str(s.index)]
        return "keep" if not s.product_visible else "ask" if s.mismatch.strip() else "swap"

    def work():
        got = analysis.model_copy(deep=True)
        for s in got.shots:
            s.plan = decide(s)
        todo = [s for s in got.shots if s.plan in ("swap", "ask")]
        if own and not todo:
            raise ValueError(f"这条视频里没有要换的镜头（现在认的旧产品是“{got.old_product}”）。认错了就改一下旧产品的说法再试")
        notes = [f"第 {s.index} 个镜头换了可能穿帮：{s.mismatch}。直接确认就照换，不想换就把它设成保留原样" for s in todo if s.plan == "ask"]
        if texts := [f"第 {s.index} 个镜头 {'、'.join(s.burned_text)}" for s in todo if s.burned_text]:
            notes.append("画面里压着字，换产品时不会改这些字：" + "；".join(texts))
        return r.data("analysis.json", got, notes=notes)

    out = r.step("plan", [analysis, mine, own], work, gate=lambda o: any(s["plan"] == "ask" for s in o["data"]["shots"]))
    got = SourceAnalysis(**out["data"])
    for s in got.shots:                         # 用户看过原因还点了确认，就是照换
        s.plan = "swap" if s.plan == "ask" else s.plan
    if own and faces(got, [s.index for s in got.shots]):
        r.choose("video", VIDEO, faces=True)
    return got


def faces(analysis: SourceAnalysis, wanted: list[int]) -> bool:
    return any(s.real_face for s in analysis.shots if s.plan == "swap" and s.index in wanted)


# ---------- 5. 先换一张静态图 ----------
@dataclass
class Still:
    """换好产品的一张静态图：照原片的哪一刻换，给哪一段用。"""
    segment: int                                # 从 0 数
    shot: int
    at_s: float                                 # 原片第几秒
    name: str
    like: str = ""                              # 照着哪一张画：同一个镜头里先换好的那张

    @property
    def file(self) -> str:
        return f"proof/{self.name}.png"


def stills_of(analysis: SourceAnalysis, segments: list[SegmentPlan], most: int) -> list[Still]:
    """每个要换的镜头一张，挑产品最清楚的那一刻。长镜头拆成两段的，两段各一张。

    手里拿着的产品会转、会倾斜，只给一张，后面的样子就全靠模型猜，标签容易变暗、变糊。这种再加一张离得最远的时刻。most 是一段最多几张。
    """
    every, seen, out = {s.index: s for s in analysis.shots}, Counter(), []

    def name(i: int) -> str:
        seen[i] += 1
        return f"{i:02d}" if seen[i] == 1 else f"{i:02d}-{seen[i]}"

    for n, seg in enumerate(segments):
        mine, more = [], []
        for i in seg.shots:
            s, moments = every[i], shots.moments(every[i].start_s, every[i].end_s)
            a, b = max(s.start_s, seg.clip_from + seg.use_from), min(s.end_s, seg.clip_from + seg.use_to)
            best = moments[min(5, max(1, s.best_frame)) - 1]
            mine.append(Still(n, i, best if a <= best < b else round((a + b) / 2, 3), name(i)))
            far = max((t for t in moments if a <= t < b), key=lambda t: abs(t - mine[-1].at_s), default=None)
            if s.hand_overlap and far is not None and abs(far - mine[-1].at_s) >= 1:
                more.append((i, far, mine[-1].name))
        mine += [Still(n, i, at, name(i), like) for i, at, like in more[:max(0, most - len(mine))]]
        out += sorted(mine, key=lambda x: x.at_s)
    return out


def proof(r: Run, card: ProductCard, analysis: SourceAnalysis, segments: list[SegmentPlan], source: Path) -> list[Still]:
    caps = r.caps(r.models["video"])
    stills = stills_of(analysis, segments, caps.max_pins if caps.pins_keyframes else min(caps.max_pins, caps.max_ref_images - 1))
    again = {str(s.shot): r.nonce(f"proof:{s.shot}") for s in stills}
    prompt = settings.prompt("swap/proof.md", old_product=analysis.old_product, product_name=f"{card.name}（{card.look}）", real_size=card.real_size or "不清楚，按手和旁边东西的比例来")
    if len(r.images) > 1:
        prompt += "\n" + settings.prompt("swap/angles.md", pictures="、".join(f"图片 {n + 2}" for n in range(1, len(r.images))))

    def one(s: Still) -> tuple[list[str], list[str]]:
        was, raw = r.path(f"proof/{s.name}-before.png"), f"proof/{s.name}-first.png"
        given = [*r.images, *([r.dir / f"proof/{s.like}.png"] if s.like else [])]
        text = prompt + ("\n" + settings.prompt("swap/same.md", picture=f"图片 {len(given) + 1}") if s.like else "") + quality.wrong(r, s.name)

        def work():
            ffmpeg.frame(source, s.at_s, was)
            r.draw("proof", text, (analysis.width, analysis.height), r.path(raw), [was, *given], item=f"still-{s.name}")
            return {"files": {"before": f"proof/{was.name}", "after": raw}}

        first = r.dir / r.step("proof", [source, s.at_s, text, given, again[str(s.shot)], r.nonce("proof")], work, item=f"still-{s.name}")["files"]["after"]
        best, left, fixed = quality.mend(r, card, s.name, first, (analysis.width, analysis.height), step="proof")     # 别的东西都是原片里真有的，只看产品
        if best != r.dir / s.file:
            shutil.copyfile(best, r.dir / s.file)
        return left, fixed

    def work():
        first = [s for s in stills if not s.like]
        found = dict(zip([s.name for s in first], r.each(one, first)))             # 后一批要照着前一批画，所以分两批
        later = [s for s in stills if s.like]
        found |= dict(zip([s.name for s in later], r.each(one, later)))
        files = {s.name: s.file for s in stills} | {f"{s.name}-before": f"proof/{s.name}-before.png" for s in stills}
        return {"files": files, "stills": [vars(s) for s in stills], "notes": [f"第 {s.shot} 个镜头的产品画错了，已经自动重画：{'；'.join(d)}" for s in stills if (d := found[s.name][1])]
                + [f"第 {s.shot} 个镜头的产品可能不像：{'；'.join(d)}" for s in stills if (d := found[s.name][0])]}

    r.step("proof", [source, [[s.name, s.at_s] for s in stills], prompt, r.images, again], work, gate=lambda o: r.app["gates"]["proof"])
    return stills


# ---------- 6. 换整段视频 ----------
def inside(analysis: SourceAnalysis, seg: SegmentPlan) -> list[script.Span]:
    """这一段里有哪几个镜头，时间从这一段的开头算。"""
    out = []
    for s in analysis.shots:
        a, b = max(s.start_s, seg.clip_from) - seg.clip_from, min(s.end_s, seg.clip_to) - seg.clip_from
        if b - a < 0.05:
            continue
        facts = [f"{s.shot_size} / {s.camera}", f"动作：{s.action}", f"光线：{s.lighting}"]
        facts.append(f"产品：{s.product_pose}" + ("，手挡住了一部分" if s.hand_overlap else "") if s.index in seg.shots else "这个镜头跟原视频一样，不用改")
        out.append(script.Span(a, b, [(a, "。".join(x.rstrip("。") for x in facts) + "。")], [s.index]))
    return out


def swap_clips(r: Run, card: ProductCard, analysis: SourceAnalysis, segments: list[SegmentPlan], source: Path, stills: list[Still]) -> list[Path]:
    def job(n: int) -> Job:
        seg, mine = segments[n], [s for s in stills if s.segment == n]
        name = next((m for i in seg.shots if (m := r.shot_model(i, VIDEO, faces(analysis, seg.shots)))), r.models["video"])
        caps, style, length = r.caps(name), r.entry("video", name)["prompt"], seg.clip_to - seg.clip_from
        mode = mode_of(caps)
        limits = caps.for_mode(mode)
        if not limits.min_s - 0.01 <= length <= limits.max_s + 0.01:
            raise ValueError(f"第 {'、'.join(map(str, seg.shots))} 个镜头所在的这一段是 {length:.1f} 秒，{r.title(name)} 只能做 {limits.min_s:g}～{limits.max_s:g} 秒的，换一个模型")
        pins = [(s.at_s - seg.clip_from, r.dir / s.file) for s in mine][:caps.max_pins]
        pinned = caps.pins_keyframes and mode == VideoMode.edit         # 静态图能钉在时间点上的，不用再给产品图

        def request() -> VideoRequest:
            ask = length if mode == VideoMode.edit else limits.fit(length)                     # 只认整秒的，原片又没有多的可带，就停在最后一帧补满
            piece = ffmpeg.cut(source, r.path(f"swap/source-{n + 1}.mp4"), seg.clip_from, seg.clip_from + ask, pad=ask > length)
            shown = pins if pinned else pins[:caps.max_ref_images - 1]
            # 顺序：产品图、换好的静态图、产品的其他角度。提示词里按这个顺序说
            refs = [] if pinned else [r.images[0], *(p for _, p in shown), *r.images[1:]][:caps.max_ref_images]
            text = words(item, seg, style, mode, [at for at, _ in shown], len(refs), caps.max_prompt)
            return VideoRequest(mode=mode, prompt=text, duration_s=ask, resolution=r.resolution, ratio="16:9" if analysis.width >= analysis.height else "9:16",
                                source_video=piece if mode == VideoMode.edit else None, ref_videos=[] if mode == VideoMode.edit else [piece],
                                keyframes=[Keyframe(at_s=at, image=p) for at, p in shown] if pinned else [], ref_images=refs)

        item = f"seg-{n + 1}"
        redo = [r.nonce("swap_clips"), *(r.nonce(f"swap_clips:{i}") for i in seg.shots)]        # 重做其中一个镜头，就要重做整段
        return Job(item, lambda: [source, seg, pins, name, r.resolution, analysis.old_product, card, redo], request, r.path(f"swap/{item}.mp4"), name, length)

    def words(item: str, seg: SegmentPlan, style: str, mode: VideoMode, times: list[float], given: int, most: int) -> str:
        """有拼法文件的，先让 writer 描述成品再拼；没有的，模板本身就是提示词。given 是一共给了几张参考图，most 是最多几个字符。"""
        first = 2 if given else 1               # 第一张静态图排第几
        angles = range(first + len(times), given + 1)
        if not (settings.ROOT / "prompts/swap" / f"{style}.yaml").exists():
            name = script.Layout(f"video/{style}.take.yaml").picture
            more = settings.prompt("swap/angles.md", pictures="、".join(map(name, angles))) if angles else ""
            return settings.prompt(f"swap/{style}.md", old_product=analysis.old_product, product_name=card.name, proofs="、".join(name(first + k) for k in range(len(times))), angles=more)
        layout, items = script.Layout(f"swap/{style}.yaml", given=mode == VideoMode.reference), inside(analysis, seg)
        return script.ask_script(lambda p, s, check=None: r.ask("swap_clips", p, s, check=check, item=item), f"swap/{style}.md", layout, items, [],
                                 final=lambda x: layout.compose(x, items, mode, [(first + k, at) for k, at in enumerate(times)], [1, *angles] if given else []), most=most,
                                 old_product=analysis.old_product, product_card=f"{card.name}。{card.look}。不能变的地方：{'；'.join(card.must_keep)}")

    jobs = [job(n) for n in range(len(segments))]

    def work():
        new = [s for s, j in zip(segments, jobs) if not r.fresh(db.step(r.pid, "swap_clips", j.item), digest(j.inputs()))]
        r.say(f"  这次要换 {len(new)} 段，一共 {sum(s.clip_to - s.clip_from for s in new):.1f} 秒")
        return {"files": {k: v["file"] for k, v in r.film("swap_clips", jobs).items()}, "segments": [s.model_dump() for s in segments]}

    out = r.step("swap_clips", [j.inputs() for j in jobs], work, gate=lambda o: r.app["gates"]["clips"])
    return [r.dir / out["files"][j.item] for j in jobs]


# ---------- 7. 对齐 ----------
def film_size(r: Run, analysis: SourceAnalysis) -> tuple[int, int]:
    """成片多大：画幅跟原片一样，清晰度按用户选的。原片本来就小的不放大。"""
    shrink = min(1.0, r.short_side / min(analysis.width, analysis.height))
    return round(analysis.width * shrink / 2) * 2, round(analysis.height * shrink / 2) * 2


def conform(r: Run, analysis: SourceAnalysis, segments: list[SegmentPlan], source: Path, made: list[Path]) -> tuple[list[Path], list[list[float]]]:
    """时长、帧率、尺寸和颜色都对到原片上，不然贴回去会错位、会变色。返回对齐后的文件，和各自要校多少颜色。"""
    size = film_size(r, analysis)

    def one(n: int) -> Path:
        want, clip, out = segments[n].clip_to - segments[n].clip_from, made[n], r.path(f"conform/seg-{n + 1}.mp4")
        ratio = ffmpeg.probe(clip).duration_s / want
        # 差得不多（常差零点几秒）就整段匀一匀。长出很多的，是模型只认固定的帧数、在结尾补了停帧，直接不要
        speed = 1 / ratio if ratio <= 1.02 else 1.0
        ffmpeg.run(["-i", clip, "-an", "-vf", f"setpts=(PTS-STARTPTS)*{speed:.6f},fps={analysis.fps},scale={size[0]}:{size[1]}:force_original_aspect_ratio=increase:flags=lanczos,"
                    f"crop={size[0]}:{size[1]},setsar=1,tpad=stop=-1:stop_mode=clone", "-frames:v", round(want * analysis.fps), *ffmpeg.DRAFT, out])
        return out

    def work():
        files, was, gains = r.each(one, list(range(len(segments)))), ffmpeg.read(source), []
        for seg, path in zip(segments, files):
            now, times = ffmpeg.read(path), shots.moments(seg.use_from, seg.use_to, 8)
            pairs = [(joins.at(now, t, analysis.fps), joins.at(was, seg.clip_from + t, analysis.fps)) for t in times]
            gains.append(joins.gain([a for a, _ in pairs], [b for _, b in pairs], same_scene=True) if r.edit["color_match"] else (1.0, 1.0, 1.0))
        return {"files": {p.stem: str(p.relative_to(r.dir)) for p in files}, "gains": gains}

    out = r.step("conform", [source, segments, made, r.edit["color_match"], size], work)
    return [r.dir / f for f in out["files"].values()], out["gains"]


# ---------- 8. 贴回去 ----------
def finish(r: Run, analysis: SourceAnalysis, segments: list[SegmentPlan], source: Path, files: list[Path], gains: list[list[float]]) -> None:
    def work():
        parts = [assemble.Piece(p, s.clip_from + s.use_from, s.use_from, s.use_to, s.blend_in_s, tuple(g)) for p, s, g in zip(files, segments, gains)]
        size, label = film_size(r, analysis), []
        if policy.ai_label(r.app):
            captions.label("AI 生成", size, r.path("captions/label.png"))
            label = [assemble.Overlay(r.path("captions/label.png"), 0, analysis.duration_s)]
        assemble.compose(r.path("final.mp4"), size, analysis.fps, analysis.duration_s, parts, label, base=source)
        return {"files": {"final.mp4": "final.mp4"}, "seconds": analysis.duration_s,
                "parts": [{"file": p.file.name, "from": round(p.start_s, 3), "to": round(p.end_s, 3)} for p in parts],
                "notes": ["原声没有改。里面要是提到旧产品的名字或价格，发布前要自己换掉"]}

    r.step("assemble", [source, segments, files, gains, film_size(r, analysis), policy.ai_label(r.app)], work)


# ---------- 别人的视频：照结构重拍 ----------
def remake_brief(r: Run, analysis: SourceAnalysis) -> Brief:
    return Brief(**r.project["brief"]).model_copy(update={
        "shot_count": len(analysis.shots), "duration_s": round(analysis.duration_s, 2), "max_cuts": None, "ratio": "16:9" if analysis.width >= analysis.height else "9:16"})


def remake(r: Run, card: ProductCard, brief: Brief, analysis: SourceAnalysis) -> Storyboard:
    lines = [f"整体：{analysis.rhythm}。画面风格：{analysis.style}"]
    for s in analysis.shots:
        facts = {"景别": s.shot_size, "运镜": s.camera, "灯光": s.lighting, "动作": s.action, "转场": s.transition_out, "产品": s.product_pose if s.product_visible else "没出现"}
        lines.append(f"第 {s.index} 个镜头，{s.end_s - s.start_s:.2f} 秒。" + "；".join(f"{k}：{v}" for k, v in facts.items() if v))
    head = settings.prompt("storyboard/remake.md", source_analysis="\n".join(lines))
    return create.storyboard(r, card, brief, head, "没有", [round(s.end_s - s.start_s, 3) for s in analysis.shots])
