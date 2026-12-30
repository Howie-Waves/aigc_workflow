"""排节奏：每个镜头停几拍、话放在第几秒、镜头走多快。只算数，不碰文件。

原来照分镜的秒数一格一格剪，每个镜头一样长，话和话中间也一样空，看着就僵。这里照着配乐的拍子重新排：
一句话没说完的接得紧一点，说完了停一停；切镜头、镜头推到位，都落在拍子上；省下来的时间留给最后的定版。
镜头的先后、总长不变，说到什么还是拍什么。
"""
from dataclasses import dataclass, field
from itertools import combinations
from math import comb, inf

import numpy as np

STEP = 0.5                # 没有配乐时，按半秒一格来排
SETTLE = (2.2, 4.6)       # 片尾定版停多久，最少、最多
IDLE, TRIM = 1.0, 2.0     # 说完以后最多等几秒；本来就排得更久的，最多替它省几秒
RUSH_S, LANDED = 0.6, 0.3       # 冲过去那一下有多长；落地以后走多慢
SLOW, FAST, TENDER = 0.55, 2.4, 1.45            # 最慢、最快能走多快；有人的最快这么快
REST, TAIL = {True: 0.42, False: 0.18}, {True: 0.3, False: 0.12}        # 一句话后面、最后一句后面最少空几秒：说完了的，和半句
GRID = 0.1                # 素材每隔几秒看一眼字幕底下有没有印着字
FEW, KEEP = 2000, 12      # 一个镜头的排法不超过这么多就全试；再多就一格一格往后排，每一拍留几种最顺的


@dataclass
class Line:
    """一句话。"""
    mark: int                                   # 说的是这个连续镜头里的第几格，从 0 数
    at: float                                   # 在素材的第几秒开始说
    length: float
    stop: bool                                  # 说完停一停。false 是逗号，紧接着说下一句
    over: np.ndarray | None = None              # 素材每隔 GRID 秒，这句字幕会不会压到产品上印的字，0 到 1


@dataclass
class Run:
    """一个连续镜头，中间不切。"""
    marks: list[float]                          # 每一格画面在素材的第几秒
    end: float                                  # 素材能用到第几秒
    lines: list[Line] = field(default_factory=list)
    hold: float = 1.0                           # 想让它停多久：小于 1 短一点，大于 1 长一点
    tender: bool = False                        # 有人，快慢不能动太多，不然动作会怪
    locked: bool = False                        # 画面里的人在说话：原速放，声音和画面一起走
    rush: bool = False                          # 中间一口气冲过去，全片最多一处
    speed: tuple[np.ndarray, float] | None = None       # 素材每一帧画面动多快（画面宽度的百分之几），和一秒几帧


@dataclass
class Shape:
    """一个连续镜头排好的样子，时间都从镜头开头数。"""
    length: float
    path: list[tuple[float, float]]             # 第几秒，放到素材的第几秒
    lands: list[float]                          # 每一格画面第几秒到位
    lines: list[float]                          # 每句话第几秒开始
    cost: float = 0.0


def _enough(planned: float, most: float) -> float:
    """空着的画面最多留几秒。本来就拍得特别长的，照原来的安排，不硬压：总长不变，这里省下的，别的镜头就得放慢来补。"""
    return max(most, planned - TRIM)


def _idle(run: Run) -> float:
    return _enough(run.end - run.lines[-1].at - run.lines[-1].length, IDLE) if run.lines else IDLE


def _speed(v: float, run: Run) -> float:
    """走这么快有多别扭。差一点点看不出来，不算。"""
    off = max(0.0, abs(np.log2(v)) - 0.07)
    return off ** 2 * (9 if run.tender else 2.2 if v < 1 else 0.7)


def _due(run: Run, lands: list[float], pace: list[float], last: bool) -> list[float]:
    """每句该在第几秒开始说：画面到位就开口，不让人干等。片尾的名字，一到位就念。"""
    end = len(run.marks) - 1
    return [lands[x.mark] + (0.15 if last and x.mark == end > 0 else min(0.35, max(-0.2, (x.at - run.marks[x.mark]) / pace[x.mark]))) for x in run.lines]


