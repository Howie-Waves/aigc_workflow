"""调用 FFmpeg 的小工具。切的时候都先换算成第几帧，不会差一帧。"""
import json
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

DRAFT = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "14", "-pix_fmt", "yuv420p"]      # 中间文件，画质留足
FINAL = ["-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p"]
CLEAN = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "4", "-pix_fmt", "yuv420p"]       # 后面还要再压一次的：几乎不压。不然平整的灰底每压一次就偏一点色
EXACT = "accurate_rnd+full_chroma_int+full_chroma_inp"                                      # 颜色换算不许取整偷懒，原因同上
SOUND = ["-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2"]
SILENCE = ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo"]


class MediaError(RuntimeError):
    """视频文件处理不了。"""


@dataclass(frozen=True)
class Info:
    width: int
    height: int
    fps: float
    duration_s: float
    has_audio: bool


def _call(tool: str, args: list) -> bytes:
    try:
        p = subprocess.run([tool, *map(str, args)], capture_output=True)
    except FileNotFoundError as e:
        raise MediaError("这台电脑没装 FFmpeg。在终端运行 brew install ffmpeg，装好再重试") from e
    if p.returncode:
        raise MediaError(f"FFmpeg 处理失败：{p.stderr.decode(errors='replace').strip()[-800:]}")
    return p.stdout


def run(args: list) -> None:
    _call("ffmpeg", ["-hide_banner", "-loglevel", "error", "-nostdin", "-y", *args])


def probe(path: Path) -> Info:
    data = json.loads(_call("ffprobe", ["-v", "error", "-show_streams", "-show_format", "-of", "json", path]))
    video = next((s for s in data["streams"] if s["codec_type"] == "video"), None)
    if video is None:
        raise MediaError(f"{path.name} 里没有画面")
    w, h = int(video["width"]), int(video["height"])
    turned = next((abs(int(x["rotation"])) for x in video.get("side_data_list", []) if "rotation" in x), 0)
    if turned in (90, 270):                     # 手机竖拍的视频，存的是横的加一个旋转标记
        w, h = h, w
    rates = [r for r in (video.get("avg_frame_rate"), video.get("r_frame_rate")) if r and not r.startswith("0/") and not r.endswith("/0")]
    a, b = (rates or ["24/1"])[0].split("/")
    seconds = float(video.get("duration") or data["format"].get("duration") or 0)
    return Info(w, h, int(a) / int(b), seconds, any(s["codec_type"] == "audio" for s in data["streams"]))


def probe_sound(path: Path) -> bool:
    """有没有声音。只有声音、没有画面的文件也能看。"""
    return bool(_call("ffprobe", ["-v", "error", "-select_streams", "a:0", "-show_entries", "stream=index", "-of", "csv=p=0", path]).strip())


def loudness(path: Path) -> float | None:
    """整段声音有多响，单位 LUFS。没有声音就是 None。"""
    text = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-vn", "-af", "ebur128=framelog=quiet", "-f", "null", "-"], capture_output=True, text=True).stderr
    found = re.findall(r"I:\s+(-?[\d.]+) LUFS", text)
    return float(found[-1]) if found else None


def seek(frame: int, fps: float) -> str:
    """往前让四分之一帧，正好从这一帧开始，不会因为小数误差多一帧或少一帧。"""
    return f"{max(0.0, (frame - 0.25) / fps):.6f}"


def cut(src: Path, out: Path, start_s: float, end_s: float, fps: float | None = None, size: tuple[int, int] | None = None,
        pad: bool = False) -> Path:
    """截一段，画面和声音一起。没有声音就补静音。pad：原片不够长时，停在最后一帧补满。补多少都写死，没完没了地补，ffmpeg 偶尔会停不下来。"""
    info = probe(src)
    rate = fps or info.fps
    first, count = round(start_s * info.fps), max(1, round((end_s - start_s) * rate))
    video = [f"fps={rate}:start_time=0", "setpts=PTS-STARTPTS"]
    if size:
        video.append(f"scale={size[0]}:{size[1]}:force_original_aspect_ratio=increase:flags=lanczos,crop={size[0]}:{size[1]},setsar=1")
    if pad:
        video.append(f"tpad=stop={count}:stop_mode=clone")
    out.parent.mkdir(parents=True, exist_ok=True)
    seconds = f"{count / rate:.6f}"
    run(["-ss", seek(first, info.fps), "-i", src, *([] if info.has_audio else SILENCE),
         "-map", "0:v:0", "-map", "0:a:0" if info.has_audio else "1:a:0",
         "-vf", ",".join(video), "-af", f"apad=whole_dur={seconds}", "-frames:v", count, "-t", seconds, *DRAFT, *SOUND, out])
    return out


