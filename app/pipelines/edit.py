"""剪辑：把拍好的几段剪成一条片子。

先听清每句话在素材的哪里，请 AI 定哪里停久一点、哪里让人眼前一亮；再配乐、照着拍子排节奏、变速、混音；最后放上字和转场。
每一步做不成都有退路：排不出节奏就照分镜的秒数剪，网页用不了就放不会动的字，没配上音乐就不配。片子总出得来。
"""
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from app import policy, settings
from app.media import assemble, captions, ffmpeg, grid, joins, mix, polish, retime, rhythm, speech
from app.media.captions import Row, Words, tidy
from app.pipelines import music
from app.pipelines.own_script import letters, talk_s
from app.pipelines.run import Run
from app.providers.common import ProviderError, log_detail
from app.schemas import Brief, EditIdea, ProductCard, Shot, Storyboard, TakePlan, TakeShot, TitleIdea

HOLD = {"short": 0.75, "normal": 1.0, "long": 1.35}
QUICK_S = 1.9             # 前后两个镜头都比这短，切的时候加一声很轻的“嗖”
DASH_S = 8.0              # 比这长的镜头不冲，一下子跨过去太多，拍好的都看不见了


def runs_of(plan: TakePlan) -> list[list[TakeShot]]:
    """一段里的几个连续镜头。"""
    out: list[list[TakeShot]] = []
    for t in plan.shots:
        if t.cut_in or not out:
            out.append([])
        out[-1].append(t)
    return out


# ---------- 素材 ----------
@dataclass
class Bit:
    """一个连续镜头在某一段素材里的那一截。"""
    file: Path
    plan: TakePlan
    shots: list[TakeShot]
    cuts: tuple[bool, bool] = (False, False)    # 头、尾是不是素材里自己切的

    def at(self, t: TakeShot) -> float:
        """这一格从素材的第几秒开始。"""
        return self.plan.use_from + t.start_s - self.plan.shots[0].start_s


@dataclass
class Strip:
    """剪的时候的一个连续镜头。"""
    file: Path
    shots: list[Shot]
    run: rhythm.Run
    planned: float                              # 分镜里给了它几秒
    said: dict[int, speech.Said]                # 第几个镜头 → 这句话在素材的哪里
    jumps: list[float]                          # 素材在第几秒自己跳了一下
    gain: tuple[float, float, float] = (1.0, 1.0, 1.0)
    begin: float = 0.0                          # 从成片的第几秒开始
    shape: rhythm.Shape | None = None


@dataclass
class Survey:
    """一段素材先看一遍、听一遍。"""
    fps: float
    jumps: list[float]
    gain: tuple[float, float, float]            # 对着分镜图校色，红绿蓝各乘多少
    sight: captions.Sight | None                # 哪一刻、哪里印着字。不打字幕的不用看
    speed: np.ndarray                           # 每一帧画面动多快