def _hidden(x: Line, at: float, path: list[tuple[float, float]]) -> float:
    """这句话放在第 at 秒，字幕有几秒压在产品印的字上。"""
    if x.over is None or not x.over.any():
        return 0.0
    now = np.arange(at, at + x.length + 0.3, GRID)
    spot = np.interp(now, *zip(*path)) / GRID
    return float(x.over[np.clip(np.round(spot).astype(int), 0, len(x.over) - 1)].sum()) * GRID


def _begin(run: Run, n: int, over: float, want: float) -> float:
    """第 n 句从第几秒说。over：上一句说到第几秒。中间留一点空；上一句是半句的，别隔太久，除非中间还有不说话的画面。"""
    if n == 0:
        return max(0.12, want)
    before, x = run.lines[n - 1], run.lines[n]
    return max(over + REST[before.stop], want if before.stop or x.mark > before.mark + 1 else min(want, over + 0.5))


def _talk(run: Run, lands: list[float], want: list[float], length: float, path: list[tuple[float, float]], spare: float | None, early: float = 0.5) -> tuple[list[float], float] | None:
    """话放在哪。want：最好第几秒开始。没说完的半句拉近一点，别说到下一个镜头去；字幕要压到产品上印的字，就挪开一点。放不下就返回 None。

    spare：说完以后最多等几秒，再等就嫌久，None 是不管。early：画面还没到位就先说了，有多不好。
    """
    if not run.lines:
        return [], 0.0
    stop = run.lines[-1].stop
    tail, rest = TAIL[stop], [REST[x.stop] for x in run.lines[:-1]]
    if sum(x.length for x in run.lines) + sum(rest) + 0.12 + tail > length + 1e-6:
        return None

    def price(x: Line, a: float) -> float:
        off = a - lands[x.mark] - 0.15
        return (0.5 if off > 0 else early) * max(0.0, abs(off) - 0.35) ** 2 + _hidden(x, a, path)

    at: list[float] = []
    for n, (x, w) in enumerate(zip(run.lines, want)):
        over = at[-1] + run.lines[n - 1].length if at else 0.0
        first = _begin(run, n, over, w)
        ways = [first] if x.over is None or not x.over.any() else [first, *(_begin(run, n, over, first + d / 5) for d in range(-8, 9))]
        at.append(min(ways, key=lambda a: price(x, a) + 0.02 * abs(a - first)))
    late = length - tail
    for n in range(len(at) - 1, -1, -1):
        at[n] = min(at[n], late - run.lines[n].length)
        late = at[n] - (rest[n - 1] if n else 0)
    idle = length - at[-1] - run.lines[-1].length                                         # 说完以后，还要等多久才切
    return at, sum(price(x, a) for x, a in zip(run.lines, at)) + (0.0 if spare is None else 1.5 * max(0.0, idle - (spare if stop else spare - 0.6)) ** 2)


def _dash(run: Run, length: float, spots: list[float]) -> Shape | None:
    """先照常走，再一口气冲到这个镜头的尽头，落在拍子上，然后几乎停住。路不够长，冲不起来的，返回 None。"""
    best = None
    for land in spots:
        go, end = land - RUSH_S, run.end - LANDED * (length - land)
        lands = [0.0] + [land] * (len(run.marks) - 1)
        for pace in (0.9, 0.75):
            here = run.marks[0] + pace * go
            if go < 0.5 or length - land < 0.7 or (end - here) / RUSH_S < 2.5:
                continue
            path = [(0.0, run.marks[0]), (go, here), (land, end), (length, run.end)]
            talk = _talk(run, lands, _due(run, lands, [pace] + [np.inf] * (len(run.marks) - 1), False), length, path, 1.9, 0.08)          # 先念名字，再冲过去给人看，正好
            if talk is None:
                continue
            before = [a + x.length for a, x in zip(talk[0], run.lines) if x.mark == 0 or a < go]
            busy, late = max(0.0, max(before, default=0.0) - land - 0.1), max(0.0, land - max(before, default=land) - 0.7)       # 前一句说完了再冲，也别等太久
            cost = talk[1] + 2 * busy + 0.3 * late + 0.1 * max(0.0, length - land - 2.5) + (0.05 if pace < 0.9 else 0.0)
            if best is None or cost < best.cost:
                best = Shape(length, path, lands, talk[0], cost)
    return best


