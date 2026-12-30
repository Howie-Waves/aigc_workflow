"""用户自己写好的视频提示词太长、一段拍不完时：按时间分成几段，一段接一段地拍，再接成一条。

大模型只负责分开和换时间，不重写。漏了原话、把一句台词拆开了，程序会挑出来让它改；改不好的，照实告诉用户。
"""
import re

from app import settings
from app.pipelines.own_script import letters
from app.pipelines.planner import Cell, Room, fitted
from app.pipelines.run import Run
from app.pipelines.script import Layout
from app.providers.common import ProviderError
from app.schemas import Brief, PromptPart, PromptParts, ShortPrompt, VideoCaps, VideoMode

CLOCK = re.compile(r"(?<![\d:])(\d\d):(\d\d\.\d+)")          # 提示词里的时间，例如 00:03.500
SAID = re.compile(r"<d>.*?</d>", re.S)                       # 台词
MARKS = re.compile(r"<[A-Za-z ]+\d+>|\[[A-Za-z ]+\d+\]|" + CLOCK.pattern)        # 参考图、镜头这些编号，和时间
STILLS = 4                # 第二段起，多给几张前面拍出来的画面，认人、认地方用


def split(r: Run, brief: Brief, cells: list[Cell], room: Room, caps: VideoCaps, layout: Layout) -> tuple[list[PromptPart], list[str]]:
    """分好的几段，prompt 可以直接交给视频模型；和要告诉用户的话。"""
    source, count, joins = brief.raw_prompt, len(cells), VideoMode.extend in caps.modes
    least, most = min(caps.min_s, brief.duration_s / count), [room.first, *[room.later] * (count - 1)]
    stills = still_names(r, caps, layout)
    more = [k for k, use in (("stills", stills), ("goes_on", joins)) if use]
    how = settings.table("video/split.yaml")
    prompt = settings.prompt(
        "video/split.md", raw_prompt=source, duration_s=f"{brief.duration_s:g}", count=count, least=f"{least:g}", schema=PromptParts, where=how[joins],
        limit=how["limit"].format(most=int(caps.max_prompt * 0.93)) if caps.max_prompt else "",
        plan="\n".join(f"第 {n} 段大约 {c.seconds:g} 秒，最多 {top:g} 秒" for n, (c, top) in enumerate(zip(cells, most), 1)),
        pictures="、".join(layout.picture(n) for n in range(1, len(r.images) + 1)), how="\n".join(settings.fill(layout.rules["parts"][k]["how"], {"stills": stills}).strip() for k in more))

    def check(got: PromptParts) -> list[str]:
        if len(got.parts) != count:
            return [f"parts 要正好 {count} 段，现在是 {len(got.parts)} 段"]
        out = [f"第 {n} 段 {p.seconds:g} 秒，要在 {least:g} 到 {top:g} 秒之间" for n, (p, top) in enumerate(zip(got.parts, most), 1) if not least - 0.05 <= p.seconds <= top + 0.05]
        if abs((total := sum(p.seconds for p in got.parts)) - brief.duration_s) > 0.1:
            out.append(f"seconds 加起来是 {total:g} 秒，要正好 {brief.duration_s:g} 秒")
        for n, p in enumerate(got.parts, 1):
            if late := [x[0] for x in CLOCK.finditer(p.prompt) if _seconds(x) >= p.seconds]:
                out.append(f"第 {n} 段只有 {p.seconds:g} 秒，里面却写了 {'、'.join(late)}。时间要从这一段的开头重新数")
            if n > 1 and (lost := [x for x in _names(layout, stills, p.goes_on and joins) if x not in p.prompt]):
                out.append(f"第 {n} 段没有写 {'、'.join(lost)}")
            if n == 1 and (early := [x for x in _names(layout, stills, False) if x in p.prompt and x not in source]):
                out.append(f"第 1 段还没有 {'、'.join(early)}，不要提")
            if n > 1 and not p.goes_on and (mark := layout.rules["parts"]["goes_on"]["mark"]) in p.prompt:
                out.append(f"第 {n} 段的 goes_on 是 false，就不要写 {mark}")
            if caps.max_prompt and len(p.prompt) > caps.max_prompt:
                out.append(f"第 {n} 段有 {len(p.prompt)} 个字符，视频模型最多收 {caps.max_prompt} 个。先删说了两遍的话和堆在一起的形容词，台词不动")
        for said in dict.fromkeys(SAID.findall(source)):
            if sum(p.prompt.count(said) for p in got.parts) != source.count(said):
                out.append(f"这句台词要原样放在说它的那一段里，不能多也不能少：{said}")
        return out + ([f"原文里的这几句哪一段都没有写到：{'；'.join(lost[:8])}"] if (lost := missing(got.parts, source)) else [])

    got = r.ask("clips", prompt, PromptParts, r.images if r.entry("writer").get("sees_images") else [], check=check, item="split")
    if len(got.parts) != count:
        raise ValueError(f"分段的模型给了 {len(got.parts)} 段，要 {count} 段。重做一次，或者换一个写分镜的模型")
    lengths = fitted([p.seconds for p in got.parts], brief.duration_s, most)
    parts = [PromptPart(seconds=x, goes_on=n > 0 and p.goes_on and joins, prompt=p.prompt) for n, (p, x) in enumerate(zip(got.parts, lengths))]
    for p in parts[1:]:
        p.prompt = _whole(p, layout, stills, caps.lead_in_s if p.goes_on else 0.0)
    notes = [f"原文里的这几句没放进去：{'；'.join(x[:40] for x in lost[:4])}"] if (lost := missing(parts, source)) else []
    for n, p in enumerate(parts, 1):
        p.prompt, _ = shortened(r, p.prompt, caps.max_prompt, f"short-{n}")
    return parts, notes


