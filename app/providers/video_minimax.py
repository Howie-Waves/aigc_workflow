"""MiniMax 官方的 H3。https://platform.minimax.io/docs/api-reference/video-generation-v2-create"""
import base64
import io
import math
import re
import tempfile
from pathlib import Path

from PIL import Image, ImageOps

from app.media import ffmpeg
from app.providers.common import ProviderError, data_uri, on_white, send
from app.providers.video_content import ContentVideo
from app.schemas import VideoRequest

# 官方规定的：图和视频每边多少、宽比高多少、参考视频几秒。压小一点再传：一次请求最多 64 MB，它自己也只按 768P 上下来看
SIDE, SHAPE, SECONDS = (256, 1920), (0.4, 2.5), (2, 15)
CLIP_SIDE, CLIP_RATE = 768, "12M"
RATIOS = {"21:9": 9 / 21, "16:9": 9 / 16, "4:3": 3 / 4, "1:1": 1, "3:4": 4 / 3, "9:16": 16 / 9}           # 能拍的几种画幅，高是宽的几倍


class MiniMaxVideo(ContentVideo):
    create = "/v2/video_generation"
    query = "/v2/query/video_generation"
    hints = {
        401: "密钥不对，或者跟网址不是同一个站的。国际站的密钥配 https://api.minimax.io，国内站的配 https://api.minimaxi.com，两边不通用。重新填：运行 uv run python -m app.cli setup。",
        402: "MiniMax 账户里的钱不够了。去它的网站充值，再点“接着做”，做好的部分不会重来。",
        422: "没通过 MiniMax 的内容审核。换一张图，或者把说法改一改再试。",
        429: "MiniMax 说太快了，等一两分钟再点“接着做”。"}
    reasons = {"1008": "账户里的钱不够了，去充值再接着做。", "1026": "没通过 MiniMax 的内容审核，换一张图或者改一改说法。", "1027": "拍出来的画面没通过 MiniMax 的内容审核，再拍一次，或者改一改说法。"}

    def hello(self) -> str | None:
        """这把密钥能不能用。只是看一眼任务清单，不花钱。"""
        try:
            send(self.web, "GET", self.base + self.query, self.model, self.retries, hints=self.hints, params={"page_num": 1, "page_size": 1})
        except ProviderError as e:
            if e.code not in (404, 405):
                raise
            return "这个网址不让提前查，拍第一条时才知道行不行"

    def _body(self, req: VideoRequest) -> dict:
        ratio = req.ratio
        if req.ref_videos:                      # 照着一段视频改的，画幅跟它最接近
            info = ffmpeg.probe(req.ref_videos[0])
            ratio = min(RATIOS, key=lambda x: abs(math.log(info.width / info.height * RATIOS[x])))
        return super()._body(req) | {"resolution": req.resolution.upper(), "ratio": ratio}

    def _id(self, data: dict) -> str:
        return data["task_id"]

    def _task(self, job_id: str) -> dict:
        return super()._task(job_id)["task"]

    def _url(self, task: dict) -> str | None:
        return (task.get("content") or {}).get("url")

    def _image(self, path: Path) -> str:
        """太长太扁的两边补白，太小的放大，太大的缩小。"""
        with Image.open(path) as img:
            img = on_white(ImageOps.exif_transpose(img))
        w, h = img.size
        if not SHAPE[0] <= w / h <= SHAPE[1]:
            img = ImageOps.pad(img, (max(w, round(h * SHAPE[0]) + 1), max(h, round(w / SHAPE[1]) + 1)), Image.LANCZOS, color="white")
        k = min(max(1.0, SIDE[0] / min(img.size)), SIDE[1] / max(img.size))
        if k != 1:
            img = img.resize((max(SIDE[0], round(img.width * k)), max(SIDE[0], round(img.height * k))), Image.LANCZOS)
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=94)
        return f"data:image/jpeg;base64,{base64.b64encode(buf.getvalue()).decode()}"

    def _video(self, path: Path) -> str:
        with tempfile.TemporaryDirectory(dir=path.parent) as side:
            return data_uri(ffmpeg.lighter(path, Path(side) / "up.mp4", CLIP_SIDE, SECONDS, CLIP_RATE))


def make(entry: dict, settings, role: str) -> MiniMaxVideo:
    base = re.sub(r"/(v\d+|anthropic)(/.*)?$", "", settings.env[entry["base_url_env"]])          # 从文档里抄来的，后面常常多带一截 /v1，前面忘了写 https://
    return MiniMaxVideo(entry, base if "://" in base else f"https://{base}", settings.env, settings.app["retry"]["network"])
