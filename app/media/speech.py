"""听出每句话从哪一刻开始、到哪一刻停，字幕和剪辑都照着它走。

不认字，只听什么时候有人声，再按先后跟台词对上。所以什么语言都行，不用装别的，也不联网。
"""
import re
from dataclasses import dataclass, field
from math import log
from pathlib import Path

import numpy as np

from app.media import ffmpeg

RATE, STEP = 16000, 0.01          # 每 10 毫秒看一眼
WIDE = r"\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af"
Span = tuple[float, float]


@dataclass
class Said:
    """一句话。parts 是它在素材里的几截人声，中间停顿的地方断开；空着就是没听到。"""
    text: str
    due: Span                                   # 照分镜，该在素材的第几秒到第几秒说
    parts: list[Span] = field(default_factory=list)
    how: str = "heard"                          # heard 听到了；silent 没人念，时间是估的；mixed 有人说话，但跟别的声音分不开

    @property
    def start(self) -> float:
        return self.parts[0][0]

    @property
    def end(self) -> float:
        return self.parts[-1][1]


def sound(path: Path, rate: int = RATE, channels: int = 1) -> np.ndarray:
    """整段声音。没有声音的给一个空的。"""
    if not ffmpeg.probe_sound(path):
        return np.zeros((0, channels) if channels > 1 else 0, np.float32)
    raw = np.frombuffer(ffmpeg._call("ffmpeg", ["-v", "error", "-i", path, "-vn", "-ac", channels, "-ar", rate, "-f", "f32le", "-"]), np.float32)
    return raw.reshape(-1, channels) if channels > 1 else raw


