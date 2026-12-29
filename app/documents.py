"""把用户上传的脚本文件变成文字。表格一行变一行，格子之间用竖线隔开，这样看得出哪句是哪个镜头的。"""
import csv
import io
import re
from collections.abc import Iterable
from pathlib import Path

TYPES = {".txt", ".md", ".docx", ".xlsx", ".csv", ".pdf"}
MOST_BYTES = 10 * 1024 * 1024


def read(path: Path, name: str) -> str:
    """name 是用户那边的文件名，用来认格式和报错。"""
    kind = Path(name).suffix.lower()
    if kind in (".doc", ".xls"):
        raise ValueError(f"{name} 是老格式，用 Word 或 Excel 另存成 {kind}x 再传，或者直接把文字粘贴进来")
    if kind not in TYPES:
        raise ValueError(f"不认识这种文件：{name}。脚本可以是 {'、'.join(sorted(TYPES))}，或者直接粘贴文字")
    if path.stat().st_size > MOST_BYTES:
        raise ValueError(f"{name} 太大了，脚本文件最大 {MOST_BYTES // 1024 // 1024} MB。图片多的话，只把文字粘贴进来")
    try:
        text = {".docx": _word, ".xlsx": _sheet, ".pdf": _pdf, ".csv": _csv}.get(kind, _plain)(path)
    except Exception as e:                      # 坏文件什么错都可能报，对用户来说都是一回事
        raise ValueError(f"{name} 打不开，可能坏了或者加了密码。把文字粘贴进来也行") from e
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(line.rstrip() for line in text.replace("\r\n", "\n").splitlines())).strip()
    if not text:
        raise ValueError(f"{name} 里没有读到文字。要是扫描的图片，把文字粘贴进来")
    return text


def _plain(path: Path) -> str:
    raw = path.read_bytes()
    for code in ("utf-8-sig", "gb18030"):       # 中文 Windows 的记事本常存成后一种
        try:
            return raw.decode(code)
        except UnicodeDecodeError:
            continue
    raise ValueError("认不出文字编码")


def _rows(rows: Iterable[Iterable[object]]) -> str:
    """空行不要，空格子留着位置，不然后面的格子对不上表头。横着合并的格子会重复出现，只留一次。"""
    out = []
    for row in rows:
        cells = ["" if x is None else re.sub(r"\s+", " ", str(x)).strip() for x in row]
        cells = ["" if n and x == cells[n - 1] else x for n, x in enumerate(cells)]
        if any(cells):
            out.append(" | ".join(cells).rstrip(" |"))
    return "\n".join(out)


def _word(path: Path) -> str:
    from docx import Document                   # 这几个库都只有这里用，用到再载入
    from docx.table import Table
    return "\n".join(_rows([c.text for c in row.cells] for row in x.rows) if isinstance(x, Table) else x.text for x in Document(str(path)).iter_inner_content())


def _sheet(path: Path) -> str:
    from openpyxl import load_workbook
    book = load_workbook(path, read_only=True, data_only=True)
    try:
        return "\n\n".join(x for page in book.worksheets if (x := _rows(page.iter_rows(values_only=True))))
    finally:
        book.close()


def _csv(path: Path) -> str:
    return _rows(csv.reader(io.StringIO(_plain(path))))


def _pdf(path: Path) -> str:
    from pypdf import PdfReader
    return "\n".join(page.extract_text() for page in PdfReader(path).pages)
