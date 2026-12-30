"""画面上的字：台词字幕、花字、片尾定版、价格，还有角上的标注和 Logo。不让视频模型画字，它会画错。

这里只算每样字放在哪、多大、深色还是浅色。平时由 editor/film.html 画，会动；它用不了的时候，用 Pillow 画成不会动的。
"""
import re
from dataclasses import dataclass, field, replace
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from app import settings
from app.media import ffmpeg, speech

# 没给字体时先用系统自带的，只适合自己看。正式用要换成有商用授权的（INFO-13）
SYSTEM_FONTS = ["/System/Library/Fonts/PingFang.ttc", "/System/Library/Fonts/Hiragino Sans GB.ttc", "/System/Library/Fonts/STHeiti Medium.ttc",
                "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc", "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc", "C:/Windows/Fonts/msyhbd.ttc"]
Box = tuple[float, float, float, float]          # 左、上、右、下


@dataclass(frozen=True)
class Style:
    """一种字的样子，大小都按画面短边算。space：字和字之间空多少，lead：一行占多高，都按字的大小算。after：下面再空多少。"""
    size: float
    space: float
    lead: float
    after: float = 0.0


STYLES = {"line": Style(0.056, 0.12, 1.26), "main": Style(0.071, 0.14, 1.24), "note": Style(0.04, 0.16, 1.45), "name": Style(0.112, 0.12, 1.26, 0.054), "tail": Style(0.04, 0.18, 1.48),
          "price": Style(0.075, 0.04, 1.5), "label": Style(0.026, 0.0, 1.35)}


@dataclass
class Row:
    """一行字。units：一个个字，和每个字在成片的第几秒出来。"""
    role: str                                   # 用 STYLES 里的哪一种
    units: list[tuple[str, float]]
    size: int = 0
    width: float = 0.0

    @property
    def text(self) -> str:
        return "".join(x for x, _ in self.units)


@dataclass
class Words:
    """一起出现的几行字：放在哪，什么时候。"""
    kind: str                                   # line 台词字幕，title 花字，end 片尾定版
    rows: list[Row]
    start_s: float
    end_s: float
    box: Box = (0, 0, 0, 0)
    align: str = "center"
    tall: bool = False                          # 竖着排
    dark: bool = False                          # 底下的画面亮，用深色的字
    plain: bool = False                         # 底下不亮也不暗，彩色的字看不清，用白的
    spoken_s: float = 0.0                       # 台词念完是第几秒，之后随时可以收
    veil: list[float] = field(default_factory=list)     # 从头到尾每隔 GAP 秒，字底下要压多暗，0 到 1
    hint: tuple[str, str] | None = None         # AI 看过画面，觉得哪一块空：left、center、right；top、middle、bottom
    wait_s: float = 0.0                         # 片尾的字：要放的地方还被产品挡着，最晚可以等到第几秒再出来。0 就是不等

    def shift(self, by: float) -> None:
        """整组字往后挪几秒，什么时候收不变。"""
        for r in self.rows:
            r.units = [(x, round(t + by, 3)) for x, t in r.units]
        self.start_s = round(self.start_s + by, 3)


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


def tidy(text: str) -> str:
    """画面上的字，末尾不带逗号句号。"""
    return text.strip().rstrip("，。、；：,.;:")


def pieces(text: str, tall: bool) -> list[str]:
    """一句台词拆成几条字幕，一条一行。在标点处断开，太短的并到一起；没有标点又太长的，从中间断。拼起来还是原来那句。"""
    most, out = 13 if tall else 20, []
    for part in re.split(r"(?<=[，。！？；：、…\n])|(?<=[,.!?;:])(?=\s)", text):
        if out and _wide(out[-1] + part) <= most:
            out[-1] += part
        elif part.strip():
            out.append(part)
    return [x for part in out for x in _halve(part, most * 1.25)]


