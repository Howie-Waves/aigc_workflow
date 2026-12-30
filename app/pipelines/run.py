"""跑流程的底座，create 和 swap 共用。

- 每一步的输入算一个指纹。输入没变、结果还在，就跳过；变了才重做。所以改一处只重做它后面受影响的部分。
- 要用户确认的步骤，做完就停下。
- 视频任务先把外部编号存进数据库再等结果。程序断了重启，拿编号接着查，不重复提交，不重复花钱。
"""
import hashlib
import json
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import TypeVar

from pydantic import BaseModel

from app import db, policy, settings, storage
from app.media import ffmpeg
from app.providers import registry
from app.providers.common import ProviderError, lines
from app.schemas import VideoCaps, VideoRequest

T = TypeVar("T", bound=BaseModel)
# 后来才加的字段和它们的默认值。没用上的不算进指纹，不然加一个字段，以前做好的项目就全都要重做。以后加字段也写到这里
ADDED = {"script": None, "speak": None, "subtitles": None, "voice": "", "speaker": "", "person": None, "scene": 1, "people": [], "photo": 1, "scenes": [], "cast": [], "views": [], "size": ""}
APART = {"review", "resolution", "font"}       # 这几样不进要求的指纹：确不确认不影响结果；清晰度只影响拍和剪，字体只影响剪，那两步自己会算进去，前面的不用重做

TITLES = {
    "product_card": "看图认产品", "brief": "定要求", "storyboard": "写分镜", "looks": "拍定妆照", "sheet": "画分镜图", "keyframes": "切成每个镜头的画面", "clips": "生成视频",
    "ingest": "整理参考视频", "cut": "找切点", "analyze": "看懂每个镜头", "plan": "决定每个镜头怎么处理", "proof": "先换一张静态图", "swap_clips": "换整段视频",
    "conform": "对齐原片", "assemble": "剪辑成片",
}
ROLE = {"product_card": "vision", "analyze": "vision", "brief": "writer", "storyboard": "writer", "looks": "image", "sheet": "image", "keyframes": "image", "proof": "image",
        "clips": "video", "swap_clips": "video"}


def dressed(pid: str) -> bool:
    """有没有定妆照这一步。以前做的项目没有，分镜里也没写场景，还照原来的走。"""
    written = (db.step(pid, "storyboard") or {}).get("outputs")
    return not written or bool(written["data"].get("scenes"))


def straight(project: dict) -> bool:
    """用户的提示词直接交给视频模型，不写分镜。写的其实只是要求的，“定要求”那一步会认出来，改成先写分镜。"""
    brief = project["brief"]
    if brief["mode"] != "raw" or brief["raw_target"] != "video":
        return False
    settled = ((db.step(project["id"], "brief") or {}).get("outputs") or {}).get("data") or {}
    return settled.get("raw_prompt") != brief["raw_prompt"] or settled.get("raw_target") == "video"       # 提示词后来又改过的，上次认的不算


def order(project: dict) -> list[str]:
    """这个项目一共有哪几步。"""
    looks = ["looks"] if dressed(project["id"]) else []
    if project["kind"] == "create":
        middle = [] if straight(project) else ["storyboard", *looks, "sheet", "keyframes"]
        return ["product_card", "brief", *middle, "clips", "assemble"]
    head = ["product_card", "ingest", "cut", "analyze", "plan"]
    if policy.may_swap(project["source_rights"]):
        return [*head, "proof", "swap_clips", "conform", "assemble"]
    return [*head, "storyboard", *looks, "sheet", "keyframes", "clips", "assemble"]


def choose(cfg: settings.Settings, role: str, wanted: list[set[str]], mine: str | None = None, market: str | None = None, faces: bool = False) -> str:
    """挑一个模型。wanted 是几种要求，前面的优先。mine 是用户点名的，点了就只看它。"""
    first: Exception | None = None
    for needs in wanted:
        try:
            return registry.pick(cfg.models, role, cfg.env, mine, needs, (lambda e: policy.blocked(e, cfg.app, market, faces)) if role == "video" else lambda e: None)
        except registry.MissingInfo as e:
            first = first or e
    raise first


class Pause(Exception):
    """停下来等用户，不是出错。"""


@dataclass
class Job:
    """要视频模型做的一段。"""
    item: str
    inputs: Callable[[], object]                # 算指纹用。要等前一段做完才知道的，到时候再算
    request: Callable[[], VideoRequest]
    out: Path
    model: str
    least_s: float                              # 至少要做出多长才够用
    keep: dict = field(default_factory=dict)    # 跟结果存在一起的东西
    after: str | None = None                    # 要等哪一段做完才能开始


