"""让段和段接得自然：选两边运动最接近的剪点，把每段的颜色校到同一个标准。"""
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

LIGHT = np.array([0.299, 0.587, 0.114], np.float32)
KNEE, TOP = 180.0, 215.0         # 压高光只动比 KNEE 亮的；比 TOP 亮就算发白


def motion(frames: np.ndarray) -> np.ndarray:
    """每一帧画面整体往哪动、动多快，和推近拉远的速度。单位是画面宽度的百分之几。"""
    gray = [cv2.cvtColor(f, cv2.COLOR_RGB2GRAY) for f in frames]
    h, w = gray[0].shape
    y, x = np.mgrid[0:h, 0:w].astype(np.float32)
    x, y = (x - w / 2) / w, (y - h / 2) / w
    out = np.zeros((len(gray), 3), np.float32)
    for i in range(len(gray) - 1):
        flow = cv2.calcOpticalFlowFarneback(gray[i], gray[i + 1], None, 0.5, 3, 15, 2, 5, 1.1, 0)
        zoom = (flow[..., 0] * x + flow[..., 1] * y).sum() / (x ** 2 + y ** 2).sum()     # 往外散是推近，往里收是拉远
        out[i] = (*(flow.reshape(-1, 2).mean(axis=0) / w * 100), zoom / w * 100)
    out[-1] = out[-2] if len(out) > 1 else 0
    return out


def slip(clips: list[dict], fps: float, reach_s: float) -> list[float]:
    """每段前后各能挪一点（总长不变），挑出接口两边运动最接近的一组。返回每段挪几秒。

    clips 里每段要有：motion 运动，use_from、use_to 用哪一截，loose 能不能挪，cut 它前面是不是硬切。
    """
    reach = round(reach_s * fps)
    options = []
    for c in clips:
        first, last = round(c["use_from"] * fps), round(c["use_to"] * fps)
        back = min(reach, first) if c["loose"] else 0
        ahead = min(reach, max(0, len(c["motion"]) - last)) if c["loose"] else 0
        options.append(list(range(-back, ahead + 1)))
    cost = [0.02 * abs(d) for d in options[0]]
    trail = []
    for i in range(1, len(clips)):
        a, b = clips[i - 1], clips[i]
        out_at, in_at = round(a["use_to"] * fps) - 1, round(b["use_from"] * fps)
        new, back = [], []
        for d in options[i]:
            entry = b["motion"][min(in_at + d, len(b["motion"]) - 1)]
            if b["cut"]:
                gaps = [cost[k] + float(np.linalg.norm(a["motion"][min(out_at + e, len(a["motion"]) - 1)] - entry)) for k, e in enumerate(options[i - 1])]
            else:
                gaps = list(cost)
            k = int(np.argmin(gaps))
            new.append(gaps[k] + 0.02 * abs(d))      # 差不多好就少挪，画面才不偏离分镜
            back.append(k)
        cost, trail = new, [*trail, back]
    k = int(np.argmin(cost))
    picks = [k]
    for back in reversed(trail):
        k = back[k]
        picks.append(k)
    return [options[i][k] / fps for i, k in enumerate(reversed(picks))]


def small(path: Path, width: int = 160) -> np.ndarray:
    with Image.open(path) as img:
        return np.asarray(img.convert("RGB").resize((width, max(2, round(img.height * width / img.width))), Image.BOX))


def gain(have: list[np.ndarray], want: list[np.ndarray], limit: tuple[float, float] = (0.85, 1.18), same_scene: bool = False) -> tuple[float, float, float]:
    """红绿蓝各乘多少，能让 have 的颜色接近 want。限制幅度，免得校过头。

    same_scene：两边是同一个画面，只换了里面一样东西。只拿没变的地方来比。
    """
    a_sum, b_sum = np.zeros(3), np.zeros(3)
    for a, b in zip(have, want):
        a = cv2.resize(a, (b.shape[1], b.shape[0]), interpolation=cv2.INTER_AREA) if a.shape != b.shape else a
        a, b = _linear(a), _linear(b)
        if same_scene:
            change = np.abs(a - b).mean(axis=2)
            keep = change <= np.quantile(change, 0.6)
            a, b = a[keep], b[keep]
        a_sum += a.reshape(-1, 3).mean(axis=0)
        b_sum += b.reshape(-1, 3).mean(axis=0)
    if not have or a_sum.min() < 1e-4:
        return (1.0, 1.0, 1.0)
    ratio = (b_sum / a_sum) ** (1 / 2.2)         # 在线性光里比，换回屏幕上的数值再乘
    return tuple(round(float(x), 4) for x in np.clip(ratio, *limit))


def _linear(img: np.ndarray) -> np.ndarray:
    return (img.astype(np.float32) / 255) ** 2.2


def at(frames: np.ndarray, seconds: float, fps: float) -> np.ndarray:
    return frames[min(len(frames) - 1, max(0, round(seconds * fps)))]


