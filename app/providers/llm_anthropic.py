"""Claude，用官方 SDK。它不收思考预算和温度，都不传。"""
import base64
from pathlib import Path

import anthropic
from pydantic import BaseModel

from app.providers.common import JsonLLM, ProviderError, image_bytes


class Claude(JsonLLM):
    def __init__(self, entry: dict, env: dict[str, str], retries: int):
        self.name = self.model = entry["model"]
        # 地址写全，免得 SDK 去读电脑上的环境变量。断网和对方忙，SDK 自己会重试
        self.client = anthropic.Anthropic(api_key=env["ANTHROPIC_API_KEY"], base_url=env.get(entry.get("base_url_env", "")) or "https://api.anthropic.com", max_retries=retries)
        self.params = dict(entry.get("params", {}))
        # 模型拒答时由服务端换一个模型接着答。走第三方网关不认这个参数时，把 models.yaml 里的 fallbacks 删掉
        self.betas = {"betas": ["server-side-fallback-2026-07-01"]} if "fallbacks" in self.params else {}

    def write(self, prompt: str) -> str:
        return self._say(prompt, [])

    def _json(self, prompt: str, schema: type[BaseModel], images: list[Path]) -> str:
        return self._say(prompt, images, output_config={"format": {"type": "json_schema", "schema": anthropic.transform_schema(schema)}})

    def _say(self, prompt: str, images: list[Path], **more) -> str:
        content: list[dict] = []
        for path in images:
            data, mime = image_bytes(path, 1568)
            content.append({"type": "image", "source": {"type": "base64", "media_type": mime, "data": base64.b64encode(data).decode()}})
        content.append({"type": "text", "text": prompt})
        try:                                     # 边写边收，写得再长也不会因为等太久而断开
            with self.client.beta.messages.stream(model=self.model, max_tokens=32000, messages=[{"role": "user", "content": content}],
                                                  **self.betas, **self.params, **more) as stream:
                r = stream.get_final_message()
        except anthropic.AuthenticationError as e:
            raise ProviderError("ANTHROPIC_API_KEY 不对，或者已经失效") from e
        except anthropic.RateLimitError as e:
            raise ProviderError(f"{self.model} 的调用太频繁，或者额度用完了") from e
        except anthropic.APIStatusError as e:
            raise ProviderError(f"{self.model} 退回了请求（{e.status_code}）：{e.message[:600]}") from e
        except anthropic.APIConnectionError as e:
            raise ProviderError(f"连不上 {self.model}：{e}") from e
        text = "".join(b.text for b in r.content if b.type == "text")
        if r.stop_reason == "refusal":
            raise ProviderError(f"{self.model} 不肯回答这个请求")
        if r.stop_reason == "max_tokens":
            raise ProviderError(f"{self.model} 的输出太长，被截断了")
        return text                              # 格式没对上（schema_enforcement_failed）时，交给 ask 校验和重问


def make(entry: dict, settings, role: str) -> Claude:
    return Claude(entry, settings.env, settings.app["retry"]["network"])
