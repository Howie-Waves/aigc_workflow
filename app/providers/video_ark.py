"""火山方舟的 Seedance。https://docs.volcengine.com/docs/ark/seedance-2-5-and-2-6"""
from app.providers.video_content import ContentVideo
from app.schemas import VideoMode, VideoRequest

KIND = {VideoMode.reference: "reference", VideoMode.multi_shot: "reference", VideoMode.edit: "edit", VideoMode.extend: "extend"}


class ArkVideo(ContentVideo):
    create = query = "/contents/generations/tasks"

    def _body(self, req: VideoRequest) -> dict:
        body = super()._body(req) | {"watermark": False}
        if kind := KIND.get(req.mode):          # 写明是哪种任务，免得它按提示词猜错
            body["omni_reference_task_type"] = kind
        if kind != "reference":                 # 首尾帧、改视频、续拍，画幅都只能跟着素材走
            body["ratio"] = "adaptive"
        if kind == "edit":                      # 改视频时长也跟着原片
            body["duration"] = -1
        return body

    def _url(self, task: dict) -> str | None:
        return (task.get("content") or {}).get("video_url")


def make(entry: dict, settings, role: str) -> ArkVideo:
    base = settings.env.get(entry.get("base_url_env", "")) or entry["base_url"]
    return ArkVideo(entry, base, settings.env, settings.app["retry"]["network"])
