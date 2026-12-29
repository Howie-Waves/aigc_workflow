"""字幕、价格、标注和 Logo：用 Pillow 画成透明图，剪辑时叠上去。不让视频模型画字，它会画错。"""
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from app import settings

# 没给字体时先用系统自带的，只适合自己看。正式用要换成有商用授权的（INFO-13）
SYSTEM_FONTS = ["/System/Library/Fonts/PingFang.ttc", "/System/Library/Fonts/Hiragino Sans GB.ttc", "/System/Library/Fonts/STHeiti Medium.ttc",
                "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc", "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc", "C:/Windows/Fonts/msyhbd.ttc"]


def brand_font() -> Path | None:
    """用户自己放在 data/brand/ 里的字体。"""
    return next(iter(sorted(p for p in (settings.DATA / "brand").glob("*") if p.suffix.lower() in (".ttf", ".otf", ".ttc"))), None)


def find_font(size: int) -> tuple[ImageFont.FreeTypeFont | ImageFont.ImageFont, bool]:
    """返回字体，和它是不是用户给的。"""
    for path, own in [*((str(p), True) for p in [brand_font()] if p), *((p, False) for p in SYSTEM_FONTS)]:
        try:
            return ImageFont.truetype(path, size), own
        except OSError:
            continue
    return ImageFont.load_default(size), False


def _wrap(text: str, font, width: float) -> list[str]:
    """按宽度折行。英文不从单词中间断开，标点不放行首。"""
    words, word = [], ""
    for ch in text:
        if ch.isascii() and not ch.isspace():
            word += ch
            continue
        words += [w for w in (word, ch) if w]
        word = ""
    lines, line = [], ""
    for w in [*words, *([word] if word else [])]:
        if w == "\n":
            lines.append(line)
            line = ""
        elif font.getlength(line + w) <= width or not line or w in "，。！？、：；,.!?:;)）】》":
            line += w
        else:
            lines.append(line)
            line = w.lstrip()
    return [x.strip() for x in [*lines, line] if x.strip()]


def tidy(text: str) -> str:
    """画面上的字，末尾不带逗号句号。"""
    return text.strip().rstrip("，。、；：,.;:")


def phrases(text: str, frame: tuple[int, int]) -> list[tuple[str, float]]:
    """一句台词拆成几条字幕，和每条占多少时间。在标点处断开，太短的并到一起，结尾的逗号句号不要。"""
    def width(x: str) -> float:
        return sum(1.0 if ord(c) > 0x2e7f else 0.5 for c in x)

    most, out = 14 if frame[1] > frame[0] else 20, []
    for piece in re.split(r"(?<=[，。！？；：、…\n])|(?<=[,.!?;:])(?=\s)", text):
        if out and width(out[-1] + piece) <= most:
            out[-1] += piece
        elif piece.strip():
            out.append(piece)
    shown = [(tidy(x), width(x)) for x in out]
    total = sum(w for _, w in shown)
    return [(x, w / total) for x, w in shown if x]


THIN = np.ones((11, 11), np.uint8)


@lru_cache(maxsize=32)
def _survey(path: Path, changed: int, frame: tuple[int, int]) -> tuple[np.ndarray, np.ndarray]:
    """一张画面缩小以后，每个点有多乱，和哪里印着字。changed：文件改动的时间，换了内容就重算。"""
    with Image.open(path) as img:
        pic = np.asarray(img.convert("RGB").resize((480, round(frame[1] * 480 / frame[0]))), dtype=np.float32)
    gray, side = pic.mean(axis=2), np.median(np.concatenate([pic[:, :38], pic[:, -38:]], axis=1), axis=1)[:, None]
    busy = np.abs(pic - side).max(axis=2) * 0.2 + np.abs(np.diff(gray, axis=0, prepend=gray[:1])) + np.abs(np.diff(gray, axis=1, prepend=gray[:, :1]))
    letters = np.zeros(gray.shape, bool)
    for tone in (cv2.MORPH_BLACKHAT, cv2.MORPH_TOPHAT):         # 深色的字，浅色的字
        _, ids, stats, _ = cv2.connectedComponentsWithStats((cv2.morphologyEx(gray.astype(np.uint8), tone, THIN) > 60).astype(np.uint8), connectivity=8)
        # 字和标志是一小块一小块的，反光和产品的轮廓是长长的一条
        small = [n for n, (_, _, w, h, area) in enumerate(stats) if n and 3 <= min(w, h) and 6 <= h and max(w, h) < min(4 * min(w, h), 240) and area > max(15, w * h * 0.12)]
        letters |= np.isin(ids, small)
    return busy, letters


