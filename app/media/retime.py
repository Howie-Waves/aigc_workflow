"""让一段视频按新的快慢走。慢的地方把中间的画面补出来，不会一顿一顿；快的地方带上动态模糊，像真的镜头在冲。"""
import os
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import cv2
import numpy as np

from app.media import ffmpeg

TORN = 0.004             # 补出来的画面，这么多地方前后对不上，就当它撕裂了
CHUNK = 24                # 一次做几帧。素材边读边扔，长片子也不占内存


def _between(a: np.ndarray, b: np.ndarray, k: float, flow) -> np.ndarray:
    """两帧中间第 k 处的画面。从前一帧往后推一张，从后一帧往前推一张，两张合起来。
    单看每个点从哪走到哪容易看错：反光一扫过，会当成是东西在动，光滑的产品上小小的接口、灯就散成碎片。所以再照盯住的那些点推一遍，每一小块，哪种推出来的两张更像，就用哪种。
    两种都对不上的，就用离得近的那一帧。"""
    grey = [cv2.cvtColor(x, cv2.COLOR_RGB2GRAY) for x in (a, b)]
    here, there = _follow(*grey)
    size = grey[0].shape
    out, off, odd = _halfway(a, b, k, flow.calc(*grey, None), flow.calc(*grey[::-1], None))
    if len(here) >= 12:
        steady, less, few = _halfway(a, b, k, _steady(here, there, size), _steady(there, here, size))
        good = cv2.dilate((less < off * 0.5 - 0.1).astype(np.uint8), np.ones((31, 31), np.uint8)) & (less < off + 0.1)       # 明显像得多才换，连同它旁边一圈。键盘这种重复的花样，错开一格也像对得上
        good = cv2.GaussianBlur(good.astype(np.float32), (0, 0), 3)[..., None]
        out, odd = (out * (1 - good) + steady * good).round().astype(np.uint8), np.where(good[..., 0] > 0.5, few, odd)
    if (cv2.boxFilter(odd, -1, (13, 13)) > 0.3).mean() > TORN:
        return a if k < 0.5 else b
    return out


