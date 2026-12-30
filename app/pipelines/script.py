"""把一段视频里的几个镜头写成提示词。

内容由 writer 写；时间点、编号、台词原话和各家的固定格式由程序按 prompts/ 里的 yaml 拼，免得大模型抄错。
"""
import math
import re
from collections.abc import Callable
from dataclasses import dataclass, field

from app import settings
from app.providers.common import ProviderError
from app.schemas import Shot, Storyboard, TakePlan, TakeScript

WORD = 6.6                # 一个英文单词平均占几个字符，空格和标点算在里面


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
    """prompts/ 里的一份 yaml：某一家的提示词怎么拼。given：分镜图、原片和上一段都只能当参考素材给，同名的几条换成它 given 里写的。"""

    def __init__(self, name: str, given: bool = False):
        self.rules = settings.table(name)
        for k, v in (self.rules.pop("given", None) or {}).items() if given else ():
            self.rules[k] = self.rules[k] | v if isinstance(v, dict) and isinstance(self.rules.get(k), dict) else v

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

    def compose(self, script: TakeScript, items: list[Span], mode: str, panels: list[tuple[int, float]] = [], products: list[int] = [], voice: str = "", follow: str = "") -> str:
        """panels：分镜图或静态图以参考图的身份给出时，图片编号和它对应第几秒。products：哪几张是产品图，writer 自己会提到的就不用传。voice：旁白是什么样的声音。

        follow：上一段的结尾以参考视频的身份给出时，怎么接着它拍。flow 是同一个镜头不切，cut 是换个角度、动作接着走。
        """
        r, names = self.rules, [self.rules["shot_name"].format(n=n + 1) for n in range(len(items))]
        lead = r.get("lead") if follow else None
        opens = [lead[follow] if lead and n == 0 else r["shots"][min(n, 1)] for n in range(len(items))]

        def home(at: float) -> int:
            return max(n for n, s in enumerate(items) if s.start_s <= at + 1e-3 or n == 0)

        def told(rule: str | dict, n: int, at: float) -> str:
            """一张图怎么说。分“镜头从它开始”和“中途走到它”两种说法的，看它在镜头的哪里。"""
            k, begin, end = home(at), items[home(at)].start_s, items[home(at)].end_s
            part = (at - begin) / max(0.1, end - begin)
            text = rule if isinstance(rule, str) else rule["first" if part < 0.02 else "later"]
            return text.format(n=n, shot=k + 1, at=self.clock(at), when=next((x for most, x in r.get("when", []) if part <= most), ""))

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
                texts[home(at)] += told(r["match"], n, at)
        inside = [bool(re.search(r"[a-z] \{text\}", x)) for x in opens]                      # 前面是半句英文，接着写就得小写
        texts = [re.sub(r"^(An?|The) ", lambda m: m[0].lower(), t) if half else t for t, half in zip(texts, inside)]
        shots = [x.format(n=n + 1, text=t, **{"from": self.clock(s.start_s), "to": self.clock(s.end_s)}) for n, (x, s, t) in enumerate(zip(opens, items, texts))]
        named = {n: r["product"].format(n=n) for n in products} | {n: told(r["panel"], n, at) for n, at in panels}
        pictures = [*([lead["define"]] if lead else []), *(named[n] for n in sorted(named))]
        subjects = [r["subject"].format(n=n + 1, text=closed(t)) for n, t in enumerate(script.subjects)]
        rules = r["keep"] if isinstance(r["keep"], list) else [r["keep"]] * len(shown)
        keeps = [rule.format(n=n + 1, shots=where) for n, (rule, where) in enumerate(zip(rules, shown))]
        keep_panels = [*([lead["keep"]] if lead else []), *(told(r["keep_panel"], n, at) for n, at in panels)]
        separate = "{{panels}}" in r["text"]    # 有的格式把图片的说明单独放一处
        text = settings.fill(r["text"], {
            "task": r["task"].get(mode, ""), "summary": closed(script.summary), "style": closed(script.style), "light": r["light"].format(text=closed(script.light)) if script.light.strip() and "light" in r else "", "soundscape": closed(script.soundscape), "shots": r["between"].join(shots),
            "subjects": "\n".join(subjects if separate else [*pictures, *subjects]), "panels": "\n".join(pictures),
            "keeps": "\n".join(keeps if separate else [*keep_panels, *keeps]), "keep_panels": "\n".join(keep_panels)})
        return re.sub(r"\n{3,}", "\n\n", text).strip()


def ask_script(ask, prompt_name: str, layout: Layout, items: list[Span], pictures: list[str], final: Callable[[TakeScript], str], most: int = 0, **values) -> str:
    """返回可以直接交给视频模型的提示词。ask 是流程给的“问 writer 要一份表”，段数对不上、写得太长，就让它重写。

    final：把 writer 写的内容拼成最后的提示词。most：视频模型最多收几个字符，0 是不限。程序自己要加的那些话也占地方，先扣掉，剩下的才是 writer 能写的。
    """
    limit = ""
    if most and "limit" in layout.rules:
        spare = most - len(final(TakeScript(style="", subjects=[""] * 3, shots=[""] * len(items))))
        limit = layout.rules["limit"].format(words=max(100, int(spare / WORD / 50) * 50))
    prompt = settings.prompt(prompt_name, pictures="\n".join(pictures) or "没有", count=len(items), shots=layout.describe(items), about=layout.rules.get("about", ""), limit=limit,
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
        if most and (over := len(final(s)) - most) > 0:
            bad.append(f"太长了，至少再删掉 {math.ceil(over / WORD / 10) * 10 + 20} 个英文单词。删重复的话和形容，动作、运镜和 [Line] 编号都留着")
        return bad

    script = ask(prompt, TakeScript, check=check)
    if len(script.shots) != len(items):
        raise ValueError(f"写视频提示词的模型给了 {len(script.shots)} 段，要 {len(items)} 段。重做一次，或者换一个写分镜的模型")
    return trimmed(script, final, most) if most else final(script)


def trimmed(script: TakeScript, final: Callable[[TakeScript], str], most: int) -> str:
    """让它写短，它还是写长了的：从最长的那一段里，挑中间最长的一句删掉，删到放得下。开头、结尾和说话的那几句不动。"""
    script = script.model_copy(deep=True)
    while len(text := final(script)) > most:
        cuts = []
        for n, shot in enumerate(script.shots):
            parts = re.split(r"(?<=[.!?])\s+", shot.strip())
            if free := [k for k in range(1, len(parts) - 1) if "[Line" not in parts[k]]:
                cuts.append((len(shot), n, parts, max(free, key=lambda k: len(parts[k]))))
        if not cuts:
            raise ProviderError(f"这一段的提示词有 {len(text)} 个字符，视频模型最多收 {most} 个，压不下来。少写几句台词，或者少几个镜头再试")
        _, n, parts, k = max(cuts, key=lambda x: x[0])
        script.shots[n] = " ".join(parts[:k] + parts[k + 1:])
    return text
