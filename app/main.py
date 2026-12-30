"""HTTP 接口。只收请求、改数据库，真正的活由 worker 做。没有登录，所以只能开在本机。

返回的格式都在 views.py。前端是另一个独立的程序，在 web/ 里，只通过这些接口打交道。
"""
import shutil
import tempfile
import traceback
from contextlib import contextmanager
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, Query, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, create_model

from app import db, documents, projects, settings, storage, views
from app.media.ffmpeg import MediaError
from app.providers.common import ProviderError, log_detail
from app.providers.registry import MissingInfo
from app.schemas import Brief, ProductCard, Storyboard

db.moved()
app = FastAPI(title="AI 电商视频", description="从零生成带货视频，或者把参考视频里的产品换成自己的。做不了的时候，detail 里是能直接给用户看的原因。",
              generate_unique_id_function=lambda route: route.name, responses={"default": {"model": views.Problem, "description": "做不了，detail 是原因"}})
if origins := settings.load().app["web"]["origins"]:
    app.add_middleware(CORSMiddleware, allow_origins=origins, allow_methods=["*"], allow_headers=["*"])

ERRORS = {MissingInfo: 501, projects.NotFound: 404, projects.Busy: 409, ProviderError: 502, MediaError: 400, ValueError: 400}


async def _explain(request: Request, e: Exception) -> JSONResponse:
    code = next((code for kind, code in ERRORS.items() if isinstance(e, kind)), 500)
    detail = str(e) if code != 500 else f"程序自己出错了（{type(e).__name__}）。{log_detail('errors', ''.join(traceback.format_exception(e)))}"
    return JSONResponse({"detail": detail}, status_code=code)


async def _malformed(request: Request, e: RequestValidationError) -> JSONResponse:
    return JSONResponse({"detail": "；".join(f"{'.'.join(map(str, x['loc'][1:])) or '内容'} 填得不对：{x['msg']}" for x in e.errors()[:5])}, status_code=422)


for kind in (*ERRORS, Exception):
    app.add_exception_handler(kind, _explain)
app.add_exception_handler(RequestValidationError, _malformed)

Role = Literal["vision", "writer", "image", "video"]
BriefChange = create_model("BriefChange", __doc__="只带要改的。raw_prompt 是用户改过的整段提示词，script 是用户改过的脚本。",
                           **{k: (f.annotation | None, None) for k, f in Brief.model_fields.items() if k != "max_cuts"})


class NewProject(BaseModel):
    kind: Literal["create", "swap"]
    assets: list[str]                                       # 先用 POST /api/assets 上传，这里填返回的编号
    brief: Brief = Brief()                                  # 只带用户选过的，没带的用默认值
    models: dict[Role, str] = {}                            # 不填就用默认的
    source_rights: Literal["own", "others"] | None = None   # swap 必填：参考视频是自己的或有授权，还是别人的


class Analysis(BaseModel):
    old_product: str | None = None                          # 要被换掉的是哪个东西
    plan: dict[int, Literal["keep", "swap"]] = {}           # 第几个镜头换不换


class Redo(BaseModel):
    model: str | None = None                                # 顺便换一个模型


class RedoShot(Redo):
    what: Literal["picture", "video"] | None = None         # 重画图，还是重新生成视频。不填就看现在做到哪了


def changed(body: BaseModel) -> dict:
    return {k: v for k, v in body.model_dump(exclude_unset=True).items() if v is not None}


@contextmanager
def received(f: UploadFile):
    """上传的文件先落到一个临时文件里。返回它的位置，和用户那边的文件名。"""
    name = Path(f.filename or "").name
    with tempfile.NamedTemporaryFile(suffix=Path(name).suffix, delete_on_close=False) as tmp:
        shutil.copyfileobj(f.file, tmp)
        tmp.close()                             # 写完先关上，Windows 不许同一个文件开着又打开一次。用完照样自动删
        yield Path(tmp.name), name


# ---- 新建之前 ----
@app.get("/api/health", summary="干活的程序开着没有")
def health() -> views.Health:
    return views.Health(worker=projects.working())


@app.get("/api/options", summary="新建项目时能选什么，文件最大能多大")
def options() -> views.Options:
    return views.options()


@app.post("/api/assets", summary="上传产品图、参考视频")
def upload(files: list[UploadFile]) -> list[views.Asset]:
    out = []
    for f in files:
        with received(f) as (path, name):
            out.append(views.asset(db.asset(storage.add_upload(path, name))))
    return out


@app.post("/api/scripts", summary="把脚本文件变成文字。给用户看过、改过，再放进新建项目的 brief.script")
def read_script(file: UploadFile) -> views.ScriptText:
    with received(file) as (path, name):
        return views.ScriptText(name=name, text=documents.read(path, name))