def gather(r: Run, brief: Brief, board: Storyboard, frames: dict[int, Path], made: dict) -> list[Strip]:
    """每个连续镜头用哪段素材的哪一截。补拍的盖掉原来的；一个镜头分在两段里拍的，先接成一段。"""
    shots, files = {s.index: s for s in board.shots}, {k: r.dir / v for k, v in made["clips"].items()}
    patches = {p["shots"][0]["shot"]: TakePlan(**p) for p in made["data"]["patches"]}
    chains: list[list[Bit]] = []
    for n, plan in enumerate(TakePlan(**p) for p in made["data"]["takes"]):
        parts = runs_of(plan)
        for k, part in enumerate(parts):
            bit = Bit(files[f"take-{plan.take}"], plan, part, (k > 0, k + 1 < len(parts)))
            if patch := patches.get(part[0].shot):
                bit = Bit(files[f"patch-{part[0].shot}"], patch, patch.shots)
            if n and k == 0 and not part[0].cut_in:
                chains[-1].append(bit)
            else:
                chains.append([bit])

    def survey(bit: Bit) -> Survey:
        v, fps, spots = ffmpeg.read(bit.file), ffmpeg.probe(bit.file).fps, bit.plan.shots
        gain = joins.gain([joins.at(v, t.at_s, fps) for t in spots], [joins.small(frames[t.shot]) for t in spots]) if r.edit["color_match"] else (1.0, 1.0, 1.0)
        return Survey(fps, joins.jumps(v, fps), gain, captions.Sight(bit.file, rhythm.GRID) if brief.subtitled else None, joins.speed(v))

    seen = {b.file: b for c in chains for b in c}
    seen = dict(zip(seen, r.each(survey, list(seen.values()))))
    heard: dict[Path, dict[int, speech.Said]] = {}

    def hear(file: Path, due: dict[int, tuple[float, float]]) -> dict[int, speech.Said]:
        """这段素材里每句台词是什么时候说的。没人念、只打字幕的，和没念出来的，按字数估一个。"""
        lines = {i: d for i, d in due.items() if shots[i].voiceover.strip()}
        if not lines or not brief.talks and not brief.subtitled:
            return {}
        got = speech.listen(file, [(shots[i].voiceover, d) for i, d in lines.items()]) if brief.talks else [speech.Said(shots[i].voiceover, d) for i, d in lines.items()]
        out = dict(zip(lines, got or [speech.Said(shots[i].voiceover, d, [(d[0] + 0.1, d[1] - 0.15)], "mixed") for i, d in lines.items()]))
        for x in out.values():
            if not x.parts:
                x.how, x.parts = "silent", [(x.due[0] + 0.15, min(x.due[1] - 0.15, x.due[0] + 0.45 + talk_s(x.text, r.app["script"]) * 1.2))]
        return out

    strips = []
    for n, chain in enumerate(chains, 1):
        first = chain[0]
        if len(chain) == 1:
            file, info, marks = first.file, seen[first.file], [first.at(t) for t in first.shots]
            end = marks[-1] + first.shots[-1].duration_s
            due = {t.shot: (first.at(t), first.at(t) + t.duration_s) for t in first.plan.shots}
            if file not in heard:
                heard[file] = hear(file, due)
            said = heard[file]
            if first.cuts[0]:                   # 真正切的那一帧常常跟计划差一点，往里让一帧，不会带出一帧别的画面
                marks[0] = _near(info.jumps, marks[0]) + 1 / info.fps
            if first.cuts[1]:
                end = _near(info.jumps, end) - 1 / info.fps
            gain, jumps, sight, speed = info.gain, info.jumps, info.sight, (info.speed, info.fps)
        else:
            file, marks, end, due = _weld(r, chain, seen, r.path(f"edit/join-{n}.mp4"))
            v, fps = ffmpeg.read(file), ffmpeg.probe(file).fps
            said, gain, jumps, speed = hear(file, due), (1.0, 1.0, 1.0), joins.jumps(v, fps), (joins.speed(v), fps)
            sight = captions.Sight(file, rhythm.GRID) if brief.subtitled else None
        mine = [t.shot for b in chain for t in b.shots]
        said = {i: said[i] for i in dict.fromkeys(mine) if i in said}
        cells = [shots[i] for i in mine]
        lines = [rhythm.Line(mine.index(i), x.start, x.end - x.start, x.text.strip()[-1] not in "，,、：:；;—…" or i == board.shots[-1].index, _printed(sight, x.text)) for i, x in said.items()]
        # 画面里的人在说话，或者声音里分不出哪里是话的，原速放，声音一整段地留着
        locked = any(x.how == "mixed" or brief.talks and shots[i].speaker.strip() for i, x in said.items())
        strips.append(Strip(file, cells, rhythm.Run(marks, end, lines, tender=any(s.people for s in cells), locked=locked, speed=speed), sum(t.duration_s for b in chain for t in b.shots), said,
                            [j for j in jumps if marks[0] - 0.1 < j < end + 0.1], gain))
    return strips


def _printed(sight: captions.Sight | None, text: str) -> np.ndarray | None:
    """素材每隔一小会儿，这句字幕会不会压到产品上印的字。"""
    if sight is None:
        return None
    seen = sight.printed(captions.usual_spot(text, sight.frame))
    return np.interp(np.arange(0, len(seen) / sight.rate, rhythm.GRID), np.arange(len(seen)) / sight.rate, seen)


