"""云端视频模型里最常见的一种写法：素材都放进 content[]，用 role 说明是什么。各家只在细节上不同，由子类补。"""
from pathlib import Path

import httpx

from app import storage
from app.providers.common import ProviderError, data_uri, fetch, nearest_tier, send
from app.providers.registry import tiers
from app.schemas import VideoCaps, VideoJob, VideoMode, VideoRequest

STATUS = {"queued": "queued", "running": "running", "succeeded": "succeeded"}       # 其余的都算失败
WHY = {"cancelled": "任务被取消了", "expired": "任务排队太久，过期了"}
GONE = {400, 404, 410}                          # 拿编号去查，对方说没有这个任务


class ContentVideo:
    create: str                                 # 建任务的路径
    query: str                                  # 查任务的路径，后面接编号
    hints: dict[int, str] = {}                  # 哪个状态码该怎么办
    reasons: dict[str, str] = {}                # 任务没做成时，对方给的错误号是什么意思

    def __init__(self, entry: dict, base: str, env: dict[str, str], retries: int):
        self.model, self.base, self.env, self.retries = entry["model"], base.rstrip("/"), env, retries
        self.caps, self.tiers, self.params = VideoCaps(**entry["caps"]), tiers(entry, env), dict(entry.get("params", {}))
        self.web = httpx.Client(timeout=180, headers={"Authorization": f"Bearer {env[entry['env'][0]]}"})
        self.plain = httpx.Client(timeout=600)  # 下载结果不带密钥

    def tier(self, mode: VideoMode, want: str) -> str:
        return nearest_tier(want, self.tiers)

    def submit(self, req: VideoRequest) -> str:
        if req.keyframes:
            raise ValueError(f"{self.model} 不能把图钉在时间点上，分镜图要放进 ref_images")
        if (most := self.caps.max_prompt) and len(req.prompt) > most:
            raise ProviderError(f"提示词有 {len(req.prompt)} 个字符，{self.model} 最多收 {most} 个")
        r = send(self.web, "POST", self.base + self.create, self.model, self.retries, once=True, hints=self.hints, json=self._body(req))
        return self._id(r.json())

    def poll(self, job_id: str) -> VideoJob:
        try:
            task = self._task(job_id)
        except ProviderError as e:
            if e.code in GONE:                  # 一直问下去也不会有。算失败，下次就重新交一个
                return VideoJob(status="failed", error=f"{self.model} 那边查不到这个任务了，要重新拍。{e}")
            raise
        status, why = STATUS.get(task["status"], "failed"), task.get("error") or {}
        error = self.reasons.get(str(why.get("code")), "") + (why.get("message") or WHY.get(task["status"]) or "对方没说原因")
        return VideoJob(status=status, error=None if status != "failed" else f"{self.model} 没做出来：{error}")

    def download(self, job_id: str, out: Path) -> Path:
        """每次都重新问一遍地址，因为链接会过期。"""
        url = self._url(self._task(job_id))
        if not url:
            raise ProviderError(f"{self.model} 说做完了，但没给视频地址")
        return fetch(self.plain, url, out, self.model, self.retries)

    # ---- 子类可以改的地方 ----
    def _body(self, req: VideoRequest) -> dict:
        return {"model": self.model, "content": self._content(req), "duration": round(req.duration_s), "resolution": req.resolution,
                "ratio": req.ratio, "generate_audio": req.audio, **self.params}

    def _id(self, data: dict) -> str:
        return data["id"]

    def _task(self, job_id: str) -> dict:
        return send(self.web, "GET", f"{self.base}{self.query}/{job_id}", self.model, self.retries, hints=self.hints).json()

    def _url(self, task: dict) -> str | None:
        raise NotImplementedError

    def _image(self, path: Path) -> str:
        return data_uri(path)

    def _video(self, path: Path) -> str:
        return storage.publish(path, self.env) if self.caps.video_input_needs_public_url else data_uri(path)

    # ---- 共用 ----
    def _content(self, req: VideoRequest) -> list[dict]:
        images = [(p, "first_frame") for p in [req.first_frame] if p] + [(p, "last_frame") for p in [req.last_frame] if p]
        images += [(p, "reference_image") for p in req.ref_images]
        videos = [p for p in (req.source_video, req.lead_in, *req.ref_videos) if p]
        return [{"type": "text", "text": req.prompt},
                *({"type": "image_url", "image_url": {"url": self._image(p)}, "role": role} for p, role in images),
                *({"type": "video_url", "video_url": {"url": self._video(p)}, "role": "reference_video"} for p in videos)]
