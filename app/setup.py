"""帮人把 .env 填好，再查一遍能不能用。只在自己的终端里跑；密钥输入时不显示，也不打印出来。"""
import getpass
import json
import re
import shutil
import subprocess
import sys
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit

import httpx

from app import settings
from app.providers.common import ProviderError
from app.providers.registry import WORKFLOWS, MissingInfo, make, pick

ENV = settings.ROOT / ".env"
MINE, MINE_IMAGE, APP, H3, GPU = "my-api", "my-api-image", "chatgpt", "h3-official", "h3-comfyui"          # models.yaml 里的名字
SITES = {"国际站": ("https://api.minimax.io", "https://platform.minimax.io/console/keys"), "国内站": ("https://api.minimaxi.com", "https://platform.minimax.cn")}       # Base URL，和拿密钥的网页


# ---- 问 ----
def ask(if_needed: bool = False) -> None:
    """if_needed：打开程序时用的。填过用什么拍视频，就什么也不问；没填过，只问还缺的。"""
    new = not ENV.exists()
    if if_needed and not new and films():
        return
    if not sys.stdin.isatty():
        if not if_needed:
            raise ValueError("这个命令要在终端里跑，因为要问你几个问题")
        if new:                                 # 不是双击打开的，没法问，先照样打开
            shutil.copy(settings.ROOT / ".env.example", ENV)
        return
    if new or not if_needed:
        print("\n一共两件事：用谁来想和画，用谁来拍。随时按 control + C 退出，下次再来。")
        ask_mind()
    else:
        print("\n还差一件事：用谁来拍视频。")
    ask_camera(settings.load().env)
    print("\n查一遍能不能用。")
    if not check() and if_needed:
        input("\n看清楚了按回车，先把程序打开：")


def ask_mind() -> None:
    print("\n【1】看图、写分镜、画图，用哪种？\n  1. 这台电脑上登录好的 ChatGPT 应用。不用密钥，花你订阅的额度\n  2. 中转站，或 OpenAI 官方接口。填一个地址和一把密钥，按用量付费")
    said = choose("选 1 或 2：", "12")
    if not ENV.exists():                        # 答了第一个问题才建。没答就退出的，下次从头问
        shutil.copy(settings.ROOT / ".env.example", ENV)
    have = settings.load().env
    if said == "2":
        ask_api(have)
    elif have.get("API_KEY") and yes("你以前填过接口。改用 ChatGPT 的话，要把那几行停用（前面加 #，不会删掉）。好吗？"):
        switch_off(["API_KEY", "API_BASE_URL"])


def ask_camera(have: dict[str, str]) -> None:
    usual = "2" if have.get("COMFY_URL") and not have.get("MINIMAX_API_KEY") else "1"
    print("\n【2】拍视频，用哪种？\n  1. MiniMax H3 官方接口。填你自己的 Base URL 和 API Key，按秒收费，15 秒的片子大约 4 到 10 块钱\n  2. 自己租的显卡电脑，上面跑着 ComfyUI，按小时付租金")
    if choose(f"选 1 或 2（直接回车就是 {usual}）：", "12", usual) == "1":
        return ask_minimax(have)
    if have.get("MINIMAX_API_KEY") and yes("你以前填过 MiniMax 的密钥。改用自己的显卡电脑，要把那几行停用（前面加 #，不会删掉）。好吗？"):
        switch_off(["MINIMAX_API_KEY", "MINIMAX_BASE_URL"])
    kept = "。直接回车就用原来的" if have.get("COMFY_URL") else "。还没租就直接回车，以后再填"
    if url := input(f"网址在哪，看 配置说明.md 的第 2 步。\n把 ComfyUI 的网址贴在这里{kept}：").strip():
        write({"COMFY_URL": url})


