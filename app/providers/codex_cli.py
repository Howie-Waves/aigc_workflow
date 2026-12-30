"""本机 ChatGPT 应用自带的 Codex。用应用里登录好的账号，不用密钥，花的是订阅的额度。文字和画图都能做。

只适合自己开发时用：它认的是这台电脑上的这一个账号。上线给别人用，要换成正式的接口。
"""
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from fractions import Fraction
from pathlib import Path

from PIL import Image
from pydantic import BaseModel

from app.providers.common import JsonLLM, ProviderError, log_detail, save

PATIENCE_S = 360          # 一次最多等多久。平时几十秒，最久两分半；偶尔有一次会一直没有回应
ASKS = 2                  # 没有回应的，最多问几次
OFFLINE_S = 120           # 断了网，最多等它自己恢复多久
SEATS = threading.BoundedSemaphore(6)       # 几个项目一起做时，最多同时开几个，再多电脑会卡，也容易被限速
TRIES = 3                 # 画出来的宽高比不对，最多画几次
DRAW = """用 image_gen 工具画一张图，只画一张，不要检查，也不要重画。画完只回一个“好”字。
{refs}两条横线之间是提示词，一字不改地传给它，不要翻译、补充或缩短：
----
整张图是{way}，宽高比 {ratio}，画面铺满，不留边。参考图的宽高比不一样也不用管。
{prompt}
----"""


class Codex(JsonLLM):
    def __init__(self, entry: dict):
        self.name, self.model, self.command = "ChatGPT", entry["model"], entry["command"]
        self.options = [x for name in entry["disable"] for x in ("--disable", name)]
        self.options += [x for key, value in entry.get("params", {}).items() for x in (f"--{key}", str(value))]

    def write(self, prompt: str) -> str:
        return self._run(prompt)[0]

    def _json(self, prompt: str, schema: type[BaseModel], images: list[Path]) -> str:
        return self._run(prompt, images, schema)[0]

    def draw(self, prompt: str, size: tuple[int, int], out: Path, refs: list[Path] = []) -> Path:
        ratio = Fraction(*size)
        listed = "".join(f"图片 {n}：{p.resolve()}\n" for n, p in enumerate(refs, 1))
        ask = DRAW.format(prompt=prompt, way="横版宽屏，宽大于高" if ratio > 1 else "竖版，高大于宽", ratio=f"{ratio.numerator}:{ratio.denominator}",
                          refs=listed and f"参考图照下面的顺序，全部放进 referenced_image_paths：\n{listed}")
        for _ in range(TRIES):
            said, thread = self._run(ask)
            folder = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex") / "generated_images" / thread       # 它只会存到这里，搬走
            made = sorted(folder.glob("*.png"), key=lambda p: p.stat().st_mtime) if thread else []
            if not made:
                raise ProviderError(f"{self.name} 没有画出图：{said[:300] or '什么都没说'}")
            save(made[-1].read_bytes(), out)
            shutil.rmtree(folder)
            with Image.open(out) as img:        # 尺寸是它自己定的，偶尔会照着参考图画成竖的，硬塞进横屏会变形
                if abs(img.width / img.height / float(ratio) - 1) < 0.1:
                    return out
        raise ProviderError(f"{self.name} 画了 {TRIES} 次，宽高比都不是 {ratio.numerator}:{ratio.denominator}。重做这一张")

    def _run(self, prompt: str, images: list[Path] = [], schema: type[BaseModel] | None = None) -> tuple[str, str]:
        """返回它最后说的话，和这次对话的编号。

        只让它答题：在一个空文件夹里跑，只读，不读用户自己的设置，不留对话记录。断网重试由它自己做。
        """
        env = {k: v for k, v in os.environ.items() if k not in ("OPENAI_API_KEY", "OPENAI_BASE_URL", "CODEX_API_KEY")}       # 只用应用里登录的账号
        with tempfile.TemporaryDirectory() as empty, tempfile.TemporaryDirectory() as side:
            answer, shape, asked = Path(side) / "answer.txt", Path(side) / "schema.json", Path(side) / "prompt.txt"
            asked.write_text(prompt, encoding="utf-8")
            command = [self.command, "exec", *(x for p in images for x in ("-i", str(p.resolve()))), "--json", "--ephemeral", "--ignore-user-config", "--ignore-rules",
                       "--no-subagents", "--skip-git-repo-check", "--sandbox", "read-only", "--cd", empty, "--model", self.model, *self.options, "--output-last-message", str(answer)]
            if schema:
                shape.write_text(json.dumps(strict(schema.model_json_schema()), ensure_ascii=False), encoding="utf-8")
                command += ["--output-schema", str(shape)]
            for _ in range(ASKS):
                with SEATS:
                    if done := self._wait([*command, "-"], asked, env):
                        break
                log_detail("chatgpt", f"等了 {PATIENCE_S} 秒没有回应")
            else:
                raise ProviderError(f"{self.name} 问了 {ASKS} 次都没有回应，每次等了 {PATIENCE_S // 60} 分钟。过一会儿再点“接着做”，做好的不会重来")
            code, out, err = done
            events = [json.loads(x) for x in out.splitlines() if x.startswith("{")]
            said = answer.read_text(encoding="utf-8").strip() if answer.exists() else ""
        thread = next((e["thread_id"] for e in events if e.get("type") == "thread.started"), "")
        told = [str(e.get("message") or (e.get("error") or {}).get("message") or "") for e in events if e.get("type") in ("error", "turn.failed")]
        if code or not said:
            where = log_detail("chatgpt", err or out)
            told = told or re.findall(r"^Error: (.+)", err, re.M)       # 还没开始答就退出的，原因写在这边
            why = told[-1][:300] if told else f"{where}。先打开 ChatGPT 应用，看看是不是要重新登录"
            raise ProviderError(plain(self.name, why) or f"{self.name} 没有答上来：{why}")
        return said, thread

    def _wait(self, command: list[str], asked: Path, env: dict[str, str]) -> tuple[int, str, str] | None:
        """等它答完，等太久了就算了，返回空的。连不上网时它不报错也不退出，会一直等下去，所以边等边看它最后说的是什么。"""
        began, lost = time.time(), None
        with asked.open("rb") as prompt, subprocess.Popen(command, stdin=prompt, stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding="utf-8", env=env) as p:
            try:
                while True:
                    try:
                        out, err = p.communicate(timeout=2)
                        return p.returncode, out, err
                    except subprocess.TimeoutExpired as e:
                        now, last = time.time(), (e.output or b"").strip().rsplit(b"\n", 1)[-1]
                        lost = (lost or now) if b"waiting for network" in last else None
                        if lost and now - lost > OFFLINE_S:
                            raise ProviderError(plain(self.name, "waiting for network")) from e
                        if now - began > PATIENCE_S:
                            p.kill()
                            return None
            except BaseException:
                p.kill()
                raise