def _near(jumps: list[float], t: float) -> float:
    best = min(jumps, key=lambda j: abs(j - t), default=t)
    return best if abs(best - t) < 0.35 else t


def _weld(r: Run, chain: list[Bit], seen: dict[Path, Survey], out: Path) -> tuple[Path, list[float], float, dict[int, tuple[float, float]]]:
    """一个镜头分在两段里拍的，接成一段，后面就当一个镜头剪。返回文件、每一格在第几秒、多长、每句话该在哪。"""
    pieces, marks, due, at = [], [], {}, 0.0
    for n, bit in enumerate(chain):
        a = bit.at(bit.shots[0])
        b = bit.at(bit.shots[-1]) + bit.shots[-1].duration_s
        blend = min(r.edit["blend_s"], a) if n and bit.plan.seam_in != "shared_frame" else 0.0        # 接着上一段拍的，开头重放了一小截，正好拿来淡化
        pieces.append(assemble.Piece(bit.file, at, a, b, blend, seen[bit.file].gain))
        for t in bit.shots:
            here = at + bit.at(t) - a
            if t.shot in due:                   # 一个镜头太长，占了好几格：还是同一句话
                due[t.shot] = (due[t.shot][0], here + t.duration_s)
            else:
                due[t.shot] = (here, here + t.duration_s)
            marks.append(here)
        at += b - a
    info = ffmpeg.probe(chain[0].file)
    return assemble.compose(out, (info.width, info.height), info.fps, at, pieces, quality=ffmpeg.CLEAN), marks, at, due


# ---------- 主意 ----------
def advise(r: Run, card: ProductCard, brief: Brief, board: Storyboard, frames: dict[int, Path]) -> EditIdea:
    """请写分镜的那个模型来当剪辑师，定哪里停久、哪里转场、花字怎么排。问不成就用默认的，不耽误出片。"""
    rows, fresh = [], {run[0].index for run in board.runs()}
    for s in board.shots:
        words = "；".join(f"{k}：{v.strip()}" for k, v in (("台词", s.voiceover if brief.talks or brief.subtitled else ""), ("花字", s.on_screen_text)) if v.strip())
        rows.append(f"- {s.index}，{'新的一刀' if s.index in fresh else '接着上一个'}，{s.duration_s:g} 秒，{s.shot_size}{'，有人' if s.people else ''}。{s.picture[:90]} {words}")
    last = board.shots[-1]
    ending = "- 最后一个镜头是片尾定版，也写进 titles：big 是产品名或品牌名，可以从这个镜头的花字里摘，也可以从台词里原样摘；花字里剩下的、或者整句花字放 small。" if last.on_screen_text.strip() or last.voiceover.strip() and brief.subtitled else ""
    sees = bool(r.entry("writer").get("sees_images"))
    reveals, turns = ("只能写 0。" if not x else f"只能写 {'、'.join(map(str, x))}{'' if len(x) == 1 else ' 里的一个'}，或者 0。" for x in _spots(board))
    prompt = settings.prompt("edit/idea.md", product=card.name, style=brief.style, seconds=f"{brief.duration_s:g}", shots="\n".join(rows), count=len(rows), ending=ending, reveals=reveals, turns=turns, schema=EditIdea, avoid="这是竖屏，右边中间往下有点赞那一排按钮，最下面是文案，都不要选。" if brief.ratio == "9:16" else "最下面是台词字幕，别选 bottom。" if brief.subtitled else "",
                             seen="图片是每个镜头的画面，下面写着编号。" if sees else "")

    def work():
        pictures = [grid.strip([(str(s.index), frames[s.index]) for s in board.shots], r.path("edit/shots.jpg"), 4 if brief.ratio == "16:9" else 6, 480 if brief.ratio == "16:9" else 270)] if sees else []
        return {"idea": r.ask("assemble", prompt, EditIdea, pictures, check=lambda x: _faults(x, board), item="edit").model_dump()}

    try:
        return EditIdea(**r.step("assemble", [prompt, r.models["writer"], r.nonce("assemble")], work, item="edit")["idea"])
    except ProviderError as e:
        log_detail("edit", str(e))
        return EditIdea()