def jumps(v: np.ndarray, fps: float) -> list[float]:
    """画面在第几秒突然换了一下：这一帧的变化比前后几帧都大很多。安排好的硬切也算在里面，由流程去掉。"""
    change = np.abs(np.diff(v.astype(np.float32).mean(axis=3), axis=0)).mean(axis=(1, 2))
    near = [np.median(np.r_[change[max(0, i - 6):i], change[i + 1:i + 7]]) for i in range(len(change))]
    return [(i + 1) / fps for i, c in enumerate(change) if c > 9 and c > 3 * near[i]]


def flares(v: np.ndarray, fps: float, rise: float = 0.1) -> list[float]:
    """画面在第几秒忽然亮成一片白、一秒之内又暗回去。数的是亮得发白的地方占多大，前后都少、就中间多。"""
    white = (v.astype(np.float32) @ LIGHT > 228).mean(axis=(1, 2))
    white = np.convolve(np.pad(white, 2, mode="edge"), np.ones(5) / 5, "valid")
    marks, reach, out = [0, *(round(t * fps) for t in jumps(v, fps)), len(v)], round(fps), []
    for a, b in zip(marks, marks[1:]):          # 切到别的画面，亮度本来就会变，所以只在两刀之间比
        part = white[a:b]
        for i in range(1, len(part) - 1):
            top = part[max(0, i - reach // 2):i + reach // 2 + 1]
            if i == max(0, i - reach // 2) + int(top.argmax()) and part[i] - max(part[max(0, i - reach):i + 1].min(), part[i:i + reach + 1].min()) > rise:
                out.append((a + i) / fps)
    return out


def white(img: np.ndarray) -> float:
    """画面里亮得发白的地方占多大。"""
    return float((img.astype(np.float32) @ LIGHT > TOP).mean())


def tame(v: np.ndarray, fps: float, runs: list[list[tuple[float, float]]]) -> np.ndarray:
    """每一帧的高光要压多少，1 是不动。镜头绕过金属、玻璃的时候，视频模型爱自己加一道闪白。

    分镜图是对的，所以拿它当上限：发白的地方比前后两格都大，就把高光压回去。runs：每个连续镜头里，每一格在第几秒、发白的占多大。
    """
    light, out, near = v.astype(np.float32) @ LIGHT, np.ones(len(v), np.float32), round(fps / 6)
    marks = [round(run[0][0] * fps) for run in runs[1:]]
    for run, a, b in zip(runs, [0, *marks], [*marks, len(v)]):
        part = np.ones(b - a, np.float32)
        for i in range(a, b):
            t = i / fps
            most = max([w for at, w in run if at <= t + 0.02][-1:] + [w for at, w in run if at > t][:1] or [1.0])
            if (light[i] > TOP).mean() > most + 0.005:
                part[i - a] = min(1.0, (TOP - KNEE) / max(1.0, float(np.quantile(light[i], max(0.0, 1 - most - 0.002))) - KNEE))
        if len(part):                           # 慢慢压、慢慢放，看不出来动过
            low = np.array([part[max(0, i - near):i + near + 1].min() for i in range(len(part))])
            out[a:b] = np.convolve(np.pad(low, near, mode="edge"), np.ones(2 * near + 1) / (2 * near + 1), "valid")
    return out


def doubles(v: np.ndarray, fps: float) -> list[float]:
    """画面在第几秒叠了影：旧位置淡掉、新位置浮出来，而不是真的移过去。

    同一批细节，“前到中”加“中到后”的位移，本来等于“前到后”直接量的。叠影时两层各自几乎不动，加起来就对不上。
    """
    sift, pairs = cv2.SIFT_create(700, contrastThreshold=0.015), cv2.BFMatcher()
    seen = [sift.detectAndCompute(cv2.cvtColor(f, cv2.COLOR_RGB2GRAY), None) for f in v]

    def move(i: int, j: int):
        (a, da), (b, db) = seen[i], seen[j]
        if len(a) < 12 or len(b) < 12:
            return None
        same = [m[0] for m in pairs.knnMatch(da, db, k=2) if len(m) == 2 and m[0].distance < 0.75 * m[1].distance]
        if len(same) < 12:
            return None
        src, dst = np.float32([a[m.queryIdx].pt for m in same]), np.float32([b[m.trainIdx].pt for m in same])
        how, ok = cv2.estimateAffinePartial2D(src, dst, method=cv2.RANSAC, ransacReprojThreshold=3)
        return (how, src[ok[:, 0] == 1]) if how is not None and ok.sum() >= 12 else None

    def go(how: np.ndarray, points: np.ndarray) -> np.ndarray:
        return points @ how[:, :2].T + how[:, 2]

    off = []
    for reach in (round(fps / 6), round(fps / 4)):
        for t in range(reach, len(v) - reach):
            first, then, whole = move(t - reach, t), move(t, t + reach), move(t - reach, t + reach)
            if first and then and whole:
                gap = np.linalg.norm(go(then[0], go(first[0], whole[1])) - go(whole[0], whole[1]), axis=1)
                off += [t / fps] if np.median(gap) > 0.08 * min(v.shape[1:3]) else []
    groups: list[list[float]] = []
    for t in sorted(off):
        if groups and t - groups[-1][-1] < 0.35:
            groups[-1].append(t)
        else:
            groups.append([t])
    return [float(np.median(g)) for g in groups if len(g) >= 3]         # 只量到一两次的，多半是量错了