def _step(run: Run, n: int, a: float, b: float) -> tuple[float, float, float]:
    """第 n 格从第 a 秒走到第 b 秒：走多快、开头少放几秒、少放了有多不好。"""
    far = run.marks[n + 1] - run.marks[n]
    cutoff = min(0.35 * far, max(0.0, far - (b - a))) if n == 0 else 0.0                    # 太赶的，开头少放一点，不全靠加快
    return (far - cutoff) / (b - a), cutoff, 0.15 * cutoff / 0.35


def _picks(run: Run, spots: list[float], length: float) -> list[tuple[float, ...]]:
    """每一格在哪一拍到位，哪些排法值得细算。

    长镜头格数一多，排法有几亿种，全试要算几个小时。所以一格一格往后排，走到每一拍只留最顺的几种。
    """
    need = len(run.marks) - 1
    if comb(len(spots), need) <= FEW:
        return list(combinations(spots, need))
    ways: dict[float, list[tuple[float, float, tuple[float, ...]]]] = {0.0: [(0.0, 0.0, ())]}       # 到哪一拍 → （有多别扭，话说到第几秒，前面每一格在哪到位）
    late = length - TAIL[run.lines[-1].stop] if run.lines else length
    for n in range(need):
        mine = [(k, x) for k, x in enumerate(run.lines) if x.mark == n]
        ahead = sum(x.length + REST[x.stop] for x in run.lines if x.mark > n)              # 后面的话还要这么久
        more: dict[float, list[tuple[float, float, tuple[float, ...]]]] = {}
        for a, before in ways.items():
            for b in spots[:len(spots) - need + n + 1]:
                if b <= a:
                    continue
                pace, _, price = _step(run, n, a, b)
                if pace < SLOW:
                    break
                if pace > (TENDER if run.tender else FAST):
                    continue
                price += _speed(pace, run)
                for cost, over, trail in before:
                    for k, x in mine:
                        at = _begin(run, k, over, a + min(0.35, max(-0.2, (x.at - run.marks[n]) / pace)))
                        cost, over = cost + 0.5 * max(0.0, abs(at - a - 0.15) - 0.35) ** 2, at + x.length
                    more.setdefault(b, []).append((cost + price, over, (*trail, b)))
        ways = {b: sorted(x, key=lambda w: w[0] + 0.5 * max(0.0, max(w[1], b) + ahead - late - 0.35) ** 2)[:KEEP] for b, x in more.items()}
    return [trail for x in ways.values() for _, _, trail in x]


def shape(run: Run, length: float, beats: list[float], last: bool = False) -> Shape | None:
    """这个连续镜头放 length 秒，里面怎么走最好。beats：镜头里有哪几拍。排不下就返回 None。"""
    marks, best = run.marks, None
    if run.locked:                              # 一个字都不能剪掉。开口之前干等太久的，从开口前一点点进
        first = run.lines[0].at if run.lines and run.lines[0].mark == 0 else marks[0]
        for head in {marks[0], min([max(marks[0], first - 0.35), *marks[1:2]])}:
            idle = head + length - run.lines[-1].at - run.lines[-1].length if run.lines else 0.0
            cost = 0.5 * max(0.0, first - head - 0.4) ** 2 + (0.0 if last else 1.5 * max(0.0, idle - _idle(run)) ** 2)
            if run.end - head > length - 0.02 and idle > -0.02 and (best is None or cost < best.cost):
                best = Shape(length, [(0.0, head), (length, head + length)], [min(length, max(0.0, m - head)) for m in marks], [x.at - head for x in run.lines], cost)
        return best
    spots = [b for b in beats if 0.3 < b < length - (SETTLE[0] * 0.6 if last else 0.3)]
    if run.rush and not last and (got := _dash(run, length, spots)):
        return got
    for picks in _picks(run, spots, length):
        lands = [0.0, *picks]
        steps = [_step(run, n, a, b) for n, (a, b) in enumerate(zip(lands, lands[1:]))]
        pace, cost, head = [x[0] for x in steps], sum(x[2] for x in steps), marks[0] + sum(x[1] for x in steps)
        left, over = length - lands[-1], run.end - marks[-1]
        pace.append(min(1.0, over / left))
        if min(pace[:-1], default=1) < SLOW or max(pace) > (TENDER if run.tender else FAST) or pace[-1] < (0.4 if last else 0.6):
            continue
        for n, v in enumerate(pace):                        # 片尾慢慢停住，慢一点是应该的
            cost += _speed(v, run) * (0.12 if last and n == len(pace) - 1 else 1)
        if last:
            cost += 0.5 * (max(0.0, SETTLE[0] - left) + max(0.0, left - _enough(over, SETTLE[1]))) ** 2
        path = [(0.0, head), *zip(lands[1:], marks[1:]), (length, marks[-1] + pace[-1] * left)]
        talk = _talk(run, lands, _due(run, lands, pace, last), length, path, None if last else _idle(run))
        if talk and (best is None or cost + talk[1] < best.cost):
            best = Shape(length, path, lands, talk[0], cost + talk[1])
    return best