def shortened(r: Run, text: str, most: int, item: str = "short") -> tuple[str, list[str]]:
    """提示词比视频模型收的还长，就请大模型压短，台词一个字不动。不长的原样返回。另外返回要告诉用户的话。"""
    if not most or len(text) <= most:
        return text, []

    def check(got: ShortPrompt) -> list[str]:
        new = got.prompt
        out = [f"还是太长，有 {len(new)} 个字符，最多 {most} 个"] if len(new) > most else []
        out += [f"这句台词要原样留着：{x}" for x in dict.fromkeys(SAID.findall(text)) if new.count(x) != text.count(x)]
        lost = [x for x in dict.fromkeys(m[0] for m in MARKS.finditer(text)) if x not in new]
        return out + ([f"这几个编号和时间不能丢：{'、'.join(lost[:12])}"] if lost else [])

    def work():
        return {"data": r.ask("clips", settings.prompt("video/shorten.md", raw_prompt=text, count=len(text), most=most, aim=int(most * 0.93), schema=ShortPrompt), ShortPrompt, check=check, item=item).model_dump()}

    new = r.step("clips", [text, most, r.nonce("clips")], work, item=item)["data"]["prompt"]
    if len(new) > most or any(x not in new for x in SAID.findall(text)):
        raise ProviderError(f"你的提示词有 {len(text)} 个字符，这个视频模型最多收 {most} 个，自动压短没有压好。自己删掉一些再拍")
    return new, [f"你的提示词有 {len(text)} 个字符，这个视频模型最多收 {most} 个，已经压短到 {len(new)} 个再拍，台词一个字没动"]


def still_names(r: Run, caps: VideoCaps, layout: Layout) -> str:
    """前面拍出来的那几张画面，在提示词里叫什么。排在产品图后面。"""
    room = min(STILLS, caps.max_ref_images - len(r.images)) if VideoMode.reference in caps.modes else 0
    return layout.rules["parts"]["join"].join(layout.picture(len(r.images) + n) for n in range(1, room + 1))


def missing(parts: list[PromptPart], source: str) -> list[str]:
    """原文里有哪几句，哪一段都没有写到。时间、编号和“切到”这种话本来就要改，所以不看它们，只看一小截一小截的字还在不在，剩下不到一半才算漏了。"""
    have = set().union(*(_bits(p.prompt) for p in parts))
    return [x.strip() for x in re.split(r"[。！？!?；;\n]+|(?<=[^\W\d]{2})\.(?=\s|$)", source) if len(want := _bits(re.sub(r"\[[^\]]*\]", "", x))) >= 6 and len(want & have) < 0.5 * len(want)]


def _bits(text: str) -> set[str]:
    plain = re.sub(r"\d", "", letters(text))
    return {plain[i:i + 4] for i in range(len(plain) - 3)}


def _seconds(clock: re.Match) -> float:
    return int(clock[1]) * 60 + float(clock[2])


def _names(layout: Layout, stills: str, goes_on: bool) -> list[str]:
    """第二段起，提示词里一定要有的：那几张画面的名字，和“接着上一段”的写法。"""
    rules = layout.rules["parts"]
    return [*(x for x in stills.split(rules["join"]) if x), *([rules["goes_on"]["mark"]] if goes_on else [])]


def _whole(p: PromptPart, layout: Layout, stills: str, lead: float) -> str:
    """接着拍的，开头先重放上一段的结尾，所以时间都往后挪。该提到的参考还是没写的，补在最前面。"""
    text = CLOCK.sub(lambda x: layout.clock(_seconds(x) + lead), p.prompt) if lead else p.prompt
    asked = {"goes_on": _names(layout, "", p.goes_on), "stills": _names(layout, stills, False)}
    lines = [settings.fill(layout.rules["parts"][k]["line"], {"stills": stills}) for k, names in asked.items() if any(x not in text for x in names)]
    return "\n".join([*lines, text])