def lighter(src: Path, out: Path, side: int, seconds: tuple[float, float], rate: str) -> Path:
    """压小一点再传给别人：最短边不超过 side，码率不超过 rate。seconds：最短、最长几秒，太短的在开头停住第一帧补够，太长的去掉结尾。"""
    info = probe(src)
    k, wait = min(1.0, side / min(info.width, info.height)), max(0.0, seconds[0] - info.duration_s)
    size = "x".join(str(round(x * k / 2) * 2) for x in (info.width, info.height))
    run(["-i", src, *([] if info.has_audio else SILENCE), "-map", "0:v:0", "-map", "0:a:0" if info.has_audio else "1:a:0",
         "-vf", f"scale={size}:flags=lanczos,setsar=1,tpad=start_duration={wait:.3f}:start_mode=clone", "-af", f"adelay={wait * 1000:.0f}:all=1", "-t", f"{min(info.duration_s + wait, seconds[1] - 0.05):.3f}",
         "-c:v", "libx264", "-preset", "medium", "-crf", "18", "-maxrate", rate, "-bufsize", rate, "-pix_fmt", "yuv420p", *SOUND, "-movflags", "+faststart", out])
    return out


def frame(src: Path, at_s: float, out: Path) -> Path:
    """截一张图。时间超过结尾就给最后一帧。"""
    info = probe(src)
    last = max(0, round(info.duration_s * info.fps) - 1)
    out.parent.mkdir(parents=True, exist_ok=True)
    run(["-ss", seek(min(round(at_s * info.fps), last), info.fps), "-i", src, "-frames:v", 1, out])
    if not out.exists():
        raise MediaError(f"{src.name} 的第 {at_s:g} 秒截不出图")
    return out


def matrix_of(src: Path) -> str:
    """画面用的哪一套颜色换算。解码和编码都交给 FFmpeg，照原片的标记来；OpenCV 不认这个标记，读出来会偏色。"""
    marked = _call("ffprobe", ["-v", "error", "-select_streams", "v:0", "-show_entries", "stream=color_space", "-of", "csv=p=0", src]).decode()
    return "bt709" if "bt709" in marked else "bt601"


def press(src: Path, out: Path, how: np.ndarray, knee: float) -> Path:
    """逐帧压高光：比 knee 亮的部分，超出多少乘以 how。别的颜色和声音不动。"""
    info, side = probe(src), out.with_suffix(".part.mp4")
    matrix = matrix_of(src)
    tags = ["-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709"] if matrix == "bt709" else []
    quiet, raw = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y"], ["-f", "rawvideo", "-pix_fmt", "rgb24"]
    back = subprocess.Popen([*quiet, "-i", str(src), "-map", "0:v:0", "-vf", f"scale=in_color_matrix={matrix}:flags={EXACT}", "-fps_mode", "passthrough", *raw, "-"], stdout=subprocess.PIPE)
    fwd = subprocess.Popen([*quiet[:4], "-y", *raw, "-s", f"{info.width}x{info.height}", "-r", str(info.fps), "-i", "-",
                            "-vf", f"scale=out_color_matrix={matrix}:out_range=tv:flags={EXACT}", *CLEAN, *tags, str(side)], stdin=subprocess.PIPE)
    try:
        for k in how:
            data = back.stdout.read(info.width * info.height * 3)
            if len(data) < info.width * info.height * 3:
                break
            if k < 0.995:
                f = np.frombuffer(data, np.uint8).reshape(info.height, info.width, 3).astype(np.float32)
                y = f @ np.array([0.299, 0.587, 0.114], np.float32)
                data = np.clip(f * np.where(y > knee, (knee + (y - knee) * k) / np.maximum(y, 1), 1)[..., None] + 0.5, 0, 255).astype(np.uint8).tobytes()
            fwd.stdin.write(data)
    finally:
        back.stdout.close()
        fwd.stdin.close()
        codes = back.wait(), fwd.wait()
    if codes[1]:
        raise MediaError(f"{src.name} 压高光失败")
    run(["-i", side, "-i", src, "-map", "0:v", "-map", "1:a?", "-c", "copy", out])
    side.unlink()
    return out


def read(src: Path, width: int = 160, every: int = 1) -> np.ndarray:
    """把整段读成小图（帧数, 高, 宽, RGB），算运动和颜色用。every：每几帧留一帧。"""
    cap, out = cv2.VideoCapture(str(src)), []
    try:
        while True:
            ok, img = cap.read()
            if not ok:
                break
            img = cv2.resize(img, (width, max(2, round(img.shape[0] * width / img.shape[1]))), interpolation=cv2.INTER_AREA)
            out.append(img[:, :, ::-1])
            for _ in range(every - 1):
                cap.grab()
    finally:
        cap.release()
    if not out:
        raise MediaError(f"{src.name} 打不开")
    return np.stack(out)
