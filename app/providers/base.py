"""四个位置的接口。流程代码只认这里的方法，不知道背后是哪一家。"""
from collections.abc import Callable
from pathlib import Path
from typing import Protocol, TypeVar

from pydantic import BaseModel

from app.schemas import VideoCaps, VideoJob, VideoMode, VideoRequest

T = TypeVar("T", bound=BaseModel)


class LLM(Protocol):
    def ask(self, prompt: str, schema: type[T], images: list[Path] = [], check: Callable[[T], list[str]] | None = None) -> T:
        """要求只输出 JSON，用 schema 校验。不合格就把错误带回去重问，最多两次。

        check 返回内容上的问题（空列表就是没问题），同样带回去重问。问完还有问题时返回问题最少的一份，由流程决定怎么办。
        """

    def write(self, prompt: str) -> str:
        """要一段普通文字，例如生图提示词。"""


class ImageModel(Protocol):
    def draw(self, prompt: str, size: tuple[int, int], out: Path, refs: list[Path] = []) -> Path: ...


class VideoModel(Protocol):
    caps: VideoCaps

    def tier(self, mode: VideoMode, want: str) -> str: ...     # 要的分辨率没有时，实际用哪一档
    def submit(self, req: VideoRequest) -> str: ...            # 返回外部任务编号，马上存库
    def poll(self, job_id: str) -> VideoJob: ...
    def download(self, job_id: str, out: Path) -> Path: ...