def _spots(board: Storyboard) -> tuple[list[int], list[int]]:
    """哪几个镜头能一口气冲到位，哪几个镜头前面能放光晕。冲是冲到一个连续镜头的最后一格；里面不能有人，也不能是片尾，片尾要慢慢停住。"""
    runs = board.runs()
    return [run[-1].index for run in runs[:-1] if len(run) > 1 and not any(x.people for x in run)], [run[0].index for run in runs[1:]]


def _faults(x: EditIdea, board: Storyboard) -> list[str]:
    """主意里用不了的地方。非空就带着这些话让模型改。"""
    out, last = [], board.shots[-1]
    if len(x.pace) != len(board.shots):
        out.append(f"pace 要正好 {len(board.shots)} 个")
    for name, value, spots in zip(("reveal", "turn"), (x.reveal, x.turn), _spots(board)):
        if value not in [0, *spots]:
            out.append(f"{name} 不能写 {value}，只能写 {'、'.join(map(str, [*spots, 0]))}")
    shown = {t.shot: t for t in x.titles}
    for s in board.shots:
        if (text := letters(s.on_screen_text)) and s is not last and (s.index not in shown or not _same(shown[s.index], text)):
            out.append(f"镜头 {s.index} 的花字是“{s.on_screen_text}”，big 和 small 合起来要一字不差")
    if last.index in shown and not _closes(shown[last.index], last):
        out.append(f"最后一个镜头的 big 要从“{last.on_screen_text or last.voiceover}”" + (f"或“{last.voiceover}”" if last.on_screen_text and last.voiceover else "") + "里原样摘，花字里的字一个都不能丢")
    return out


def _same(t: TitleIdea, text: str) -> bool:
    return text in (letters(t.big + t.small), letters(t.small + t.big))


def _closes(t: TitleIdea, last: Shot) -> bool:
    text, line, big = letters(last.on_screen_text), letters(last.voiceover), letters(t.big)
    return bool(big) and (bool(text) and _same(t, text) or big in line and letters(t.small) == text)


# ---------- 节奏 ----------
def pace(r: Run, strips: list[Strip], total: float, track: music.Track | None, idea: EditIdea, notes: list[str]) -> tuple[float | None, float | None]:
    """每个镜头从第几秒开始、里面怎么走。返回光晕转场在第几秒，和配乐从第几秒开始用。"""
    fps, runs = r.edit["fps"], [s.run for s in strips]
    wishes = dict(zip((x.index for s in strips for x in s.shots), idea.pace))
    for n, s in enumerate(strips):
        s.run.hold = float(np.mean([HOLD[wishes.get(x.index, "normal")] for x in s.shots])) if wishes else 0.85 if n == 0 and len(strips) > 2 else 1.0
        s.run.rush = idea.reveal == s.shots[-1].index and len(s.shots) > 1 and not s.run.tender
        others = sum(x.run.end - x.run.marks[0] for x in strips if x is not s)
        if s.run.rush and (s.run.end - s.run.marks[0] > DASH_S or others < 0.7 * (total - rhythm.wish(s.run, False))):
            s.run.rush = False                  # 总长不变，冲过去省下的时间，要靠别的镜头放慢来补。补得太慢、一下子跨过去太多的，就不冲了
    turn = next((n for n, s in enumerate(strips) if n and s.shots[0].index == idea.turn), len(strips) - 1 if len(strips) > 2 and not wishes else None)
    step = track.beat if track else rhythm.STEP
    count = int(total / step) + 1
    even = [round(k * step * fps) / fps for k in range(count + 1)]
    cuts = rhythm.arrange(runs, total, step) if r.edit["rhythm"] else None
    shapes = rhythm.lay(runs, cuts, even, total) if cuts else None
    if not shapes:                              # 排不下，照分镜的秒数剪
        shapes = rhythm.plain(runs, [s.planned for s in strips])
        cuts = [min(count, round(sum(s.planned for s in strips[:n]) / step)) for n in range(len(strips))]
        plain = True
    else:
        plain = False
    start = None
    if track:
        landing = cuts[-1] + round(shapes[-1].lands[-1] / step)
        try:
            start = music.begin(track, total, cuts[1:], [landing, *([cuts[turn]] if turn else [])])
        except ProviderError as e:
            notes.append(f"这次没配上音乐：{e}。片子不受影响，想要的话重做一次剪辑")
    if start is not None and not plain:         # 曲子选好了，照它真正的拍子再对一遍
        real = [round((b - start) * fps) / fps for b in track.beats if b > start - 0.05]
        exact = rhythm.lay(runs, cuts, [0.0, *real[1:]], total) if len(real) > max(cuts) else None
        shapes = exact or shapes
    at = 0.0
    for s, shape in zip(strips, shapes):
        s.begin, s.shape = round(at, 6), shape
        at += shape.length
    return strips[turn].begin if turn else None, start


