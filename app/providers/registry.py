"""挑模型。只看配置和 .env，不认识任何一家的名字。"""
import importlib
import shutil
from collections.abc import Callable, Mapping
from pathlib import Path
from urllib.parse import urlsplit

WORKFLOWS = Path(__file__).resolve().parents[2] / "workflows"
ROLES = {"vision": "看图认产品", "writer": "写分镜和提示词", "image": "生图", "video": "生视频"}
WORK = ROLES | {"music": "配乐"}                  # 配乐不用用户挑，所以不算在上面四个里
STORAGE = ("S3_ENDPOINT", "S3_BUCKET", "S3_ACCESS_KEY", "S3_SECRET_KEY")      # 对象存储，少一项就传不上去


class MissingInfo(RuntimeError):
    """缺信息，不是程序坏了。接口返回 501，命令行直接显示这句话。"""


def title(cfg: dict, name: str) -> str:
    """给用户看的名字。"""
    return cfg["models"][name].get("title", name)


def named(cfg: dict, said: str) -> str:
    """用户点名时说的可能是给他看的名字，换成清单里的名字。"""
    return next((k for k, e in cfg["models"].items() if e.get("title") == said), said)


def tiers(entry: dict, env: Mapping[str, str]) -> list[str]:
    """能拍哪几档清晰度。空的是多大都行。"""
    site = env.get(entry.get("base_url_env", ""), "").split("://")[-1].split("/")[0].split(":")[0]          # 忘了写 https:// 的也认得出
    return next((v for k, v in entry.get("resolutions_at", {}).items() if f".{site}".endswith(f".{k}")), entry.get("resolutions", []))


def abilities(entry: dict) -> set[str]:
    caps = entry.get("caps", {})
    out = set(caps.get("modes", []))
    if entry.get("sees_images"):
        out.add("sees_images")
    if caps.get("max_ref_videos") or "edit" in out:
        out.add("video_input")
    return out


def blocked(entry: dict, env: Mapping[str, str], needs: set[str]) -> str | None:
    """这个模型现在为什么不能用。能用就返回 None。"""
    if lacking := needs - abilities(entry):
        return f"不支持 {'、'.join(sorted(lacking))}"
    required = list(entry["env"])
    if "video_input" in needs and entry["caps"].get("video_input_needs_public_url"):
        required += STORAGE                     # 要传视频给它，就得先有对象存储
    if missing := [k for k in required if not env.get(k)]:
        return f"缺 {'、'.join(missing)}"
    if (there := env.get(entry.get("base_url_env", ""))) and "only_at" in entry and urlsplit(there).hostname != entry["only_at"]:
        return "现在填的是中转站，不用。换成官方的密钥和地址就能用"
    if entry.get("command") and not shutil.which(entry["command"]):
        return "这台电脑上没装"
    if wrong := [k for k in required if k.endswith("_URL") and any(c.isspace() for c in env[k])]:
        return f"{'、'.join(wrong)} 填的不是网址，要 https:// 开头的那种"
    for mode in needs & set(entry.get("workflows", {})):
        folder = WORKFLOWS / entry["workflows"][mode]
        if not (folder / "workflow.api.json").exists():
            return f"缺 workflows/{folder.name}/workflow.api.json"
    return None


def pick(cfg: dict, role: str, env: Mapping[str, str], want: str | None = None, needs: set[str] = frozenset(),
         refuse: Callable[[dict], str | None] = lambda entry: None) -> str:
    """返回模型在清单里的名字。want 是用户点名的。needs 里可以放 sees_images、video_input，和 edit 这类视频模式。refuse 是额外的规则检查，返回不能用的原因。"""
    want = named(cfg, want) if want else None
    if want and role not in cfg["models"].get(want, {}).get("roles", []):
        raise ValueError(f"{title(cfg, want) if want in cfg['models'] else want} 不能用来{WORK[role]}")
    reasons, unset = [], True
    for name in [want] if want else cfg["prefer"][role]:
        reason = blocked(cfg["models"][name], env, needs) or refuse(cfg["models"][name])
        if reason is None:
            return name
        reasons.append(f"{title(cfg, name)} {reason}")
        unset = unset and reason.startswith("缺")
    if not want and unset and (tip := cfg.get("missing", {}).get(role)):        # 哪家都还没填：告诉他填哪一样就行，不列一长串
        raise MissingInfo(tip)
    raise MissingInfo(f"{WORK[role]}还没有能用的模型：{'；'.join(reasons)}。怎么配看 配置说明.md")


def make(name: str, role: str, settings):
    """按清单里的名字造出一个能用的模型。驱动文件叫什么，也写在清单里。"""
    entry = settings.models["models"][name]
    if theirs := settings.env.get(entry.get("model_env", "")):
        entry = entry | {"model": theirs}
    return importlib.import_module(f"app.providers.{entry['driver']}").make(entry, settings, role)
