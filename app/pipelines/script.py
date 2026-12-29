"""把一段视频里的几个镜头写成提示词。

内容由 writer 写；时间点、编号、台词原话和各家的固定格式由程序按 prompts/ 里的 yaml 拼，免得大模型抄错。
"""
import re
from collections.abc import Callable
from dataclasses import dataclass, field

from app import settings
from app.schemas import Shot, Storyboard, TakePlan, TakeScript


@dataclass
class Line:
    """一句要念出来的话。writer 只写 [Line 3] 占个位置，程序再换成原话。"""
    shot: int
    text: str
    speaker: str                                # 空着是画外旁白
    voice: int                                  # 这一段里第几个开口的人
    seconds: float

    @property
    def tag(self) -> str:
        return f"[Line {self.shot}]"


@dataclass
class Span:
    """一个连续镜头：中间不切。"""
    start_s: float
    end_s: float
    marks: list[tuple[float, str]] = field(default_factory=list)     # 第几秒走到哪一格、那一格什么样
    shots: list[int] = field(default_factory=list)
    lines: list[Line] = field(default_factory=list)


def give_lines(items: list[Span], board: Storyboard, seconds: Callable[[str], float]) -> None:
    """把台词分到各个连续镜头里。seconds：一句话念完要几秒。"""
    shots, people = {s.index: s for s in board.shots}, []
    for span in items:
        for i in span.shots:
            if text := shots[i].voiceover.strip():
                who = shots[i].speaker.strip()
                if who not in people:
                    people.append(who)
                span.lines.append(Line(i, text, who, people.index(who) + 1, seconds(text)))


def language_of(text: str) -> str:
    """台词前面要标是哪种语言，看字就知道。"""
    for pattern, name in ((r"[\u3040-\u30ff]", "Japanese"), (r"[\uac00-\ud7af]", "Korean"), (r"[\u3400-\u9fff]", "Chinese")):
        if re.search(pattern, text):
            return name
    return "English"


def brief_of(shot: Shot) -> str:
    """只给画面和声音。旁白和字幕不给，免得画进视频里。"""
    parts = [f"{shot.shot_size} / {shot.camera}", f"画面：{shot.picture}", f"动作：{shot.motion}"]
    if shot.sfx:
        parts.append(f"音效：{shot.sfx}")
    if shot.bridge:
        parts.append(f"接到下一个：{shot.bridge}")
    return "。".join(p.rstrip("。") for p in parts) + "。"


def spans(plan: TakePlan, board: Storyboard, lead_s: float) -> list[Span]:
    """这一段里有哪几个连续镜头，各从第几秒到第几秒。时间是这一段自己的，不是成片的。"""
    shots = {s.index: s for s in board.shots}
    first = plan.shots[0]
    out: list[Span] = []
    if plan.seam_in == "extend" and lead_s:     # 开头放的是上一段的结尾
        before = shots[first.shot - 1]
        mark = (0.0, f"上一段的结尾，画面已经有了，一句话带过就行。{brief_of(before)}")
        out.append(Span(0.0, first.at_s, [mark]))
        if not first.cut_in:                    # 接着同一个连续镜头往下拍，不另起一个
            out[0].marks.append((first.at_s, f"第 {first.shot} 格。{brief_of(shots[first.shot])}"))
            out[0].shots.append(first.shot)
    for t in plan.shots:
        if t.shot in (out[-1].shots if out else []):
            continue
        if not out or t.cut_in:
            out.append(Span(t.at_s, plan.generate_s))
        out[-1].marks.append((t.at_s, f"第 {t.shot} 格。{brief_of(shots[t.shot])}"))
        out[-1].shots.append(t.shot)
    for a, b in zip(out, out[1:]):
        a.end_s = b.start_s
    out[-1].end_s = plan.generate_s
    return out


