"""所有兼容 OpenAI Chat Completions 写法的大模型。换一家只改 models.yaml 的 base_url 和密钥名。"""
from pathlib import Path

import httpx
from pydantic import BaseModel

from app.providers.common import JsonLLM, ProviderError, data_uri, send


class ChatLLM(JsonLLM):
    def __init__(self, entry: dict, env: dict[str, str], retries: int):
        self.name = self.model = entry["model"]
        self.base = (env.get(entry.get("base_url_env", "")) or entry.get("base_url") or "https://api.openai.com/v1").rstrip("/")
        self.params, self.strict = dict(entry.get("params", {})), bool(entry.get("json_schema"))
        self.retries = retries
        self.web = httpx.Client(timeout=600, headers={"Authorization": f"Bearer {env[entry['env'][0]]}"})

    def write(self, prompt: str) -> str:
        return self._say(prompt, [])

    def _json(self, prompt: str, schema: type[BaseModel], images: list[Path]) -> str:
        kind = {"type": "json_schema", "json_schema": {"name": schema.__name__, "schema": schema.model_json_schema()}} if self.strict else {"type": "json_object"}
        return self._say(prompt, images, response_format=kind)

    def _say(self, prompt: str, images: list[Path], **more) -> str:
        content = [{"type": "text", "text": prompt}] + [{"type": "image_url", "image_url": {"url": data_uri(p)}} for p in images]
        body = {"model": self.model, "messages": [{"role": "user", "content": content if images else prompt}], **self.params, **more}
        choice = send(self.web, "POST", f"{self.base}/chat/completions", self.model, self.retries, json=body).json()["choices"][0]
        said = choice["message"]
        if said.get("refusal"):
            raise ProviderError(f"{self.model} 不肯回答：{said['refusal'][:300]}")
        if choice.get("finish_reason") == "length":
            raise ProviderError(f"{self.model} 的输出太长，被截断了。把 models.yaml 里它的上限调大")
        return (said.get("content") or "").strip()


def make(entry: dict, settings, role: str) -> ChatLLM:
    return ChatLLM(entry, settings.env, settings.app["retry"]["network"])
