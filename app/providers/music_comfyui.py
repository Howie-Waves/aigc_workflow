"""用同一台 ComfyUI 做配乐。提交、问进度跟做视频一样，只是填的格子和拿回来的文件不同。"""
import json
import random
import time
import uuid
from pathlib import Path

import httpx
import yaml

from app.providers.common import ProviderError, save
from app.providers.registry import WORKFLOWS
from app.providers.video_comfyui import WHO, ComfyUIVideo, explain


class ComfyUIMusic(ComfyUIVideo):
    def __init__(self, base_url: str, folder: Path, retries: int, free_first: bool):
        self.base, self.folder, self.retries, self.free_first = base_url.rstrip("/"), folder, retries, free_first
        self.web = httpx.Client(timeout=120, trust_env=False)

    def compose(self, tags: str, bpm: int, key: str, seconds: float, out: Path, wait_s: float = 600) -> Path:
        rules = yaml.safe_load((self.folder / "map.yaml").read_text(encoding="utf-8"))
        prefix = f"job{uuid.uuid4().hex[:12]}"
        graph = self._fill(json.loads((self.folder / "workflow.api.json").read_text(encoding="utf-8")), rules,
                           {"tags": tags, "bpm": bpm, "key": key, "seconds": seconds, "seed": random.randrange(2**31), "file_prefix": prefix})
        if self.free_first:
            self._ask("POST", "/api/free", json={"unload_models": True, "free_memory": False})
            time.sleep(2)
        job = f"{self._ask('POST', '/api/prompt', once=True, json={'prompt': graph, 'client_id': prefix}).json()['prompt_id']}:{prefix}"
        until = time.time() + wait_s
        while (state := self.poll(job)).status == "running":
            if time.time() > until:
                raise ProviderError("配乐等太久了")
            time.sleep(2)
        if state.status != "succeeded":
            raise ProviderError(state.error)
        for node in self._job(job)["outputs"].values():
            for f in node.get("audio", []):
                r = self.web.get(f"{self.base}/api/view", params={k: f.get(k, "") for k in ("filename", "subfolder", "type")}, timeout=300)
                if r.status_code == 200 and len(r.content) > 10_000:
                    return save(r.content, out)
        raise ProviderError(f"{WHO}跑完了，但没找到音乐文件。{explain('music')}")


def make(entry: dict, settings, role: str) -> ComfyUIMusic:
    return ComfyUIMusic(settings.env["COMFY_URL"], WORKFLOWS / entry["workflow"], settings.app["retry"]["network"], bool(entry.get("free_first")))