def ask_minimax(have: dict[str, str]) -> None:
    url, key = have.get("MINIMAX_BASE_URL") or SITES["国际站"][0], have.get("MINIMAX_API_KEY", "")
    print("\n密钥在你自己的 MiniMax 账户里拿，要先注册、充值。两个站的密钥不通用，在哪个站拿的，就填哪个站的网址：")
    for name, (base, page) in SITES.items():
        print(f"  {name}：Base URL 是 {base}，拿密钥去 {page}")
    while True:
        url = input(f"Base URL（直接回车就用 {url}）：").strip() or url
        url = url if "://" in url else f"https://{url}"
        key = getpass.getpass(f"API Key。贴进来不会显示，贴完按回车（{'直接回车就用原来的' if key else '还没有就直接回车，以后再填'}）：").strip() or key
        if not key:
            return print("那先不填。填好之前拍不了视频，下次打开程序会再问你。")
        if (site := right_site(url, key)) != url:
            print(f"这把密钥是另一个站的，Base URL 已经替你换成 {site}")
            url = site
        write({"MINIMAX_BASE_URL": url, "MINIMAX_API_KEY": key})
        if step("Base URL 和 API Key 对得上", lambda: official(settings.load())) or not yes("再填一次吗？"):
            return


def right_site(url: str, key: str) -> str:
    """两个站常有人填反。填的那个站不认这把密钥，就问问 MiniMax 的另一个站，认的话就用那边的网址。别的网址不乱猜。"""
    bases = [base for base, _ in SITES.values()]
    others = [x for x in bases if urlsplit(x).hostname != urlsplit(url).hostname]
    for base in [url, *others] if len(others) < len(bases) else []:
        cfg = settings.load()
        cfg.env.update(MINIMAX_BASE_URL=base, MINIMAX_API_KEY=key)
        try:
            make(H3, "video", cfg).hello()
            return base
        except ProviderError as e:
            if e.code != 401:                   # 断网、没钱这些，不是填反了
                break
    return url


def ask_api(have: dict[str, str]) -> None:
    kept = "（直接回车就用原来的）"
    url = input(f"接口地址，中转站的一般以 /v1 结尾{kept if have.get('API_BASE_URL') else '。用官方的就填 https://api.openai.com/v1'}：").strip()
    key = getpass.getpass(f"密钥。贴进来不会显示，贴完按回车{kept if have.get('API_KEY') else ''}：").strip()
    image = getpass.getpass("画图用的密钥。跟上面是同一把就直接回车：").strip()
    write({k: v for k, v in {"API_BASE_URL": url, "API_KEY": key, "API_IMAGE_KEY": image}.items() if v})
    cfg = settings.load()
    if not (cfg.env.get("API_BASE_URL") and cfg.env.get("API_KEY")):
        raise ValueError("地址和密钥都要填。再运行一次就行")
    for title, name, key_name in (("看图和写分镜", MINE, "API_KEY"), ("画图", MINE_IMAGE, "API_IMAGE_KEY")):
        entry = cfg.models["models"][name]
        now, names = cfg.env.get(entry["model_env"]) or entry["model"], listed(cfg.env["API_BASE_URL"], cfg.env[key_name])
        near = [x for x in names or [] if ("image" in x.lower()) == (name == MINE_IMAGE)]
        if near:
            print(f"\n这把密钥能用的模型：{'、'.join(near[:40])}")
        if said := input(f"{title}用哪个模型？直接回车就用 {now}：").strip():
            write({entry["model_env"]: said})


def choose(text: str, allowed: str, usual: str = "") -> str:
    while (said := input(text).strip() or usual) not in list(allowed):
        pass
    return said


def yes(text: str) -> bool:
    return input(f"{text}（y 好 / n 不）：").strip().lower() in ("y", "yes", "好")


# ---- 改 .env ----
def write(values: dict[str, str]) -> None:
    """只改点名的几行，别的一个字不动。"""
    lines = ENV.read_text(encoding="utf-8").splitlines()
    for key, value in values.items():
        if re.search(r"[\r\n']", value):
            raise ValueError(f"{key} 里有不该有的符号，重新复制一次")
        line, at = f"{key}='{value}'", [n for n, x in enumerate(lines) if re.match(rf"\s*{key}\s*=", x)]
        for n in at:
            lines[n] = line
        if not at:
            lines.append(line)
    save(lines)


