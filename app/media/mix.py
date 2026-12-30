"""混音：话放到排好的地方，配乐有话时让开、没话时抬起来，再加几下很轻的音效，最后把整条片子调到一样响。"""
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from app import settings
from app.media import ffmpeg, speech

RATE = 48000
FX = settings.ROOT / "editor/node_modules/hyperframes/dist/skills/media-use/audio/assets/sfx"       # 剪辑工具自带的音效，可以商用，不用署名
Span = tuple[float, float]


@dataclass
class Voice:
    """一截说话声：用素材的第几秒到第几秒，放在成片的第几秒。said：里面真正在说话的几截，也按素材的时间写。"""
    file: Path
    start: float
    end: float
    at: float
    said: list[Span]


@dataclass
class Bed:
    """片段自己的声音，跟着画面一样快慢。hush：素材里哪几截是说话，那几截另外放，这里要空出来。"""
    file: Path
    at: float                                   # 从成片的第几秒开始
    path: np.ndarray                            # 每一帧放素材的第几秒
    hush: list[Span] = field(default_factory=list)


@dataclass
class Hit:
    """一下音效：最响的那一刻落在成片的第几秒。kind 对应 config/app.yaml 里的 edit.fx。"""
    kind: str
    at: float


def _db(x: float) -> float:
    return 10 ** (x / 20)


def _rms(x: np.ndarray) -> float:
    return 20 * float(np.log10(np.sqrt(np.mean(x ** 2)) + 1e-9)) if len(x) else -180.0


def _fade(x: np.ndarray, begin: float, end: float, soft: float = 1.0) -> np.ndarray:
    """两头慢慢进、慢慢出，不会“啪”一下。soft 越大，出得越轻柔。"""
    x, a, b = x.copy(), min(len(x), round(begin * RATE)), min(len(x), round(end * RATE))
    x[:a] *= np.linspace(0, 1, a)[:, None]
    x[len(x) - b:] *= (np.linspace(1, 0, b) if soft == 1 else np.cos(np.linspace(0, np.pi / 2, b)) ** soft)[:, None]
    return x


def _put(track: np.ndarray, x: np.ndarray, at: float) -> None:
    n = round(at * RATE)
    x, n = (x[-n:], 0) if n < 0 else (x, n)
    x = x[:max(0, len(track) - n)]
    track[n:n + len(x)] += x


