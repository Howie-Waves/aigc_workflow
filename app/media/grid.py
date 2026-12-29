"""把九宫格切成一格一张。生图模型画的分隔线常常不在正中，所以先等分，再在切线附近找真正的分隔线。"""
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageOps

from app.media.captions import find_font

INSET = 0.006             # 每边往里收一点，去掉残留的白边


def layout(count: int) -> int:
    """几行几列。行数和列数一样，整张图的画幅就是每一格的画幅。"""
    return 2 if count <= 4 else 3


def split(sheet: Path, count: int, ratio: str, outs: list[Path], studio: bool = False) -> list[Path]:
    """切出前 count 格，按 ratio 裁准，存到 outs。studio：每一格都是纯色的底，不能把底当成分隔带裁掉。"""
    side = layout(count)
    with Image.open(sheet) as img:
        img = img.convert("RGB")
        gray = np.asarray(img.convert("L"), dtype=np.float32)
        columns, rows = _bands(gray, side, studio), _bands(gray.T, side, studio)
        a, b = map(int, ratio.split(":"))
        for n in range(count):
            (x0, x1), (y0, y1) = columns[n % side], rows[n // side]
            w, h = x1 - x0, y1 - y0
            x0, x1, y0, y1 = x0 + w * INSET, x1 - w * INSET, y0 + h * INSET, y1 - h * INSET
            w, h = x1 - x0, y1 - y0
            if w / h > a / b:                   # 太宽就裁两边，太高就裁上下
                cut = (w - h * a / b) / 2
                x0, x1 = x0 + cut, x1 - cut
            else:
                cut = (h - w * b / a) / 2
                y0, y1 = y0 + cut, y1 - cut
            outs[n].parent.mkdir(parents=True, exist_ok=True)
            img.crop((round(x0), round(y0), round(x1), round(y1))).save(outs[n])
    return outs


def strip(pictures: list[tuple[str, Path]], out: Path, columns: int, width: int) -> Path:
    """几张图拼成一张，每张下面写着它叫什么，都没名字就不写。大小不一样的，缩进同样大的格子里。"""
    shown = []
    for name, path in pictures:
        with Image.open(path) as img:
            shown.append((name, ImageOps.contain(ImageOps.exif_transpose(img).convert("RGB"), (width, round(width * 16 / 9)), Image.LANCZOS)))
    high, bar, rows = max(img.height for _, img in shown), 34 if any(name for name, _ in shown) else 0, -(-len(shown) // columns)
    board = Image.new("RGB", (width * columns, (high + bar) * rows), "black")
    pen, font = ImageDraw.Draw(board), find_font(24)[0]
    for n, (name, img) in enumerate(shown):
        x, y = n % columns * width, n // columns * (high + bar)
        board.paste(img, (x + (width - img.width) // 2, y + (high - img.height) // 2))
        pen.text((x + 8, y + high + 3), name, fill="white", font=font)
    out.parent.mkdir(parents=True, exist_ok=True)
    board.save(out, quality=90)
    return out


def alike(old: Path, new: Path) -> float:
    """两张图的取景像不像，1 是一样。缩成很小的灰度图再比，只看东西在哪、多大，不看细节。允许差一点点位置。"""
    def small(path: Path, box: tuple[float, float, float, float]) -> np.ndarray:
        with Image.open(path) as img:
            w, h = img.size
            pic = img.convert("L").crop((round(box[0] * w), round(box[1] * h), round(box[2] * w), round(box[3] * h)))
            out = np.asarray(pic.resize((36, 64) if h > w else (64, 36), Image.BOX), dtype=np.float64)
        return (out - out.mean()) / (out.std() + 1e-6)

    b, near = small(new, (0, 0, 1, 1)), [(z + x, z + y, 1 - z + x, 1 - z + y) for z in (0, 0.02, 0.04) for x in {-z, 0, z} for y in {-z, 0, z}]
    return max(float((small(old, box) * b).mean()) for box in near)


def _bands(gray: np.ndarray, side: int, studio: bool = False) -> list[tuple[int, int]]:
    """横着看：每一格从第几列到第几列。竖着看时把图转置再传进来。"""
    size = gray.shape[1]
    cell = size / side
    plain = (gray.std(axis=0) < 7) & (not studio)       # 整列一个颜色，就是边框或分隔带
    step = np.median(np.abs(np.diff(gray, axis=1)), axis=0)      # 每一列跟右边那列差多少。整条都差得多，就是画出来的线
    reach = round(cell * (0.08 if studio else 0.03))

    def lines(a: int, b: int) -> np.ndarray:
        """a 到 b 之间有哪些从头到尾断开的缝，返回缝右边那一列。分隔线可能是黑、灰、黑好几层，所以不止一条。"""
        a, b = max(0, a), min(size - 1, b)
        near = step[a:b]
        return a + 1 + np.flatnonzero((near > 6) & (near > 3 * (np.median(near) + 0.5)))

    lo, hi = 0, size
    while lo < cell * 0.06 and plain[lo]:
        lo += 1
    while size - hi < cell * 0.06 and plain[hi - 1]:
        hi -= 1
    if len(found := lines(lo, lo + reach)):
        lo = int(found[-1])
    if len(found := lines(hi - reach, hi)):
        hi = int(found[0])
    ends, begins = [], [lo]
    for i in range(1, side):
        mid, wide = round(cell * i), round(cell * 0.06)
        near = [x for x in range(mid - wide, mid + wide) if plain[x]]
        a = b = mid
        if near:                                # 有分隔带：左边那格到带子前，右边那格从带子后开始
            a = b = min(near, key=lambda x: abs(x - mid))
            while a > mid - wide and plain[a - 1]:
                a -= 1
            while b < mid + wide and plain[b]:
                b += 1
        found = lines(a - reach, b + reach)     # 带子两边可能还有别的颜色的细线，一起去掉
        ends.append(min(a, int(found[0])) if len(found) else a)
        begins.append(max(b, int(found[-1])) if len(found) else b)
    return list(zip(begins, [*ends, hi]))