def _halfway(a: np.ndarray, b: np.ndarray, k: float, go: np.ndarray, back: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """照 go、back 这种走法，从前后两帧各推一张，合起来。再返回每个地方附近两张差多少（大片的明暗不算），哪些点差得很多。"""
    y, x = np.mgrid[0:a.shape[0], 0:a.shape[1]].astype(np.float32)
    one, two = (cv2.remap(img, x - way[..., 0] * np.float32(far), y - way[..., 1] * np.float32(far), cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE) for img, way, far in ((a, go, k), (b, back, 1 - k)))
    gap = cv2.cvtColor(one, cv2.COLOR_RGB2GRAY).astype(np.float32) - cv2.cvtColor(two, cv2.COLOR_RGB2GRAY)
    gap = np.clip(np.abs(gap - cv2.blur(gap, (41, 41))) - 5, 0, 60)
    return cv2.addWeighted(one, 1 - k, two, k, 0), cv2.boxFilter(gap, -1, (31, 31)), (cv2.absdiff(one, two).max(axis=2) > 48).astype(np.float32)


def _follow(a: np.ndarray, b: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """盯住几百个看得清的点，返回它们在两帧里各在哪。来回对一遍，对不上的不要。"""
    spots = cv2.goodFeaturesToTrack(a, 600, 0.003, 7)
    if spots is None:
        return np.zeros((0, 2), np.float32), np.zeros((0, 2), np.float32)
    look = dict(winSize=(21, 21), maxLevel=4)
    there, seen, _ = cv2.calcOpticalFlowPyrLK(a, b, spots, None, **look)
    again, too, _ = cv2.calcOpticalFlowPyrLK(b, a, there, None, **look)
    sure = (seen & too).ravel().astype(bool) & (np.abs(spots - again).reshape(-1, 2).max(axis=1) < 0.5)
    return spots.reshape(-1, 2)[sure], there.reshape(-1, 2)[sure]


def _steady(here: np.ndarray, there: np.ndarray, size: tuple[int, int]) -> np.ndarray:
    """照盯住的点，推出每个点从哪走到哪：先看整个画面怎么一起动，再看附近的点差多少。平平的地方也跟着旁边走，不会乱。"""
    whole = cv2.estimateAffine2D(here, there, method=cv2.RANSAC, ransacReprojThreshold=3)[0]
    whole = np.float32([[1, 0, 0], [0, 1, 0]]) if whole is None else whole.astype(np.float32)
    y, x = np.mgrid[0:size[0]:8, 0:size[1]:8].astype(np.float32) + 3.5
    way = np.dstack([x, y, np.ones_like(x)]) @ whole.T - np.dstack([x, y])
    left, held, more = np.zeros_like(way), np.zeros(x.shape, np.float32), np.zeros_like(way)
    at = np.clip((here / 8).astype(int), 0, np.array(x.shape[::-1]) - 1)
    np.add.at(left, (at[:, 1], at[:, 0]), there - np.c_[here, np.ones(len(here), np.float32)] @ whole.T)
    np.add.at(held, (at[:, 1], at[:, 0]), 1)
    for wide in (16, 7, 3):                     # 先看一大片，再看近处，近处有盯住的点就听近处的
        near, some = cv2.GaussianBlur(left, (0, 0), wide), cv2.GaussianBlur(held, (0, 0), wide)[..., None]
        more += (near / (some + 1e-6) - more) * some / (some + 0.05 / (wide * wide))
    return cv2.resize(way + more, size[::-1], interpolation=cv2.INTER_LINEAR)


def _picture(seen: dict[int, np.ndarray], at: float, to: float, jumps: list[int], flow) -> np.ndarray:
    """放到素材第 at 帧、下一刻走到第 to 帧时的画面。jumps：素材里画面自己跳了一下的地方，补画面时不能跨过去。"""
    first, last, fast, blur = min(seen), max(seen), to - at > 1.5, 0
    for j in jumps:
        if fast:                                # 正好冲过一处跳的，竖着糊一下盖过去
            blur = max(blur, int(seen[first].shape[0] * 0.15 * np.exp(-(abs((at + to) / 2 - j) / (to - at) / 1.1) ** 2)))
        if at < j <= to:
            at, to = (at, j - 1) if j - at > to - j else (j, max(j, to))

    def look(k: float) -> np.ndarray:
        k = min(max(k, first), last)
        low, part = int(k), k % 1
        if part < 0.06 or part > 0.94 or low + 1 in jumps or low + 1 not in seen:
            return seen[min(last, round(k) if low + 1 not in jumps else low)]
        return _between(seen[low], seen[low + 1], part, flow)

    if not fast:
        return look(at)
    img = np.mean([look(k).astype(np.float32) for k in np.linspace(at, at + (to - at) * 0.7, max(5, int((to - at) * 6)))], axis=0)
    return (cv2.blur(img, (1, blur | 1), borderType=cv2.BORDER_REFLECT) if blur > 2 else img).astype(np.uint8)


def play(src: Path, out: Path, at: np.ndarray, fps: float, jumps: list[float] = [], grain: float = 0.0) -> Path:
    """at：新的每一帧放素材的第几秒，比帧数多一个，最后那个用来算最后一帧走多快。jumps：素材在第几秒跳了一下。grain：很轻的胶片颗粒，让补出来的画面跟原来的看着一样。没有声音。"""
    info = ffmpeg.probe(src)
    size, spots, breaks = info.width * info.height * 3, np.clip(at, 0, None) * info.fps, [round(j * info.fps) for j in jumps]
    begin = max(0, int(spots[0]) - 1)
    matrix = ffmpeg.matrix_of(src)
    raw = ["-f", "rawvideo", "-pix_fmt", "rgb24"]
    back = subprocess.Popen(["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-ss", ffmpeg.seek(begin, info.fps), "-i", str(src), "-map", "0:v:0", "-vf", f"scale=in_color_matrix={matrix}:flags={ffmpeg.EXACT}",
                             "-fps_mode", "passthrough", *raw, "-"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    fwd = subprocess.Popen(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *raw, "-s", f"{info.width}x{info.height}", "-r", f"{fps:g}", "-i", "-", "-vf", f"scale=out_color_matrix=bt709:out_range=tv:flags={ffmpeg.EXACT}",
                            *ffmpeg.CLEAN, "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", str(out)], stdin=subprocess.PIPE)
    seen: dict[int, np.ndarray] = {}
    following, over = begin, False

    def draw(n: int) -> bytes:
        img = _picture(seen, float(spots[n]), float(spots[n + 1]), breaks, cv2.DISOpticalFlow_create(cv2.DISOPTICAL_FLOW_PRESET_MEDIUM))
        if grain:
            noise = cv2.GaussianBlur(np.random.default_rng(n).normal(0, grain, img.shape[:2]).astype(np.float32), (0, 0), 0.7)
            light = cv2.cvtColor(img, cv2.COLOR_RGB2GRAY).astype(np.float32) / 255
            img = np.clip(img.astype(np.float32) + (noise * np.sqrt(np.clip(4 * light * (1 - light), 0.15, 1)))[..., None], 0, 255).astype(np.uint8)       # 亮的、黑的地方颗粒少，干净的浅底不会脏
        return img.tobytes()

    try:
        with ThreadPoolExecutor(max(2, (os.cpu_count() or 4) // 2)) as pool:
            for a in range(0, len(spots) - 1, CHUNK):
                b = min(a + CHUNK, len(spots) - 1)
                while not over and following <= int(spots[b]) + 2:
                    data = back.stdout.read(size)
                    if over := len(data) < size:
                        break
                    seen[following] = np.frombuffer(data, np.uint8).reshape(info.height, info.width, 3)
                    following += 1
                for k in [k for k in seen if k < int(spots[a]) - 1 and k < following - 1]:      # 至少留最后一帧，素材不够长就停在它上面
                    del seen[k]
                if not seen:
                    raise ffmpeg.MediaError(f"{src.name} 的第 {at[a]:.1f} 秒没有画面")
                for img in pool.map(draw, range(a, b)):
                    fwd.stdin.write(img)
    finally:
        back.stdout.close()
        fwd.stdin.close()
        back.terminate()
        codes = back.wait(), fwd.wait()
    if codes[1] or not out.exists():
        raise ffmpeg.MediaError(f"{src.name} 变速失败")
    return out