def _mess(pictures: list[Path], frame: tuple[int, int], box: tuple[float, float, float, float]) -> float:
    """这块地方适不适合放字，越小越适合。跟同一高度的画面两边比，颜色差得多，就是有产品挡着；边和纹理多，也不适合；压到产品上印的字最糟。"""
    worst, cell = 0.0, 20
    x0, y0, x1, y1 = (max(0, round(v * 480 / frame[0])) for v in box)
    for path in pictures:
        busy, letters = _survey(path, path.stat().st_mtime_ns, frame)
        parts = [busy[y:min(y + cell, y1), x:min(x + cell, x1)].mean() for y in range(y0, max(y1, y0 + 1), cell) for x in range(x0, max(x1, x0 + 1), cell)]
        worst = max(worst, float(np.percentile(parts, 90)) + 500 * float(letters[y0:max(y1, y0 + 1), x0:max(x1, x0 + 1)].mean()))
    return worst


Box = tuple[float, float, float, float]          # 左、上、右、下


SIZES = {"caption": 0.07, "line": 0.056, "title": 0.08, "hero": 0.11, "price": 0.085, "label": 0.026}       # 字多大，按画面短边算

RULED = ("caption", "title", "hero")           # 动态字幕里，这几种字底下有一道短横线，要给它留地方


@dataclass
class Words:
    """一条要上屏的字：放在哪、多大、什么时候出现。x 是中线，top 是顶，box 是它占的地方。"""
    kind: str
    lines: list[str]
    size: int
    x: float
    top: float
    box: Box
    start_s: float = 0
    end_s: float = 0


def place(text: str, frame: tuple[int, int], kind: str = "caption", over: list[Path] = [], beside: list[str] = [], taken: list[Box] = []) -> Words:
    """给一条字挑个地方。kind：caption 一行字，line 台词的字幕，title 有台词时画面上方的花字，hero 片尾定版的大字，price 价格，label 角落里的小字标注。

    over：字会压在哪几张画面上，给了就挑干净的地方放。beside：同一个镜头里轮流出现的其他几条，要放在同一个地方，不然字会跳来跳去。
    taken：同时出现的别的字占了哪几块，要躲开。
    """
    w, h = frame
    short = min(w, h)
    size = round(short * SIZES[kind])
    font = find_font(size)[0]
    lines = _wrap(text, font, w * 0.84)
    step = round(size * 1.35)
    if kind == "label":
        wide = font.getlength(text)
        return Words(kind, [text], size, w - short * 0.03 - wide / 2, short * 0.03, (w - short * 0.03 - wide, short * 0.03, w - short * 0.03, short * 0.03 + step))
    widest, tall, upright = max(font.getlength(x) for x in lines), step * len(lines), h > w
    rule = round(size * 0.22) if kind in RULED else 0        # 字底下短横线占的高度。线很细，压到哪都不要紧，挑地方时只看字
    room = [x for t in beside for x in _wrap(t, font, w * 0.84)]        # 挑地方时按最宽的那条算
    broad = max([widest, *(font.getlength(x) for x in room)])
    # 竖屏最下面的五分之一和最上面会被平台的按钮、文案挡住，都避开。先用平常的位置，那里有产品再换。每个位置写的是中线在哪、顶在哪
    # 横屏的产品多半在中间，从上到下都占着，两边是空的：不是台词的短字可以放到旁边
    side = max(0.18, broad / w / 2 + 0.03)
    aside = [] if upright or widest > w * 0.3 else [(w * (1 - side), h * 0.45 - tall / 2), (w * side, h * 0.45 - tall / 2)]
    if kind in ("caption", "line", "hero"):
        places = [(w / 2, h * y - tall) for y in ((0.76, 0.8, 0.68) if upright else (0.9, 0.97))] + [(w / 2, h * (0.1 if upright else 0.05))] + (aside if kind != "line" else [])
    elif kind == "title":                   # 上面放不下（多半是人的脸），就放到台词字幕的头顶上
        places = [(w / 2, h * y) for y in ((0.13, 0.22) if upright else (0.07, 0.16))] + aside + ([(w / 2, h * 0.75 - tall)] if upright else [])
    else:                                   # 价格在字幕上面一点
        places = [(w / 2, h * (0.76 if upright else 0.9) - step * 1.6 - tall), *([(w / 2, h * 0.2)] if upright else aside)]
    places = [(x, min(y, h * 0.995 - tall - rule)) for x, y in places]
    places = [(x, y) for x, y in places if not any(x - broad / 2 < b[2] and b[0] < x + broad / 2 and y < b[3] and b[1] < y + tall + rule for b in taken)] or places[:1]
    mess = [_mess(over, frame, (x - broad / 2, y + size * 0.18, x + broad / 2, y + tall - size * 0.14)) for x, y in places]       # 一行字上下本来就留着空，不算
    x, top = places[0] if mess[0] <= min(mess) + 4 else places[mess.index(min(mess))]
    box = (x - widest / 2, top, x + widest / 2, top + tall + rule)
    if kind == "price":
        box = (x - widest / 2 - size * 0.6, top - size * 0.25, x + widest / 2 + size * 0.6, top + tall + size * 0.1)
    return Words(kind, lines, size, x, top, box)