def _air(rise: float, fall: float, low: float, high: float) -> np.ndarray:
    """一阵风：rise 秒里越来越响、越来越亮，fall 秒里散掉。low、high 是最闷和最亮时的音高。"""
    n, size, hop = round((rise + fall) * RATE), 2048, 512
    both, side = np.random.default_rng(7).standard_normal((2, n + size, 1)).astype(np.float32)
    noise, out = np.hstack([both + 0.6 * side, both - 0.6 * side]), np.zeros((n + size, 2), np.float32)
    window, hz = np.hanning(size)[:, None], np.fft.rfftfreq(size, 1 / RATE) + 1
    for a in range(0, n + 1, hop):
        t = a / RATE - rise
        x = t / (rise if t < 0 else fall)
        swell = np.cos(np.pi / 2 * min(1.0, abs(x))) ** 2
        middle = low * (high / low) ** swell
        tone = np.exp(-0.5 * (np.log2(hz / middle) / 0.8) ** 2) * np.sqrt(middle / hz) * swell ** 1.5
        pan = np.array([1 - 0.3 * x, 1 + 0.3 * x])                                  # 从左边到右边
        out[a:a + size] += np.fft.irfft(np.fft.rfft(noise[a:a + size] * window, axis=0) * tone[:, None] * pan, axis=0) * window
    return out[size // 2:size // 2 + n]


def _thump(hz: float, fall: float) -> np.ndarray:
    """闷闷的一声：hz 是多低的音，fall 秒里消掉大半。带一点高一些的音，手机喇叭也听得到。"""
    t = np.arange(round(6 * fall * RATE)) / RATE
    turn = 2 * np.pi * np.cumsum(hz * (1 + 1.2 * np.exp(-t / 0.03))) / RATE
    x = (np.sin(turn) * np.exp(-t / fall) + 0.3 * np.sin(3 * turn) * np.exp(-t / fall * 3)) * (1 - np.exp(-t / 0.004))
    return np.repeat(x[:, None], 2, axis=1).astype(np.float32)


def _effect(fx: dict) -> tuple[np.ndarray, float]:
    """一下音效，和它最响的是第几秒。最响的那 0.05 秒正好是 fx["loud"] 分贝。"""
    if "air" in fx:
        x, peak = _air(*fx["air"]), fx["air"][0]
    elif "thump" in fx:
        x, peak = _thump(*fx["thump"]), 0.0
    else:
        x, peak = speech.sound(FX / f"{fx['file']}.mp3", RATE, 2), fx["peak_s"]
    step = RATE // 20
    top = max((_rms(x[k:k + step]) for k in range(0, len(x), step)), default=0.0)
    return _fade(x, 0.0, 0.05) * _db(fx["loud"] - top), peak


def _follow(x: np.ndarray, b: Bed, fps: float, over: float) -> np.ndarray:
    """让声音跟画面一样快慢。两头各多给 over 秒，好跟前后的声音叠着过。走得太快的地方收小，不然会尖叫。"""
    x = x.copy()
    for start, end in b.hush:
        x[max(0, round((start - 0.1) * RATE)):round((end + 0.2) * RATE)] = 0
    length = (len(b.path) - 1) / fps
    now = np.arange(round(-over * RATE), round((length + over) * RATE)) / RATE
    frames = np.arange(len(b.path)) / fps
    spot = np.interp(now, frames, b.path) + np.minimum(now, 0) + np.maximum(now - length, 0)
    quiet = np.interp(now, frames[:-1], np.minimum(1.0, 1.4 / np.maximum(1e-3, np.diff(b.path) * fps)) ** 2)
    outside = (spot < 0) | (spot * RATE > len(x) - 2)
    spot = np.clip(spot * RATE, 0, len(x) - 2)
    low = spot.astype(np.int64)
    part = (spot - low).astype(np.float32)[:, None]
    return (x[low] * (1 - part) + x[low + 1] * part) * np.where(outside, 0, quiet).astype(np.float32)[:, None]


def mix(out: Path, total: float, fps: float, voices: list[Voice], beds: list[Bed], music: tuple[Path, float] | None, hits: list[Hit], edit: dict) -> Path:
    """music：哪首、从第几秒开始用。edit 是 config/app.yaml 里的那一节，几样声音各多响都在里面。"""
    count, seen = round(total * RATE), {p: speech.sound(p, RATE, 2) for p in {*(v.file for v in voices), *(b.file for b in beds)}}
    track, own, busy = np.zeros((count, 2), np.float32), np.zeros((count, 2), np.float32), np.zeros(count, bool)
    for file in dict.fromkeys(v.file for v in voices):              # 几段素材说话不一样响，各自调到同样响
        mine, x = [v for v in voices if v.file == file], seen[file]
        lift = _db(edit["voice_loud"] - _rms(np.concatenate([x[round(a * RATE):round(b * RATE)] for v in mine for a, b in v.said] or [x])))
        for v in mine:
            early = min(0.03, v.start)
            _put(track, _fade(x[round((v.start - early) * RATE):round((v.end + 0.08) * RATE)], 0.012, 0.04) * lift, v.at - early)
            for a, b in v.said:
                busy[max(0, round((v.at + a - v.start) * RATE)):max(0, round((v.at + b - v.start) * RATE))] = True
    over = edit["sound_overlap_s"]              # 切镜头的地方，声音比画面早一点进、晚一点走，听起来不断
    for n, b in enumerate(beds):
        if len(seen[b.file]) > 2:
            _put(own, _fade(_follow(seen[b.file], b, fps, over), 2 * over if n else over + 0.03, 2 * over), b.at - over)
    track += own * (edit["clip_sfx_volume"] if music else 1.0)
    if music:
        x = speech.sound(music[0], RATE, 2)[round(music[1] * RATE):][:count]
        x = np.pad(x, ((0, count - len(x)), (0, 0)))
        near = np.convolve(np.pad(busy[::RATE // 100].astype(np.float32), (12, 14)), np.ones(27), "valid") > 0.5          # 开口前 0.14 秒就让开，说完再等 0.12 秒
        level, now = np.ones(len(near)), 1.0
        for i, talking in enumerate(near):
            goal = _db(-edit["duck"]) if talking else 1.0
            now += (goal - now) * (0.16 if goal < now else 0.035)                      # 让得快，回来得慢
            level[i] = now
        loud = _db((edit["bgm_loud_talk"] if busy.any() else edit["bgm_loud"]) - _rms(x[np.abs(x).max(axis=1) > 0.003]))
        track += _fade(x * loud * np.interp(np.arange(count), np.arange(len(level)) * (RATE // 100), level).astype(np.float32)[:, None], 0.05, min(1.6, total / 4), 1.5)
    for h in hits:
        if (fx := (edit["fx"] or {}).get(h.kind)) and ("file" not in fx or (FX / f"{fx['file']}.mp3").exists()):
            x, peak = _effect(fx)
            _put(track, x, h.at - peak)
    raw = out.with_suffix(".raw.wav")
    _write(track, raw)
    now = ffmpeg.loudness(raw)
    lift = min(15.0, edit["loudest"] - now) if now is not None and now > -60 else 0.0
    ffmpeg.run(["-i", raw, "-af", f"volume={lift:.2f}dB,alimiter=limit=0.7:attack=4:release=60:level=disabled", "-ar", RATE, "-c:a", "pcm_s16le", out])
    raw.unlink()
    return out


def _write(x: np.ndarray, out: Path) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    got = subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "f32le", "-ar", str(RATE), "-ac", "2", "-i", "-", "-c:a", "pcm_f32le", str(out)], input=x.astype(np.float32).tobytes(), capture_output=True)
    if got.returncode:
        raise ffmpeg.MediaError(f"声音写不出来：{got.stderr.decode(errors='replace').strip()[-300:]}")