# ---------- 字 ----------
def subtitles(text: str, said: speech.Said, move: float, until: float, tall: bool) -> list[Words]:
    """一句台词的字幕，念到哪个字，哪个字出来。move：素材的时间加多少是成片的时间。until：这个镜头到第几秒，念完了就别留到下一个镜头。"""
    timed, out, n = speech.spread(text, said.parts), [], 0
    for piece in captions.pieces(text, tall):
        units, size = [], 0
        while n < len(timed) and size < len(piece):
            units.append(timed[n])
            size += len(timed[n][0])
            n += 1
        while units and (units[-1][0].isspace() or units[-1][0] in "，。、；：,.;:"):      # 末尾的逗号句号不要，中间的换成空
            units.pop()
        while units and units[0][0].isspace():
            units.pop(0)
        shown = [(" " if x.isspace() or x in "，。、；：,;:" else x, round(t + move, 3)) for x, t in units]
        shown = [u for k, u in enumerate(shown) if not (u[0] == " " and shown[k - 1][0] == " ")]
        if shown and said.how != "heard":       # 时间是估的，就整条一起出来
            shown = [(x, shown[0][1]) for x, _ in shown]
        if shown:
            out.append(Words("line", [Row("line", shown)], shown[0][1], min(said.end + move + 0.5, max(said.end + move + 0.1, until)), spoken_s=said.end + move))
    return out


def _spell(text: str, at: float, gap: float) -> list[tuple[str, float]]:
    """花字一个字接一个字出来。"""
    return [(x, round(at + n * gap, 3)) for n, (x, _) in enumerate(speech.units(text))]


def _rows(big: str, small: str, source: str, at: float, roles: tuple[str, str]) -> list[Row]:
    """大字、小字各一行，谁在前照原文。大字不在原文里的，大字在前。"""
    rows = [Row(roles[0], _spell(big, at, 0.05 if roles[0] == "main" else 0.09))]
    if small:
        first = letters(big) in letters(source) and not letters(source).startswith(letters(big))
        rows.insert(0 if first else 1, Row("note" if first else roles[1], [(small, round(at + (0.0 if first else 0.3), 3))]))
    return rows


