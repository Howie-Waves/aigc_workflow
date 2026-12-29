"""看参考视频：找切点、截图拼成一张、算节奏。"""
import tempfile
from pathlib import Path

from scenedetect import AdaptiveDetector, detect

from app.media import ffmpeg, grid

SHORTEST_S = 0.3          # 比这还短的多半是闪光或误判，并进前一个镜头


def find_shots(path: Path) -> list[tuple[float, float]]:
    """每个镜头从第几秒到第几秒，首尾相接，盖住整条视频。"""
    info = ffmpeg.probe(path)
    found = detect(str(path), AdaptiveDetector(min_scene_len=max(2, round(SHORTEST_S * info.fps))), start_in_scene=True)
    cuts = sorted({round(a.get_seconds() * info.fps) for a, _ in found} - {0})
    total = round(info.duration_s * info.fps)
    marks = [0]
    for c in cuts:
        if c - marks[-1] >= SHORTEST_S * info.fps and total - c >= SHORTEST_S * info.fps:
            marks.append(c)
    marks.append(total)
    return [(round(a / info.fps, 4), round(b / info.fps, 4)) for a, b in zip(marks, marks[1:])]


def moments(start_s: float, end_s: float, count: int = 5) -> list[float]:
    """在一个镜头里均匀取几个时刻，躲开切点两边的过渡帧。"""
    return [round(start_s + (end_s - start_s) * (i + 0.5) / count, 3) for i in range(count)]


def contact(path: Path, times: list[float], out: Path, columns: int, width: int = 480) -> Path:
    """把几个时刻的截图拼成一张，时间写在每张下面。"""
    with tempfile.TemporaryDirectory() as side:
        return grid.strip([(f"{n}   {t:.2f} s", ffmpeg.frame(path, t, Path(side) / f"{n}.png")) for n, t in enumerate(times, 1)], out, columns, width)


def rhythm(shots: list[tuple[float, float]]) -> str:
    """平均几秒一切、哪里最密。从切点算，不靠模型猜。"""
    lengths = [b - a for a, b in shots]
    total = shots[-1][1]
    if len(shots) == 1:
        return f"全长 {total:.1f} 秒，一镜到底，没有切镜"
    window = min(5.0, total)
    starts = [a for a, _ in shots[1:]]
    busiest = max((max(0.0, min(t, total - window)) for t in starts), key=lambda t: sum(t <= s < t + window for s in starts))
    dense = sum(busiest <= s < busiest + window for s in starts)
    return (f"全长 {total:.1f} 秒，{len(shots)} 个镜头，平均 {total / len(shots):.1f} 秒一切；最短 {min(lengths):.1f} 秒，最长 {max(lengths):.1f} 秒；"
            f"最密的是 {busiest:.0f}～{busiest + window:.0f} 秒，切了 {dense} 次")