def switch_off(keys: list[str]) -> None:
    save([f"# {x}" if any(re.match(rf"\s*{k}\s*=", x) for k in keys) else x for x in ENV.read_text(encoding="utf-8").splitlines()])


def save(lines: list[str]) -> None:
    part = ENV.with_name(".env.part")
    part.touch(mode=0o600)                      # 里面有密钥，只让自己看
    part.write_text("\n".join(lines) + "\n", encoding="utf-8")
    part.replace(ENV)


# ---- 查 ----
def films() -> str | None:
    """现在默认用哪个模型拍视频。一个都没填好，就是没有。"""
    cfg = settings.load()
    try:
        return pick(cfg.models, "video", cfg.env)
    except MissingInfo:
        return None


def remind() -> str:
    """打开程序以后，黑色窗口里提醒的那句话。"""
    name = films()
    return settings.load().models["models"][name].get("remind", "") if name else "还没填 MiniMax H3 的 Base URL 和 API Key，现在拍不了视频。关掉这个窗口再打开，会再问你一次。"


def check() -> bool:
    cfg = settings.load()
    mine = bool(cfg.env.get("API_KEY") or cfg.env.get("API_BASE_URL"))
    if mine:
        print("\n看图、写分镜、画图：用你填的接口")
        good = [step("文字模型会回答", lambda: talk(cfg)), step("画图模型在清单里", lambda: draws(cfg))]
    else:
        print("\n看图、写分镜、画图：用这台电脑上的 ChatGPT 应用")
        good = [step("装了，也登录了", lambda: signed_in(cfg))]
    name, own = films(), bool(cfg.env.get("COMFY_URL"))
    if name in (None, H3):
        print("拍视频：MiniMax H3 官方接口")
        good.append(step("Base URL 和 API Key 对得上", lambda: official(cfg)))
    if own:
        print("拍视频和配乐：你自己的显卡电脑" if name == GPU else "配乐：你自己的显卡电脑。没开机的时候照样能拍，只是没有配乐")
        ready = step("连得上，要用的东西都在", lambda: gpu(cfg))
        good += [ready] if name == GPU else []
    elif cfg.app["edit"]["bgm"] == "auto":
        print(f"配乐：没有。{cfg.models['missing']['music']}")
    print("\n都好了。双击 启动.command 就能用。" if all(good) else "\n打 ✗ 的还不能用。改好以后再查一遍：uv run python -m app.cli check")
    return all(good)


def step(title: str, work: Callable[[], str | None]) -> bool:
    try:
        more = work()
    except (ProviderError, ValueError, OSError, httpx.HTTPError, httpx.InvalidURL) as e:
        print(f"  ✗ {title}：{e}")
        return False
    print(f"  ✓ {title}" + (f"。{more}" if more else ""))
    return True


def signed_in(cfg: settings.Settings) -> None:
    command = shutil.which(cfg.models["models"][APP]["command"])
    if not command:
        raise ValueError("没找到 ChatGPT 应用。去 https://chatgpt.com/download 下载，放进“应用程序”，打开并登录")
    if subprocess.run([command, "login", "status"], capture_output=True, timeout=30).returncode:
        raise ValueError("还没登录。打开 ChatGPT 应用登录好，再查一遍")


def talk(cfg: settings.Settings) -> str:
    for key in ("API_BASE_URL", "API_KEY"):
        if not cfg.env.get(key):
            raise ValueError(f".env 里的 {key} 还空着")
    model = make(MINE, "writer", cfg)
    if not model.write("只回一个字：好"):
        raise ValueError(f"{model.model} 什么都没回，换一个模型名试试")
    return f"现在用 {model.model}"


