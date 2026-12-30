"""把 ComfyUI 当成一个视频模型来用。

工作流的节点名只写在 workflows/*/map.yaml 里，这里只认“提示词、图、帧数”这些名字，换工作流不用改代码。
ComfyUI 没有登录，它的地址和节点名不能让用户看到，所以报错的细节只写进本机的日志。
"""
import copy
import fnmatch
import io
import json
import math
import random
import re
import time
import uuid
from pathlib import Path

import httpx
import yaml
from PIL import Image, ImageOps

from app.media import ffmpeg
from app.providers.common import ProviderError, log_detail, nearest_tier, save, send
from app.providers.registry import WORKFLOWS
from app.schemas import VideoCaps, VideoJob, VideoMode, VideoRequest

WHO = "自己部署的视频模型"


def explain(text: str) -> str:
    """原文里有节点名，只写进本机的日志。最常见的几种另外说一句人话。"""
    hints = {("missing_node_type", "does not exist"): "它少了要用的组件，多半是版本太旧，或者有插件没装。更新到最新版再试。",
             ("value_not_in_list",): "它找不到工作流里写的模型文件，多半是文件名不一样或者没下载。",
             ("OutOfMemory", "out of memory"): "显存不够，把 config/app.yaml 里的 max_take_s 调小试试。",
             ("<html", "<!DOCTYPE", "Cannot POST"): "这个地址打开的不是 ComfyUI。先看服务器开机了没有，再看 ComfyUI 启动了没有。都开着，就是 COMFY_URL 填成了控制面板的地址：要点 WebUI-6006 打开的那个，不是 6008。",
             ("Errno", "timed out", "handshake", "nodename"): "先看服务器开机了没有，再看这台电脑能不能上网。"}
    return next((say for words, say in hints.items() if any(w in text for w in words)), "") + log_detail("comfyui", text)