def _halve(part: str, most: float) -> list[str]:
    """尽量断在空格、“的了着”后面，别把一个词切成两半。"""
    cells, out = [x for x, _ in speech.units(part)], []
    for left in range(-int(-_wide(tidy(part)) // most), 1, -1):
        each, best, cut = _wide("".join(cells)) / left, 9.0, 1
        for k in range(1, len(cells)):
            off = abs(_wide("".join(cells[:k])) / each - 1)
            off += 1 if re.fullmatch(r"[^\w\s]", cells[k]) else 0 if cells[k - 1].isspace() else 0.2 if cells[k - 1] in "的了着过得地" else 0.45
            if off < best:
                best, cut = off, k
        out.append("".join(cells[:cut]))
        cells = cells[cut:]
    return [*out, "".join(cells)]


def _wide(text: str) -> float:
    """占几个汉字宽。"""
    return sum(1.0 if ord(c) > 0x2e7f else 0.5 for c in text)


def split_title(text: str) -> tuple[list[str], int]:
    """花字分成一行还是两行，哪一行是大字。空格、逗号处断开，带数字的那半是大字。英文词和词之间不断。"""
    parts: list[str] = []
    for x in re.split(r"[\s，,、：:|｜/]+", tidy(text)):
        if parts and parts[-1].isascii() and x.isascii():
            parts[-1] += " " + x
        elif x:
            parts.append(x)
    if len(parts) > 2:
        k = min(range(1, len(parts)), key=lambda k: abs(_wide("".join(parts[:k])) - _wide("".join(parts[k:]))))
        parts = [" ".join(parts[:k]), " ".join(parts[k:])]
    return parts, 1 if len(parts) == 2 and re.search(r"\d", parts[1]) and not re.search(r"\d", parts[0]) else 0


# ---------- 挑地方 ----------
CELL, GAP = 8, 0.1
THIN = np.ones((11, 11), np.uint8)


class Sight:
    """一段片子从头到尾隔一会儿看一眼：哪里乱、哪里印着字、哪里亮。字要放在干净的地方，不能压在产品上。"""

    def __init__(self, film: Path, gap_s: float = 0.5):
        info = ffmpeg.probe(film)
        self.frame, every = (info.width, info.height), max(1, round(info.fps * gap_s))
        self.rate, self.scale = info.fps / every, 480 / info.width / CELL
        self.busy, self.print, self.light, self.edge = (np.stack(x) for x in zip(*(self._survey(p) for p in ffmpeg.read(film, 480, every))))

    @staticmethod
    def _survey(pic: np.ndarray) -> tuple[np.ndarray, ...]:
        pic = pic.astype(np.float32)
        gray, side = pic.mean(axis=2), np.median(np.concatenate([pic[:, :38], pic[:, -38:]], axis=1), axis=1)[:, None]
        down, across = np.abs(np.diff(gray, axis=0, prepend=gray[:1])), np.abs(np.diff(gray, axis=1, prepend=gray[:, :1]))
        busy, edge = np.abs(pic - side).max(axis=2) * 0.2 + down + across, np.maximum(down, across) > 7
        letters = np.zeros(gray.shape, bool)
        for tone in (cv2.MORPH_BLACKHAT, cv2.MORPH_TOPHAT):     # 深色的字，浅色的字
            _, ids, stats, _ = cv2.connectedComponentsWithStats((cv2.morphologyEx(gray.astype(np.uint8), tone, THIN) > 60).astype(np.uint8), connectivity=8)
            # 字和标志是一小块一小块的，反光和产品的轮廓是长长的一条
            small = [n for n, (_, _, w, h, area) in enumerate(stats) if n and 3 <= min(w, h) and 6 <= h and max(w, h) < min(4 * min(w, h), 240) and area > max(15, w * h * 0.12)]
            letters |= np.isin(ids, small)
        rows, cols = gray.shape[0] // CELL, gray.shape[1] // CELL
        return tuple(x[:rows * CELL, :cols * CELL].reshape(rows, CELL, cols, CELL).mean(axis=(1, 3)).astype(np.float32) for x in (busy, letters, gray / 255, edge))

    def _part(self, grid: np.ndarray, box: Box, a: float, b: float) -> np.ndarray:
        x0, y0, x1, y1 = (v * self.scale for v in box)
        rows, cols, first = slice(max(0, int(y0)), max(1, int(np.ceil(y1)))), slice(max(0, int(x0)), max(1, int(np.ceil(x1)))), min(len(grid) - 1, max(0, int(a * self.rate)))
        return grid[first:max(first + 1, int(np.ceil(min(b, 1e5) * self.rate))), rows, cols]

    def _looks(self, box: Box, a: float, b: float) -> np.ndarray:
        """从第 a 秒到第 b 秒，每看一眼，这块地方适不适合放字，越小越适合。跟画面两边比，颜色差得多，就是有产品挡着；有产品的轮廓穿过去，或者一半亮一半暗，也不适合；压到产品上印的字最糟。"""
        edge = (box[3] - box[1]) * 0.1                          # 一行字上下本来就空着一点，不算
        busy, letters, light, edge = (self._part(x, (box[0], box[1] + edge, box[2], box[3] - edge), a, b) for x in (self.busy, self.print, self.light, self.edge))
        uneven = np.percentile(light, 95, axis=(1, 2)) - np.percentile(light, 5, axis=(1, 2))
        return np.percentile(busy, 90, axis=(1, 2)) + 500 * letters.mean(axis=(1, 2)) + 700 * edge.mean(axis=(1, 2)) + 100 * uneven

    def mess(self, box: Box, a: float, b: float) -> float:
        """从第 a 秒到第 b 秒，这块地方总的适不适合放字。最糟的那一眼算一半。"""
        each = self._looks(box, a, b)
        return float((each.max() + each.mean()) / 2)

    def clear(self, box: Box, a: float, b: float) -> float:
        """从第 a 秒往后，这块地方从第几秒起就没有产品的轮廓、印的字挡着了。"""
        each = 700 * self._part(self.edge, box, a, b).mean(axis=(1, 2)) + 500 * self._part(self.print, box, a, b).mean(axis=(1, 2))
        blocked = np.flatnonzero(each > each[-1] + 30)
        return a + (blocked[-1] + 1) / self.rate if len(blocked) else a

    def printed(self, box: Box, a: float = 0, b: float = 9e9) -> np.ndarray:
        """从第 a 秒到第 b 秒，每看一眼，这块地方压没压到印着的字，0 到 1。"""
        return np.minimum(1.0, self._part(self.print, box, a, b).mean(axis=(1, 2)) / 0.06)

    def veil(self, words: Words, box: Box, floats: bool) -> list[float]:
        """字底下要压多暗。竖屏的字浮在画面中间，底下跟字一样亮的地方压一点；正好有产品印的字经过，多压一点，不让两层字叠在一起。"""
        now = np.arange(words.start_s - 0.2, words.end_s + 0.2 + GAP, GAP)
        light = np.percentile(self._part(self.light, box, 0, 9e9), 70, axis=(1, 2))
        near = np.clip(((0.8 - light if words.dark else light) - 0.3) / 0.3, 0, 1) * 0.5 if floats else np.zeros(len(light))
        need = np.interp(now, np.arange(len(light)) / self.rate, np.maximum(near, self.printed(box)))
        need = np.array([need[max(0, k - 2):k + 3].max() for k in range(len(need))])         # 印的字到之前先压好，过去了再放开
        return [round(float(v), 2) for v in np.convolve(np.pad(need, 2, "edge"), np.ones(5) / 5, "valid")]

    def bright(self, box: Box, a: float, b: float) -> float:
        """这块地方有多亮，0 到 1。0.56 以上要用深色的字，0.36 以上彩色的字看不清，要用白的。"""
        return float(np.percentile(self._part(self.light, box, a, b), 30))


def _measure(rows: list[Row], short: float, most: float) -> tuple[float, float]:
    """定好每一行多大，返回整块多宽、多高。太长的缩小一点。"""
    tall = 0.0
    for r in rows:
        style = STYLES[r.role]
        r.size = round(short * style.size)
        r.width = _across(r, r.size)
        if r.width > most:
            r.size = max(round(short * 0.034), int(r.size * most / r.width))
            r.width = _across(r, r.size)
        tall += r.size * style.lead + (short * style.after if r is not rows[-1] else 0)
    return max(r.width for r in rows), tall


def _across(r: Row, size: int) -> float:
    return find_font(size)[0].getlength(r.text) + STYLES[r.role].space * size * max(0, len(r.text) - 1)


HEIGHTS = {False: (0.945,), True: (0.76, 0.8, 0.7)}          # 字幕的底边在画面多高的地方，前面的优先。竖屏最下面五分之一会被平台的按钮、文案挡住，要避开
ABOVE = {False: 0.17, True: 0.24}                            # 哪一句正好压住产品上印的字，就那一句换到上面


def _spot(words: Words, frame: tuple[int, int], y: float) -> Box:
    wide, tall = _measure(words.rows, min(frame), frame[0] * 0.9)
    return (frame[0] / 2 - wide / 2, frame[1] * y - tall, frame[0] / 2 + wide / 2, frame[1] * y)


def usual_spot(text: str, frame: tuple[int, int]) -> Box:
    """这句台词的字幕平时会占哪块地方。分成几条的，看最长的一条。"""
    longest = max(pieces(text, frame[1] > frame[0]), key=_wide)
    return _spot(Words("line", [Row("line", [(longest, 0.0)])], 0, 0), frame, HEIGHTS[frame[1] > frame[0]][0])


def place_lines(lines: list[Words], sight: Sight) -> None:
    """台词字幕从头到尾在同一个高度，不跳来跳去。只有大半时间都压着产品上印的字的那一句，才换到上面。"""
    boxes = {y: [_spot(x, sight.frame, y) for x in lines] for y in HEIGHTS[sight.frame[1] > sight.frame[0]]}
    score = {y: float(np.mean([sight.mess(b, x.start_s, x.end_s) for b, x in zip(spots, lines)])) for y, spots in boxes.items()} if len(boxes) > 1 else dict.fromkeys(boxes, 0.0)
    best = next(y for y in boxes if score[y] <= min(score.values()) + 4)
    dark = np.mean([sight.bright(b, x.start_s, x.end_s) > 0.56 for b, x in zip(boxes[best], lines)]) > 0.8        # 整条片子统一：几乎都亮，才用深色的字
    for x, box in zip(lines, boxes[best]):
        above = _spot(x, sight.frame, ABOVE[sight.frame[1] > sight.frame[0]])
        floats = sight.frame[1] > sight.frame[0]
        if sight.printed(box, x.start_s, x.end_s).mean() > 0.33 and sight.mess(above, x.start_s, x.end_s) < 0.7 * sight.mess(box, x.start_s, x.end_s):
            box, floats = above, True
        while x.end_s - 0.1 > x.spoken_s + 0.1 and sight.printed(box, x.end_s - 0.2, x.end_s).max() > 0.5:       # 念完了，产品印的字正好露出来，早点让开
            x.end_s = round(x.end_s - 0.1, 3)
        x.box, x.dark = box, bool(dark)
        x.veil = sight.veil(x, box, floats)


def place(words: Words, sight: Sight, taken: list[Box] = [], before: Words | None = None) -> Words:
    """给花字、片尾定版挑个地方。taken：别的字占着的地方。before：上一条花字，差不多干净就放在同一边，看着才像一套。"""
    begin = words.start_s + (0.35 * (words.end_s - words.start_s) if words.kind == "end" else 0)          # 片尾看停稳以后的画面
    best = None
    for scale in (1.0, 0.82) if words.kind == "end" else (1.0,):            # 片尾的名字，空的地方不够大就小一号
        mine = replace(words, rows=[replace(r) for r in words.rows])
        for n, (x, y, align, where) in enumerate(_places(mine, sight.frame, taken, scale)):
            box = (x, y, x + mine.box[2], y + mine.box[3])
            fit = sum(a == b for a, b in zip(words.hint, where)) if words.hint else 0
            near = before is not None and abs(x - before.box[0]) + abs(y - before.box[1]) < min(sight.frame) * 0.2
            score = sight.mess(box, begin, words.end_s) + 1.5 * n - (0, 6, 20)[fit] - 8 * near + (0 if scale == 1 else 8)
            if best is None or score < best[0]:
                best = (score, replace(mine, box=box, align=align))
    mine = best[1]
    if mine.wait_s > mine.start_s:              # 产品还没从那块地方走开，等它走开了再出来
        mine.shift(min(mine.wait_s, sight.clear(mine.box, mine.start_s, mine.end_s)) - mine.start_s)
    light = sight.bright(mine.box, mine.start_s, mine.end_s)
    return replace(mine, dark=light > 0.56, plain=0.36 < light <= 0.56)


def _places(words: Words, frame: tuple[int, int], taken: list[Box], scale: float) -> list[tuple[float, float, str, tuple[str, str]]]:
    """能放的地方：左上角在哪，字往哪边靠，在画面的哪一块。前面的优先。顺便量好每行字多大，整块的宽高先记在 box 里。"""
    (w, h), short, end = frame, min(frame), words.kind == "end"
    if words.tall:                              # 竖着排：每一行变成一列
        _measure(words.rows, short, h)
        wide = sum(r.size * STYLES[r.role].lead for r in words.rows)
        tall = max(r.size * STYLES["main"].lead * len(r.text) for r in words.rows)
    else:
        wide, tall = _measure(words.rows, short * scale, w * (0.84 if h > w else 0.8 if end else 0.4))
    words.box = (0, 0, wide, tall)
    side, low = w * (0.075 if h > w else 0.05), min([b[1] for b in taken if b[1] > h / 2], default=h * (0.76 if h > w else 0.93) + short * 0.03) - short * 0.03
    left, right, mid, top, half = side, w - side - wide, (w - wide) / 2, h * (0.12 if h > w else 0.055), h * (0.4 if h > w else 0.42) - tall / 2
    if end and h > w:
        spots = [(mid, h * y, "center", ("center", "top")) for y in (0.13, 0.095, 0.2)] + [(left, top, "left", ("left", "top")), (right, top, "right", ("right", "top")), (mid, low - tall, "center", ("center", "bottom"))]
    elif end:                                   # 先看产品旁边空不空，再看上面、下面
        spots = [(x, h * y - tall / 2, "center", (where, "middle")) for middle in (0.2, 0.25) for y in (0.44, 0.36, 0.55) for off in [max(side, w * middle - wide / 2)]
                 for x, where in ((off, "left"), (w - off - wide, "right"))] if wide < w * 0.4 else []
        spots += [(mid, h * (0.06 if scale == 1 else 0.042), "center", ("center", "top")), (mid, low - tall, "center", ("center", "bottom"))]
    elif h > w:                                 # 竖屏右边中间往下是点赞那一排按钮
        spots = [(left, top, "left", ("left", "top")), (mid, top, "center", ("center", "top")), (right, top, "right", ("right", "top")), (left, half, "left", ("left", "middle")), (left, low - tall, "left", ("left", "bottom"))]
    else:
        spots = [(right, top, "right", ("right", "top")), (left, top, "left", ("left", "top")), (mid, top, "center", ("center", "top")), (right, half, "right", ("right", "middle")), (left, half, "left", ("left", "middle")), (left, low - tall, "left", ("left", "bottom")),
                 *((x, h * 0.03, side_, (side_, "top")) for x, side_ in ((right, "right"), (left, "left"), (mid, "center")))]          # 产品的上边正好在那，就再往上一点
    return [s for s in spots if not any(s[0] < b[2] and b[0] < s[0] + wide and s[1] < b[3] and b[1] < s[1] + tall for b in taken)] or spots[-1:]


# ---------- 画成不会动的 ----------
def paint(words: Words, frame: tuple[int, int], out: Path) -> Path:
    """画成一张跟画面一样大的透明图。动态字幕用不了的时候才用它。"""
    ink, shade_of = ((28, 29, 33), (255, 255, 255)) if words.dark else ((255, 250, 242), (0, 0, 0))
    glyphs, (x0, y, x1, _) = [], words.box
    if words.tall:
        x = x0 if words.align == "left" else x1
        for r in words.rows:
            step = r.size * STYLES["main"].lead
            for n, c in enumerate(r.text):
                glyphs.append((c, r.size, x + (0.5 if words.align == "left" else -0.5) * r.size * 1.2, y + step * (n + 0.5), "mm"))
            x += (1 if words.align == "left" else -1) * r.size * STYLES[r.role].lead
    else:
        for r in words.rows:
            style = STYLES[r.role]
            x = x0 if words.align == "left" else x1 - r.width if words.align == "right" else (x0 + x1 - r.width) / 2
            for c in r.text:
                glyphs.append((c, r.size, x, y + r.size * style.lead / 2, "lm"))
                x += find_font(r.size)[0].getlength(c) + style.space * r.size
            y += r.size * style.lead + min(frame) * style.after
    shade = Image.new("L", frame, 0)            # 字底下垫一层化开的影子，压在花的地方也看得清
    for c, size, x, y, anchor in glyphs:
        ImageDraw.Draw(shade).text((x, y), c, font=find_font(size)[0], fill=255, anchor=anchor, stroke_width=round(size * 0.2), stroke_fill=255)
    shade = shade.filter(ImageFilter.GaussianBlur(min(frame) * 0.014)).point(lambda v: round(v * 0.6))
    img = Image.new("RGBA", frame, (*shade_of, 0))
    img.putalpha(shade)
    for c, size, x, y, anchor in glyphs:
        ImageDraw.Draw(img).text((x, y), c, font=find_font(size)[0], fill=(*ink, 255), anchor=anchor)
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out)
    return out


def label(text: str, frame: tuple[int, int], out: Path) -> Box:
    """右上角的小字标注，比如“AI 生成”。返回它占的地方。"""
    short, img = min(frame), Image.new("RGBA", frame, (0, 0, 0, 0))
    size = round(short * STYLES["label"].size)
    font = find_font(size)[0]
    wide, edge = font.getlength(text), short * 0.03
    ImageDraw.Draw(img).text((frame[0] - edge, edge), text, font=font, fill=(255, 255, 255, 200), anchor="ra", stroke_width=max(1, size // 14), stroke_fill=(0, 0, 0, 140))
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out)
    return (frame[0] - edge - wide, edge, frame[0] - edge, edge + size * STYLES["label"].lead)


def logo(source: Path, frame: tuple[int, int], out: Path) -> Box:
    """Logo 放左上角。右上角留给“AI 生成”。返回它占的地方。"""
    short, img = min(frame), Image.new("RGBA", frame, (0, 0, 0, 0))
    edge = round(short * 0.03)
    with Image.open(source) as mark:
        mark = mark.convert("RGBA")
        mark.thumbnail((round(short * 0.24), round(short * 0.08)), Image.LANCZOS)
        img.paste(mark, (edge, edge))
        size = mark.size
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out)
    return (edge, edge, edge + size[0], edge + size[1])
