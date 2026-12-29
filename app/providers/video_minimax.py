"""MiniMax 官方的 H3。https://platform.minimax.io/docs/api-reference/video-generation-v2-create"""
from app.providers.video_content import ContentVideo
from app.schemas import VideoRequest


class MiniMaxVideo(ContentVideo):
    create = "/v2/video_generation"
    query = "/v2/query/video_generation"

    def _body(self, req: VideoRequest) -> dict:
        return super()._body(req) | {"resolution": req.resolution.upper()}

    def _id(self, data: dict) -> str:
        return data["task_id"]

    def _task(self, job_id: str) -> dict:
        return super()._task(job_id)["task"]

    def _url(self, task: dict) -> str | None:
        return (task.get("content") or {}).get("url")


def make(entry: dict, settings, role: str) -> MiniMaxVideo:
    base = settings.env.get(entry.get("base_url_env", "")) or "https://api.minimax.io"
    return MiniMaxVideo(entry, base, settings.env, settings.app["retry"]["network"])
