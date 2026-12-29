"""GPT Image。有参考图走 edits，没有走 generations。官方返回 base64，有的中转站只给链接。"""
import base64
from pathlib import Path

import httpx

from app.providers.common import fetch, image_bytes, save, send


class GptImage:
    def __init__(self, entry: dict, env: dict[str, str], retries: int):
        self.model, self.params, self.retries = entry["model"], dict(entry.get("params", {})), retries
        self.base = (env.get(entry.get("base_url_env", "")) or "https://api.openai.com/v1").rstrip("/")
        self.web = httpx.Client(timeout=600, headers={"Authorization": f"Bearer {env[entry['env'][0]]}"})     # 复杂的图可能要两分钟

    def draw(self, prompt: str, size: tuple[int, int], out: Path, refs: list[Path] = []) -> Path:
        w, h = legal_size(*size)
        fields = {"model": self.model, "prompt": prompt, "size": f"{w}x{h}", **self.params}
        if refs:
            files = []
            for n, path in enumerate(refs):
                data, mime = image_bytes(path)
                files.append(("image[]", (f"ref{n + 1}.{mime.split('/')[1]}", data, mime)))
            r = send(self.web, "POST", f"{self.base}/images/edits", self.model, self.retries, data={k: str(v) for k, v in fields.items()}, files=files)
        else:
            r = send(self.web, "POST", f"{self.base}/images/generations", self.model, self.retries, json=fields)
        got = r.json()["data"][0]
        if got.get("b64_json"):
            return save(base64.b64decode(got["b64_json"]), out)
        with httpx.Client(timeout=300) as plain:         # 链接不一定是它自己家的，不带密钥去下载
            return fetch(plain, got["url"], out, self.model, self.retries)


def legal_size(w: int, h: int) -> tuple[int, int]:
    """宽高都要是 16 的倍数，最长边 3840，总像素 655,360～8,294,400。不合规就等比调到最近的合规尺寸。"""
    grow = max(1.0, (655_360 / (w * h)) ** 0.5)
    shrink = min(1.0, 3840 / max(w * grow, h * grow), (8_294_400 / (w * h * grow * grow)) ** 0.5)
    scale = grow * shrink
    step = (lambda v: -int(-v // 16) * 16) if grow > 1 else (lambda v: int(v // 16) * 16)
    return step(w * scale), step(h * scale)


def make(entry: dict, settings, role: str) -> GptImage:
    return GptImage(entry, settings.env, settings.app["retry"]["network"])
