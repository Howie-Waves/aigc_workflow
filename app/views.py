"""前端看到的数据长什么样。

这里的格式就是前后端之间的约定：它会变成 /openapi.json，前端的类型从那里生成。前端怎么改都行，后端只要不动这里，两边就不会互相影响。
不带密钥、地址，也不带内部服务的任何细节。
"""
from typing import Literal

from pydantic import BaseModel

from app import db, documents, policy, projects, settings, storage
from app.pipelines.run import APART, ROLE, TITLES, order
from app.providers import registry
from app.schemas import Brief, ProductCard, Ratio, SourceAnalysis, Storyboard

PIECES = {"redraw": "第 {} 格", "check": "核对第 {} 格", "take": "第 {} 段", "seg": "第 {} 段", "patch": "从第 {} 个镜头起补拍", "still": "第 {} 个镜头", "shot": "第 {} 个镜头", "person": "第 {} 个人"}
WHOLE = {"product": "产品", "places": "场景和灯光", "lineup": "前后对一遍"}


class Problem(BaseModel):
    detail: str                                 # 给用户看的原因


class Health(BaseModel):
    worker: bool                                # 干活的程序开着没有。没开的话，项目会一直排队


class Asset(BaseModel):
    id: str
    name: str
    kind: Literal["image", "video"]
    url: str


class ScriptText(BaseModel):
    name: str
    text: str


class Seconds(BaseModel):
    min: float
    max: float
    default: float


class Options(BaseModel):
    """新建项目时能选什么，文件最大能多大。"""
    ratios: list[Ratio]
    ratio: Ratio                                # 默认的画幅
    resolutions: list[str]
    resolution: str                             # 默认的清晰度
    review: bool                                # 默认要不要逐步确认
    seconds: Seconds
    voices: list[str]                           # 念旁白的声音，第一个是默认的
    fonts: list[str]                            # 画面上的字能用哪几种字体。只有一种的，网页上不用显示
    font: str                                   # 默认的字体
    script_chars: int                           # 脚本最多几个字
    script_types: list[str]
    script_mb: int
    image_types: list[str]
    image_mb: int
    most_images: int
    video_types: list[str]
    video_mb: int
    source_seconds: float                       # 参考视频最长几秒


class Question(BaseModel):
    id: str
    ask: str
    type: Literal["single", "text"]
    options: list[str] = []
    allow_custom: bool = False
    required: bool = False
    hint: str | None = None


class Prompt(BaseModel):
    prompt: str


class Model(BaseModel):
    title: str                                  # 点名用哪个模型时，也填这个
    usable: bool
    reason: str | None = None                   # 不能用的原因
    can_swap: bool | None = None                # 只有视频模型有：能不能用来换产品


class Role(BaseModel):
    title: str
    default: str | None                         # 不挑就用它
    pick: bool                                  # 让不让用户挑。false 的不用显示
    models: list[Model]


class Step(BaseModel):
    name: str
    title: str
    status: Literal["waiting", "running", "needs_confirm", "done", "stale", "failed"]      # stale：前面改过了，轮到它时再看要不要重做
    note: str | None = None                     # 要告诉用户的话，一行一条
    error: str | None = None
    since: float | None = None                  # 从什么时候开始是这个状态
    usual_s: float                              # 平时大概要几秒，只用来画进度
    doing: list[str] = []                       # 正在做哪几小件，例如“第 3 格”


class Still(BaseModel):
    """换产品：换好的一张静态图，和它原来的样子。"""
    shot: int
    at_s: float
    before: str
    after: str


class Link(BaseModel):
    title: str
    url: str


class ProjectRow(BaseModel):
    id: str
    kind: Literal["create", "swap"]
    title: str
    status: Literal["queued", "running", "needs_confirm", "done", "failed"]
    waiting_for: str | None                     # 停在哪一步等用户，步骤的 name
    now: str | None                             # 正在做哪一步，步骤的 title
    cover: str | None                           # 网址后面加 &w=320 这类就是小图
    ratio: Ratio
    seconds: float | None                       # 成片多长，做完才有
    created_at: float
    updated_at: float


