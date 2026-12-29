"""千问 Image，走它兼容 OpenAI 的写法。参考图放扩展字段 image，返回的链接 24 小时失效。"""
from pathlib import Path

import httpx

from app.providers.common import data_uri, fetch, send


class QwenImage:
    def __init__(self, entry: dict, env: dict[str, str], retries: int):
        self.model, self.params, self.retries = entry["model"], dict(entry.get("params", {})), retries
        self.url = env["DASHSCOPE_BASE_URL"].rstrip("/").removesuffix("/compatible-mode/v1") + "/compatible-mode/v1/images/generations"
        self.web = httpx.Client(timeout=600, headers={"Authorization": f"Bearer {env['DASHSCOPE_API_KEY']}"})
        self.plain = httpx.Client(timeout=300)     # 下载结果不带密钥

    def draw(self, prompt: str, size: tuple[int, int], out: Path, refs: list[Path] = []) -> Path:
        w, h = size
        shrink = min(1.0, (2048 * 2048 / (w * h)) ** 0.5)
        body = {"model": self.model, "prompt": prompt, "size": f"{int(w * shrink)}x{int(h * shrink)}", "n": 1, **self.params}
        if refs:                                   # 一张传字符串，多张传数组，没有就不能带这个字段
            images = [data_uri(p) for p in refs]
            body["image"] = images[0] if len(images) == 1 else images
        r = send(self.web, "POST", self.url, self.model, self.retries, json=body)
        return fetch(self.plain, r.json()["data"][0]["url"], out, self.model, self.retries)


def make(entry: dict, settings, role: str) -> QwenImage:
    return QwenImage(entry, settings.env, settings.app["retry"]["network"])
