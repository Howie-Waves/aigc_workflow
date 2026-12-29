"""配乐：先想好要什么感觉，做一首比片子长一点的，再挑出最合拍的一截。做不成就不配，片子照样出。"""
from pathlib import Path

import numpy as np

from app import settings
from app.media import ffmpeg
from app.pipelines.run import Run
from app.providers import registry
from app.providers.common import ProviderError
from app.schemas import Brief, MusicIdea

SPARE_S = 25              # 多做几秒，才有得挑。它常常会提前收尾，后面是空的
RATE, HOP = 22050, 256


def score(r: Run, brief: Brief, about: str | None, total: float, cuts: list[float], notes: list[str]) -> Path | None:
    """返回配好、响度也调好的一截音乐。不要配乐，或者没做成，就返回 None。"""
    if not r.edit["bgm"]:
        return None
    try:
        track = make(r, brief, about or "", total) if r.edit["bgm"] == "auto" else settings.ROOT / r.edit["bgm"]
        return fit(track, r.path("edit/music.wav"), total, cuts, r.edit["bgm_loud_talk"] if brief.talks else r.edit["bgm_loud"])
    except (ProviderError, registry.MissingInfo, ffmpeg.MediaError) as e:
        notes.append(f"这次没配上音乐：{e}。片子不受影响，想要的话重做一次剪辑")
        return None


def make(r: Run, brief: Brief, about: str, total: float) -> Path:
    seconds = round(total + SPARE_S)
    video = r.models["video"]
    name = registry.pick(r.cfg.models, "music", r.cfg.env, video if "music" in r.entry("video")["roles"] else None)       # 空跑的时候，配乐也用假的
    talk = "片子里有人说话，配乐要给人声让位：编曲稀疏，不要抢耳的主旋律。" if brief.talks else "片子里没有人说话，配乐是主要的声音，可以有一点好记的旋律。"
    prompt = settings.prompt("music/idea.md", seconds=f"{total:g}", about=about[:1500], style=brief.style, talk=talk, schema=MusicIdea)

    def work():
        idea = r.ask("assemble", prompt, MusicIdea, item="music")
        out = registry.make(name, "music", r.cfg).compose(idea.tags, idea.bpm, idea.key, seconds, r.path("edit/music.mp3"))
        return {"files": {"music": str(out.relative_to(r.dir))}, "idea": idea.model_dump()}

    return r.dir / r.step("assemble", [prompt, name, r.nonce("assemble")], work, item="music")["files"]["music"]


def fit(track: Path, out: Path, total: float, cuts: list[float], loud: float) -> Path:
    """挑从第几秒开始用：从头到尾都要有声音，切镜头的地方正好有鼓点或重音。整首都太短、太空的，当作没做成。"""
    raw = np.frombuffer(ffmpeg._call("ffmpeg", ["-v", "error", "-i", track, "-ac", 1, "-ar", RATE, "-f", "f32le", "-"]), np.float32)
    length = len(raw) / RATE
    start = 0.0
    if length > total + 0.5:
        frames = np.lib.stride_tricks.sliding_window_view(raw, 1024)[::HOP] * np.hanning(1024)
        sound = np.log1p(100 * np.abs(np.fft.rfft(frames, axis=1)))
        hit = np.maximum(0, np.diff(sound, axis=0)).mean(axis=1)                          # 每一刻冒出多少新声音，鼓点处最高
        hit = np.convolve(hit / (hit.std() + 1e-6), np.ones(3) / 3, "same")               # 差十几毫秒听不出来，不用卡那么死
        loudness = 20 * np.log10(np.sqrt(np.convolve(raw ** 2, np.ones(RATE // 2) / (RATE // 2), "same")[::RATE // 4]) + 1e-6)     # 每四分之一秒看一眼有多响
        usual = np.percentile(loudness, 80)
        rate, best = RATE / HOP, -1e9
        for at in np.arange(0, length - total - 0.3, 1 / rate):
            heard = loudness[int(at * 4):int((at + total - 1) * 4)]                       # 最后一秒本来就要淡出
            quiet = np.maximum(0, usual - 9 - heard).mean()
            points = [hit[min(len(hit) - 1, round((at + c) * rate))] for c in cuts]
            worth = (np.mean(points) if points else 0) - quiet * 2
            if worth > best:
                start, best, empty = float(at), worth, quiet
        if empty > 3:
            raise ProviderError("做出来的音乐中间断了")
    now = ffmpeg.loudness(track)
    ffmpeg.run(["-ss", f"{start:.4f}", "-t", f"{total:.4f}", "-i", track, "-af", f"volume={loud - now if now is not None else 0:.2f}dB", "-ar", 48000, "-ac", 2, out])
    return out