def wording(card: ProductCard, brief: Brief, board: Storyboard, strips: list[Strip], leak: float | None, total: float, fade: float, idea: EditIdea) -> tuple[list[Words], list[Words], Words | None]:
    """台词字幕、花字、片尾定版，各在什么时候出来。放在哪以后再定。"""
    tall, last, asked = brief.ratio == "9:16", board.shots[-1], {t.shot: t for t in idea.titles}
    lines: list[tuple[Shot, Words]] = []
    titles: list[Words] = []
    for s in strips:
        for x, at in zip(s.run.lines, s.shape.lines):
            shot = s.shots[x.mark]
            if brief.subtitled:
                lines += [(shot, w) for w in subtitles(shot.voiceover, s.said[shot.index], s.begin + at - x.at, s.begin + s.shape.length - 0.05, tall)]
        gone = [float(np.interp(m, *zip(*((b, a) for a, b in s.shape.path)))) for m in s.run.marks[1:]] + [s.shape.length]          # 每一格什么时候走完
        shown = [(shot, s.begin + land + (0.3 if s.begin == leak and land < 0.1 else 0.12), s.begin + away) for shot, land, away in zip(s.shots, s.shape.lands, gone)]
        for n, (shot, at, away) in enumerate(shown):
            if not tidy(shot.on_screen_text) or shot is last or n and shown[n - 1][0] is shot:
                continue
            text = tidy(shot.on_screen_text)
            t, (parts, big) = asked.get(shot.index), captions.split_title(text)
            if t is None or len(parts) > 1 and not tidy(t.small) and len(letters(text)) > 6:           # 没有主意的，或者太长又没拆开的
                t = TitleIdea(**(t.model_dump() if t else {"shot": shot.index}) | {"big": parts[big], "small": parts[1 - big] if len(parts) > 1 else ""})
            upright = idea.upright and not tidy(t.small) and not any(c.isascii() and c.isalnum() for c in t.big) and 2 <= len(tidy(t.big)) <= 6
            cut = s.begin + s.shape.length - 0.06           # 讲的那一格走完就收，太短的多留一会儿，但不留到下一个镜头
            to = min(max(away + 0.25, at + 1.4), cut, next((y[1] - 0.15 for y in shown[n + 1:] if tidy(y[0].on_screen_text)), cut))
            titles.append(Words("title", _rows(tidy(t.big), tidy(t.small), text, at, ("main", "note")), at, max(to, at + 0.8), tall=upright, hint=(t.side, t.level) if shot.index in asked else None))
    end = _closing(card, brief, strips[-1], last, asked.get(last.index), total, fade)
    if end:                                     # 片尾的名字正好是最后那句话，就不再打一遍字幕
        spoken = next((letters(x.text) for x in end.rows if x.role == "name"), "")
        lines = [(shot, w) for shot, w in lines if shot is not last or letters(w.rows[0].text) != spoken]
    words = [w for _, w in lines]
    for a, b in zip(words, words[1:]):
        a.end_s = min(a.end_s, b.start_s - 0.04)
    for w in words:
        w.end_s = min(w.end_s, total)
    return words, titles, end


def _closing(card: ProductCard, brief: Brief, strip: Strip, last: Shot, asked: TitleIdea | None, total: float, fade: float) -> Words | None:
    """片尾定版：产品名一个字一个字随着念白出来，底下一行小字，有价格的再加价格。只用分镜里有的字，不自己编。fade：片子最后几秒开始淡出。"""
    text, line = tidy(last.on_screen_text), tidy(last.voiceover) if brief.subtitled else ""
    known = letters(card.name + "".join(card.label_text))
    if asked and _closes(asked, last):
        big, small = tidy(asked.big), tidy(asked.small)
    elif line and len(line) <= 9 and letters(line) not in letters(text) and sum(c in known for c in letters(line)) >= 0.6 * len(letters(line)):
        big, small = line, text
    elif text:
        parts, k = captions.split_title(text)
        big, small = parts[k], parts[1 - k] if len(parts) > 1 else ""
    else:
        big = small = ""
    price = card.price if card.price and letters(card.price) not in letters(text + line) else ""
    if not big and not price:
        return None
    at = strip.begin + strip.shape.lands[-1] + 0.15
    rows = _rows(big, small, text or big, at, ("name", "tail")) if big else []
    said, spoken_name = strip.said.get(last.index), False
    if said and said.how == "heard" and letters(big) in letters(last.voiceover):          # 跟着念白出来
        k = next(n for n, x in enumerate(strip.run.lines) if strip.shots[x.mark] is last)
        move = strip.begin + strip.shape.lines[k] - strip.run.lines[k].at
        timed, spoken = speech.spread(last.voiceover, said.parts), ""
        skip = letters(last.voiceover).index(letters(big))
        times = []
        for x, t in timed:
            if letters(x):
                if skip <= len(spoken) < skip + len(letters(big)):
                    times.append(round(t + move, 3))
                spoken += letters(x)
        name, spoken_name = next(x for x in rows if x.role == "name"), True
        name.units = [(x, times[min(n, len(times) - 1)]) for n, (x, _) in enumerate(name.units)]
        for x in rows:
            if x is not name:
                x.units = [(x.text, max(at, said.end + move + 0.1) if x.role == "tail" else times[0])]
    if price:
        rows.append(Row("price", [(price, max(t for x in rows for _, t in x.units) + 0.45 if rows else at)]))
    first, final, enough = min(t for x in rows for _, t in x.units), max(t for x in rows for _, t in x.units), total - fade - 0.9
    if final > enough:                          # 念得太靠后，字刚出来片子就淡掉了：提前出来，至少留 0.9 秒看
        begin = max(min(at, first), enough - (final - first))
        for x in rows:
            x.units = [(c, round(begin + (t - first) * min(1.0, max(0.0, enough - begin) / max(final - first, 0.001)), 3)) for c, t in x.units]
        first, final = begin, max(t for x in rows for _, t in x.units)
    return Words("end", rows, first, total, hint=(asked.side, asked.level) if asked else None, wait_s=0.0 if spoken_name else round(enough - 0.4 - (final - first), 3))