def paint(words: Words, frame: tuple[int, int], out: Path) -> Path:
    """画成一张跟画面一样大的透明图。不会动，动态字幕用不了的时候才用它。"""
    size, lines, x, top, step = words.size, words.lines, words.x, words.top, round(words.size * 1.35)
    font, img = find_font(size)[0], Image.new("RGBA", frame, (0, 0, 0, 0))
    if words.kind == "label":
        ImageDraw.Draw(img).text((x, top), lines[0], font=font, fill=(255, 255, 255, 200), anchor="ma", stroke_width=max(1, size // 14), stroke_fill=(0, 0, 0, 140))
    else:
        if words.kind == "price":
            ImageDraw.Draw(img).rounded_rectangle(words.box, radius=size * 0.4, fill=(0, 0, 0, 150))
        else:                                   # 字底下垫一层化开的暗影，压在亮的地方、花的地方也看得清
            shade = Image.new("L", frame, 0)
            for n, line in enumerate(lines):
                ImageDraw.Draw(shade).text((x, top + n * step), line, font=font, fill=255, anchor="ma", stroke_width=round(size * 0.24), stroke_fill=255)
            shade = shade.filter(ImageFilter.GaussianBlur(size * 0.22)).point(lambda v: round(v * 0.66))
            img.paste(Image.new("RGBA", frame, (0, 0, 0, 255)), mask=shade)
            img.putalpha(shade)
        pen = ImageDraw.Draw(img)
        for n, line in enumerate(lines):
            pen.text((x, top + n * step), line, font=font, fill=(255, 255, 255, 255), anchor="ma", stroke_width=max(1, size // 30), stroke_fill=(0, 0, 0, 190))
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out)
    return out


def draw(text: str, frame: tuple[int, int], out: Path, kind: str = "caption", *more) -> Box:
    """挑地方，再画出来。"""
    words = place(text, frame, kind, *more)
    paint(words, frame, out)
    return words.box


def logo(source: Path, frame: tuple[int, int], out: Path) -> Path:
    """Logo 放左上角。右上角留给“AI 生成”。"""
    short, img = min(frame), Image.new("RGBA", frame, (0, 0, 0, 0))
    with Image.open(source) as mark:
        mark = mark.convert("RGBA")
        mark.thumbnail((round(short * 0.24), round(short * 0.08)), Image.LANCZOS)
        img.paste(mark, (round(short * 0.03), round(short * 0.03)))
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out)
    return out
