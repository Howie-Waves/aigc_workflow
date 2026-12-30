"""各家驱动共用的东西：联网重试、图片转码、要 JSON 就校验再重问。"""
import base64
import io
import re
import time
from collections.abc import Callable
from pathlib import Path
from typing import TypeVar

import httpx
from PIL import Image, ImageOps
from pydantic import BaseModel, ValidationError

from app import settings

T = TypeVar("T")
BUSY = {408, 429, 500, 502, 503, 504, 529}
HINTS = {401: "密钥不对，检查 .env 里这一家的密钥有没有贴全、贴错行。", 402: "账户里的钱不够了，去它的网站充值，再点“接着做”。"}


class ProviderError(RuntimeError):
    """模型那边退回来的错。这句话会直接给用户看。code：对方给的状态码，没连上的是 0。"""

    def __init__(self, text: str, code: int = 0):
        super().__init__(text)
        self.code = code


def send(web: httpx.Client, method: str, url: str, who: str, retries: int = 2, once: bool = False, private: Callable[[str], str] | None = None, hints: dict[int, str] = {}, **kw) -> httpx.Response:
    """发请求。网络断、对方忙，就等一会儿再试。

    once 用在提交视频任务上：请求可能已经到了对方那里才断网，重发会花两份钱，所以只有确定没连上、或对方明说没收时才重试。
    private 用在内部服务上：退回来的原文不能给用户看，由它收走，换成一句能给用户看的话。
    hints：这一家的哪个状态码该怎么办，写在它的原文前面。
    """
    for n in range(retries + 1):
        last, began = n == retries, time.time()
        try:
            r = web.request(method, url, **kw)
        except (httpx.ConnectError, httpx.ConnectTimeout) as e:
            if last:
                raise ProviderError(f"连不上{who}：{private(str(e)) if private else e}") from e
        except httpx.TransportError as e:
            log_detail("network", f"{who} 第 {n + 1} 次没等到回应，等了 {time.time() - began:.0f} 秒：{type(e).__name__}")
            if once:
                raise ProviderError(f"提交给 {who} 时断网了，不确定对方收到没有。去它的控制台看一眼有没有这个任务，再决定要不要重做") from e
            if last:
                raise ProviderError(f"{who} 一直没有回应：{type(e).__name__}") from e
        else:
            if r.status_code < 400:
                if "html" in r.headers.get("content-type", "") and r.content[:200].lstrip().startswith(b"<"):       # 网址填错时，对方常常照样说“好”，回来的却是一张网页
                    raise ProviderError(f"{who} 回来的是一张网页，不是数据。{private(r.text) if private else '多半是 .env 里的网址填错了'}")
                return r
            if last or r.status_code not in ({429} if once else BUSY):
                raise ProviderError(f"{who} 退回了请求（{r.status_code}）：{private(r.text) if private else (HINTS | hints).get(r.status_code, '') + explain(r)}", r.status_code)
        time.sleep(2 ** n * 2)
    raise AssertionError("走不到这里")


def explain(r: httpx.Response) -> str:
    try:
        body = r.json()
    except ValueError:
        return r.text[:600]
    err = body.get("error", body) if isinstance(body, dict) else body
    if not isinstance(err, dict):
        return str(err)[:600]
    say, code = str(err.get("message") or err)[:600], str(err.get("code") or err.get("type") or "")
    return f"{say}（{code}）" if code and code not in say else say         # 有的中转站只在 code 里写原因


def log_detail(name: str, text: str) -> str:
    """不能给用户看的细节（节点名、工作流）只写进本机的日志，返回一句告诉他去哪看。"""
    path = settings.DATA / "logs" / f"{name}.log"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(f"--- {time.strftime('%Y-%m-%d %H:%M:%S')}\n{text[:20000]}\n")
    return f"细节在 data/logs/{name}.log"


