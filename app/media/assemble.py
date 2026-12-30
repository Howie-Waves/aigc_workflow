"""按时间线合成：叠画面、接声音、压字幕。create 和 swap 共用。"""
from dataclasses import dataclass, field, replace
from pathlib import Path

from app.media import ffmpeg

RATE = 48000


@dataclass
class Piece:
    """时间线上的一截。"""
    file: Path
    start_s: float                              # 放在成片的第几秒
    use_from: float
    use_to: float
    blend_s: float = 0                          # 开头用几秒淡化过去，这几秒取自 use_from 之前
    gain: tuple[float, float, float] = (1.0, 1.0, 1.0)

    @property
    def end_s(self) -> float:
        return self.start_s + self.use_to - self.use_from


@dataclass
class Overlay:
    """跟画面一样大的透明图：字幕、价格、标注。"""
    image: Path
    start_s: float
    end_s: float


@dataclass
class Sound:
    clip_volume: float = 1.0
    loudest: float | None = None                # 一段最响到多少 LUFS，超过的压下来。有人说话的片子常常太响，段和段之间也不一样响
    overlap_s: float = 0.25                     # 硬切时声音比画面早进、晚走多少
    bgm: Path | None = None


@dataclass
class _Graph:
    """攒输入文件和滤镜，最后一次交给 FFmpeg。"""
    inputs: list = field(default_factory=list)
    chains: list[str] = field(default_factory=list)
    count: int = 0

    def add(self, *args) -> int:
        self.inputs += args
        self.count += 1
        return self.count - 1


def compose(out: Path, size: tuple[int, int], fps: float, total_s: float, pieces: list[Piece], overlays: list[Overlay] = [],
            base: Path | None = None, sound: Sound = Sound(), quality: list[str] | None = None) -> Path:
    """base：垫在最下面的原片，画面和声音都用它的，pieces 只盖住要换的地方。没有 base 就从空白开始排。quality：后面还要再压一次的，用 ffmpeg.CLEAN。"""
    w, h = size
    g = _Graph()
    pieces = [replace(p, blend_s=round(p.blend_s * fps) / fps) for p in pieces]       # 淡化也凑到整帧。不然接口上那一帧还没淡满，前一截已经收了，会暗一下
    if base:
        g.add("-i", base)
    else:
        g.add("-f", "lavfi", "-i", f"color=black:s={w}x{h}:r={fps}:d={total_s + 1 / fps:.6f}")
    last = "0:v"
    if base and (ffmpeg.probe(base).width, ffmpeg.probe(base).height) != size:
        g.chains.append(f"[0:v]scale={w}:{h}:flags=lanczos,setsar=1[base]")
        last = "base"
    color = "" if base else ":out_color_matrix=bt709"
    for n, p in enumerate(pieces):
        info = ffmpeg.probe(p.file)
        first = round((p.use_from - p.blend_s) * info.fps)
        i = g.add("-ss", ffmpeg.seek(first, info.fps), "-t", f"{p.use_to - p.use_from + p.blend_s + 2 / info.fps:.6f}", "-i", p.file)
        chain = [f"[{i}:v]fps={fps}"]
        if any(abs(x - 1) > 0.01 for x in p.gain):
            chain.append(f"scale=flags={ffmpeg.EXACT}," + "format=gbrp,colorchannelmixer=rr={}:gg={}:bb={}".format(*p.gain))
        chain.append(f"scale={w}:{h}:force_original_aspect_ratio=increase:flags=lanczos+{ffmpeg.EXACT}{color},crop={w}:{h},setsar=1,format=yuva420p")
        if p.blend_s:
            chain.append(f"setpts=PTS-STARTPTS,fade=t=in:st=0:d={p.blend_s:.6f}:alpha=1")
        # 接缝先凑到整帧，不然前一截已经收了、后一截还没到，中间会漏出一帧黑的。
        # 再往前让四分之一帧，保证合成时取到的正好是对应的那一帧。时间刻度要先调细，不然这四分之一帧会被抹掉
        begin = round(p.start_s * fps) / fps
        chain.append(f"settb=AVTB,setpts=PTS-STARTPTS+{begin - p.blend_s - 0.25 / fps:.6f}/TB[v{n}]")
        g.chains.append(",".join(chain))
        a, b = begin - p.blend_s - 0.5 / fps, p.end_s - 0.5 / fps
        g.chains.append(f"[{last}][v{n}]overlay=eof_action=repeat:enable='gte(t,{a:.6f})*lt(t,{b:.6f})'[o{n}]")
        last = f"o{n}"
    for n, x in enumerate(overlays):
        seconds = max(0.4, x.end_s - x.start_s)
        i = g.add("-loop", 1, "-framerate", fps, "-t", f"{seconds:.6f}", "-i", x.image)
        g.chains.append(f"[{i}:v]scale={w}:{h}{color},format=yuva420p,fade=t=in:st=0:d=0.15:alpha=1,fade=t=out:st={seconds - 0.15:.6f}:d=0.15:alpha=1,"
                        f"settb=AVTB,setpts=PTS-STARTPTS+{x.start_s:.6f}/TB[t{n}]")
        g.chains.append(f"[{last}][t{n}]overlay=eof_action=pass:enable='between(t,{x.start_s:.6f},{x.start_s + seconds:.6f})'[s{n}]")
        last = f"s{n}"
    g.chains.append(f"[{last}]format=yuv420p[video]")
    if base:
        voice = "0:a:0"
    else:
        _mix(g, pieces, total_s, sound)
        voice = "[sound]"
    out.parent.mkdir(parents=True, exist_ok=True)
    part = out.with_name(f".{out.stem}.part.mp4")
    tags = [] if base else ["-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709"]
    ffmpeg.run([*g.inputs, "-filter_complex", ";".join(g.chains), "-map", "[video]", "-map", voice, "-frames:v", round(total_s * fps),
                "-t", f"{total_s:.6f}", *(quality or ffmpeg.FINAL), *tags, *ffmpeg.SOUND, "-movflags", "+faststart", part])
    part.replace(out)
    return out