@dataclass
class Flight:
    """已经交出去、还没做完的一段。"""
    job: Job
    call: int
    external: str
    since: float
    lost: float | None = None                   # 从什么时候开始连不上


def known(x: object) -> object:
    """去掉没用上的新字段。"""
    if isinstance(x, list):
        return [known(v) for v in x]
    return {k: known(v) for k, v in x.items() if k not in APART and not (k in ADDED and v == ADDED[k])} if isinstance(x, dict) else x


def digest(*parts: object) -> str:
    def plain(x):
        if isinstance(x, BaseModel):
            return known(x.model_dump(mode="json"))
        if isinstance(x, Path):
            return storage.sha(x)
        raise TypeError(type(x))

    return hashlib.sha256(json.dumps(parts, default=plain, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:20]


class Run:
    def __init__(self, project: dict, say: Callable[[str], None] = print):
        self.pid, self.project, self.say = project["id"], project, say
        self.cfg = settings.load()
        self.app, self.edit = self.cfg.app, self.cfg.app["edit"]
        self.dir = storage.project_dir(self.pid)
        self.models: dict[str, str] = project["models"]
        self.choices: dict = project["choices"]
        self.keep: list[str] = self.choices.get("keep", [])                                                  # 这几步照用做好的，见 projects._kept
        self.market = project["brief"].get("market")
        self.resolution: str = project["brief"].get("resolution") or self.app["video"]["resolution"]       # 拍多清晰、成片多大，只看这里
        self.short_side = lines(self.resolution)
        font = project["brief"].get("font")
        self.font: str = font if font in self.app["fonts"] else self.edit["font"]                           # 画面上的字用哪种字体，名字见 config/app.yaml 的 fonts。选过的后来拿掉了，就用默认的
        self.review = project["brief"].get("review") is not False                                           # 以前做的项目没有这一项，都是逐步确认的
        paths = [Path(a["path"]) for a in map(db.asset, project["assets"]) if a]
        self.images = [p for p in paths if storage.kind_of(p.name) == "image"]
        self.videos = [p for p in paths if storage.kind_of(p.name) == "video"]
        self._made: dict = {}

    # ---- 模型 ----
    def choose(self, role: str, wanted: list[set[str]], faces: bool = False) -> str:
        """挑好以后记住，这个项目以后都用它。"""
        mine = self.models.get(role)
        if mine and faces and policy.blocked(self.entry(role), self.app, faces=True):
            self.say(f"画面里有真人脸，{self.title(mine)} 不收，自动换一个")
            mine = None
        try:
            name = choose(self.cfg, role, wanted, mine, self.market, faces)
        except registry.MissingInfo:            # 以前用的那个现在不能用了，换成默认的接着做。拍视频的不自动换：换一家可能要多花钱
            if not mine or role == "video":
                raise
            name = choose(self.cfg, role, wanted, None, self.market, faces)
            self.say(f"{self.title(mine)} 现在用不了，换成 {self.title(name)}")
        if self.models.get(role) != name:
            self.models[role] = name
            db.change_project(self.pid, models=self.models)
        return name

    def shot_model(self, index: int, wanted: list[set[str]], faces: bool = False) -> str | None:
        """用户重做这个镜头时另外点名的视频模型。"""
        name = self.choices.get("shot_model", {}).get(str(index))
        return choose(self.cfg, "video", wanted, name, self.market, faces) if name else None

    def entry(self, role: str, name: str | None = None) -> dict:
        return self.cfg.models["models"][name or self.models[role]]

    def title(self, name: str) -> str:
        return registry.title(self.cfg.models, name)

    def caps(self, name: str) -> VideoCaps:
        return VideoCaps(**self.entry("video", name)["caps"])

    def model(self, role: str, name: str | None = None):
        name = name or self.models[role]
        if (role, name) not in self._made:
            self._made[role, name] = registry.make(name, role, self.cfg)
        return self._made[role, name]

    @contextmanager
    def _logged(self, step: str, item: str, role: str):
        call = db.start_call(self.pid, step, item, role, self.models[role])
        try:
            yield
        except Exception as e:
            db.change_call(call, status="failed", error=str(e)[:2000])
            raise
        db.change_call(call, status="succeeded")

    def ask(self, step: str, prompt: str, schema: type[T], images: list[Path] = [], check=None, role: str = "writer", item: str = "") -> T:
        with self._logged(step, item, role):
            return self.model(role).ask(prompt, schema, images, check)

    def write(self, step: str, prompt: str, item: str = "") -> str:
        with self._logged(step, item, "writer"):
            text = self.model("writer").write(prompt).strip()
            if not text:
                raise ProviderError("写提示词的模型什么都没写，重做一次")
            return text

    def draw(self, step: str, prompt: str, size: tuple[int, int], out: Path, refs: list[Path] = [], item: str = "") -> Path:
        limit = self.entry("image").get("max_refs", 1)
        out.with_suffix(".txt").write_text(prompt, encoding="utf-8")
        with self._logged(step, item, "image"):
            return self.model("image").draw(prompt, size, out, refs[:limit])

    def each(self, work: Callable, items: list) -> list:
        """几件互不相干的小事一起做，结果按原来的顺序。"""
        with ThreadPoolExecutor(4) as pool:
            return list(pool.map(work, items))

    # ---- 步骤 ----
    def nonce(self, name: str) -> int:
        """用户点过几次重做。放进指纹里，点一次就会重做一次。"""
        return self.choices.get("redo", {}).get(name, 0)

    def path(self, name: str) -> Path:
        out = self.dir / name
        out.parent.mkdir(parents=True, exist_ok=True)
        return out

    def data(self, name: str, content: BaseModel | dict | list, **more) -> dict:
        """把一份数据存成文件，返回这一步的结果。"""
        content = content.model_dump(mode="json") if isinstance(content, BaseModel) else content
        self.path(name).write_text(json.dumps(content, ensure_ascii=False, indent=2), encoding="utf-8")
        return {"files": {name: name}, "data": content, **more}

    def fresh(self, row: dict | None, key: str) -> bool:
        """上次的结果还能不能用。"""
        return bool(row) and row["fingerprint"] == key and row["status"] in ("done", "stale", "needs_confirm") and self.whole(row)

    def whole(self, row: dict) -> bool:
        return all((self.dir / f).exists() for f in (row["outputs"] or {}).get("files", {}).values())

    def step(self, name: str, inputs: object, work: Callable[[], dict], gate: Callable[[dict], bool] = lambda out: False, item: str = "") -> dict:
        """做一步，或者跳过。item 是大步骤里的一小件，例如第几格、第几段。"""
        key, row = digest(inputs, 0 if item else self.nonce(name)), db.step(self.pid, name, item)
        if not item and name in self.keep and row and row["status"] == "done" and row["fingerprint"] != key:         # 做好以后程序或配置更新过，才对不上的。记成现在的，下次就对得上了
            db.save_step(self.pid, name, fingerprint=key)
            row["fingerprint"] = key
        if self.fresh(row, key):
            if row["status"] == "needs_confirm":
                raise Pause(name)
            if row["status"] == "stale":
                db.save_step(self.pid, name, item, status="done")
            return row["outputs"]
        self.keep = []                          # 前面真的重做了一步，后面的就都要重新看过
        if not item:
            self.say(f"{TITLES[name]}……")
            steps = order(self.project)
            for later in steps[steps.index(name) + 1:]:         # 后面的结果可能过时了，轮到它时再看要不要重做
                if old := {"done": "stale", "failed": "waiting"}.get((db.step(self.pid, later) or {}).get("status")):
                    db.save_step(self.pid, later, status=old, error=None)
        db.save_step(self.pid, name, item, status="running", fingerprint=key, error=None, note=None)
        try:
            out = work()
        except Exception as e:
            db.save_step(self.pid, name, item, status="failed", error=str(e)[:2000])
            raise
        self._register(out)
        stop = self.review and gate(out)
        db.save_step(self.pid, name, item, status="needs_confirm" if stop else "done", outputs=out, note="\n".join(out.get("notes", [])) or None)
        if stop:
            raise Pause(name)
        return out

    def _register(self, out: dict) -> None:
        """登记文件，接口才能按编号取。"""
        for f in out.get("files", {}).values():
            db.add_asset(self.dir / f, Path(f).suffix.lstrip("."), self.pid)

    # ---- 视频 ----
    def film(self, step: str, jobs: list[Job]) -> dict[str, dict]:
        """一批视频任务。同时跑几个看模型允许几个。有一个失败就不再提交新的，但已经提交的会等它做完，钱不白花。"""
        done: dict[str, dict] = {}
        waiting, flying, trouble = list(jobs), [], None
        while waiting or flying:
            for job in [] if trouble else list(waiting):
                if job.after and job.after not in done:
                    continue
                key = digest(job.inputs())
                row = db.step(self.pid, step, job.item)
                if self.fresh(row, key):
                    done[job.item] = row["outputs"]
                    waiting.remove(job)
                    continue
                if sum(f.job.model == job.model for f in flying) >= self.caps(job.model).concurrency:
                    continue
                waiting.remove(job)
                db.save_step(self.pid, step, job.item, status="running", fingerprint=key, error=None)
                try:
                    flying.append(self._submit(step, job, key))
                except Exception as e:
                    trouble = e
                    db.save_step(self.pid, step, job.item, status="failed", error=str(e)[:2000])
                    break
            if trouble:
                waiting = []
            elif waiting and not flying and all(j.after and j.after not in done for j in waiting):
                raise RuntimeError(f"{'、'.join(j.item for j in waiting)} 在等一段不存在的视频")
            for f in list(flying):
                try:
                    out = self._collect(step, f)
                except Exception as e:
                    trouble = trouble or e
                    db.save_step(self.pid, step, f.job.item, status="failed", error=str(e)[:2000])
                    flying.remove(f)
                    continue
                if out:
                    done[f.job.item] = out
                    flying.remove(f)
            if flying:
                time.sleep(min(self.entry("video", f.job.model).get("poll_s", self.app["video"]["poll_s"]) for f in flying))
        if trouble:
            raise trouble
        return done

    def _submit(self, step: str, job: Job, key: str) -> Flight:
        if call := db.open_call(self.pid, key):
            self.say(f"  {job.item}：之前已经提交过，接着等")
            return Flight(job, call["id"], call["external_id"], time.time())
        model, req = self.model("video", job.model), job.request()
        want, req.resolution = req.resolution, model.tier(req.mode, req.resolution)
        note = None if req.resolution == want else f"要 {want}，没有这一档，用了 {req.resolution}"
        job.out.with_suffix(".txt").write_text(req.prompt, encoding="utf-8")
        call = db.start_call(self.pid, step, job.item, "video", job.model, key, note, req.duration_s)
        try:
            external = model.submit(req)
        except Exception as e:
            db.change_call(call, status="failed", error=str(e)[:2000])
            raise
        db.change_call(call, external_id=external, status="running")        # 先存编号，再等结果
        self.say(f"  {job.item}：已提交，{req.duration_s:g} 秒" + (f"（{note}）" if note else ""))
        return Flight(job, call, external, time.time())

    def _collect(self, step: str, f: Flight) -> dict | None:
        """问一次做完没有。做完就马上下载，因为链接会过期。"""
        job, model, limits = f.job, self.model("video", f.job.model), self.app["video"]
        kept = "任务编号已经记下，再运行一次会接着等，不会重复花钱"
        try:
            state = model.poll(f.external)
            if state.status == "succeeded":
                model.download(f.external, job.out)
        except ProviderError as e:
            if f.lost is None:
                self.say(f"  {job.item}：{e}。先等等再试")
                f.lost = time.time()
            if e.code in (401, 403) or time.time() - f.lost > limits["offline_min"] * 60:        # 密钥不对的，等也没用
                raise ProviderError(f"{e}。{kept}") from e
            return None
        f.lost = None
        if state.status == "failed":
            db.change_call(f.call, status="failed", error=state.error)
            raise ProviderError(f"{job.item} 没做成：{state.error}")
        if state.status != "succeeded":
            if time.time() - f.since > limits["patience_min"] * 60:
                raise ProviderError(f"{job.item} 等了 {limits['patience_min']} 分钟还没好。{kept}")
            return None
        if (real := ffmpeg.probe(job.out).duration_s) < job.least_s - 0.5:      # 差零点几秒没关系，剪的时候停在最后一帧
            error = f"{job.item} 只做出 {real:.1f} 秒，至少要 {job.least_s:.1f} 秒"
            db.change_call(f.call, status="failed", error=error)
            raise ProviderError(f"{error}。再运行一次会重新提交；老是这样就换一个视频模型")
        db.change_call(f.call, status="succeeded")
        name = str(job.out.relative_to(self.dir))
        out = {"files": {job.item: name}, "file": name, **job.keep}
        self._register(out)
        db.save_step(self.pid, step, job.item, status="done", outputs=out, error=None)
        self.say(f"  {job.item}：做好了")
        return out