@app.get("/api/models", summary="四个位置各有哪些模型、能不能用、缺什么")
def models() -> dict[Role, views.Role]:
    return views.models()


@app.get("/api/brief-form", summary="引导模式的题目。选项要等认完产品才有，见项目里的 questions")
def brief_form() -> dict[Literal["questions"], list[views.Question]]:
    return settings.load().form


# ---- 项目 ----
@app.post("/api/projects", summary="新建项目", status_code=201)
def new_project(body: NewProject) -> views.Project:
    return views.project(projects.new(body.kind, body.assets, body.brief, body.models, body.source_rights))


@app.get("/api/projects", summary="最近的项目，新的在前")
def list_projects(limit: int = Query(24, ge=1, le=100), offset: int = Query(0, ge=0)) -> list[views.ProjectRow]:
    return views.listing(limit, offset)


@app.get("/api/projects/{pid}", summary="当前状态、每一步的结果")
def project(pid: str) -> views.Project:
    return views.project(pid)


@app.delete("/api/projects/{pid}", summary="从列表里拿掉。文件不删", status_code=204)
def hide_project(pid: str) -> None:
    projects.hide(pid)


@app.post("/api/projects/{pid}/resume", summary="从停下的地方接着做。已经做好的不会重做，也不会重复花钱")
def resume(pid: str) -> views.Project:
    projects.redo(pid)
    return views.project(pid)


# ---- 改 ----
@app.post("/api/projects/{pid}/suggestions", summary="引导模式：换一批人群和开头的选项")
def suggestions(pid: str) -> list[views.Question]:
    return projects.suggestions(pid)


@app.put("/api/projects/{pid}/brief", summary="交引导模式的回答，或者改拼好的提示词、改脚本")
def edit_brief(pid: str, body: BriefChange) -> views.Project:
    projects.edit_brief(pid, changed(body))
    return views.project(pid)


@app.post("/api/projects/{pid}/prompt/preview", summary="看拼好的提示词，不保存")
def preview(pid: str, body: BriefChange | None = None) -> views.Prompt:
    return views.Prompt(prompt=projects.preview(pid, changed(body) if body else {}))


@app.put("/api/projects/{pid}/product", summary="改认出来的产品资料，改完会接着做")
def edit_product(pid: str, body: ProductCard) -> views.Project:
    projects.edit_product(pid, body)
    return views.project(pid)


@app.put("/api/projects/{pid}/storyboard", summary="改分镜。改完要确认 storyboard 这一步才接着做")
def edit_storyboard(pid: str, body: Storyboard) -> views.Project:
    projects.edit_storyboard(pid, body)
    return views.project(pid)


@app.put("/api/projects/{pid}/analysis", summary="换产品：改旧产品的说法，或者指定某个镜头换不换")
def edit_analysis(pid: str, body: Analysis) -> views.Project:
    projects.edit_analysis(pid, body.old_product, body.plan)
    return views.project(pid)


# ---- 确认和重做 ----
@app.post("/api/projects/{pid}/steps/{step}/confirm", summary="过闸门")
def confirm(pid: str, step: str) -> views.Project:
    projects.confirm(pid, step)
    return views.project(pid)


@app.post("/api/projects/{pid}/steps/{step}/redo", summary="重做这一步，可以换模型。上次失败的，会从断的地方接着做")
def redo(pid: str, step: str, body: Redo | None = None) -> views.Project:
    projects.redo(pid, step, body.model if body else None)
    return views.project(pid)


@app.post("/api/projects/{pid}/shots/{index}/redo", summary="只重做一个镜头，可以换模型")
def redo_shot(pid: str, index: int, body: RedoShot | None = None) -> views.Project:
    body = body or RedoShot()
    projects.redo_shot(pid, index, body.what, body.model)
    return views.project(pid)


# ---- 文件 ----
@app.get("/api/files/{asset_id}", summary="取文件。w：要一张这么宽的小图，视频会给其中一帧。save：用这个名字存到用户电脑上")
def file(asset_id: str, w: Literal["320", "640", "1280"] | None = None, save: str | None = None, v: str | None = None) -> FileResponse:
    asset = db.asset(asset_id)
    if not asset or not Path(asset["path"]).exists():
        raise projects.NotFound("没有这个文件")
    path = storage.small(Path(asset["path"]), int(w)) if w else Path(asset["path"])
    # 网址里带着改动时间 v，内容变了网址就变，所以浏览器可以一直存着
    return FileResponse(path, filename=save, headers={"Cache-Control": "private, max-age=31536000, immutable"} if v else None)
