"""四张表：assets 文件，projects 一条视频，steps 每一步，model_calls 每次调模型。

任务队列就是 projects.status = 'queued'：接口把项目排进去，worker 取出来跑。
"""
import json
import os
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from app import settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS assets (
    id TEXT PRIMARY KEY, project_id TEXT, kind TEXT NOT NULL, name TEXT NOT NULL, path TEXT NOT NULL UNIQUE, created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS projects (
    id TEXT PRIMARY KEY, kind TEXT NOT NULL, status TEXT NOT NULL, source_rights TEXT, brief TEXT NOT NULL, models TEXT NOT NULL,
    assets TEXT NOT NULL, choices TEXT NOT NULL DEFAULT '{}', error TEXT, runner INTEGER, created_at REAL NOT NULL, updated_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS steps (
    project_id TEXT NOT NULL, name TEXT NOT NULL, item TEXT NOT NULL DEFAULT '', status TEXT NOT NULL, fingerprint TEXT,
    outputs TEXT, note TEXT, error TEXT, updated_at REAL NOT NULL, PRIMARY KEY (project_id, name, item));
CREATE TABLE IF NOT EXISTS model_calls (
    id INTEGER PRIMARY KEY AUTOINCREMENT, project_id TEXT NOT NULL, step TEXT NOT NULL, item TEXT NOT NULL DEFAULT '', role TEXT NOT NULL,
    model TEXT NOT NULL, fingerprint TEXT, external_id TEXT, status TEXT NOT NULL, note TEXT, billed_s REAL, cost REAL, error TEXT,
    started_at REAL NOT NULL, finished_at REAL);
CREATE INDEX IF NOT EXISTS calls_by_fingerprint ON model_calls (project_id, fingerprint);
"""
JSON_COLUMNS = {"brief", "models", "assets", "choices", "outputs"}


@contextmanager
def _open():
    path = settings.DATA / "app.db"
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path, timeout=30)
    con.row_factory = sqlite3.Row
    try:
        con.execute("PRAGMA journal_mode=WAL")
        con.executescript(SCHEMA)
        with con:
            yield con
    finally:
        con.close()


def _row(row: sqlite3.Row | None) -> dict | None:
    if row is None:
        return None
    return {k: json.loads(row[k]) if k in JSON_COLUMNS and row[k] else row[k] for k in row.keys()}


def _pack(values: dict) -> dict:
    return {k: json.dumps(v, ensure_ascii=False) if k in JSON_COLUMNS and v is not None else v for k, v in values.items()}


def _write(table: str, values: dict, replace: bool = False) -> int:
    values = _pack(values)
    names = ", ".join(values)
    with _open() as con:
        return con.execute(f"INSERT {'OR REPLACE ' if replace else ''}INTO {table} ({names}) VALUES ({', '.join('?' * len(values))})",
                           list(values.values())).lastrowid


def _change(table: str, where: dict, values: dict) -> int:
    values = _pack(values)
    with _open() as con:
        return con.execute(f"UPDATE {table} SET {', '.join(f'{k} = ?' for k in values)} WHERE {' AND '.join(f'{k} = ?' for k in where)}",
                           [*values.values(), *where.values()]).rowcount


def _find(sql: str, *args: Any) -> list[dict]:
    with _open() as con:
        return [_row(r) for r in con.execute(sql, args).fetchall()]


def moved() -> None:
    """项目整个搬到别的文件夹、别的电脑以后，把记着的老位置改成新的。没搬过就什么都不做。"""
    for a in _find("SELECT id, path FROM assets"):
        old = a["path"].replace("\\", "/")       # Windows 用反斜杠
        if not old.startswith(f"{settings.DATA.as_posix()}/") and "/data/" in old and (now := settings.DATA / old.rpartition("/data/")[2]).exists():
            with _open() as con:
                con.execute("UPDATE OR IGNORE assets SET path = ? WHERE id = ?", (str(now), a["id"]))


def new_id() -> str:
    return uuid.uuid4().hex[:12]


# ---- 文件 ----
def add_asset(path: Path, kind: str, project_id: str | None = None, name: str | None = None, asset_id: str | None = None) -> str:
    """同一个路径重复登记，编号不变。"""
    if found := _find("SELECT id FROM assets WHERE path = ?", str(path)):
        return found[0]["id"]
    asset_id = asset_id or new_id()
    _write("assets", {"id": asset_id, "project_id": project_id, "kind": kind, "name": name or path.name, "path": str(path), "created_at": time.time()})
    return asset_id


def asset(asset_id: str) -> dict | None:
    return next(iter(_find("SELECT * FROM assets WHERE id = ?", asset_id)), None)


def assets_of(pid: str) -> dict[str, str]:
    """这个项目做出来的文件：路径 → 编号。"""
    return {a["path"]: a["id"] for a in _find("SELECT id, path FROM assets WHERE project_id = ?", pid)}


# ---- 项目 ----
def add_project(**values: Any) -> str:
    pid, now = new_id(), time.time()
    _write("projects", {"id": pid, "status": "queued", "created_at": now, "updated_at": now, **values})
    return pid


def project(pid: str) -> dict | None:
    return next(iter(_find("SELECT * FROM projects WHERE id = ?", pid)), None)


def recent(limit: int = 20, offset: int = 0) -> list[dict]:
    return _find("SELECT * FROM projects WHERE json_extract(choices, '$.hidden') IS NULL ORDER BY created_at DESC LIMIT ? OFFSET ?", limit, offset)


def ahead(p: dict) -> int:
    """排队时前面还有几个。"""
    return _find("SELECT count(*) AS n FROM projects WHERE status = 'queued' AND updated_at < ?", p["updated_at"])[0]["n"]


def change_project(pid: str, **values: Any) -> None:
    _change("projects", {"id": pid}, {**values, "updated_at": time.time()})


def look(pid: str) -> tuple[dict | None, list[dict]]:
    """项目和它的每一步，是同一时刻的样子。"""
    with _open() as con:
        con.execute("BEGIN")
        p = con.execute("SELECT * FROM projects WHERE id = ?", (pid,)).fetchone()
        return _row(p), [_row(r) for r in con.execute("SELECT * FROM steps WHERE project_id = ? ORDER BY rowid", (pid,)).fetchall()]


def pass_gate(pid: str, step: str, **values: Any) -> None:
    """这一关过了，项目接着走。两张表一起改，不然中间来问的人会看到半新半旧的样子。"""
    now, values = time.time(), _pack(values)
    with _open() as con:
        con.execute("UPDATE steps SET status = 'done', updated_at = ? WHERE project_id = ? AND name = ? AND item = ''", (now, pid, step))
        con.execute(f"UPDATE projects SET {', '.join(f'{k} = ?' for k in values)}, updated_at = ? WHERE id = ?", [*values.values(), now, pid])


def take_next() -> dict | None:
    """取一个排队的项目，顺手标成在跑，两个 worker 不会拿到同一个。"""
    for row in _find("SELECT id FROM projects WHERE status = 'queued' ORDER BY updated_at LIMIT 5"):
        if _change("projects", {"id": row["id"], "status": "queued"}, {"status": "running", "error": None, "runner": os.getpid(), "updated_at": time.time()}):
            return project(row["id"])
    return None


def requeue_interrupted() -> int:
    """上次跑到一半断掉的（跑它的那个程序已经不在了），重新排队，从断点接着做。"""
    lost = [r["id"] for r in _find("SELECT id, runner FROM projects WHERE status = 'running'") if not alive(r["runner"])]
    return sum(_change("projects", {"id": pid, "status": "running"}, {"status": "queued"}) for pid in lost)


def alive(process: int | None) -> bool:
    if not process:
        return False
    if settings.WINDOWS:
        return _alive_on_windows(process)
    try:
        os.kill(process, 0)                     # 0 不是真的结束它，只是问问还在不在
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    return True


def _alive_on_windows(process: int) -> bool:
    """Windows 上不能用 os.kill 问，会真的打断它。编号还会很快分给别的程序，所以顺便看看是不是 Python。"""
    from ctypes import WinDLL, byref, create_unicode_buffer, wintypes

    system = WinDLL("kernel32", use_last_error=True)
    system.OpenProcess.restype = wintypes.HANDLE
    system.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    system.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    system.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, wintypes.LPDWORD]
    system.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = system.OpenProcess(0x1000 | 0x100000, False, process)          # 只要“查名字”和“问结束没有”两样权限
    if not handle:
        return False
    try:
        name, size = create_unicode_buffer(1024), wintypes.DWORD(1024)
        running = system.WaitForSingleObject(handle, 0) == 0x102            # 等 0 秒，没等到它结束，就是还在跑
        return running and bool(system.QueryFullProcessImageNameW(handle, 0, name, byref(size))) and "python" in Path(name.value).name.lower()
    finally:
        system.CloseHandle(handle)


# ---- 步骤 ----
def step(pid: str, name: str, item: str = "") -> dict | None:
    return next(iter(_find("SELECT * FROM steps WHERE project_id = ? AND name = ? AND item = ?", pid, name, item)), None)


def steps(pid: str) -> list[dict]:
    return _find("SELECT * FROM steps WHERE project_id = ? ORDER BY rowid", pid)


def save_step(pid: str, name: str, item: str = "", **values: Any) -> None:
    values["updated_at"] = time.time()
    where = {"project_id": pid, "name": name, "item": item}
    if not _change("steps", where, values):
        _write("steps", {**where, "status": "waiting", **values})


# ---- 模型调用 ----
def start_call(pid: str, step: str, item: str, role: str, model: str, fingerprint: str | None = None, note: str | None = None,
               billed_s: float | None = None) -> int:
    return _write("model_calls", {"project_id": pid, "step": step, "item": item, "role": role, "model": model, "fingerprint": fingerprint,
                                  "status": "submitting", "note": note, "billed_s": billed_s, "started_at": time.time()})


def change_call(call_id: int, **values: Any) -> None:
    if values.get("status") in ("succeeded", "failed"):
        values["finished_at"] = time.time()
    _change("model_calls", {"id": call_id}, values)


def open_call(pid: str, fingerprint: str) -> dict | None:
    """同样的请求已经提交过、还没失败的那一次。有就接着等它，不重复花钱。"""
    return next(iter(_find("SELECT * FROM model_calls WHERE project_id = ? AND fingerprint = ? AND external_id IS NOT NULL AND status != 'failed' "
                           "ORDER BY id DESC LIMIT 1", pid, fingerprint)), None)


def calls(pid: str) -> list[dict]:
    return _find("SELECT * FROM model_calls WHERE project_id = ? ORDER BY id", pid)