def loud(x: np.ndarray) -> np.ndarray:
    """每一刻人声有多响，单位分贝。只听人说话的那一段音高，水声、风声不容易混进来。"""
    n, hop = 400, round(RATE * STEP)
    if len(x) < n:
        return np.zeros(0)
    frames = np.lib.stride_tricks.sliding_window_view(np.pad(x, n // 2), n)[::hop] * np.hanning(n)
    power, hz = np.abs(np.fft.rfft(frames, axis=1)) ** 2 / (n * n / 8), np.fft.rfftfreq(n, 1 / RATE)
    return 10 * np.log10(power[:, (hz > 200) & (hz < 3800)].sum(axis=1) + 1e-9)


def spans(level: np.ndarray) -> list[Span] | None:
    """有人声的一截一截。先找明显在说话的地方，再往两头找到真正开口和收声的那一刻。从头响到尾，分不出哪里是话的，返回 None。"""
    top = float(np.percentile(level, 97)) if len(level) else -99.0
    if top < -45:
        return []                               # 根本没人说话
    rest = level[level < top - 25]              # 没人说话的时候有多吵
    if len(rest) < len(level) * 0.04:
        return None
    weak, strong = level > max(top - 40, float(np.median(rest)) + 8), level > top - 20
    edge = np.flatnonzero(np.diff(np.r_[0, weak.astype(np.int8), 0]))
    out: list[Span] = []
    for a, b in zip(edge[::2].tolist(), edge[1::2].tolist()):
        if strong[a:b].sum() < 5:
            continue
        if out and a * STEP - out[-1][1] < 0.08:            # 字和字之间本来就有的小缝，不算停顿
            out[-1] = (out[-1][0], b * STEP)
        else:
            out.append((a * STEP, b * STEP))
    return out


def units(text: str) -> list[tuple[str, float]]:
    """拆成一个个字，英文和数字按整个词。后面的数是念它要几拍，标点不占时间。"""
    out = []
    for x in re.findall(rf"[{WIDE}]|[^\W{WIDE}]+|[^\w\s]|\s+", text):
        if re.fullmatch(rf"[{WIDE}]", x):
            out.append((x, 1.0))
        elif x[0].isalnum():
            out.append((x, float(sum(2 * len(p) - 1 if p.isdigit() else max(1, len(re.findall(r"[aeiouyAEIOUY]+", p))) for p in re.findall(r"\d+|\D+", x)))))
        else:
            out.append((x, 0.0))
    return out


def beats_of(text: str) -> float:
    return sum(n for _, n in units(text))


def match(found: list[Span], lines: list[tuple[str, Span]]) -> list[Said]:
    """哪几截人声是哪一句。按先后一一对上：长短要跟字数相称，也要离它该说的时候近。实在对不上的留空，由流程照老办法估。"""
    said, total = [Said(t, due) for t, due in lines], sum(beats_of(t) for t, _ in lines)
    if not found or not total:
        return said
    pace = min(0.4, max(0.12, sum(b - a for a, b in found) / total))        # 这段声音里，平均一个字念多久
    best = np.full((len(said) + 1, len(found) + 1), np.inf)
    back: dict[tuple[int, int], tuple[int, int, bool]] = {}
    best[0, 0] = 0
    for n in range(len(said) + 1):
        for k in range(len(found) + 1):
            here = best[n, k]
            if not np.isfinite(here):
                continue
            ways = [(n, k + 1, 0.8 + 3 * (found[k][1] - found[k][0]), False)] if k < len(found) else []         # 这一截不是话
            if n < len(said):
                ways.append((n + 1, k, 4.0, False))         # 这一句没念出来
                want, (a, b), first = max(0.1, beats_of(said[n].text) * pace), said[n].due, found[k][0] if k < len(found) else 0.0
                early, talk, idle = max(0.0, a - first) + 0.3 * max(0.0, first - a - 1.0), 0.0, 0.0
                for e in range(k, len(found)):              # 从这一截起，一截一截往后并
                    gap = found[e][0] - found[e - 1][1] if e > k else 0.0
                    if gap > 1.2:
                        break
                    talk, idle = talk + found[e][1] - found[e][0], idle + max(0.0, gap - 0.6)
                    ways.append((n + 1, e + 1, 2.5 * abs(log(talk / want)) + early + max(0.0, found[e][1] - b) + idle, True))
            for m, e, cost, real in ways:
                if here + cost < best[m, e]:
                    best[m, e], back[m, e] = here + cost, (n, k, real)
    n, k = len(said), len(found)
    while (n, k) != (0, 0):
        m, e, real = back[n, k]
        if real:
            said[n - 1].parts = found[e:k]
        n, k = m, e
    return said


def listen(path: Path, lines: list[tuple[str, Span]]) -> list[Said] | None:
    """一段素材里的每句台词，真正是什么时候说的。没念出来的那句是空的；整段都分不出来，返回 None。"""
    found = spans(loud(sound(path)))
    return None if found is None else match(found, lines)


def spread(text: str, parts: list[Span]) -> list[tuple[str, float]]:
    """每个字从哪一刻开始念。先把停顿对到标点上，再在每一小句里按字数摊开。"""
    clauses: list[list[tuple[str, float]]] = [[]]
    for x, n in units(text):
        clauses[-1].append((x, n))
        if n == 0 and x.strip() and sum(m for _, m in clauses[-1]):
            clauses.append([])
    if not sum(n for _, n in clauses[-1]) and len(clauses) > 1:             # 结尾的标点跟着最后一小句
        tail = clauses.pop()
        clauses[-1] += tail
    weight = [sum(n for _, n in c) for c in clauses]
    length = [b - a for a, b in parts]
    share, gaps, cut = sum(length) / max(1e-6, sum(weight)), np.cumsum(length)[:-1], [0]
    for n in range(len(clauses) - 1):           # 每个标点找离得最近的一处停顿
        ideal = share * sum(weight[:n + 1])
        near = [k for k in range(cut[-1], len(gaps)) if abs(gaps[k] - ideal) < 0.45 * share * min(weight[n], weight[n + 1])]
        cut.append(min(near, key=lambda k: abs(gaps[k] - ideal)) + 1 if near else -1)
        if cut[-1] < 0:
            cut.pop()
            clauses[n + 1], weight[n + 1] = clauses[n] + clauses[n + 1], weight[n] + weight[n + 1]          # 一口气念过去的，两小句当一句
            clauses[n], weight[n] = [], 0.0
    out, cut = [], [*cut, len(parts)]
    for c, a, b in zip([c for c in clauses if c], cut, cut[1:]):
        mine = parts[a:b]
        spots, here = np.cumsum([0.0, *(y - x for x, y in mine)]), 0.0
        each = spots[-1] / max(1e-6, sum(n for _, n in c))
        for x, n in c:
            k = min(len(mine) - 1, int(np.searchsorted(spots, here + 1e-6, side="right")) - 1)
            out.append((x, round(float(mine[k][0] + here - spots[k]), 3)))
            here += n * each
    return out