def draws(cfg: settings.Settings) -> str:
    """真画一张要花钱，所以只看清单里有没有。"""
    entry = cfg.models["models"][MINE_IMAGE]
    name = cfg.env.get(entry["model_env"]) or entry["model"]
    if not (cfg.env.get("API_BASE_URL") and cfg.env.get("API_IMAGE_KEY")):
        raise ValueError("先把接口地址和密钥填好")
    names = listed(cfg.env["API_BASE_URL"], cfg.env["API_IMAGE_KEY"])
    if names is None:
        return f"现在用 {name}。这家不给看清单，画第一张图时才知道行不行"
    if name not in names:
        raise ValueError(f"清单里没有 {name}。看看这家把画图模型叫什么，填到 .env 的 API_IMAGE_MODEL；或者这把密钥不能画图，要换一把填到 API_IMAGE_KEY")
    return f"现在用 {name}"


def listed(base: str, key: str) -> list[str] | None:
    """这把密钥能用哪些模型。不花钱。有的中转站不给看，就返回 None。"""
    try:
        r = httpx.get(f"{base.rstrip('/')}/models", headers={"Authorization": f"Bearer {key}"}, timeout=20)
        return sorted(x["id"] for x in r.json()["data"]) if r.status_code == 200 else None
    except (httpx.HTTPError, httpx.InvalidURL, ValueError, KeyError, TypeError):
        return None


def official(cfg: settings.Settings) -> str:
    """看一眼任务清单，不花钱。"""
    entry = cfg.models["models"][H3]
    if lost := [k for k in reversed(entry["env"]) if not cfg.env.get(k)]:
        raise ValueError(f".env 里的 {'、'.join(lost)} 还空着。运行 uv run python -m app.cli setup，照着填")
    try:
        return make(H3, "video", cfg).hello() or entry["remind"]
    except ProviderError as e:
        if e.code == 401:
            raise ValueError("它说密钥不对。重新复制一次，看贴全了没有；再看看 Base URL 跟密钥是不是同一个站的，国际站和国内站不通用") from e
        raise


def gpu(cfg: settings.Settings) -> str:
    base = cfg.env.get("COMFY_URL")
    if not base:
        raise ValueError(".env 里的 COMFY_URL 还空着。看 配置说明.md 的第 2 步")
    if not known(base, "KSampler"):
        raise ValueError("这个网址打开的不是 ComfyUI。要填点 WebUI-6006 打开的那个，不是 6008")
    kinds, files = needed()
    with ThreadPoolExecutor(6) as pool:         # 一次全要有几十兆，只问用得到的
        info = dict(zip(kinds, pool.map(lambda k: known(base, k), kinds)))
    has = json.dumps(info, ensure_ascii=False).replace("\\\\", "/")
    if lost := [k for k in kinds if not info[k]] + [f for f in files if f not in has]:
        raise ValueError("连上了，但少了东西，多半是镜像选得不对。少的是：" + "、".join(lost))
    return "记得不用的时候关机"


def known(base: str, kind: str) -> dict:
    """它有没有这个组件，有就返回说明。"""
    try:
        r = httpx.get(f"{base}/api/object_info/{kind}", timeout=30, trust_env=False)
        return r.json().get(kind) or {} if r.status_code == 200 else {}
    except httpx.HTTPError as e:
        raise ValueError("连不上。先去 AutoDL 看开机了没有；换过机器的话，网址也会变") from e
    except (ValueError, AttributeError):
        return {}


def needed() -> tuple[list[str], list[str]]:
    """工作流里要用到哪些组件和模型文件。"""
    kinds, files = {"LoraLoaderModelOnly"}, set()             # 小模型（LoRA）的清单在它那里
    for folder in {f for f in WORKFLOWS.iterdir() if (f / "workflow.api.json").exists()}:
        text = (folder / "workflow.api.json").read_text(encoding="utf-8")
        kinds |= {node["class_type"] for node in json.loads(text).values()} | set(re.findall(r"class_type: (\w+)", (folder / "map.yaml").read_text(encoding="utf-8")))
        files |= set(re.findall(r'"([^"]+\.safetensors)"', text))
    return sorted(kinds), sorted(files)