class Project(ProjectRow):
    error: str | None
    ahead: int                                  # 排队时，前面还有几个
    source_rights: Literal["own", "others"] | None
    brief: Brief
    uploads: list[Asset]
    steps: list[Step]
    product: ProductCard | None = None
    questions: list[Question] | None = None     # 停下来等用户回答时才有
    storyboard: Storyboard | None = None
    looks: list[Link] = []                      # 定妆照：产品、人物、场景，一样一张
    sheets: list[str] = []                      # 九宫格
    pictures: dict[int, str] = {}               # 每个镜头的画面
    analysis: SourceAnalysis | None = None      # 换产品：原视频里每个镜头是什么、怎么处理
    stills: list[Still] = []
    clips: list[Link] = []
    final: str | None = None
    downloads: list[Link] = []
    video_seconds: float                        # 一共让视频模型生成了几秒，花钱看它
    models: dict[str, str] = {}                 # 用的是哪几个模型：做什么 → 模型的名字。只有让用户挑的那几样
    must_show: list[str]                        # 模型的许可证要求显示的名字


class _Look:
    """把数据库里的一个项目整理好。"""
    def __init__(self, p: dict, steps: list[dict] | None = None):
        self.p, self.folder = p, storage.project_dir(p["id"])
        self.ids, self.rows = db.assets_of(p["id"]), db.steps(p["id"]) if steps is None else steps
        self.steps = {s["name"]: s for s in self.rows if not s["item"]}

    def link(self, name: str | None) -> str | None:
        path = self.folder / name if name else None
        return address(self.ids[str(path)], path) if path and str(path) in self.ids and path.exists() else None

    def out(self, step: str) -> dict:
        return (self.steps.get(step) or {}).get("outputs") or {}

    def data(self, step: str) -> dict | None:
        return self.out(step).get("data")

    def links(self, step: str) -> dict[str, str]:
        return {k: url for k, f in self.out(step).get("files", {}).items() if (url := self.link(f))}

    def final(self) -> str | None:
        return self.links("assemble").get("final.mp4") if (self.steps.get("assemble") or {}).get("status") == "done" else None

    def uploads(self) -> list[Asset]:
        return [asset(a) for a in map(db.asset, self.p["assets"]) if a]

    def looks(self) -> list[Link]:
        got = self.out("looks").get("looks") or {}
        rows = [("产品", got.get("product")), *(got.get("people") or {}).items(), ("场景和灯光", got.get("places"))]
        return [Link(title=name, url=url) for name, f in rows if (url := self.link(f))]

    def row(self) -> dict:
        p, board, card = self.p, self.data("storyboard") or {}, self.data("product_card") or {}
        pictures, stills = self.links("keyframes"), [x for k, x in self.links("proof").items() if not k.endswith("-before")]
        product = next((a.url for a in self.uploads() if a.kind == "image"), None)
        cover = self.final() or next(reversed(pictures.values()), None) or self.links("sheet").get("sheet.png") or next(iter(stills), None) or product
        name = "换产品" if p["kind"] == "swap" else ""
        return {"id": p["id"], "kind": p["kind"], "status": p["status"], "cover": cover, "created_at": p["created_at"], "updated_at": p["updated_at"],
                "title": board.get("title") or "：".join(x for x in (name, card.get("name")) if x) or "新项目", "waiting_for": projects.waiting_for(p, self.rows),
                "now": next((TITLES[s] for s in order(p) if (self.steps.get(s) or {}).get("status") == "running"), None) if p["status"] == "running" else None,
                "ratio": self.ratio(), "seconds": self.out("assemble").get("seconds") if self.final() else None}

    def ratio(self) -> str:
        if source := self.data("analyze"):
            return "16:9" if source["width"] >= source["height"] else "9:16"
        return (self.data("brief") or self.p["brief"])["ratio"]

    def step(self, name: str, usual: dict) -> Step:
        row = self.steps.get(name) or {}
        status = row.get("status", "waiting")
        doing = [x for s in self.rows if s["name"] == name and s["item"] and s["status"] == "running" and (x := piece(s["item"]))] if status == "running" else []
        return Step(name=name, title=TITLES[name], status=status, note=row.get("note"), error=row.get("error"), since=row.get("updated_at"), usual_s=usual.get(name, 30), doing=doing)