def plain(name: str, why: str) -> str:
    """最常碰到的几种毛病，它只说英文。换成人话，说清楚怎么办。认不出来就返回空的。"""
    if re.search(r"\b(401|unauthorized|log ?in|logged in|sign ?in)\b", why, re.I):
        return f"{name} 没登录，或者登录过期了。打开这台电脑上的 {name} 应用登录好，再点“接着做”"
    if re.search(r"waiting for network|routing discovery failed|connection (failed|refused)|error sending request|stream disconnected|\bdns\b", why, re.I):
        return f"连不上 {name}，或者中途断了。先看看这台电脑能不能上网，再点“接着做”，做好的不会重来"
    if "usage limit" not in why.lower():
        return ""
    said = re.search(r"try again (at|in) (.+?)\.?\s*$", why, re.I)
    clock = said and re.fullmatch(r"(\d+):(\d+) ([AP])M", said[2])
    when = f"要等到 {int(clock[1]) % 12 + 12 * (clock[3] == 'P'):02d}:{clock[2]} 才恢复" if clock else f"恢复的时间它说是 {said[1]} {said[2]}" if said else "过几个小时会恢复"
    return f"{name} 的额度用完了，{when}。到时候点“接着做”，做好的不会重来"


def strict(shape: object, names: bool = False) -> object:
    """它要的格式更死板：每一项都得写出来，不许多写，也不许有默认值。names 表示这一层的键是字段名，不是格式的说明。"""
    if isinstance(shape, list):
        return [strict(x) for x in shape]
    if not isinstance(shape, dict):
        return shape
    out = {k: strict(v, k in ("properties", "$defs")) for k, v in shape.items() if names or k != "default"}
    return out if names or "properties" not in out else out | {"required": list(out["properties"]), "additionalProperties": False}


def make(entry: dict, settings, role: str) -> Codex:
    return Codex(entry)