class ComfyUIVideo:
    def __init__(self, base_url: str, workflow_dirs: dict[str, Path], caps: VideoCaps, retries: int = 2, free_first: bool = False):
        self.base = base_url.rstrip("/")
        self.dirs = workflow_dirs                      # {"first_frame": 文件夹, ...}
        self.caps = caps
        self.retries, self.free_first = retries, free_first
        self.web = httpx.Client(timeout=120, trust_env=False)   # 直连，不走电脑上的代理

    # ---- 对外的方法 ----
    def tier(self, mode: VideoMode, want: str) -> str:
        rules = self._rules(mode)
        return nearest_tier(want, list(rules.get("sizes") or rules["short_sides"]))

    def submit(self, req: VideoRequest) -> str:
        folder, rules = self.dirs[req.mode], self._rules(req.mode)
        graph = json.loads((folder / "workflow.api.json").read_text(encoding="utf-8"))
        grid = rules["frame_grid"]
        frames = grid["plus"] + max(0, math.ceil((req.duration_s * grid["fps"] - grid["plus"]) / grid["step"] - 1e-6)) * grid["step"]
        prefix = f"job{uuid.uuid4().hex[:12]}"         # 每个任务一个独有的文件名，下载时靠它认
        length = frames / grid["fps"] if req.source_video else req.duration_s     # 素材节点按秒截原片，所以要够长；没有原片时别超过模型的上限
        values = {
            "prompt": req.prompt, "seconds": math.ceil(length), "frames": frames, "file_prefix": prefix,
            "seed": req.seed if req.seed is not None else random.randrange(2**31),   # 种子不换，每次出来都一样
        }
        if "sizes" in rules:
            size = rules["sizes"].get(req.resolution, {}).get(req.ratio)
            if size is None:
                raise ValueError(f"workflows/{folder.name}/map.yaml 的 sizes 里没有 {req.resolution} {req.ratio}，先加上")
            box = tuple(size[:2])
            values |= {"width": size[0], "height": size[1], "megapixels": size[2], "aspect": rules["aspects"][req.ratio]}
        else:                                          # 改视频：画幅跟着原视频走
            info = ffmpeg.probe(req.source_video)
            box = (info.width, info.height)
            values["short_side"] = rules["short_sides"][req.resolution]

        if req.first_frame:
            values["first_frame"] = self._image(req.first_frame, f"{prefix}_a.png", box)
        if req.mode == VideoMode.first_last and req.last_frame:
            values["last_frame"] = self._image(req.last_frame, f"{prefix}_b.png", box)
        if req.source_video:
            values["source_video"] = self._clip(req.source_video, f"{prefix}_src.mp4", grid["fps"], frames)
        values["ref_images"] = [self._image(p, f"{prefix}_r{n}.png") for n, p in enumerate(req.ref_images)]
        at = [min(frames - 1, max(0, round(k.at_s * grid["fps"]))) for k in req.keyframes]
        pinned = [self._image(k.image, f"{prefix}_k{n}.png", box) for n, k in enumerate(req.keyframes)]
        if "keyframes" in rules["inputs"]:             # 工作流自己有放静态图的格子
            values |= {"keyframes": pinned, "pin_frames": ", ".join(map(str, at))}

        graph = self._fill(graph, rules, values)
        if "pins" in rules:
            pins = [("image", name, frame) for name, frame in zip(pinned, at)]
            if req.lead_in:
                lead = round(self.caps.lead_in_s * grid["fps"])
                pins.insert(0, ("clip", self._clip(req.lead_in, f"{prefix}_lead.mp4", grid["fps"], lead, box), 0))
            graph = self._pin(graph, rules["pins"], pins)
        if self.free_first:
            # 只清显存。内存里的模型留着，不然每段都要从硬盘重读一遍，多花一两分钟
            self._ask("POST", "/api/free", json={"unload_models": True, "free_memory": False})
            time.sleep(2)                              # 它收到后要一小会儿才真的清掉
        r = self._ask("POST", "/api/prompt", once=True, json={"prompt": graph, "client_id": prefix})   # 哪个格子填错了，写在日志里
        return f"{r.json()['prompt_id']}:{prefix}"

    def poll(self, job_id: str) -> VideoJob:
        job = self._job(job_id)
        if not job:                                    # 没做完时查不到记录
            if self._waiting(job_id) or self._job(job_id):
                return VideoJob(status="running")
            return VideoJob(status="failed", error=f"{WHO}那边已经没有这个任务了，多半是中途重启过。重做这一步就会重新提交")
        if job["status"]["status_str"] != "success":
            return VideoJob(status="failed", error=f"{WHO}跑到一半出错了。{explain(json.dumps(job['status'].get('messages', [])[-1:], ensure_ascii=False))}")
        return VideoJob(status="succeeded")

    def download(self, job_id: str, out: Path) -> Path:
        job, prefix = self._job(job_id), job_id.split(":")[1]
        if not job:
            raise ProviderError(f"{WHO}那边找不到这个任务的结果了。重做这一步就会重新提交")
        for query in self._candidates(job["outputs"], prefix):
            r = self.web.get(f"{self.base}/api/view", params=query, timeout=600)
            if r.status_code == 200 and r.content[4:8] == b"ftyp":      # 确认真的是 mp4
                return save(r.content, out)
        raise ProviderError(f"{WHO}跑完了，但没认出视频文件。{explain(json.dumps(job['outputs'], ensure_ascii=False))}")

    # ---- 内部 ----
    def _rules(self, mode: VideoMode) -> dict:
        return yaml.safe_load((self.dirs[mode] / "map.yaml").read_text(encoding="utf-8"))

    def _ask(self, method: str, path: str, **kw) -> httpx.Response:
        return send(self.web, method, self.base + path, WHO, self.retries, private=explain, **kw)

    def _job(self, job_id: str) -> dict | None:
        pid = job_id.split(":")[0]
        return self._ask("GET", f"/api/history/{pid}").json().get(pid)

    def _waiting(self, job_id: str) -> bool:
        return job_id.split(":")[0] in self._ask("GET", "/api/queue").text

    def _image(self, path: Path, name: str, size: tuple[int, int] | None = None) -> str:
        buf = io.BytesIO()
        with Image.open(path) as img:
            img = ImageOps.exif_transpose(img).convert("RGB")
            if size:                                   # 先居中裁好，不然模型会把图拉变形
                img = ImageOps.fit(img, size, Image.LANCZOS)
            img.save(buf, "PNG")
        return self._upload(name, buf.getvalue(), "image/png")

    def _clip(self, path: Path, name: str, fps: int, frames: int, size: tuple[int, int] | None = None) -> str:
        """换成模型要的帧率和帧数，不够长就停在最后一帧。"""
        part = path.with_name(f".{name}")
        try:
            ffmpeg.cut(path, part, 0, frames / fps, fps=fps, size=size, pad=True)
            return self._upload(name, part.read_bytes(), "video/mp4")
        finally:
            part.unlink(missing_ok=True)

    def _upload(self, name: str, data: bytes, mime: str) -> str:
        """图和视频都走这个接口，字段名都叫 image。"""
        j = self._ask("POST", "/api/upload/image", data={"overwrite": "true"}, files={"image": (name, data, mime)}).json()
        return f"{j['subfolder']}/{j['name']}" if j.get("subfolder") else j["name"]

    @staticmethod
    def _fill(graph: dict, rules: dict, values: dict) -> dict:
        graph = copy.deepcopy(graph)

        def nodes(cls: str) -> list[dict]:
            return [n for n in graph.values() if n["class_type"] == cls]

        for rule in rules.get("clear", []):
            for node in nodes(rule["class"]):
                for key in fnmatch.filter(list(node["inputs"]), rule["field"]):
                    del node["inputs"][key]
        for key, value in values.items():
            spots = rules["inputs"].get(key)
            if spots is None:
                if value and key in ("first_frame", "last_frame", "source_video", "ref_images"):
                    raise ValueError(f"这个工作流没有放 {key} 的地方，map.yaml 里要先加上")
                continue
            for rule in spots if isinstance(spots, list) else [spots]:
                found = nodes(rule["class"])
                if not found:
                    raise ValueError(f"工作流里没有 {rule['class']}，map.yaml 和 workflow.api.json 对不上")
                for node in found:
                    if isinstance(value, list):
                        node["inputs"].update({rule["field"].format(n=n): v for n, v in enumerate(value)})
                    else:
                        node["inputs"][rule["field"]] = value
        return graph

    @staticmethod
    def _pin(graph: dict, rules: dict, pins: list[tuple[str, str, int]]) -> dict:
        """按 map.yaml 里 pins 的样子，一样一样串进去。"""
        prev = rules["between"]["from"]
        for n, (kind, file, frame) in enumerate(pins):
            names = {f"${k}": f"pin{n}_{k}" for k in rules[kind]}

            def put(x):
                if isinstance(x, list):
                    return [put(v) for v in x]
                return {"$file": file, "$frame": frame, "$prev": prev, **names}.get(x, x) if isinstance(x, str) else x

            for key, node in rules[kind].items():
                graph[names[f"${key}"]] = {"class_type": node["class_type"], "inputs": {k: put(v) for k, v in node["inputs"].items()}}
            prev = [names["$guide"], 0]
        node, field = rules["between"]["to"]
        graph[node]["inputs"][field] = prev
        return graph

    @staticmethod
    def _candidates(outputs: dict, prefix: str) -> list[dict]:
        """不同的输出节点报文件的方式不一样：先找标准写法，再按独有的文件名找，最后猜几个常见名字。"""
        found = []

        def walk(x):
            if isinstance(x, dict):
                if str(x.get("filename", "")).endswith(".mp4"):
                    found.append({k: x.get(k) or d for k, d in (("filename", ""), ("subfolder", ""), ("type", "output"))})
                x = list(x.values())
            if isinstance(x, list):
                for v in x:
                    walk(v)

        walk(outputs)
        sent = [x["filename"] for x in found if x["type"] == "input"]            # 交上去的参考片也会报回来，那不是拍好的
        names = [n for n in re.findall(prefix + r'[^"&/\\]*?\.mp4', json.dumps(outputs)) if n not in sent]
        names += [f"{prefix}_00001{end}.mp4" for end in ("", "_", "-audio")]
        made = [x for x in found if x["type"] == "output"] + [{"filename": n, "subfolder": "", "type": "output"} for n in names]
        return made + [x for x in found if x["type"] not in ("input", "output")]                 # 实在没有，才用预览的那份


def make(entry: dict, settings, role: str) -> ComfyUIVideo:
    dirs = {mode: WORKFLOWS / folder for mode, folder in entry["workflows"].items()}
    return ComfyUIVideo(settings.env["COMFY_URL"], dirs, VideoCaps(**entry["caps"]), settings.app["retry"]["network"], bool(entry.get("free_first")))
