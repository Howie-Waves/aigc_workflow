"""剪辑的最后一道：动态字幕和转场。用开源的 HyperFrames，把 editor/film.html 这张网页一帧一帧拍成视频。

前面的切镜头、校色、混音还是 FFmpeg 做。这里只管“画面上再加什么”，坏了或者没装，就退回普通字幕，片子照样出得来。
"""
import json
import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from app import settings
from app.media import ffmpeg, joins
from app.media.captions import RULED, Words, brand_font

EDITOR = settings.ROOT / "editor"
TOOL = EDITOR / "node_modules/hyperframes/bin/hyperframes.mjs"
FONT = EDITOR / "node_modules/@fontsource-variable/noto-sans-sc"       # 思源黑体，可以免费商用
ALONE_S = 1.2             # 两个切口隔得比这还近，就不加转场，不然晃眼


@dataclass
class Cut:
    """一处硬切。kind：whip 顺着镜头的方向甩过去，push 推近，light 柔光一闪。way：画面往右动是 1，往左是 -1。"""
    at: float
    kind: str
    way: int = 1


def missing() -> str | None:
    if not shutil.which("node"):
        return "这台电脑没装 node"
    return None if TOOL.exists() else f"剪辑工具没装上。关掉程序，重新双击 {settings.STARTER}"


def cuts_for(base: Path, marks: list[float], total: float) -> list[Cut]:
    """每处硬切用哪种转场。镜头本来就在横着走的，顺势甩过去；没怎么动的，推近；最后一处用柔光，把定版托出来。"""
    marks = [m for m in marks if 0.5 < m < total - 0.5]
    marks = [m for n, m in enumerate(marks) if all(abs(m - x) >= ALONE_S for x in marks[:n] + marks[n + 1:])]
    if not marks:
        return []
    seen, fps, out = ffmpeg.read(base), ffmpeg.probe(base).fps, []
    for n, m in enumerate(marks):
        end = round(m * fps)
        aside = float(joins.motion(seen[max(0, end - 9):end])[:-1, 0].mean())           # 切之前，画面往哪边走、走多快
        kind = "light" if n and n == len(marks) - 1 else "whip" if abs(aside) > 0.12 else "push"
        out.append(Cut(m, kind, 1 if aside > 0 else -1))
    return out


def _fonts(text: str, folder: Path) -> str:
    """字体拆成了一百多个小文件，只拿用得上的。用户自己放了字体，就用他的。"""
    if mine := brand_font():
        shutil.copy(mine, folder / f"font{mine.suffix}")
        return f'@font-face {{ font-family: "Film"; src: url("font{mine.suffix}"); font-weight: 100 900; }}'
    need, out = {ord(c) for c in text}, []
    for rule in re.findall(r"@font-face\s*{.*?}", (FONT / "index.css").read_text(encoding="utf-8"), re.S):
        ranges = [[int(x, 16) for x in m.split("-")] for m in re.findall(r"U\+([0-9A-Fa-f]+(?:-[0-9A-Fa-f]+)?)", rule)]
        if any(r[0] <= c <= r[-1] for c in need for r in ranges):
            name = re.search(r"url\(\"?\./files/([^)\"]+)\"?\)", rule)[1]
            shutil.copy(FONT / "files" / name, folder / name)
            out.append(re.sub(r"font-family:[^;]+;", 'font-family: "Film";', rule.replace("./files/", "")))
    return "\n".join(out)


def film(base: Path, out: Path, words: list[Words], cuts: list[Cut], plates: list[Path], folder: Path) -> Path:
    """base 是剪好的、没有字的片子。声音原样搬过去。plates 是从头盖到尾的透明图，比如 Logo。"""
    if why := missing():
        raise ffmpeg.MediaError(why)
    info = ffmpeg.probe(base)
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    shutil.copy(base, folder / "base.mp4")
    for n, p in enumerate(plates):
        shutil.copy(p, folder / f"plate-{n}.png")
    data = {"width": info.width, "height": info.height, "total": info.duration_s, "cuts": [vars(c) for c in cuts], "plates": [f"plate-{n}.png" for n in range(len(plates))],
            "words": [{"lines": w.lines, "kind": w.kind, "ruled": w.kind in RULED, "x": round(w.x, 1), "top": round(w.top, 1), "size": w.size, "from": w.start_s, "to": w.end_s} for w in words]}
    page = (EDITOR / "film.html").read_text(encoding="utf-8")
    page = page.replace("/*FONTS*/", _fonts("".join(x for w in words for x in w.lines), folder)).replace("/*FILM*/ null", json.dumps(data, ensure_ascii=False).replace("</", "<\\/"))
    page = page.replace('data-start="0">', f'data-start="0" data-duration="{info.duration_s:.6f}" data-width="{info.width}" data-height="{info.height}" data-fps="{info.fps:g}">', 1)
    page = page.replace('data-track-index="0">', f'data-track-index="0" data-duration="{info.duration_s:.6f}">', 1)
    (folder / "index.html").write_text(page, encoding="utf-8")
    silent = folder / "silent.mp4"
    keep = {k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "USER", "TMPDIR", "LANG", "SYSTEMROOT", "TEMP", "TMP", "USERPROFILE", "LOCALAPPDATA", "APPDATA", "PATHEXT", "COMSPEC")}   # 密钥不给它。后面几个是 Windows 要的
    try:
        got = subprocess.run(["node", TOOL, "render", "-o", silent, "--fps", f"{info.fps:g}", "--crf", "16", "--video-frame-format", "png", "--quiet"], cwd=folder, capture_output=True,
                             encoding="utf-8", errors="replace", timeout=900, env=keep | {"HYPERFRAMES_NO_TELEMETRY": "1", "DO_NOT_TRACK": "1", "HYPERFRAMES_NO_UPDATE_CHECK": "1", "CI": "1"})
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