# ---------- 做出来 ----------
def finish(r: Run, card: ProductCard, brief: Brief, board: Storyboard, frames: dict[int, Path], made: dict) -> None:
    def work():
        return cut(r, card, brief, board, frames, made)

    files = [r.dir / f for f in made["clips"].values()]
    texts = [[s.index, s.on_screen_text, *([s.voiceover] if brief.subtitled else [])] for s in board.shots]
    r.step("assemble", [made["data"], files, frames, texts, card.price, r.edit, r.resolution, brief.ratio, policy.ai_label(r.app), r.font], work)


def cut(r: Run, card: ProductCard, brief: Brief, board: Storyboard, frames: dict[int, Path], made: dict) -> dict:
    fps, notes = r.edit["fps"], []
    total = round(sum(t.duration_s for p in made["data"]["takes"] for t in TakePlan(**p).shots) * fps) / fps
    about = f"{board.title}。{board.concept}"
    strips, idea, track = r.each(lambda f: f(), [lambda: gather(r, brief, board, frames, made), lambda: advise(r, card, brief, board, frames), lambda: music.score(r, brief, about, total, notes)])
    leak, start = pace(r, strips, total, track, idea, notes)
    size, last = assemble.out_size(brief.ratio, r.short_side), strips[-1]
    pieces, voices, beds, dash = [], [], [], None
    for n, s in enumerate(strips, 1):
        path = rhythm.curve(s.run, s.shape, fps, s is last)
        clip = retime.play(s.file, r.path(f"edit/run-{n}.mp4"), path, fps, s.jumps, r.edit["grain"])
        pieces.append(assemble.Piece(clip, s.begin, 0, s.shape.length, gain=s.gain))
        if s.run.locked:                        # 说话声和别的声音分不开，整段留着
            voices.append(mix.Voice(s.file, float(path[0]), float(path[0]) + s.shape.length, s.begin, [p for x in s.said.values() for p in x.parts]))
            continue
        voices += [mix.Voice(s.file, x.start, x.end, s.begin + at, x.parts) for x, at in zip((s.said[s.shots[k.mark].index] for k in s.run.lines), s.shape.lines) if x.how == "heard"]
        beds.append(mix.Bed(s.file, s.begin, path, [(x.start, x.end) for x in s.said.values() if x.how == "heard"]))
        if s.run.rush and len(s.shape.path) == 4:
            dash = s.begin + s.shape.path[2][0]
    bare = assemble.compose(r.path("edit/bare.mp4"), size, fps, total, pieces, quality=ffmpeg.CLEAN)           # 先接好画面，看准了字放哪、几时出来，再配声音
    lines, titles, end = wording(card, brief, board, strips, leak, total, r.edit["fade_s"], idea)
    plates, taken = stamps(r, size)
    sight = captions.Sight(bare, 0.2)
    if lines:
        captions.place_lines(lines, sight)
    done: list[Words] = []
    for w in titles:
        near = [x.box for x in lines if x.start_s < w.end_s and w.start_s < x.end_s]
        done.append(captions.place(w, sight, [*taken, *near], done[-1] if done else None))
    if end:
        end = captions.place(end, sight, [*taken, *(x.box for x in lines if x.end_s > end.start_s)])
        done.append(end)
    settle = last.begin + last.shape.lands[-1]
    hits = [mix.Hit("lift", leak)] if leak else []
    hits += [mix.Hit("rush", dash - 0.15), mix.Hit("land", dash)] if dash else []
    hits += [mix.Hit("pass", b.begin) for a, b in zip(strips, strips[1:]) if max(a.shape.length, b.shape.length) < QUICK_S]
    hits += [mix.Hit("close", settle)] if len(strips) > 1 else []
    hits += [mix.Hit("shine", end.start_s + 0.3)] if end else []
    sound = mix.mix(r.path("edit/sound.wav"), total, fps, voices, beds, (track.file, start) if track and start is not None else None, hits if start is not None else [], r.edit)
    base = assemble.voiced(bare, sound, r.path("edit/base.mp4"))
    render(r, base, [*lines, *done], polish.mood(base, settle), leak, plates, total, notes)
    for x in [bare, base, sound, *(p.file for p in pieces), *r.dir.glob("edit/join-*.mp4")]:                 # 都很大，用完就扔
        x.unlink(missing_ok=True)
    parts = [{"file": s.file.name, "from": round(s.begin, 3), "to": round(s.begin + s.shape.length, 3)} for s in strips]
    return {"files": {"final.mp4": "final.mp4"}, "seconds": total, "notes": notes, "parts": parts}