def wish(run: Run, last: bool) -> float:
    """平常该停多久。有话的看话有多长，没话的看拍了多长。"""
    shot = run.end - run.marks[0]
    if not run.lines:
        return shot * run.hold
    talk = sum(x.length for x in run.lines) + sum(0.8 if x.stop else 0.3 for x in run.lines[:-1]) + (0.75 if run.lines[-1].stop else 0.3) * run.hold
    return talk if run.rush else max(talk, (0.75 if run.lines[-1].stop else 0.6) * shot * run.hold) + (1.5 if last else 0)


def arrange(runs: list[Run], total: float, step: float) -> list[int] | None:
    """每个镜头从第几拍开始，step 是一拍几秒。怎么都排不下就返回 None。"""
    count = int((total - 1.2) / step)
    want = [wish(x, x is runs[-1]) for x in runs]
    want = [w * total / sum(want) for w in want]
    known: dict[tuple[int, float], float] = {}

    def fit(n: int, length: float) -> float:
        key = (n, round(length, 4))
        if key not in known:
            got = shape(runs[n], length, [k * step for k in range(1, int(length / step) + 1) if k * step < length - 1e-6], n == len(runs) - 1)
            known[key] = inf if got is None else got.cost + (1.0 if n < len(runs) - 1 else 0.5) * ((length - want[n]) / want[n]) ** 2
        return known[key]

    # 一个镜头一个镜头往后排。切在同一拍的，只留最好的两种，而且上一个镜头长短不同：后面不管怎么排，用得上的只有这两种
    states: dict[int, list[tuple[float, int, list[int]]]] = {0: [(0.0, 0, [0])]}               # 切在第几拍 → （有多别扭，上一个镜头几拍，前面都切在哪）
    for n in range(len(runs) - 1):
        more: dict[int, list[tuple[float, int, list[int]]]] = {}
        costs = {k: c for k in range(1, count - min(states, default=0) + 1) if (c := fit(n, k * step)) < inf}
        for at, before in states.items():
            for k, c in costs.items():
                if at + k <= count:
                    way = min(((cost + c + (0.12 if k == was else 0.0), k, [*trail, at + k]) for cost, was, trail in before), key=lambda x: x[0])       # 连着两个一样长就没有起伏
                    more.setdefault(at + k, []).append(way)
        states = {}
        for at, found in more.items():
            found.sort(key=lambda x: x[0])
            states[at] = [found[0], *[x for x in found if x[1] != found[0][1]][:1]]
    ends = [(cost + fit(len(runs) - 1, total - at * step), trail) for at, found in states.items() for cost, _, trail in found[:1]]
    best = min(ends, key=lambda e: e[0], default=(inf, []))
    return best[1] if best[0] < inf else None


def lay(runs: list[Run], cuts: list[int], grid: list[float], total: float) -> list[Shape] | None:
    """切在哪几拍定了，照真正的拍子把每个镜头排好。grid：每一拍在成片的第几秒，从 0 开始。"""
    ends = [grid[k] for k in cuts] + [total]
    out = [shape(run, b - a, [g - a for g in grid if a < g < b], run is runs[-1]) for run, a, b in zip(runs, ends, ends[1:])]
    return None if any(x is None for x in out) else out