class Layout:
    """prompts/ 里的一份 yaml：某一家的提示词怎么拼。"""

    def __init__(self, name: str):
        self.rules = settings.table(name)

    def clock(self, seconds: float) -> str:
        minutes = int(seconds // 60)
        return self.rules["clock"].format(m=minutes, s=seconds - minutes * 60)

    def picture(self, n: int) -> str:
        return self.rules["picture"].format(n=n)

    def describe(self, items: list[Span]) -> str:
        """给 writer 看的分镜。"""
        lines = []
        for n, s in enumerate(items, 1):
            lines.append(f"连续镜头 {n}（{self.clock(s.start_s)} 到 {self.clock(s.end_s)}）")
            lines += [f"  {self.clock(at)} {text}" for at, text in s.marks]
            lines += [f"  {x.tag}：第 {x.shot} 格的时候说，{f'画面里的{x.speaker}' if x.speaker else '画外旁白'}（S{x.voice}），念完大约 {x.seconds:.1f} 秒。原话是“{x.text}”" for x in s.lines]
        return "\n".join(lines)

    def said(self, x: Line, voice: str, first: bool) -> str:
        """一句台词在提示词里的写法。画外旁白整句都由程序写，因为官方规定了固定的说法。"""
        words = self.rules["line"].format(language=language_of(x.text), text=x.text)
        if x.speaker:
            return words
        return self.rules["narrator"].format(who=voice[0].upper() + voice[1:] if first else "The same narrator", n=x.voice, line=words)

    def compose(self, script: TakeScript, items: list[Span], mode: str, panels: list[tuple[int, float]] = [], products: list[int] = [], voice: str = "") -> str:
        """panels：分镜图或静态图以参考图的身份给出时，图片编号和它对应第几秒。products：哪几张是产品图，writer 自己会提到的就不用传。voice：旁白是什么样的声音。"""
        r, names = self.rules, [self.rules["shot_name"].format(n=n + 1) for n in range(len(items))]

        def home(at: float) -> int:
            return max(n for n, s in enumerate(items) if s.start_s <= at + 1e-3 or n == 0)

        def closed(text: str) -> str:
            text = text.strip()
            return text + r["stop"] if text and text[-1] not in ".!?。！？" else text

        texts, narrated = [closed(t) for t in script.shots], False
        for n, s in enumerate(items):
            for x in s.lines:
                words, narrated = self.said(x, voice, not narrated and not x.speaker), narrated or not x.speaker
                before, tag, after = texts[n].partition(x.tag)
                texts[n] = f"{before}{words}{after.replace(x.tag, '')}" if tag else f"{texts[n]} {words if not x.speaker else f'The person on screen (S{x.voice}) says, {words}'}"
        shown = [", ".join(name for name, t in zip(names, texts) if f"<Subject {n + 1}>" in t) or ", ".join(names) for n in range(len(script.subjects))]     # 每个主体在哪几个镜头里
        if "match" in r:
            for n, at in panels:
                texts[home(at)] += r["match"].format(n=n, at=self.clock(at))
        inside = [bool(re.search(r"[a-z] \{text\}", r["shots"][min(n, 1)])) for n in range(len(items))]       # 前面是半句英文，接着写就得小写
        texts = [re.sub(r"^(An?|The) ", lambda m: m[0].lower(), t) if half else t for t, half in zip(texts, inside)]
        shots = [r["shots"][min(n, 1)].format(n=n + 1, text=t, **{"from": self.clock(s.start_s), "to": self.clock(s.end_s)}) for n, (s, t) in enumerate(zip(items, texts))]
        named = {n: r["product"].format(n=n) for n in products} | {n: r["panel"].format(n=n, shot=home(at) + 1, at=self.clock(at)) for n, at in panels}
        pictures = [named[n] for n in sorted(named)]
        subjects = [r["subject"].format(n=n + 1, text=closed(t)) for n, t in enumerate(script.subjects)]
        rules = r["keep"] if isinstance(r["keep"], list) else [r["keep"]] * len(shown)
        keeps = [rule.format(n=n + 1, shots=where) for n, (rule, where) in enumerate(zip(rules, shown))]
        keep_panels = [r["keep_panel"].format(n=n, shot=home(at) + 1) for n, at in panels]
        separate = "{{panels}}" in r["text"]    # 有的格式把图片的说明单独放一处
        text = settings.fill(r["text"], {
            "task": r["task"].get(mode, ""), "summary": closed(script.summary), "style": closed(script.style), "light": r["light"].format(text=closed(script.light)) if script.light.strip() and "light" in r else "", "soundscape": closed(script.soundscape), "shots": r["between"].join(shots),
            "subjects": "\n".join(subjects if separate else [*pictures, *subjects]), "panels": "\n".join(pictures),
            "keeps": "\n".join(keeps if separate else [*keep_panels, *keeps]), "keep_panels": "\n".join(keep_panels)})
        return re.sub(r"\n{3,}", "\n\n", text).strip()


def ask_script(ask, prompt_name: str, layout: Layout, items: list[Span], pictures: list[str], **values) -> TakeScript:
    """ask 是流程给的“问 writer 要一份表”。段数对不上就让它重写。"""
    prompt = settings.prompt(prompt_name, pictures="\n".join(pictures) or "没有", count=len(items), shots=layout.describe(items),
                             speech=layout.rules["speech"] if any(s.lines for s in items) else layout.rules.get("silence", ""),
                             example_time=layout.clock(items[0].marks[-1][0] if items[0].marks else 0), schema=TakeScript, **values)

    def check(s: TakeScript) -> list[str]:
        if len(s.shots) != len(items):
            return [f"shots 要正好 {len(items)} 段，现在是 {len(s.shots)} 段"]
        bad = []
        for n, (span, text) in enumerate(zip(items, s.shots), 1):
            if (stray := layout.rules.get("stray_time")) and re.search(stray, text):
                bad.append(f"shots 的第 {n} 段里写了几分几秒，模型会在那里多切一刀。去掉时间，按先后来描述")
            for x in span.lines:
                if text.count(x.tag) != 1:
                    bad.append(f"shots 的第 {n} 段里要把 {x.tag} 原样写进去，正好写一次")
                elif x.speaker and f"(S{x.voice})" not in text.split(x.tag)[0]:
                    bad.append(f"shots 的第 {n} 段里，{x.tag} 前面要写清是画面里的谁在说，后面带上编号 (S{x.voice})")
        return bad

    script = ask(prompt, TakeScript, check=check)
    if len(script.shots) != len(items):
        raise ValueError(f"写视频提示词的模型给了 {len(script.shots)} 段，要 {len(items)} 段。重做一次，或者换一个写分镜的模型")
    return script