def stamps(r: Run, size: tuple[int, int]) -> tuple[list[Path], list[captions.Box]]:
    """从头盖到尾的小东西：“AI 生成”和 Logo。返回图和它们占的地方。"""
    plates, taken = [], []
    if policy.ai_label(r.app):
        plates.append(r.path("captions/label.png"))
        taken.append(captions.label("AI 生成", size, plates[-1]))
    if r.edit["logo"]:
        plates.append(r.path("captions/logo.png"))
        taken.append(captions.logo(settings.ROOT / r.edit["logo"], size, plates[-1]))
    return plates, taken


def render(r: Run, base: Path, words: list[Words], look: dict, leak: float | None, plates: list[Path], total: float, notes: list[str]) -> None:
    """放上字和转场。会动的做不成，就放不会动的。"""
    final = r.path("final.mp4")
    if r.edit["motion"]:
        try:
            polish.film(base, final, words, look, leak, r.edit["fade_s"], plates, r.app["fonts"][r.font], r.path("edit/page"))
            return
        except ffmpeg.MediaError as e:
            notes.append(f"动态字幕和转场这次没做成，先用了普通字幕。{log_detail('polish', str(e))}")
    if words and not captions.find_font(20)[1]:
        notes.append("字幕用的是电脑自带的字体，正式发布前要换成有商用授权的")
    info = ffmpeg.probe(base)
    size = (info.width, info.height)
    overlays = [assemble.Overlay(captions.paint(w, size, r.path(f"captions/{n:02d}.png")), w.start_s, w.end_s) for n, w in enumerate(words, 1)]
    assemble.compose(final, size, info.fps, total, [], [*overlays, *(assemble.Overlay(p, 0, total) for p in plates)], base=base)


def straight(r: Run, brief: Brief, pieces: list[assemble.Piece], cuts: list[float]) -> dict:
    """用户自己的提示词直接拍出来的片子：画面一点不动，只配乐、调响度、盖 Logo。"""
    fps, notes, total = r.edit["fps"], [], round(sum(p.use_to - p.use_from for p in pieces) * r.edit["fps"]) / r.edit["fps"]
    track, start = music.score(r, brief, brief.raw_prompt, total, notes), None
    if track:
        try:
            start = music.begin(track, total, [round(c / track.beat) for c in cuts], [])
        except ProviderError as e:
            notes.append(f"这次没配上音乐：{e}。片子不受影响，想要的话重做一次剪辑")
    beds = [mix.Bed(p.file, p.start_s, p.use_from + np.arange(round((p.use_to - p.use_from) * fps) + 1) / fps) for p in pieces]
    sound = mix.mix(r.path("edit/sound.wav"), total, fps, [], beds, (track.file, start) if start is not None else None, [], r.edit)
    size = assemble.out_size(brief.ratio, r.short_side)
    assemble.compose(r.path("final.mp4"), size, fps, total, pieces, [assemble.Overlay(p, 0, total) for p in stamps(r, size)[0]], sound=sound)
    sound.unlink()
    return {"files": {"final.mp4": "final.mp4"}, "seconds": total, "notes": notes, "parts": [{"file": p.file.name, "from": round(p.start_s, 3), "to": round(p.end_s, 3)} for p in pieces]}
