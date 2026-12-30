"""配乐：先想好要什么感觉，做一首比片子长一点的，找出每一拍在哪，再挑出最合适的一截。做不成就不配，片子照样出。"""
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from app import db, settings
from app.media import ffmpeg, speech
from app.pipelines.run import Run
from app.providers import registry
from app.providers.common import ProviderError
from app.schemas import Brief, MusicIdea

SPARE_S = 25              # 多做几秒，才有得挑。它常常会提前收尾，后面是空的
RATE, HOP = 22050, 256


@dataclass
class Track:
    """一首做好的配乐，和它的拍子。"""
    file: Path
    beats: np.ndarray                           # 每一拍在第几秒
    beat: float                                 # 一拍几秒
    hit: np.ndarray                             # 每一拍有多重，平均是 0
    level: np.ndarray                           # 每一拍有多响，单位分贝
    length: float

    def lifts(self) -> np.ndarray:
        """从这一拍开始，后四拍比前四拍响多少。音乐“起来”的地方最大。"""
        sums = np.convolve(np.pad(self.level, (4, 3), mode="edge"), np.ones(4) / 4, "valid")
        return np.clip(sums[4:] - sums[:-4], -6, 6)


def score(r: Run, brief: Brief, about: str | None, total: float, notes: list[str]) -> Track | None:
    """做好一首，找出拍子。不要配乐，或者没做成，就返回 None。"""
    if not r.edit["bgm"]:
        return None
    try:
        if r.edit["bgm"] != "auto":
            return listen(settings.ROOT / r.edit["bgm"], (75, 150))
        try:
            return listen(*make(r, brief, about or "", total))
        except (ProviderError, registry.MissingInfo) as e:          # 多半是服务器没开。这条片子上次配的那首还在，就先用着，比没有音乐好
            track = listen(*made_of(r, row["outputs"])) if (row := db.step(r.pid, "assemble", "music")) and row["outputs"] and r.whole(row) else None
            if not track or track.length < total:
                raise
            notes.append(f"新的配乐没做成：{str(e).rstrip('。')}。先用了上次那首，想换就开机后再重做一次剪辑")
            return track
    except (ProviderError, registry.MissingInfo, ffmpeg.MediaError) as e:
        notes.append(f"这次没配上音乐：{str(e).rstrip('。')}。片子不受影响，想要的话重做一次剪辑")
        return None


def make(r: Run, brief: Brief, about: str, total: float) -> tuple[Path, tuple[float, float]]:
    """做一首新的。返回文件，和一分钟大概多少拍。"""
    seconds = round(total + SPARE_S)
    video = r.models["video"]
    name = registry.pick(r.cfg.models, "music", r.cfg.env, video if "music" in r.entry("video")["roles"] else None)       # 空跑的时候，配乐也用假的
    talk = "片子里有人说话，配乐要给人声让位：编曲稀疏，不要抢耳的主旋律。" if brief.talks else "片子里没有人说话，配乐是主要的声音，可以有一点好记的旋律。"
    prompt = settings.prompt("music/idea.md", seconds=f"{total:g}", about=about[:1500], style=brief.style, talk=talk, schema=MusicIdea)

    def work():
        idea = r.ask("assemble", prompt, MusicIdea, item="music")
        out = registry.make(name, "music", r.cfg).compose(idea.tags, idea.bpm, idea.key, seconds, r.path("edit/music.mp3"))
        return {"files": {"music": str(out.relative_to(r.dir))}, "idea": idea.model_dump()}

    return made_of(r, r.step("assemble", [prompt, name, r.nonce("assemble")], work, item="music"))


def made_of(r: Run, made: dict) -> tuple[Path, tuple[float, float]]:
    bpm = made["idea"]["bpm"]
    return r.dir / made["files"]["music"], (bpm * 0.96, bpm * 1.04)


def listen(file: Path, about: tuple[float, float]) -> Track:
    """找拍子：先看大概多快，再顺着鼓点一拍一拍跟下去。about：一分钟大概多少拍，最少、最多。"""
    raw = speech.sound(file, RATE)
    if len(raw) < RATE * 3:
        raise ProviderError("做出来的音乐是空的")
    frames = np.lib.stride_tricks.sliding_window_view(np.pad(raw, 512), 1024)[::HOP] * np.hanning(1024)
    sound = np.log1p(100 * np.abs(np.fft.rfft(frames, axis=1)))
    hit = np.maximum(0, np.diff(sound, axis=0, prepend=sound[:1])).mean(axis=1)            # 每一刻冒出多少新声音，鼓点处最高
    hit, rate = (hit - hit.mean()) / (hit.std() + 1e-6), RATE / HOP
    best, period = -1e9, 60 * rate / about[0]
    for bpm in np.arange(*about, 0.1):
        wide = 60 * rate / bpm
        marks = np.arange(int(len(hit) / wide) - 1) * wide
        worth = max(hit[np.round(marks + first).astype(int)].mean() for first in np.arange(0, wide, 1.0)) - 0.6 * abs(np.log2(bpm / np.sqrt(about[0] * about[1])))
        if worth > best:
            best, period = worth, wide
    total, before = hit.copy(), np.full(len(hit), -1)
    near = np.arange(round(-1.6 * period), round(-0.5 * period))
    even = -80 * np.log(-near / period) ** 2                # 离上一拍的间隔越匀越好
    for n in range(-near[0], len(hit)):
        ways = total[n + near] + even
        k = int(ways.argmax())
        total[n], before[n] = hit[n] + ways[k], n + near[k]
    trail = [len(hit) - round(period) + int(total[-round(period):].argmax())]
    while before[trail[-1]] >= 0:
        trail.append(before[trail[-1]])
    beats = np.array(trail[::-1])
    power = np.convolve(raw ** 2, np.ones(round(period * HOP)) / round(period * HOP), "full")[round(period * HOP) - 1:]         # 从这一拍到下一拍，平均多响
    level = 10 * np.log10(power[np.minimum(beats * HOP, len(power) - 1)] + 1e-9)
    return Track(file, beats / rate, float(np.median(np.diff(beats))) / rate, hit[beats], level, len(raw) / RATE)


def begin(t: Track, total: float, cuts: list[int], turns: list[int]) -> float:
    """从第几秒开始用：整截都有声音，切镜头的地方（第几拍）是重拍，想让人眼前一亮的地方（第几拍）音乐正好起来。整首都太短、太空的，当作没做成。"""
    usual, lifts, best, start = np.percentile(t.level, 80), t.lifts(), -1e9, None
    for n, at in enumerate(t.beats):
        heard = t.level[n:n + int((total - 1) / t.beat)]            # 最后一秒本来就要淡出
        if at + total > t.length + 0.05 or not len(heard):
            break
        quiet = np.maximum(0, usual - 9 - heard).mean()
        points, rises = [t.hit[n + c] for c in cuts if n + c < len(t.hit)], [lifts[n + c] for c in turns if n + c < len(lifts)]
        worth = (np.mean(points) if points else 0) + 0.5 * sum(rises) - 2 * quiet
        if quiet <= 3 and worth > best:
            best, start = worth, float(at)
    if start is None:
        raise ProviderError("做出来的音乐太短，或者中间断了")
    return max(0.0, start - 0.02)