def _mix(g: _Graph, pieces: list[Piece], total_s: float, sound: Sound) -> None:
    """每段自带的声音：硬切处早进晚走，交叉着过去；接着拍的地方跟画面一起淡化。再垫上背景音乐。"""
    names = []
    for n, p in enumerate(pieces):
        info = ffmpeg.probe(p.file)
        if not info.has_audio:
            continue
        after = pieces[n + 1] if n + 1 < len(pieces) else None
        before = p.blend_s or (min(sound.overlap_s, p.use_from) if n else 0.0)
        beyond = 0.0 if after is None or after.blend_s else max(0.0, min(sound.overlap_s, info.duration_s - p.use_to))
        fade_in = p.blend_s or max(0.03, before * 2)
        fade_out = after.blend_s if after and after.blend_s else max(0.03, beyond * 2) if after else 0.25
        length = before + p.use_to - p.use_from + beyond
        fade_in, fade_out = min(fade_in, length / 2), min(fade_out, length / 2)
        i = g.add("-ss", f"{max(0.0, p.use_from - before):.6f}", "-t", f"{length:.6f}", "-i", p.file)
        curve = "tri" if p.blend_s else "qsin"
        volume = sound.clip_volume
        if sound.loudest is not None and (loud := ffmpeg.loudness(p.file)) is not None and loud > sound.loudest:
            volume *= 10 ** ((sound.loudest - loud) / 20)
        g.chains.append(f"[{i}:a:0]aresample={RATE},aformat=sample_fmts=fltp:channel_layouts=stereo,asetpts=PTS-STARTPTS,"
                        f"afade=t=in:d={fade_in:.6f}:curve={curve},afade=t=out:st={length - fade_out:.6f}:d={fade_out:.6f}:curve={'tri' if after and after.blend_s else 'qsin'},"
                        f"volume={volume:.4f},adelay={round(max(0.0, p.start_s - before) * RATE)}S:all=1[a{n}]")
        names.append(f"[a{n}]")
    if sound.bgm:
        i = g.add("-stream_loop", -1, "-t", f"{total_s:.6f}", "-i", sound.bgm)
        g.chains.append(f"[{i}:a:0]aresample={RATE},aformat=sample_fmts=fltp:channel_layouts=stereo,afade=t=in:d=0.3,afade=t=out:st={max(0.0, total_s - 1.5):.6f}:d=1.5[bgm]")
        names.append("[bgm]")
    if not names:
        i = g.add("-f", "lavfi", "-i", f"anullsrc=r={RATE}:cl=stereo")
        names.append(f"[{i}:a:0]")
    g.chains.append(f"{''.join(names)}amix=inputs={len(names)}:normalize=0:duration=longest,alimiter=limit=0.95:level=0,apad=whole_dur={total_s:.6f},atrim=0:{total_s:.6f}[sound]")


def out_size(ratio: str, short_side: int) -> tuple[int, int]:
    a, b = map(int, ratio.split(":"))
    long_side = round(short_side * max(a, b) / min(a, b) / 2) * 2
    return (long_side, short_side) if a >= b else (short_side, long_side)