def lines(name: str) -> int:
    """480p、2k 这种叫法，短边是多少。"""
    n = int(re.match(r"\d+", name)[0])
    return {2: 1440, 4: 2160}[n] if name.lower().endswith("k") else n


def nearest_tier(want: str, have: list[str]) -> str:
    """没有要的那一档，就往上取最近的；再往上也没有，就用最高的。"""
    enough = [x for x in have if lines(x) >= lines(want)]
    return min(enough, key=lines) if enough else max(have, key=lines)


def save(data: bytes, out: Path) -> Path:
    """先写临时文件再改名，断在半路也不会留下坏文件。"""
    out.parent.mkdir(parents=True, exist_ok=True)
    part = out.with_name(out.name + ".part")
    part.write_bytes(data)
    part.replace(out)
    return out


def fetch(web: httpx.Client, url: str, out: Path, who: str, retries: int = 2) -> Path:
    """各家给的链接大多 24 小时就失效，拿到马上存下来。"""
    return save(send(web, "GET", url, who, retries, follow_redirects=True).content, out)


def on_white(img: Image.Image) -> Image.Image:
    """透明的地方垫白，不然会变黑。"""
    if img.mode in ("RGBA", "LA", "P"):
        img = img.convert("RGBA")
        img = Image.alpha_composite(Image.new("RGBA", img.size, "white"), img)
    return img.convert("RGB")


def image_bytes(path: Path, max_side: int = 2048) -> tuple[bytes, str]:
    """摆正方向、缩到够用的大小。带透明的存 PNG，其余存 JPEG。"""
    img = ImageOps.exif_transpose(Image.open(path))
    clear = img.mode in ("RGBA", "LA", "P") and img.convert("RGBA").getextrema()[3][0] < 255
    img = img.convert("RGBA" if clear else "RGB")
    img.thumbnail((max_side, max_side), Image.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, "PNG") if clear else img.save(buf, "JPEG", quality=94)
    return buf.getvalue(), "image/png" if clear else "image/jpeg"


def data_uri(path: Path, max_side: int = 2048) -> str:
    if path.suffix.lower() in (".mp4", ".mov"):
        return f"data:video/mp4;base64,{base64.b64encode(path.read_bytes()).decode()}"
    data, mime = image_bytes(path, max_side)
    return f"data:{mime};base64,{base64.b64encode(data).decode()}"


def pick_json(text: str) -> str:
    """有的模型会在 JSON 外面包一层 ```，或者前后多说两句。"""
    if m := re.search(r"```(?:json)?\s*(.*?)```", text, re.S):
        text = m[1]
    a, b = text.find("{"), text.rfind("}")
    return text[a:b + 1] if 0 <= a < b else text


class JsonLLM:
    """ask 的统一做法。子类实现 _json（要 JSON）和 write（要普通文字）。"""
    name = "大模型"

    def _json(self, prompt: str, schema: type[BaseModel], images: list[Path]) -> str:
        raise NotImplementedError

    def ask(self, prompt: str, schema: type[T], images: list[Path] = [], check: Callable[[T], list[str]] | None = None) -> T:
        best: tuple[int, T] | None = None
        now, wrong = prompt, ""
        for _ in range(3):
            text = pick_json(self._json(now, schema, images))
            try:
                got = schema.model_validate_json(text)
                bad = check(got) if check else []
                if not bad:
                    return got
                if best is None or len(bad) < best[0]:
                    best = (len(bad), got)
                wrong = "；".join(bad)
            except ValidationError as e:
                wrong = "；".join(f"{'.'.join(map(str, x['loc'])) or '整体'}：{x['msg']}" for x in e.errors()[:8])
            now = f"{prompt}\n\n你上一次的输出是：\n{text[:12000]}\n\n不合格的地方：{wrong}\n把这些地方改好，重新输出完整的 JSON，不要写别的话。"
        if best:
            return best[1]
        raise ProviderError(f"{self.name} 连着三次没按格式输出：{wrong[:500]}")
