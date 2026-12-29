"""用户自己写好的脚本：拆成一个个镜头，核对每句话都是原话，估出每个镜头几秒。

模型只负责读懂和拆开。台词和字幕最后由程序从原文里截出来，所以一个字都不会变。
"""
import re
import unicodedata

from app import settings
from app.pipelines.run import Run
from app.schemas import Brief, Script

LONGEST_LINE_S = 9.0      # 一个镜头里的话最多念这么久，再长就拆成两个镜头，不然一段视频放不下
STOP = "\"'“”‘’「」『』《》()（）[]【】|"         # 截原话时，走到这些就停


def letters(text: str) -> str:
    """只留字和数字，用来比对。空格、标点、全角半角都不管。"""
    return "".join(c for c in unicodedata.normalize("NFKC", text).lower() if c.isalnum())


def exact(source: str, piece: str) -> str | None:
    """在原文里找到这句话，按原文截出来，标点也跟原文一样。找不到就返回 None。"""
    want, plain, at = letters(piece), "", []
    if not want:
        return ""
    for i, ch in enumerate(source):
        for c in letters(ch):
            plain += c
            at.append(i)
    n = plain.find(want)
    if n < 0:
        return None
    a, b = at[n], at[n + len(want) - 1] + 1
    while a and source[a - 1] in "¥￥$€£#@+-":        # 价格、话题这类，符号也算
        a -= 1
    while b < len(source) and not source[b].isalnum() and not source[b].isspace() and source[b] not in STOP:
        b += 1
    text = re.sub(r"\s*\n\s*", " ", source[a:b])
    return re.sub(r"[\U0001F000-\U0001FFFF\u2600-\u27BF\uFE0F\u200D]", "", text).strip()       # 表情符号念不出来，字体里也没有


def talk_s(text: str, rules: dict) -> float:
    """正常速度念完要几秒。"""
    wide = len(re.findall(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]", text))
    words = len(re.findall(r"[^\W\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]+", text))
    return wide / rules["chars_per_s"] + words / rules["words_per_s"]


def problems(got: Script, source: str, rules: dict) -> list[str]:
    """拆得不对的地方。非空就带着这些话让模型改。"""
    out = []
    for n, s in enumerate(got.shots, 1):
        out += [f"第 {n} 个镜头的 {name} 不是脚本里的原话，要从脚本里逐字照抄：{words[:40]}" for name, words in (("line", s.line), ("caption", s.caption)) if exact(source, words) is None]
        if talk_s(s.line, rules) > LONGEST_LINE_S:
            out.append(f"第 {n} 个镜头的话太长，在句号或逗号处拆成两个镜头，每个只放一半")
    if lost := left_out(got, source):
        out.append(f"脚本里的这几句没有放进任何一个镜头，也没写进 notes：{'；'.join(lost[:8])}")
    return out


def left_out(got: Script, source: str) -> list[str]:
    """脚本里哪几句被漏掉了。"""
    used = letters("".join(f"{s.text}{s.line}{s.caption}" for s in got.shots) + got.notes)
    return [x.strip() for x in re.split(r"[。！？!?；;，,、：:\n|]+", source) if len(letters(x)) >= 5 and letters(x) not in used]


def read(r: Run, brief: Brief) -> tuple[Script, list[str]]:
    """拆好的脚本，每个镜头的 seconds 都定好了；和要告诉用户的话。"""
    rules, source, notes = r.app["script"], brief.script, []
    got = r.ask("brief", settings.prompt("brief/script.md", script=source, schema=Script), Script, check=lambda s: problems(s, source, rules))
    for n, s in enumerate(got.shots, 1):
        for name in ("line", "caption"):
            if (words := exact(source, getattr(s, name))) is None:
                notes.append(f"第 {n} 个镜头的“{getattr(s, name)[:20]}”跟脚本原文对不上，确认前看一眼")
            else:
                setattr(s, name, words)
        need = talk_s(s.line, rules) if brief.talks else 0.0
        if s.seconds and need > s.seconds * rules["hurry"]:
            longer = round(need / rules["hurry"] + 0.3, 1)
            notes.append(f"第 {n} 个镜头的话 {s.seconds:g} 秒念不完，加长到 {longer:g} 秒")
            s.seconds = longer
        s.seconds = round(s.seconds or (max(need + 0.6, 1.5) if s.line else rules["bare_shot_s"]), 1)
    if lost := left_out(got, source):
        notes.append(f"脚本里的这几句没有用上：{'；'.join(lost[:5])}")
    total = sum(s.seconds for s in got.shots)
    if total > (most := r.app["limits"]["max_s"]):
        raise ValueError(f"照这份脚本拍要 {total:.0f} 秒，现在一条最长 {most} 秒。把它分成几份，或者删短一点")
    notes.insert(0, f"脚本拆成了 {len(got.shots)} 个镜头，一共 {total:g} 秒")
    return got, notes