def piece(item: str) -> str | None:
    """一小件的名字，换成给人看的说法。"""
    if item in WHOLE:
        return WHOLE[item]
    kind, _, rest = item.partition("-")
    number = rest.split("-")[0]
    return PIECES[kind].format(int(number)) if kind in PIECES and number.isdigit() else None


def address(asset_id: str, path) -> str:
    """带上改动时间：文件重做过，网址就变，浏览器才不会拿旧的给用户看。"""
    return f"/api/files/{asset_id}?v={path.stat().st_mtime_ns // 10**6}"


def asset(a: dict) -> Asset:
    return Asset(id=a["id"], name=a["name"], kind=a["kind"], url=f"/api/files/{a['id']}?v=1")


def options() -> Options:
    app = settings.load().app
    make, most = app["create"], app["limits"]
    return Options(ratios=["16:9", "9:16"], ratio=make["ratio"], resolutions=app["video"]["resolutions"], resolution=app["video"]["resolution"], review=app["review"], seconds=Seconds(min=most["min_s"], max=most["max_s"], default=make["duration_s"]), voices=list(app["voices"]), fonts=list(app["fonts"]), font=app["edit"]["font"],
                   script_chars=projects.script_limit(app), script_types=sorted(documents.TYPES), script_mb=documents.MOST_BYTES // 1024 // 1024, image_types=sorted(storage.IMAGES), image_mb=most["image_mb"],
                   most_images=most["images"], video_types=sorted(storage.VIDEOS), video_mb=most["video_mb"], source_seconds=app["swap"]["max_source_s"])


def listing(limit: int, offset: int) -> list[ProjectRow]:
    return [ProjectRow(**_Look(p).row()) for p in db.recent(limit, offset)]


def project(pid: str) -> Project:
    (p, steps), cfg = db.look(pid), settings.load()
    if p is None:
        raise projects.NotFound(f"没有 {pid} 这个项目")
    x = _Look(p, steps)
    row, usual, draws = x.row(), cfg.app["usual_s"], "image" in {ROLE.get(s) for s in order(p)}      # 直接生视频的不画图，就不提画图的模型
    source = x.data("plan") or x.data("analyze")
    stills = [{"shot": s["shot"], "at_s": s["at_s"], "before": x.links("proof").get(f"{s['name']}-before"), "after": x.links("proof").get(s["name"])} for s in x.out("proof").get("stills", [])]
    clips = [Link(title=piece(k) or k, url=url) for step in ("clips", "swap_clips") for k, url in x.links(step).items() if piece(k)]
    files = {"成片": x.final(), "分镜表": x.links("storyboard").get("storyboard.md"), "分镜图": x.links("sheet").get("sheet.png"), "拼好的提示词": x.links("brief").get("prompt.md")}
    return Project(
        **row, error=p["error"], ahead=db.ahead(p) if p["status"] == "queued" else 0, source_rights=p["source_rights"], brief=Brief(**{**(x.data("brief") or p["brief"]), **{k: p["brief"].get(k) for k in APART}}), uploads=x.uploads(),
        steps=[x.step(name, usual) for name in order(p)], product=x.data("product_card"), questions=projects.questions(pid) if row["waiting_for"] == "brief" else None, storyboard=x.data("storyboard"),
        looks=x.looks(), sheets=[url for k, url in x.links("sheet").items() if k.endswith(".png")], pictures={int(k): url for k, url in x.links("keyframes").items()}, analysis=source,
        stills=[s for s in stills if s["before"] and s["after"]], clips=clips, final=x.final(), downloads=[Link(title=k, url=v) for k, v in files.items() if v],
        video_seconds=round(sum(c["billed_s"] or 0 for c in db.calls(pid) if c["external_id"]), 2),
        models={registry.ROLES[role]: registry.title(cfg.models, p["models"][role]) for role in cfg.app["pick"] if (draws or role != "image") and p["models"].get(role) in cfg.models["models"]},
        must_show=sorted({s for m in p["models"].values() if (s := policy.show_in_ui(cfg.models["models"].get(m, {}), cfg.app))}))


def models() -> dict[str, Role]:
    cfg = settings.load().models
    return {role: Role(title=x["title"], default=x["default"] and registry.title(cfg, x["default"]), pick=x["pick"], models=[Model(title=registry.title(cfg, m["name"]), **m) for m in x["models"] if not m["hidden"]])
            for role, x in projects.models().items()}