def plain(runs: list[Run], lengths: list[float]) -> list[Shape]:
    """不排节奏：照分镜的秒数，原速放。话说得晚、片子结束了还没说完的，往前挪一点。"""
    out = []
    for r, x in zip(runs, lengths):
        begin = r.marks[0]
        if r.locked and r.lines:                # 画面里的人在说话，声音和画面一起挪
            begin = min(max(begin, r.lines[-1].at + r.lines[-1].length + 0.12 - x), max(begin, r.lines[0].at))
        at, late = [max(0.0, s.at - begin) for s in r.lines], x - 0.12
        if not r.locked:
            for n in range(len(at) - 1, -1, -1):
                at[n] = max(0.0, min(at[n], late - r.lines[n].length))
                late = at[n] - 0.12
        out.append(Shape(x, [(0.0, begin), (x, begin + x)], [min(x, max(0.0, m - begin)) for m in r.marks], at))
    return out


def _calm(run: Run, a: float, b: float, pace: float) -> tuple[np.ndarray, np.ndarray]:
    """从素材第 a 秒走到第 b 秒，快慢只动画面平稳的地方，镜头甩过去的那一下还是原速，不然会一顿一顿。返回一张对照表：匀着走到哪，该放到哪。"""
    spots = np.linspace(a, b, max(2, round((b - a) * 100)))
    if run.speed is None or pace > 2:
        return spots, spots
    still = np.interp(spots * run.speed[1], np.arange(len(run.speed[0])), np.clip((3.0 - run.speed[0]) / 1.5, 0, 1))
    for spare in np.linspace(0, 1, 11):         # 平稳的地方不够多，甩的地方也分一点
        calm = still + (1 - still) * spare
        dense = pace + (1 - pace) * calm / max(1e-6, float(calm.mean()))
        if dense.min() > 0 and pace / dense.max() > 0.62 * min(1.0, pace) and pace / dense.min() < 1.6 * max(1.0, pace):
            break
    even = a + np.r_[0.0, np.cumsum((dense[1:] + dense[:-1]) / 2)] * (spots[1] - spots[0])
    return a + (even - a) * (b - a) / (even[-1] - a), spots


def curve(run: Run, it: Shape, fps: float, last: bool = False) -> np.ndarray:
    """每一帧放素材的第几秒，比帧数多一个。快慢是慢慢变的，片尾停住。"""
    count = round(it.length * fps)
    (t, s), now = ([list(x) for x in zip(*it.path)]), np.arange(count + 1) / fps
    pace = [(b - a) / (y - x) for a, b, x, y in zip(s, s[1:], t, t[1:])]
    if run.locked or len(pace) == 1 and not last and abs(pace[0] - 1) < 0.04:          # 原速的对准整帧，画面最清楚。素材差一两帧的，停在最后一帧，别带进下一个镜头
        return np.minimum(round(s[0] * fps) / fps + now, max(s[0], round(run.end * fps) / fps - 1 / fps))
    slope = [pace[0], *(2 * a * b / (a + b) for a, b in zip(pace, pace[1:])), 0.05 * pace[-1] if last else pace[-1]]
    if last and len(pace) == 1:
        slope[0] = min(1.0, 1.7 * pace[0])
    out = np.zeros(count + 1)
    for n, (a, b) in enumerate(zip(t, t[1:])):
        wide, rise, x = b - a, s[n + 1] - s[n], np.clip((now - a) / (b - a), 0, 1)
        go, stop = (min(v * wide, 3 * rise) for v in slope[n:n + 2])
        part = s[n] + go * (x ** 3 - 2 * x ** 2 + x) + rise * (3 * x ** 2 - 2 * x ** 3) + stop * (x ** 3 - x ** 2)
        out = np.where(now >= a - 1e-6, np.interp(part, *_calm(run, s[n], s[n + 1], rise / wide)) if rise > 0.2 else part, out)
    return np.maximum.accumulate(out)
