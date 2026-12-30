"""剪辑的最后一道：动态字幕、转场和片尾。用开源的 HyperFrames，把 editor/film.html 这张网页一帧一帧拍成视频。

前面的变速、混音、校色都做好了。这里只管“画面上再加什么”，坏了或者没装，就退回不会动的字幕，片子照样出得来。
"""
import colorsys
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import numpy as np

from app import settings
from app.media import ffmpeg, joins
from app.media.captions import GAP, STYLES, Words, brand_font

EDITOR = settings.ROOT / "editor"
TOOL = EDITOR / "node_modules/hyperframes/bin/hyperframes.mjs"


def missing() -> str | None:
    if not shutil.which("node"):
        return "这台电脑没装 node"
    return None if TOOL.exists() else "剪辑工具没装上。关掉程序，重新双击 启动.command"


def _hex(rgb) -> str:
    return "#" + "".join(f"{round(min(1, max(0, float(c))) * 255):02x}" for c in rgb)


def mood(base: Path, settle: float) -> dict:
    """颜色从片子自己身上取，加上去的东西才像是一起拍的：亮处的颜色给大字和光晕，暗处的给字幕底下的影子。settle：片尾定版从第几秒开始。"""
    v = ffmpeg.read(base, 96, every=6).astype(np.float32) / 255
    light = v @ joins.LIGHT
    level, low = float(np.median(light)), v[:, v.shape[1] * 2 // 3:].mean(axis=(0, 1, 2))
    tail = v[min(len(v) - 1, round(settle * ffmpeg.probe(base).fps / 6)):].reshape(-1, 3)
    top, gap = tail.max(axis=1), np.ptp(tail, axis=1)
    keep = (top > 0.5) & (gap / np.maximum(top, 1e-3) > 0.12)               # 片尾画面里亮的、有颜色的地方
    accent = (0.96, 0.97, 0.98)
    if keep.mean() > 0.02:
        r, g, b = tail[keep].T
        angle = np.arctan2(np.sqrt(3) * (g - b), 2 * r - g - b)
        toward = np.array([(np.cos(angle) * gap[keep]).sum(), (np.sin(angle) * gap[keep]).sum()]) / gap[keep].sum()
        if np.linalg.norm(toward) > 0.6:                                    # 颜色都差不多才用它，花花绿绿的就用白的
            hue = float(np.arctan2(toward[1], toward[0]) / (2 * np.pi) % 1)
            accent = colorsys.hsv_to_rgb(hue, float(np.clip(np.median(gap[keep] / top[keep]), 0.16, 0.36)), 0.96)
    hue, sat, _ = colorsys.rgb_to_hsv(*accent)
    warm = sat > 0.1                                                        # 片子里没什么颜色的，光晕也用白的
    return {"accent": _hex(accent), "deep": ",".join(str(round(255 * float(c) * 0.13)) for c in low), "shade": round(0.34 * min(1.0, max(0.0, (0.62 - level) / 0.3)), 3), "bright": level > 0.6,
            "glow": [_hex(colorsys.hsv_to_rgb(hue, 0.44, 1)), _hex(colorsys.hsv_to_rgb((hue - 0.02) % 1, 0.74, 1))] if warm else ["#ffffff", "#f1f4ff"]}


def _fonts(text: str, folder: Path, package: str) -> str:
    """字体拆成了一百多个小文件，只拿用得上的。用户自己放了字体，就用他的。package：editor/node_modules 里的哪个文件夹。"""
    if mine := brand_font():
        shutil.copy(mine, folder / f"font{mine.suffix}")
        return f'@font-face {{ font-family: "Film"; src: url("font{mine.suffix}"); font-weight: 100 900; }}'
    need, out, home = {ord(c) for c in text}, [], EDITOR / "node_modules" / package
    if not (home / "index.css").exists():
        raise ffmpeg.MediaError(f"字体 {package} 没装上。关掉程序，重新双击 启动.command")
    for rule in re.findall(r"@font-face\s*{.*?}", (home / "index.css").read_text(encoding="utf-8"), re.S):
        ranges = [[int(x, 16) for x in m.split("-")] for m in re.findall(r"U\+([0-9A-Fa-f]+(?:-[0-9A-Fa-f]+)?)", rule)]
        if any(r[0] <= c <= r[-1] for c in need for r in ranges):
            name = re.search(r"url\(\"?\./files/([^)\"]+)\"?\)", rule)[1]
            shutil.copy(home / "files" / name, folder / name)
            out.append(re.sub(r"font-family:[^;]+;", 'font-family: "Film";', rule.replace("./files/", "")))
    return "\n".join(out)


def film(base: Path, out: Path, words: list[Words], look: dict, leak: float | None, fade_s: float, plates: list[Path], font: str, folder: Path) -> Path:
    """base 是剪好的、没有字的片子，声音原样搬过去。look 是 mood() 取的颜色。leak：光晕转场在第几秒。plates 是从头盖到尾的透明图，比如 Logo。"""
    if why := missing():
        raise ffmpeg.MediaError(why)
    info = ffmpeg.probe(base)
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    shutil.copy(base, folder / "base.mp4")
    for n, p in enumerate(plates):
        shutil.copy(p, folder / f"plate-{n}.png")

    def row(r) -> dict:
        style = STYLES[r.role]
        return {"role": r.role, "size": r.size, "space": style.space, "lead": style.lead, "after": round(min(info.width, info.height) * style.after, 1), "units": [[x, round(t, 3)] for x, t in r.units]}

    data = {"width": info.width, "height": info.height, "total": info.duration_s, "look": look, "leak": leak, "fade": fade_s, "gap": GAP, "plates": [f"plate-{n}.png" for n in range(len(plates))],
            "words": [{"kind": w.kind, "from": round(w.start_s, 3), "to": round(w.end_s, 3), "box": [round(v, 1) for v in w.box], "align": w.align, "tall": w.tall, "dark": w.dark, "plain": w.plain, "veil": w.veil, "rows": [row(r) for r in w.rows]} for w in words]}
    page = (EDITOR / "film.html").read_text(encoding="utf-8")
    page = page.replace("/*FONTS*/", _fonts("".join(r.text for w in words for r in w.rows), folder, font)).replace("/*FILM*/ null", json.dumps(data, ensure_ascii=False).replace("</", "<\\/"))
    page = page.replace('data-start="0">', f'data-start="0" data-duration="{info.duration_s:.6f}" data-width="{info.width}" data-height="{info.height}" data-fps="{info.fps:g}">', 1)
    page = page.replace('data-track-index="0">', f'data-track-index="0" data-duration="{info.duration_s:.6f}">', 1)
    (folder / "index.html").write_text(page, encoding="utf-8")
    silent = folder / "silent.mp4"
    keep = {k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "USER", "TMPDIR", "LANG")}         # 密钥不给它
    try:
        got = subprocess.run(["node", TOOL, "render", "-o", silent, "--fps", f"{info.fps:g}", "--crf", "16", "--video-frame-format", "png", "--quiet"], cwd=folder, capture_output=True,
                             text=True, timeout=900, env=keep | {"HYPERFRAMES_NO_TELEMETRY": "1", "DO_NOT_TRACK": "1", "HYPERFRAMES_NO_UPDATE_CHECK": "1", "CI": "1"})
    except subprocess.TimeoutExpired as e:
        raise ffmpeg.MediaError("剪辑工具 15 分钟还没做完") from e
    if got.returncode or not silent.exists():
        raise ffmpeg.MediaError(f"剪辑工具出错了：{(got.stderr or got.stdout).strip()[-800:]}")
    made = ffmpeg.probe(silent)
    if (made.width, made.height) != (info.width, info.height) or abs(made.duration_s - info.duration_s) > 0.1:
        raise ffmpeg.MediaError(f"剪辑工具做出来的大小或时长不对：{made.width}×{made.height}，{made.duration_s:.2f} 秒")
    part = out.with_name(f".{out.stem}.part.mp4")
    ffmpeg.run(["-i", silent, "-i", base, "-map", "0:v:0", "-map", "1:a:0", "-c", "copy", "-movflags", "+faststart", part])
    part.replace(out)
    for x in (silent, folder / "base.mp4"):                     # 大文件用完就扔，网页留着，方便查问题
        x.unlink()
    return out
