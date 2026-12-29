"""读配置、.env 和提示词。每次用到都重新读，改完文件不用重启。"""
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path

import yaml
from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
WINDOWS = sys.platform == "win32"
INSTALLER, STARTER = ("Windows安装.bat", "Windows启动.bat") if WINDOWS else ("新电脑先点这个.command", "启动.command")


@dataclass(frozen=True)
class Settings:
    env: dict[str, str]                         # 只来自 .env，不看系统环境变量。不许打印，也不许返回给前端
    models: dict
    app: dict
    form: dict


def _yaml(name: str) -> dict:
    return yaml.safe_load((ROOT / "config" / name).read_text(encoding="utf-8")) or {}


def _address(key: str, value: str) -> str:
    """忘了写 https:// 的替他补上；从浏览器地址栏复制时多带的 #…、?… 去掉。"""
    if not key.endswith(("_URL", "_ENDPOINT", "_PUBLIC_BASE")):
        return value
    value = re.split(r"[#?]", value)[0].rstrip("/")
    if "://" in value:
        return value
    return ("http://" if re.match(r"localhost|[\d.]+(:|/|$)", value) else "https://") + value


def load() -> Settings:
    env = {k: _address(k, v.strip()) for k, v in dotenv_values(ROOT / ".env").items() if v and v.strip()}
    models = _yaml("models.yaml")
    env |= {k: env[other] for k, other in models.get("same_as", {}).items() if k not in env and other in env}
    return Settings(env=env, models=models, app=_yaml("app.yaml"), form=_yaml("brief_form.yaml"))


def fill(text: str, values: dict, where: str = "提示词") -> str:
    """把 {{名字}} 换成值，值是数据格式时换成它的 JSON Schema。少给了变量就报错，不能让 {{}} 漏进提示词。"""
    def put(m: re.Match) -> str:
        if m[1] not in values:
            raise KeyError(f"{where} 里有 {{{{{m[1]}}}}}，但程序没给这个变量")
        value = values[m[1]]
        return json.dumps(value.model_json_schema(), ensure_ascii=False) if isinstance(value, type) else str(value)

    return re.sub(r"\{\{(\w+)\}\}", put, text)


def table(name: str) -> dict:
    """取 prompts/ 里的一份 yaml。"""
    return yaml.safe_load((ROOT / "prompts" / name).read_text(encoding="utf-8"))


def prompt(name: str, **values) -> str:
    """取 prompts/ 里的一段，填好变量。"""
    return fill((ROOT / "prompts" / name).read_text(encoding="utf-8"), values, f"prompts/{name}").strip()
