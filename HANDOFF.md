# HANDOFF：AI 电商视频 APP 的后端框架

> 这份给 Claude Code 读。它是从零写的，以前的 `HANDOFF.md` 和 `START.md` 作废。
> 各家接口的事实核对于 2026-12-28。

## 0. 先看这一节

要搭的是一个后端：两个功能，四个可以随时换模型的位置。**现在只做第一阶段，把框架搭出来。**

项目文件夹里开始时有两个文件：这份文档，和 Hongyu 从 ComfyUI 导出的 `U02-minimax_h3_图生视频官方无加速版.json`。把那个 JSON 复制成 `workflows/h3_fl2va/workflow.api.json`，内容不要改。没找到就当 INFO-02 还没给，接着做别的。

第一阶段的规矩：

1. **不测试。** 不写测试文件，不调用任何真实模型，不连 AutoDL，不花钱。只允许确认两件事：程序能启动，配置文件能读进来。
2. **缺信息就留空位。** 标着 `INFO-xx` 的是 Hongyu 还没给的信息，清单在第 12 节。不要自己编。程序缺了它也要能启动；真正用到那一步时才报错，写清楚缺什么、填到哪。
3. **不写死。** 流程代码里不出现任何一家模型的名字。模型名、地址、参数都在 `config/` 里。
4. **密钥只从 `.env` 读。** `.env` 不进 git，不打印，不写进日志，也不返回给前端。
5. **不做前端、登录、支付。** 只做 HTTP 接口和命令行。
6. **写驱动前先核对官方文档。** 链接在第 5 节。和这里不一样时以官方为准，最后告诉 Hongyu 哪里不一样。
7. **小事自己定，** 记进 `DECISIONS.md`。第一阶段不需要停下来问。

所有说明都用中文写，假设 Hongyu 不写代码。做完后告诉他：怎么启动；哪些是空位；按第 12 节生成好的 `INFO_NEEDED.md` 在哪。然后停下，等他说“信息补齐了，开始第二阶段”。

## 1. 产品是什么

给卖家用的电商视频工具。两个功能共用同一套分镜格式、模型接口和剪辑。

| 功能 | 用户给什么 | 得到什么 |
| --- | --- | --- |
| `create` 从零生成 | 产品图 | 一条新的带货视频 |
| `swap` 换产品 | 参考视频 + 产品图 | 参考视频里的产品换成自己的 |

`create` 的输入分三种模式：

| 模式 | 用户做什么 | 后端做什么 |
| --- | --- | --- |
| `auto` 无提示词 | 只传产品图 | 用内置的导演提示词 |
| `guided` 引导 | 回答几个选择题 | 把回答拼进提示词，返回给用户看，用户还能改 |
| `raw` 空白 | 粘贴自己的提示词 | 原文一个字不改，直接用 |

设计原则：

- **固定流程，不做自由发挥的 Agent。** 步骤是已知的，固定下来更稳，也算得清花多少钱。大模型只负责其中几步。
- **分镜表是中间语言。** 剧本、生图、生视频、剪辑都只认第 4 节的 `Storyboard`。换视频模型时，只是把同一份分镜翻译成另一种提示词。
- **每一步的结果都存成文件。** 断了能接着跑，改一步只重做它后面受影响的部分，单个镜头能单独重做。
- **先便宜后贵。** 先出静态图给人看，点头了再花钱生成视频。

## 2. 两条流程

```text
create 从零生成
  产品图 → 看图认产品 → 写分镜（9 镜表格 + 九宫格提示词） → 出九宫格图 →【确认】
        → 切成 9 张首帧图 → 每个镜头生成一段视频 → 剪辑 → 成片

swap 换产品
  参考视频 → 按镜头切开 → 看懂每个镜头 → 决定每个镜头怎么处理
     ├ 没有产品的镜头：原样保留
     ├ 有产品、视频是自己的或有授权：先换一张静态图 →【确认】→ 用视频编辑换整段 → 贴回原位置
     └ 视频是别人的：只取结构，转成分镜表，走 create 的后半段重拍
```

【确认】是闸门，在 `config/app.yaml` 里可以改成自动通过。

## 3. 第一阶段要交付的东西

```text
shop-video/
  HANDOFF.md  README.md  DECISIONS.md  INFO_NEEDED.md
  .env.example  .gitignore  pyproject.toml
  config/
    models.yaml            # 有哪些模型，默认先用谁（第 5 节）
    app.yaml               # 画幅、时长、闸门、剪辑参数
    brief_form.yaml        # 引导模式问什么（第 6 节）
  prompts/                 # 全部提示词，一个文件一段（第 8 节）
  workflows/
    h3_fl2va/              # workflow.api.json + map.yaml（附录 A）
    h3_ref2va/             # 空位，INFO-03
  app/
    schemas.py             # 数据格式（第 4 节，照抄）
    settings.py  db.py  storage.py  policy.py  cli.py
    main.py                # FastAPI
    worker.py              # 从数据库里取任务，一个个跑
    providers/
      base.py  registry.py
      llm_openai_chat.py  llm_anthropic.py
      image_openai.py  image_qwen.py
      video_comfyui.py  video_ark.py  video_minimax.py
      fake.py              # 假模型：出占位图和占位视频。第一阶段写好，不用跑
    pipelines/
      create.py  swap.py  planner.py
    media/
      ffmpeg.py  shots.py  grid.py  assemble.py  captions.py
  data/                    # 用户文件和结果，不进 git
```

算完成的标准：

- 代码都写完整，不留 TODO。例外只有第 12 节的空位，和文中写明“留好位置”的几处。
- `uvicorn app.main:app` 能启动，`/docs` 能打开，第 9 节的接口都在，没做的返回 501 并说明缺什么。
- `python -m app.cli models` 能列出四个位置各有哪些模型、哪个缺密钥。
- 所有驱动文件都在，方法签名和第 5 节一致。请求怎么拼、结果怎么取都写好，只是还没真的调用过。
- `INFO_NEEDED.md` 和 `.env.example` 跟第 12 节一一对应。

技术选型：Python 3.11 以上、FastAPI、Pydantic v2、SQLite（以后能换 Postgres）、httpx、PyYAML、Pillow、FFmpeg、PySceneDetect。任务队列先用数据库里的一张表加一个 `worker` 进程，不引入 Redis。跑在 Hongyu 的 Mac 上，视频生成在 AutoDL 或各家云端，本机不需要显卡。

## 4. 数据格式

所有模块只通过这些格式打交道。照抄成 `app/schemas.py`，可以加字段，不要改已有字段的意思。

```python
# app/schemas.py
from __future__ import annotations

import math
from enum import StrEnum
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

Ratio = Literal["16:9", "9:16"]             # 要加别的画幅：这里、models.yaml 的 sheet、map.yaml 的 sizes 各加一项


class ProductCard(BaseModel):
    """看图认出来的产品。写分镜的模型不能看图时，就只靠它。"""
    name: str
    category: str
    look: str                                   # 外形、比例、颜色、材质，泵头还是滴管这类细节
    label_text: list[str] = []                  # 标签上看得清的字，看不清就不写
    must_keep: list[str] = []                   # 画面里不能变的地方
    real_size: str | None = None                # 例如“口红大小”，来自用户或手持图
    price: str | None = None                    # 只能来自用户
    selling_point_ideas: list[str] = []         # 模型从图上看出来的，给用户挑
    selling_points: list[str] = []              # 用户确认过的，有就优先用
    unsure: list[str] = []                      # 没看清、要用户确认的


class Brief(BaseModel):
    mode: Literal["auto", "guided", "raw"] = "auto"
    template_id: str = "director_9"
    answers: dict[str, str] = {}                # guided：每道题的回答
    raw_prompt: str | None = None               # raw：用户粘贴的原文
    raw_target: Literal["storyboard", "video"] = "storyboard"   # 粘贴的是写分镜的提示词，还是直接生视频的
    style: str = "高端的创意产品展示"
    duration_s: float = 15
    shot_count: int = 9
    ratio: Ratio = "16:9"
    language: str = "zh"
    platform: str | None = None                 # INFO-11
    market: str | None = None                   # INFO-11，两位国家代码


class Shot(BaseModel):
    index: int = Field(ge=1)
    shot_size: str                              # 景别
    camera: str                                 # 运镜
    picture: str                                # 画面详细描述，写清产品的状态
    motion: str                                 # 这个镜头里什么在动
    duration_s: float = Field(gt=0)
    voiceover: str = ""                         # 旁白
    sfx: str = ""                               # 音效
    on_screen_text: str = ""                    # 字幕，由程序叠加，不让视频模型画
    product_visible: bool = True
    joint_to_next: Literal["cut_away", "match_action", "end"] = "cut_away"


class Storyboard(BaseModel):
    title: str
    concept: str
    shots: list[Shot]
    sheet_prompt: str                           # 九宫格的生图提示词。用户改了镜头，这段要重写

    def problems(self, brief: Brief) -> list[str]:
        """不合格的地方。非空就带着这些话让模型改，最多两次。"""
        out = []
        if [s.index for s in self.shots] != list(range(1, brief.shot_count + 1)):
            out.append(f"镜头要正好 {brief.shot_count} 个，序号从 1 连续排下来")
        total = sum(s.duration_s for s in self.shots)
        if abs(total - brief.duration_s) > 0.1:
            out.append(f"时长加起来是 {total:g} 秒，要正好 {brief.duration_s:g} 秒")
        return out

    def to_markdown(self) -> str:
        """给用户看的五列表格。"""
        rows = ["| 镜头序号 | 景别与运镜 | 画面详细描述 | 时长 | 旁白/音效 |", "| --- | --- | --- | --- | --- |"]
        for s in self.shots:
            sound = "；".join(x for x in (s.voiceover and f"旁白：{s.voiceover}", s.sfx and f"音效：{s.sfx}") if x)
            cells = (str(s.index), f"{s.shot_size} / {s.camera}", s.picture, f"{s.duration_s:g} 秒", sound or "无")
            rows.append("| " + " | ".join(c.replace("|", "／").replace("\n", " ") for c in cells) + " |")
        return "\n".join(rows)


class SourceShot(BaseModel):
    """参考视频里的一个镜头。"""
    index: int
    start_s: float
    end_s: float
    shot_size: str = ""
    camera: str = ""
    lighting: str = ""
    materials: str = ""                         # 主要材质和反光
    transition_out: str = ""                    # 怎么转到下一个镜头
    action: str = ""
    burned_text: list[str] = []                 # 画面里压着的字
    product_visible: bool = False
    product_pose: str = ""                      # 产品的角度、在手里还是桌上
    hand_overlap: bool = False                  # 手挡住产品
    real_face: bool = False                     # 有看得清的真人脸
    plan: Literal["keep", "swap", "remake", "ask"] = "keep"


class SourceAnalysis(BaseModel):
    """参考视频的分析结果。"""
    rights: Literal["own", "others"]            # 用户自己的或有授权，还是别人的
    duration_s: float
    fps: float
    width: int
    height: int
    old_product: str = ""                       # 要被换掉的产品，模型先认，用户能改
    style: str = ""                             # 整体的光线、色调、质感
    rhythm: str = ""                            # 节奏：平均几秒一切、哪里最密。程序从切点算，不靠模型猜
    shots: list[SourceShot] = []


# ---------- 模型接口 ----------

class VideoMode(StrEnum):
    first_frame = "first_frame"                 # 首帧生视频
    first_last = "first_last"                   # 首尾帧生视频
    reference = "reference"                     # 参考图、参考视频生成新视频
    edit = "edit"                               # 改一段已有的视频，其他地方不动


class VideoCaps(BaseModel):
    modes: set[VideoMode]
    min_s: float
    max_s: float
    step_s: float = 1
    max_ref_images: int = 0
    max_ref_videos: int = 0
    video_input_needs_public_url: bool = False
    accepts_real_faces: bool = True
    concurrency: int = 1

    def fit(self, seconds: float) -> float:
        """不短于 seconds、模型又允许的最短时长。"""
        want = max(seconds, self.min_s)
        got = self.min_s + math.ceil((want - self.min_s) / self.step_s - 1e-6) * self.step_s
        if got > self.max_s + 1e-6:
            raise ValueError(f"要 {seconds:g} 秒，这个模型一段最多 {self.max_s:g} 秒")
        return got


class VideoRequest(BaseModel):
    mode: VideoMode
    prompt: str
    duration_s: float
    resolution: str = "480p"
    ratio: Ratio = "16:9"
    first_frame: Path | None = None
    last_frame: Path | None = None
    ref_images: list[Path] = []
    ref_videos: list[Path] = []
    source_video: Path | None = None            # edit 用：要改的那一段
    seed: int | None = None
    audio: bool = False


class VideoJob(BaseModel):
    status: Literal["queued", "running", "succeeded", "failed"]
    error: str | None = None


class ClipPlan(BaseModel):
    """一个镜头要向视频模型要几秒、用其中哪一截。"""
    shot: int
    generate_s: float
    use_from: float
    use_to: float


class SegmentPlan(BaseModel):
    """换产品时，从原片里截哪一段去改，改完用其中哪一截。"""
    shots: list[int]
    clip_from: float
    clip_to: float
    use_from: float
    use_to: float
```

数据库先建四张表：`assets`（上传的文件）、`projects`（一条视频：功能、模式、Brief、用哪几个模型、做到哪一步）、`steps`（每一步的状态、输入指纹、输出文件、错误）、`model_calls`（每次调用：哪个模型、外部任务编号、用时、花费、成败）。

- 步骤状态：`waiting`、`running`、`needs_confirm`、`done`、`failed`。
- 输入指纹没变就不重做。改了第 N 步，只把用到它结果的步骤标成要重做。
- 视频任务提交后，先把外部任务编号存进 `model_calls`，再去等结果。程序断了重启，先查这个编号，不要重复提交。
- 各家返回的图片和视频链接大多 24 小时就失效，拿到马上下载。

## 5. 模型接口

Hongyu 说的是三个地方要能换模型：写分镜、生图、生视频。这里多拆出一个“看图”，因为有的文字模型看不了图。

| 位置 | 干什么 | 必须会 |
| --- | --- | --- |
| `vision` | 看产品图、看参考视频的截图、检查产品有没有走样 | 看图 |
| `writer` | 写分镜、把分镜翻译成视频提示词 | 写结构化内容 |
| `image` | 出九宫格、重画首帧、换产品的静态图 | 用参考图生图 |
| `video` | 生视频、改视频 | 看 `VideoCaps.modes` |

配音先不做，留一个 `voice` 位置，默认关。

### 5.1 模型清单

加一个模型，只在这里加一段。加一家新公司，才需要写新驱动。

```yaml
# config/models.yaml
# env：缺一个就不能用。base_url_env：可以不填，不填用官方地址。
# prompt：这个视频模型用哪套提示词写法，对应 prompts/video/ 和 prompts/swap/ 里的同名文件。
prefer:                       # 没指定时，按顺序用第一个“该填的都填了、能力够”的
  vision: [claude-sonnet, gpt-sol, deepseek-flash]
  writer: [claude-sonnet, gpt-sol, deepseek-pro, deepseek-flash]
  image: [gpt-image-quality, qwen-image-pro, qwen-image-multi, gpt-image-fast]
  video: [h3-comfyui, seedance, h3-official, seedance-flash]

models:
  # 大语言模型
  claude-sonnet:
    {roles: [vision, writer], driver: llm_anthropic, model: claude-sonnet-5-6, env: [ANTHROPIC_API_KEY], base_url_env: ANTHROPIC_BASE_URL, sees_images: true}
  claude-opus:
    {roles: [vision, writer], driver: llm_anthropic, model: claude-opus-5-6, env: [ANTHROPIC_API_KEY], base_url_env: ANTHROPIC_BASE_URL, sees_images: true}
  gpt-sol:
    {roles: [vision, writer], driver: llm_openai_chat, model: gpt-6.2-sol, env: [OPENAI_API_KEY], base_url_env: OPENAI_BASE_URL, sees_images: true}
  gpt-astra:
    {roles: [vision, writer], driver: llm_openai_chat, model: gpt-6.3-astra, env: [OPENAI_API_KEY], base_url_env: OPENAI_BASE_URL, sees_images: true}
  deepseek-flash:
    {roles: [vision, writer], driver: llm_openai_chat, model: deepseek-flash, base_url: "https://api.deepseek.com", env: [DEEPSEEK_API_KEY], sees_images: true}
  deepseek-pro:               # 看不了图，只能当 writer
    {roles: [writer], driver: llm_openai_chat, model: deepseek-v4-pro, base_url: "https://api.deepseek.com", env: [DEEPSEEK_API_KEY], sees_images: false}

  # 生图
  gpt-image-quality:
    {roles: [image], driver: image_openai, model: gpt-image-2.6-sunburst, env: [OPENAI_API_KEY], base_url_env: OPENAI_BASE_URL, max_refs: 16, sheet: {"16:9": [3840, 2160], "9:16": [2160, 3840]}}
  gpt-image-fast:
    {roles: [image], driver: image_openai, model: gpt-image-2.6-flare, env: [OPENAI_API_KEY], base_url_env: OPENAI_BASE_URL, max_refs: 16, sheet: {"16:9": [3840, 2160], "9:16": [2160, 3840]}}
  qwen-image-pro:             # 参考图最多 3 张
    {roles: [image], driver: image_qwen, model: qwen-image-3.0-pro, env: [DASHSCOPE_API_KEY, DASHSCOPE_BASE_URL], max_refs: 3, sheet: {"16:9": [2688, 1512], "9:16": [1512, 2688]}}
  qwen-image-multi:           # 参考图最多 10 张
    {roles: [image], driver: image_qwen, model: qwen-image-2.1-pro, env: [DASHSCOPE_API_KEY, DASHSCOPE_BASE_URL], max_refs: 10, sheet: {"16:9": [2688, 1512], "9:16": [1512, 2688]}}

  # 生视频
  h3-comfyui:                 # Hongyu 自己部署在 AutoDL 5090 上的
    roles: [video]
    driver: video_comfyui
    prompt: h3
    env: [COMFY_URL]
    workflows: {first_frame: h3_fl2va, first_last: h3_fl2va, reference: h3_ref2va}
    caps: {modes: [first_frame, first_last, reference], min_s: 5, max_s: 15, max_ref_images: 9, max_ref_videos: 3, concurrency: 1}
    license: minimax-h3-community
  h3-official:
    roles: [video]
    driver: video_minimax
    prompt: h3
    model: MiniMax-H3
    env: [MINIMAX_API_KEY]
    base_url_env: MINIMAX_BASE_URL
    caps: {modes: [first_frame, first_last, reference], min_s: 4, max_s: 15, max_ref_images: 9, max_ref_videos: 3, video_input_needs_public_url: true, concurrency: 2}   # 并发上限没查到，先保守写 2
  seedance:
    roles: [video]
    driver: video_ark
    prompt: seedance
    model: doubao-seedance-2-6-261215
    base_url: https://ark.cn-beijing.volces.com/api/v3
    env: [ARK_API_KEY]
    caps: {modes: [first_frame, first_last, reference, edit], min_s: 4, max_s: 30, max_ref_images: 30, max_ref_videos: 10, video_input_needs_public_url: true, accepts_real_faces: false, concurrency: 3}
  seedance-flash:
    roles: [video]
    driver: video_ark
    prompt: seedance
    model: doubao-seedance-2-6-flash-261215
    base_url: https://ark.cn-beijing.volces.com/api/v3
    env: [ARK_API_KEY]
    caps: {modes: [first_frame, first_last, reference, edit], min_s: 4, max_s: 30, max_ref_images: 10, max_ref_videos: 5, video_input_needs_public_url: true, accepts_real_faces: false, concurrency: 3}

  # 假模型：不花钱，第二阶段先用它空跑。不放进 prefer，点名才用
  fake:
    roles: [vision, writer, image, video]
    driver: fake
    prompt: seedance
    env: [USE_FAKE]           # .env 里写 1
    sees_images: true
    max_refs: 16
    sheet: {"16:9": [1920, 1080], "9:16": [1080, 1920]}
    caps: {modes: [first_frame, first_last, reference, edit], min_s: 4, max_s: 30, max_ref_images: 9, max_ref_videos: 3}
```

选择顺序：这一次请求里指定的 → 这个项目里指定的 → `prefer`。一个都不能用时，说清楚每个模型缺什么。

```python
# app/providers/registry.py
from collections.abc import Mapping
from pathlib import Path

WORKFLOWS = Path("workflows")


class MissingInfo(RuntimeError):
    """缺信息，不是程序坏了。接口返回 501，命令行直接显示这句话。"""


def abilities(entry: dict) -> set[str]:
    caps = entry.get("caps", {})
    out = set(caps.get("modes", []))
    if entry.get("sees_images"):
        out.add("sees_images")
    if caps.get("max_ref_videos"):
        out.add("video_input")
    return out


def blocked(entry: dict, env: Mapping[str, str], needs: set[str]) -> str | None:
    """这个模型现在为什么不能用。能用就返回 None。"""
    if lacking := needs - abilities(entry):
        return f"不支持 {'、'.join(sorted(lacking))}"
    required = list(entry["env"])
    if "video_input" in needs and entry["caps"].get("video_input_needs_public_url"):
        required.append("S3_BUCKET")            # 要传视频给它，就得先有对象存储
    if missing := [k for k in required if not env.get(k)]:
        return f"缺 {'、'.join(missing)}"
    for mode in needs & set(entry.get("workflows", {})):
        folder = WORKFLOWS / entry["workflows"][mode]
        if not (folder / "workflow.api.json").exists():
            return f"缺 {folder}/workflow.api.json"
    return None


def pick(cfg: dict, role: str, env: Mapping[str, str], want: str | None = None, needs: set[str] = frozenset()) -> str:
    """返回模型在清单里的名字。needs 里可以放 sees_images、video_input，和 edit 这类视频模式。"""
    if want and role not in cfg["models"].get(want, {}).get("roles", []):
        raise ValueError(f"{want} 不能用在 {role}")
    reasons = []
    for name in [want] if want else cfg["prefer"][role]:
        reason = blocked(cfg["models"][name], env, needs)
        if reason is None:
            return name
        reasons.append(f"{name} {reason}")
    raise MissingInfo(f"{role} 还没有能用的模型：{'；'.join(reasons)}。去哪拿见 INFO_NEEDED.md")
```

### 5.2 三种驱动的样子

```python
# app/providers/base.py
from pathlib import Path
from typing import Protocol, TypeVar

from pydantic import BaseModel

from app.schemas import VideoCaps, VideoJob, VideoRequest

T = TypeVar("T", bound=BaseModel)


class LLM(Protocol):
    def ask(self, prompt: str, schema: type[T], images: list[Path] = []) -> T:
        """要求只输出 JSON，用 schema 校验。不合格就把错误带回去重问，最多两次。"""

    def write(self, prompt: str) -> str:
        """要一段普通文字，例如视频提示词。"""


class ImageModel(Protocol):
    def draw(self, prompt: str, size: tuple[int, int], out: Path, refs: list[Path] = []) -> Path: ...


class VideoModel(Protocol):
    caps: VideoCaps

    def submit(self, req: VideoRequest) -> str: ...            # 返回外部任务编号，马上存库
    def poll(self, job_id: str) -> VideoJob: ...
    def download(self, job_id: str, out: Path) -> Path: ...
```

- `ask` 用“要 JSON、校验、重问”这一种办法就够，不依赖某一家的专用功能。哪家有更严格的结构化输出，可以在自己的驱动里用上。
- `resolution` 是档位。模型没有这一档，驱动就往上取最近的一档，记进 `model_calls`。

### 5.3 已核实的接口要点

**ComfyUI（自部署 H3）**：见附录 A，代码可以直接用。

**Seedance**（[官方文档](https://docs.volcengine.com/docs/ark/seedance-2-5-and-2-6)）
- 建任务：`POST {base_url}/contents/generations/tasks`；查任务：`GET` 同一路径加 `/{id}`。请求头 `Authorization: Bearer`。
- 型号：`doubao-seedance-2-6-261215`、`doubao-seedance-2-6-flash-261215`、`doubao-seedance-2-5-260628`、`doubao-seedance-2-5-flash-261115`。
- 素材放在 `content[]` 里，`role` 有 `first_frame`、`last_frame`、`reference_image`、`reference_video`、`reference_audio`。
- 普通生成：`duration` 4～30 秒；分辨率 480p、720p、1080p、4K，看型号。首帧、首尾帧只能用 `ratio: adaptive`。
- **改视频**：`omni_reference_task_type: "edit"`，`ratio: "adaptive"`，`duration: -1`，原片 4～30 秒。输出时长可能差 0.4 秒以内。提示词里要有“编辑视频”“替换”这类词。
- 图片可以用 base64。**视频只收公网链接或方舟的素材 ID**，所以需要对象存储（INFO-05）。输入视频至少约 41 万像素，480×864 刚好够。
- **不收带真人脸的参考图和视频。** AI 画的人脸会不会被拦，第二阶段要试。
- 结果在 `content.video_url`，保存 24 小时。个人账号最多同时跑 3 个任务，企业 10 个。

**MiniMax 官方 H3**（[官方文档](https://platform.minimax.io/docs/api-reference/video-generation-v2-create)）
- 建任务：`POST /v2/video_generation`；查任务：`GET /v2/query/video_generation/{task_id}`。国际站 `https://api.minimax.io`，国内站地址开工时核对。
- 也是 `content[]` 加 `role` 的写法，跟 Seedance 很像，两个驱动可以共用一个基类。时长是 4～15 的整数。分辨率只有 768P 和 2K，没有 480p。

**GPT Image**（[官方文档](https://developers.openai.com/api/docs/guides/image-generation)）
- 有参考图用 `/v1/images/edits`，没有用 `/v1/images/generations`。返回 base64。
- 宽高都要是 16 的倍数，最长边 3840，总像素 655,360～8,294,400。
- 复杂的图可能要两分钟。账号可能要先做组织验证。参考图最多 16 张是第三方文档写的，官方页没写明。

**千问 Image**（[官方文档](https://help.aliyun.com/zh/model-studio/qwen-image-generation-and-editing-api-reference)）
- 地址里带业务空间编号：`https://{WorkspaceId}.cn-beijing.maas.aliyuncs.com`。有 OpenAI 兼容写法 `/compatible-mode/v1/images/generations`，参考图放扩展字段 `image`。
- 总像素不超过 2048×2048。3.0 系列参考图 1～3 张，2.1 系列 1～10 张。
- 尺寸写法两种接口不同：兼容接口是 `2688x1512`，DashScope 接口是 `2688*1512`。链接 24 小时失效。

**DeepSeek**（[官方文档](https://api-docs.deepseek.com/quick_start/pricing)）
- 兼容 OpenAI 写法。`deepseek-flash` 能看图，`deepseek-v4-pro` 不能。图片只能放在 `user` 消息里。

**Claude**（[官方文档](https://platform.claude.com/docs/en/claude_api_primer)）
- 用官方 `anthropic` SDK。`claude-opus-5-6` 不能关闭思考，也不接受思考预算参数，不要传。

**GPT**（[官方文档](https://developers.openai.com/api/docs/models/compare)）
- `gpt-6.3-astra`、`gpt-6.2-sol`、`gpt-6.1-terra`、`gpt-6-luna` 都能看图。

每家的地址都能在 `.env` 里改，换地域或走公司网关时用。OpenAI 和 Claude 只在它们支持的地区开放；用不了时，DeepSeek 看图和写分镜、千问生图、H3 或 Seedance 生视频，也能走完整条流程。

## 6. 功能一：create

| 步 | 名字 | 用谁 | 结果 |
| --- | --- | --- | --- |
| 1 | `product_card` | `vision` | `product.json` |
| 2 | `brief` | 程序；`guided` 时用 `writer` 出选项 | `brief.json`、`prompt.md`（最终用的提示词） |
| 3 | `storyboard` | `writer` | `storyboard.json`、`storyboard.md`（五列表格） |
| 4 | `sheet` | `image` | `sheet.png` 九宫格，默认要确认 |
| 5 | `keyframes` | 程序切图，必要时 `image` 重画 | `frames/01.png` … |
| 6 | `clips` | `writer` 翻译提示词，`video` 生成 | `clips/01.mp4` … |
| 7 | `assemble` | 程序 | `final.mp4` |

**第 2 步，三种模式最后都变成同一样东西：一段提示词。**
- `auto`：内置模板 `director_9`，变量用默认值。
- `guided`：同一个模板，后面接上“用户补充的要求”。先跑第 1 步，让 `writer` 出选项，然后停在 `needs_confirm` 等用户交回答。用户改过拼好的提示词，就存进 `raw_prompt`，之后按 `raw` 走。
- `raw` 且 `raw_target=storyboard`：用户原文代替模板。程序只在后面追加 JSON 输出要求。
- `raw` 且 `raw_target=video`：跳过第 3～5 步，原文加产品图直接交给视频模型。模型会 `reference` 就把产品图当参考图，不会就当首帧图。

```yaml
# config/brief_form.yaml
# 前端照着它画表单。改题目不用改代码。
# options_from 表示选项从哪来：product 是看图认出来的，writer 是让模型按这个产品现写的。
questions:
  - {id: key_message, ask: 最想让人记住哪一点, type: single, options_from: product, allow_custom: true, required: true}
  - {id: audience, ask: 卖给谁, type: single, options_from: writer, option_count: 3, allow_custom: true}
  - id: platform
    ask: 发在哪
    type: single
    options: [抖音, 小红书, 淘宝, TikTok, Instagram, 独立站]
    sets_ratio: {抖音: "9:16", 小红书: "9:16", TikTok: "9:16", Instagram: "9:16"}
  - {id: style, ask: 想要什么感觉, type: single, options: [高端的创意产品展示, 真实生活场景, 节日送礼, 对比演示], allow_custom: true}
  - {id: hook, ask: 挑一个开头, type: single, options_from: writer, option_count: 3, allow_custom: true}
  - {id: price, ask: 价格和优惠, type: text, hint: 只有你知道，AI 不会替你编}
  - {id: avoid, ask: 有什么不能说、不能出现, type: text}
```

**第 3 步**：`writer` 能看图就把产品图一起给它，不能看图就只给 `ProductCard`。用 `Storyboard.problems()` 检查，不合格带着原因重问。

**第 4 步，九宫格**：用产品图当参考图。行数和列数一样，所以整张图的画幅就是每一格的画幅：

| 生图模型 | 16:9 整图 → 每格 | 9:16 整图 → 每格 |
| --- | --- | --- |
| GPT Image 2.6 | 3840×2160 → 1280×720 | 2160×3840 → 720×1280 |
| 千问 Image | 2688×1512 → 896×504 | 1512×2688 → 504×896 |

4 个镜头以内用 2×2，9 个以内用 3×3，多出来的格子不管。超过 9 个就每 9 个一张，后面的图拿第一张当参考，风格才接得上。

`sheet_prompt` 第 3 步已经写好。用户改过分镜，或者镜头超过 9 个，就用 `prompts/storyboard/sheet_prompt.md` 重写。

**第 5 步，切图**：九宫格不能整张喂给首帧模式，否则视频的第一帧就是一张九宫格。`grid.py` 先按等分切，再在切线附近找分隔线微调，每边往里收一点去掉白边。每格再裁成视频模型要的尺寸。`vision` 对着产品图逐格检查，把可能走样的标出来，由用户决定重不重画。重画时用产品图加这一格当参考。

**第 6 步，生视频**：默认 `per_shot`，每个镜头一段。镜头往往只有一两秒，模型一段最短 4～5 秒，所以多生成一点，只用中间那截：

```python
# app/pipelines/planner.py
"""把镜头换算成要向视频模型要几段、每段几秒、用哪一截。各家时长限制只影响这个文件。"""
import math

from app.schemas import ClipPlan, SegmentPlan, Shot, SourceShot, VideoCaps


def plan_clips(shots: list[Shot], caps: VideoCaps, head: float = 0.5, tail: float = 0.8) -> list[ClipPlan]:
    """每段的开头刚起步、结尾在减速，都不用。head 和 tail 来自 config/app.yaml。"""
    return [ClipPlan(shot=s.index, generate_s=caps.fit(head + s.duration_s + tail), use_from=head, use_to=head + s.duration_s)
            for s in shots]


def plan_segments(shots: list[SourceShot], caps: VideoCaps, video_s: float) -> list[SegmentPlan]:
    """只管要换产品的镜头。相邻的并成一段；太长就拆开；太短就往两边多带一点，做完再切回原来的长度。"""
    if video_s < caps.min_s:
        raise ValueError(f"整条视频只有 {video_s:g} 秒，这个模型至少要 {caps.min_s:g} 秒")
    runs: list[tuple[float, float, list[int]]] = []
    for s in (s for s in shots if s.plan == "swap"):
        if runs and abs(runs[-1][1] - s.start_s) < 0.05 and s.end_s - runs[-1][0] <= caps.max_s:
            runs[-1] = (runs[-1][0], s.end_s, runs[-1][2] + [s.index])
            continue
        parts = max(1, math.ceil((s.end_s - s.start_s) / caps.max_s - 1e-6))
        step = (s.end_s - s.start_s) / parts
        runs += [(s.start_s + i * step, s.start_s + (i + 1) * step, [s.index]) for i in range(parts)]
    out = []
    for a, b, ids in runs:
        lo = max(0.0, a - max(0.0, caps.min_s - (b - a)) / 2)
        hi = min(video_s, max(b, lo + caps.min_s))
        lo = min(lo, max(0.0, hi - caps.min_s))
        out.append(SegmentPlan(shots=ids, clip_from=lo, clip_to=hi, use_from=a - lo, use_to=b - lo))
    return out
```

生成方式做成可以换的 `strategy`。第一阶段只写 `per_shot`，另外两个留好位置，选了就返回 501。

| `strategy` | 怎么做 | 15 秒的片子要生成多少（按 H3 算） | 需要的模式 |
| --- | --- | --- | --- |
| `per_shot` | 一个镜头一段 | 9 段，每段 5 秒，共 45 秒 | `first_frame` |
| `per_row` | 九宫格一行三个镜头一段，段内在哪切由模型决定 | 3 段，共 15 秒左右 | `reference` |
| `one_pass` | 九宫格整张当参考图，一次出整条 | 1 段 15 秒 | `reference` |

镜头衔接的规矩，写进提示词和剪辑：
- 所有首帧来自同一张九宫格，光线和人物才统一。
- 相邻两段要么接同一个动作（`match_action`），要么远近差得足够多（`cut_away`），最僵的是只差一点点。
- `match_action` 的两段，前一段可以再加一张尾帧，模型支持 `first_last` 时才用。
- 动作写“正在继续”，不写“开始”。

**第 7 步，剪辑**：按 `ClipPlan` 截取；统一调色到第一段；字幕和价格用 Pillow 画成透明图再叠上去，不让视频模型画字；放大到 1080p 输出。参数都放 `config/app.yaml`。

声音分三层：片段自带的音效，压低音量；背景音乐，有就从头铺到尾；旁白走 `voice` 位置，先关着，文字留在分镜表里。视频提示词只要音效，不要音乐和人声，不然每段的音乐不一样，一切就断。

## 7. 功能二：swap

视频生视频的模型是有的：Seedance 2.5 和 2.6 有专门的编辑模式，H3 能拿视频当参考。所以主线是“编辑”，不是“看懂以后全部重画”。看懂视频仍然要做，用来决定改哪里、怎么写提示词，也给别人的视频重拍用。

| 步 | 名字 | 用谁 | 结果 |
| --- | --- | --- | --- |
| 1 | `ingest` | 程序 | 统一格式的 `source.mp4`、原声 `audio.wav` |
| 2 | `cut` | PySceneDetect | 每个镜头的起止时间 |
| 3 | `analyze` | `vision`，节奏由程序算 | `analysis.json`：运镜、灯光、材质、转场、节奏、动作、产品在哪 |
| 4 | `plan` | 程序 | 每个镜头 `keep`、`swap`、`remake` 或 `ask` |
| 5 | `proof` | `image` | 每段一张换好产品的静态图，默认要确认 |
| 6 | `swap_clips` | `video`，先找会 `edit` 的，没有再用 `reference` | 换好的片段 |
| 7 | `conform` | 程序 | 对齐到原镜头的时长、尺寸和颜色 |
| 8 | `assemble` | 程序 | 放回原时间线，接上原声，`final.mp4` |

更稳的关键在四点：
1. **只动有产品的镜头。** 其他镜头原样保留，剪辑、节奏、转场自然都在。
2. **先换一张静态图给用户看。** 图便宜，也看得出产品对不对。点头以后，这张图跟产品图一起当参考。
3. **一段里可以有几个镜头。** 编辑模型一段最短 4 秒，单个镜头常常不到，用 `plan_segments` 合并或往两边多带一点。
4. **改完要对齐。** 输出时长可能差零点几秒，先对齐再放回去，不然原声会错位。

第 3 步先用全片的截图认出主要产品，填进 `old_product`，用户能改。再给每个镜头抽 5 张截图，拼成一张带时间的图给 `vision`。节奏由程序从切点算。截图看不准运镜时，以后在 `vision` 位置换一个能直接看视频的模型。

第 4 步怎么决定，按顺序判断：
1. 用户选了“这是别人的视频” → 全部 `remake`：用 `prompts/storyboard/remake.md` 写成一份新的 `Storyboard`，镜头数和时长跟原片一样，再从 `create` 的第 4 步往下走。
2. 镜头里没有产品 → `keep`。
3. 有产品，但外形和用法差太多（例如按压泵头换滴管瓶） → `ask`，把原因告诉用户。
4. 其余 → `swap`。有真人脸时，只能选 `accepts_real_faces` 为真的视频模型。

第 6 步选模型：先用 `{"edit", "video_input"}` 去 `pick`，没有再用 `{"reference", "video_input"}`。在第 1 步之前就选好，免得前面花了钱才发现缺东西。两种模式不一样：`edit` 是真的改原片。`reference` 是拿原片当参考重新生成，像不像原片，要第二阶段试过才知道；用它时，原片段放进 `ref_videos`，产品图和换好的静态图放进 `ref_images`。

`ingest` 时必须问用户一句：这条视频是自己的或有授权，还是别人的（`source_rights: own | others`）。没有这个答案不往下走。

原声默认保留。原声里提到旧产品的名字或价格时，在结果里提醒用户，第一版不自动改口播。

## 8. 提示词

一段一个文件，用 `{{名字}}` 放变量，程序只做替换。下面每块第一行的 `# prompts/...` 是文件路径，不要写进文件。`{{schema}}` 用 Pydantic 的 `model_json_schema()` 生成。

### 8.1 内置导演模板

这是 Hongyu 的原文，只把数字和风格换成了变量。用默认值填进去，要跟原文一字不差。

```text
# prompts/storyboard/director_9.md
你现在是世界顶级的短片导演及视觉策划专家。你的任务是根据我提供的产品图片，构思并策划一支{{duration_s}}秒的视频广告，{{style}}。包含{{shot_count}}个关键镜头。
请严格按照以下两个步骤执行：
第一步：策划与分镜设计基于产品卖点、风格及视觉特征，设计一个引人入胜的视觉叙事逻辑。请输出一个包含{{shot_count}}个镜头的 Markdown分镜表格，表头需包含：镜头序号（1-{{shot_count}}）；景别与运镜（如：特写/推镜头/低角度）；画面详细描述（需精确描述产品在画面中的状态，确保与原产品一致）；时长（总计{{duration_s}}秒）；旁白/音效。
第二步：编写绘画提示词，我需要你编写一段生图提示词，生成一张{{grid}}网格的分镜设计图（即一张大图里包含{{shot_count}}个按顺序排列的{{ratio}}画面）。
```

默认值：`duration_s=15`，`style=高端的创意产品展示`，`shot_count=9`，`grid=3x3`，`ratio=16:9`。

### 8.2 追加的输出要求

`auto`、`guided`、`raw`、`remake` 都接在后面。

```text
# prompts/storyboard/_output.md
以上是创作要求。为了让程序读取，请把两步的结果合成一个 JSON 输出，不要输出表格，也不要写别的话。程序会把它还原成表格。

产品资料：
{{product_card}}

用户补充的要求（没有就忽略）：
{{answers}}

JSON 的格式：
{{schema}}

要求：
1. 镜头正好 {{shot_count}} 个，时长加起来正好 {{duration_s}} 秒。
2. picture 写清产品的角度、位置和状态。产品的外形、颜色、标签以产品图为准，不要改。
3. motion 只写一个动作、一种镜头移动，写成正在继续的样子。
4. joint_to_next：下一个镜头接同一个动作，写 match_action；换主体或远近差很多，写 cut_away；最后一个写 end。
5. 卖点先用产品资料里的 selling_points，它是空的就用 selling_point_ideas。不要编功效、数字、销量或“我用了两周”这类亲身体验。
6. on_screen_text 是字幕，由程序叠加。picture 和 sheet_prompt 里都不要让画面出现字幕、数字或水印。
7. sheet_prompt 要写明：{{grid}} 等分网格，从左到右、从上到下，每格 {{ratio}}，格子一样大；同一个产品、同一种光线和色调；不要格子编号和文字；然后按顺序描述每一格的画面。
```

`raw` 且用户原文的镜头数或时长跟 `Brief` 不同时，以用户原文为准，先让 `writer` 从原文里读出这两个数，写回 `Brief`。

### 8.3 看产品图

```text
# prompts/analysis/product_card.md
看这几张产品图，填写产品资料，只输出 JSON。
- 只写看得见的。看不清的字、猜不准的材质，写进 unsure，不要补全。
- look 写到能让画师照着画：外形、比例、颜色、材质、反光，瓶盖、泵头或滴管这类细节。
- must_keep 写三到五条画错了就不是这个产品的地方。
- selling_point_ideas 写六条以内，每条不超过八个字，只从看得见的信息推。不写医疗、功效或数据类的话。
- price 和 selling_points 留空，只能由用户填。
JSON 的格式：
{{schema}}
```

### 8.4 分镜翻译成视频提示词

由 `writer` 翻译，每个镜头一次，用哪个文件看模型清单里的 `prompt`。人和产品的长相交给首帧图，提示词里不重复描述。`{{shot}}` 只放景别、运镜、画面、动作、时长和音效，旁白和字幕不给它，免得画进视频里。

```text
# prompts/video/h3.md
把这个镜头写成 MiniMax H3 的英文提示词，直接输出提示词，不要解释。写三段，段名照抄：
integrated_multimodal_description: [Shot 1] ……（一个连续镜头。用 <Picture 1> 指首帧图里的人和产品，不重新描述长相。写正在发生的动作，再写镜头怎么动、幅度多大、多快。）
overall_soundscape: ……（只写环境音和动作音，没有人说话。）
non_diegetic_music: ……（没有配乐。写法按官方指南。）
只写想看到的，不写“不要什么”。
镜头：{{shot}}
```

H3 的提示词前面还要有固定的一句，说明参考图对应视频的哪个时间。这句由程序拼上去，不让模型抄：

```yaml
# prompts/video/h3.first_line.yaml
# 按模式取一句，放在写好的提示词前面，中间空一行。别的模型没有这个文件，就不拼。
first_frame: "For the target video, at 0.00 seconds into the target video, <Picture 1> (from [Shot 1]) is fully referenced."
first_last: "How the reference pictures align with the target video — Picture 1 (from Shot 1) aligns with the 0.00-second mark of the target video; Picture 2 (from Shot 1) aligns with the {{end}}-second mark of the target video."
frames: {fps: 24, step: 17, plus: 5}      # 算 {{end}} 用：帧数是 17 的倍数加 5。要 5 秒，得到 124 帧，写 5.17
```

官方写法在 [MiniMax 的提示词指南](https://github.com/MiniMax-AI/MiniMax-H3/blob/main/skills/h3-prompt-writing/references/base-en.txt)，写 `reference` 用的模板前先读它。

```text
# prompts/video/seedance.md
把这个镜头写成 Seedance 的中文提示词，直接输出提示词，不要解释。
顺序：主体、动作、场景、画面风格、运镜、声音。用 @图片1 指首帧图，说明它提供人物、产品和构图。
不要重新描述人和产品的长相。写正在发生的动作。声音只写环境音和动作音，没有配乐，没有人说话。
镜头：{{shot}}
```

### 8.5 看懂参考视频

```text
# prompts/analysis/source_shot.md
这张图是参考视频里第 {{index}} 个镜头的 5 张截图，从左到右按时间排列，时间写在下面。
按 JSON 格式填写：景别、运镜、灯光、材质、动作、怎么转到下一个镜头、画面里压着的字。
再判断：有没有产品，产品什么角度、在手里还是桌上，手有没有挡住它，有没有看得清的真人脸。
运镜从截图之间的变化推断，看不出来就写“看不出”。
要被换掉的产品是：{{old_product}}
JSON 的格式：
{{schema}}
```

`index`、`start_s`、`end_s`、`plan` 由程序填，生成这里的 `{{schema}}` 时去掉。

### 8.6 换产品

```text
# prompts/swap/proof.md
把图片 1 里的 {{old_product}} 换成图片 2 的 {{product_name}}。
新产品的外形、比例、颜色、材质和标签以图片 2 为准，忽略图片 2 的背景。真实大小：{{real_size}}。
位置、朝向、透视、光线、倒影和被手挡住的部分，跟图片 1 里的旧产品一致。
人物、手、背景、构图、画面里的其他东西都不变。
```

```text
# prompts/swap/seedance.md
编辑视频：把 @视频1 里的 {{old_product}} 替换成 @图片1 的 {{product_name}}。
@视频1 决定构图、运镜、动作、光线、剪辑点和时间。
@图片1 决定新产品的外形、比例、颜色、材质和标签，忽略它的背景。@图片2 是换好以后应有的样子。
范围：每一帧里出现旧产品的地方，包括倒影和影子。
保持不变：人物、手的动作、背景、画面里的其他物品、镜头运动、剪辑点。
```

H3 的换产品模板 `prompts/swap/h3.md` 等 INFO-03 到了再写，先放一个占位文件，写明缺什么。

### 8.7 照别人的视频重拍

```text
# prompts/storyboard/remake.md
下面是一条参考视频的拆解。照它的结构，给我的产品重新写一份分镜。
保留：镜头顺序、每个镜头的时长、景别、运镜、转场，和整条的节奏。
换掉：产品、人物、场景、文案和音乐。不要照抄原来的台词和画面里的字。
参考视频：
{{source_analysis}}
```

### 8.8 还有五段短的，由你来写

共同的要求：只写看得见的，看不清就说看不清；不编功效和数字；生图的都要写明画面里没有文字、边框和水印。

| 文件 | 干什么 | 输出 |
| --- | --- | --- |
| `prompts/brief/suggestions.md` | 引导模式出选项 | `audience` 三条，写谁在什么情况下需要它；`hook` 三条，写前三秒看到和听到什么，手法各不相同 |
| `prompts/storyboard/sheet_prompt.md` | 按改过的分镜重写九宫格提示词，要求同 8.2 第 7 条 | 一段提示词 |
| `prompts/image/redraw.md` | 照九宫格某一格的构图，用产品图重画一张清晰的 | 一张图 |
| `prompts/analysis/check_product.md` | 对比产品图和生成的画面 | `same`、`diffs` |
| `prompts/analysis/source_overview.md` | 看参考视频的全片截图 | `old_product`、`style` |

## 9. 接口和命令行

前端以后做，接口先按这样的界面设计：**向导加分镜板**。第一页传图、选模式；第二页是九宫格和每个镜头一张卡片，能改字、能单独重做；第三页看成片、换某一段、下载。不做自由画布，也不做纯聊天。

| 方法和路径 | 做什么 |
| --- | --- |
| `POST /api/assets` | 上传产品图、参考视频 |
| `GET /api/models` | 四个位置各有哪些模型、能不能用、缺什么。不返回密钥和地址 |
| `GET /api/brief-form` | 引导模式的题目 |
| `POST /api/projects` | 新建。`kind: create 或 swap`，带素材、Brief、`models`、`source_rights` |
| `GET /api/projects/{id}` | 当前状态、每一步的结果 |
| `POST /api/projects/{id}/suggestions` | 引导模式：让模型按产品给出人群和开头的选项 |
| `PUT /api/projects/{id}/brief` | 交引导模式的回答，或者改拼好的提示词 |
| `POST /api/projects/{id}/prompt/preview` | 看拼好的提示词 |
| `PUT /api/projects/{id}/storyboard` | 用户改分镜 |
| `POST /api/projects/{id}/steps/{step}/confirm` | 过闸门 |
| `POST /api/projects/{id}/steps/{step}/redo` | 重做这一步，可以换模型 |
| `POST /api/projects/{id}/shots/{index}/redo` | 只重做一个镜头，可以换模型 |
| `GET /api/files/{asset_id}` | 取文件 |

命令行：`models`、`create <图...> [--mode] [--prompt-file] [--writer] [--image] [--video]`、`swap <视频> <图...> --rights own|others`、`status <id>`、`confirm <id> <step>`、`redo <id> [--shot N]`。

**ComfyUI 只当内部服务。** 它没有登录，拿到地址的人就能用显卡、看工作流。前端和接口返回里都不能出现它的地址、工作流 JSON 或节点名。

## 10. 规则检查

放在 `policy.py`，数据放 `config/app.yaml`。命中时给用户能看懂的话。

| 情况 | 怎么办 | 依据 |
| --- | --- | --- |
| 模型的 `license` 不许用在这个市场（自部署的 H3：美国、欧盟、英国、韩国） | 不让用，提示换模型 | [H3 许可](https://huggingface.co/MiniMaxAI/MiniMax-H3/raw/main/LICENSE)，生成的视频也算在内 |
| 用到自部署的 H3 | 界面要显著写“MiniMax H3”，接口返回一个标记给前端 | 同上 |
| 素材有真人脸，选了不收真人脸的模型 | 自动换模型，没有可换的就停下说明 | Seedance 官方文档 |
| `source_rights` 是 `others` | 只能 `remake`，不能 `swap` | 产品自己的规则 |
| 成片 | 标“AI 生成”，默认开 | 国内的 AI 内容标识规定、各平台要求 |

AutoDL 的公网地址[条款](https://api.autodl.com/docs/service_agreement/)写的是只限科研、只能本人用。所以 AutoDL 只用来开发。正式给客户用之前，显卡要换到能商用的地方，代码上只是换 `COMFY_URL`。

## 11. 默认选择

Hongyu 随时能改这个文件，不用改代码。

```yaml
# config/app.yaml
create:
  ratio: "16:9"                 # 按 Hongyu 的提示词。选了抖音、小红书、TikTok、Instagram 就变成 9:16
  duration_s: 15
  shot_count: 9
  style: 高端的创意产品展示
  strategy: per_shot            # 坏了只重做那一个镜头。代价：用 H3 要生成 9 × 5 = 45 秒，只用 15 秒
swap:
  max_source_s: 60              # 参考视频最长几秒，控制花费
video:
  resolution: 480p              # 省钱，成片再放大
gates: {sheet: true, proof: true, clips: false}   # true 就停下等用户确认。前两步之后才开始花大钱
retry: {network: 2, bad_result: 0}                # 效果不好不自动重做，免得悄悄花钱
edit:
  head_s: 0.5                   # 每段开头去掉多少
  tail_s: 0.8                   # 每段结尾去掉多少
  short_side: 1080
  fps: 24                       # create 用；swap 跟原片一样
  clip_sfx_volume: 0.6
  bgm: null                     # INFO-13，没有也能出片
  voice: false                  # 配音，以后做
  ai_label: true
markets: []                     # INFO-11，卖到哪些国家。空着就不拦，只提醒
licenses:                       # 模型清单里写了 license 的，按这里检查。EU 表示欧盟全部成员国
  minimax-h3-community: {blocked_markets: [US, GB, KR, EU], show_in_ui: MiniMax H3}
```

## 12. 待补信息

生成 `INFO_NEEDED.md` 和 `.env.example` 时，编号和名字要跟这里一致。密钥和地址由 Hongyu 自己填进 `.env`，不要让他贴在聊天里。

| 编号 | 要什么 | 去哪拿 | 填到哪 |
| --- | --- | --- | --- |
| INFO-01 | ComfyUI 地址 | AutoDL 开机 → 控制面板“启动ComfyUI”页 → 第二行“ComfyUI地址”。设了 IP 白名单要把这台电脑加进去 | `COMFY_URL` |
| INFO-02 | H3 首尾帧工作流 | 已经有了：`U02-minimax_h3_图生视频官方无加速版.json`，放在项目文件夹里 | `workflows/h3_fl2va/workflow.api.json` |
| INFO-03 | H3 多图、视频参考工作流 | ComfyUI 里打开 U01 开头的多图参考工作流，跑通一次，导出（API）。换产品还要一份能放参考视频的 | `workflows/h3_ref2va/` |
| INFO-04 | 火山方舟密钥；用 2.6 还是 flash；个人还是企业账号 | 火山方舟控制台 | `ARK_API_KEY`、`models.yaml` |
| INFO-05 | 对象存储，要能给出公网链接 | 火山 TOS、阿里 OSS 或任何 S3 兼容的 | `S3_ENDPOINT`、`S3_BUCKET`、`S3_ACCESS_KEY`、`S3_SECRET_KEY`、`S3_PUBLIC_BASE` |
| INFO-06 | 千问密钥和业务空间编号、地域 | 阿里云百炼 | `DASHSCOPE_API_KEY`、`DASHSCOPE_BASE_URL` |
| INFO-07 | OpenAI 密钥 | OpenAI 平台，先确认所在地区能用 | `OPENAI_API_KEY`、`OPENAI_BASE_URL` |
| INFO-08 | Claude 密钥 | Claude Console，先确认所在地区能用 | `ANTHROPIC_API_KEY`、`ANTHROPIC_BASE_URL` |
| INFO-09 | DeepSeek 密钥 | DeepSeek 开放平台 | `DEEPSEEK_API_KEY` |
| INFO-10 | MiniMax 官方密钥和站点，可以不要 | MiniMax 开放平台 | `MINIMAX_API_KEY`、`MINIMAX_BASE_URL` |
| INFO-11 | 卖到哪些国家、发哪些平台 | Hongyu 定 | `config/app.yaml` |
| INFO-12 | 第 11 节的默认选择要不要改，尤其是画幅和镜头数 | Hongyu 定 | `config/app.yaml` |
| INFO-13 | 字体、背景音乐、Logo，要有商用授权 | Hongyu 给 | `data/brand/` |
| INFO-14 | 测试素材：产品图 1～3 张，自己拍的参考视频 1 条 | Hongyu 给 | `data/samples/` |
| INFO-15 | 放大用的工作流，可以不要 | ComfyUI 里导出（API） | `workflows/upscale/` |

不用全部补齐。四个位置各有一个能用的模型，再加测试素材 INFO-14，就能开始第二阶段：

- 生视频：INFO-01 或 INFO-04
- 生图：INFO-06 或 INFO-07
- 看图和写分镜：INFO-07、INFO-08、INFO-09 里的一个
- 要试换产品，再加 INFO-04 和 INFO-05，或者 INFO-01 和 INFO-03

## 13. 第二阶段（现在不做）

等 Hongyu 说“信息补齐了，开始第二阶段”再按顺序做，每步过了才做下一步：

1. 全部换成 `fake`，两条流程空跑一遍，不花钱。
2. `vision` 和 `writer`：一张产品图写出合格的分镜。
3. `image`：出一张九宫格，切成 9 张。
4. `video`：只生成一段。
5. `create` 完整跑一条。
6. `swap` 先换一个镜头，再换整条。

整个第二阶段最多生成 30 段视频，超过先问 Hongyu。用完 AutoDL 提醒他关机。在服务器上只生成和下载，不删东西，不改设置。

## 附录 A：ComfyUI 驱动

工作流是核心资产，换工作流不该改代码。每个工作流一个文件夹：导出的 `workflow.api.json`，加一份 `map.yaml` 说明哪个格子填什么。

下面这份对应 Hongyu 的 U02 工作流。它用的不是官方的“加载图像”节点，图和提示词都填在 `ZealmanH3PickReferenceMedia` 里。

```yaml
# workflows/h3_fl2va/map.yaml
inputs:
  prompt:      {class: ZealmanH3PickReferenceMedia, field: prompt}
  first_frame: {class: ZealmanH3PickReferenceMedia, field: ref_image_0}
  last_frame:  {class: ZealmanH3PickReferenceMedia, field: ref_image_1}   # 从连线推断：第二张图接到 last_frame
  seconds:     {class: ZealmanH3PickReferenceMedia, field: seconds}
  aspect:      {class: ZealmanH3PickReferenceMedia, field: aspect_ratio}
  megapixels:  {class: ZealmanH3PickReferenceMedia, field: megapixels}
  width:       {class: MiniMaxH3ImageToVideo, field: width}
  height:      {class: MiniMaxH3ImageToVideo, field: height}
  seed:        {class: RandomNoise, field: noise_seed}
  file_prefix: {class: ZealmanVideoOutput, field: filename_prefix}
clear:                                    # 提交前先清掉手动跑时留下的素材
  - {class: ZealmanH3PickReferenceMedia, field: "ref_image_*"}
aspects:                                  # 9:16 抄自原工作流；16:9 是按 ComfyUI 自带的写法填的，第二阶段确认
  "16:9": "16:9 (Widescreen)"
  "9:16": "9:16 (Portrait Widescreen)"
sizes:                                    # 宽、高、megapixels
  480p: {"16:9": [864, 480, 0.4], "9:16": [480, 864, 0.4]}
  768p: {"16:9": [1344, 768, 0.98], "9:16": [768, 1344, 0.98]}
```

这段代码在 ComfyUI 0.49.0 上，用 Hongyu 的真实工作流跑通过上传、提交、查询、下载。那台机器没有显卡，H3 和 Zealman 的节点是替身，要到第二阶段才第一次真跑。

```python
# app/providers/video_comfyui.py
"""把 ComfyUI 当成一个视频模型来用。"""
import copy
import fnmatch
import io
import json
import random
import re
import uuid
from pathlib import Path

import httpx
import yaml
from PIL import Image, ImageOps

from app.schemas import VideoCaps, VideoJob, VideoMode, VideoRequest


class ComfyUIVideo:
    def __init__(self, base_url: str, workflow_dirs: dict[str, Path], caps: VideoCaps):
        self.base = base_url.rstrip("/")
        self.dirs = workflow_dirs                      # {"first_frame": 文件夹, ...}
        self.caps = caps
        self.web = httpx.Client(timeout=120, trust_env=False)   # 直连，不走电脑上的代理

    # ---- 对外的三个方法 ----
    def submit(self, req: VideoRequest) -> str:
        folder = self.dirs[req.mode]
        graph = json.loads((folder / "workflow.api.json").read_text(encoding="utf-8"))
        rules = yaml.safe_load((folder / "map.yaml").read_text(encoding="utf-8"))
        size = rules["sizes"].get(req.resolution, {}).get(req.ratio)
        if size is None:
            raise ValueError(f"{folder}/map.yaml 的 sizes 里没有 {req.resolution} {req.ratio}，先加上")
        width, height, megapixels = size
        prefix = f"job{uuid.uuid4().hex[:12]}"         # 每个任务一个独有的文件名，下载时靠它认
        values = {
            "prompt": req.prompt, "seconds": int(req.duration_s), "aspect": rules["aspects"][req.ratio],
            "width": width, "height": height, "megapixels": megapixels, "file_prefix": prefix,
            "seed": req.seed if req.seed is not None else random.randrange(2**31),   # 种子不换，每次出来都一样
        }
        if req.first_frame:
            values["first_frame"] = self._upload(req.first_frame, f"{prefix}_a.png", (width, height))
        if req.mode == VideoMode.first_last and req.last_frame:
            values["last_frame"] = self._upload(req.last_frame, f"{prefix}_b.png", (width, height))
        r = self.web.post(f"{self.base}/api/prompt", json={"prompt": self._fill(graph, rules, values), "client_id": prefix})
        if r.status_code != 200:                       # 哪个格子填错了，写在返回里
            raise RuntimeError(f"ComfyUI 不收这个任务：{r.text[:1500]}")
        return f"{r.json()['prompt_id']}:{prefix}"

    def poll(self, job_id: str) -> VideoJob:
        job = self._job(job_id)
        if not job:
            return VideoJob(status="running")          # 没做完时 ComfyUI 返回空
        if job["status"]["status_str"] != "success":
            return VideoJob(status="failed", error=json.dumps(job["status"]["messages"][-1], ensure_ascii=False)[:1500])
        return VideoJob(status="succeeded")

    def download(self, job_id: str, out: Path) -> Path:
        job, prefix = self._job(job_id), job_id.split(":")[1]
        for query in self._candidates(job["outputs"], prefix):
            r = self.web.get(f"{self.base}/api/view", params=query)
            if r.status_code == 200 and r.content[4:8] == b"ftyp":      # 确认真的是 mp4
                part = out.with_suffix(".part")
                part.write_bytes(r.content)
                part.replace(out)
                return out
        raise RuntimeError(f"跑完了，但没认出视频文件：{json.dumps(job['outputs'], ensure_ascii=False)[:1500]}")

    # ---- 内部 ----
    def _job(self, job_id: str) -> dict | None:
        pid = job_id.split(":")[0]
        return self.web.get(f"{self.base}/api/history/{pid}").json().get(pid)

    def _upload(self, path: Path, name: str, size: tuple[int, int]) -> str:
        buf = io.BytesIO()
        img = ImageOps.exif_transpose(Image.open(path)).convert("RGB")
        ImageOps.fit(img, size, Image.LANCZOS).save(buf, "PNG")         # 先居中裁好，不然 H3 会把图拉变形
        r = self.web.post(f"{self.base}/api/upload/image", data={"overwrite": "true"},
                          files={"image": (name, buf.getvalue(), "image/png")})
        r.raise_for_status()
        j = r.json()
        return f"{j['subfolder']}/{j['name']}" if j.get("subfolder") else j["name"]

    @staticmethod
    def _fill(graph: dict, rules: dict, values: dict) -> dict:
        graph = copy.deepcopy(graph)
        for rule in rules.get("clear", []):
            for node in graph.values():
                if node["class_type"] == rule["class"]:
                    for key in fnmatch.filter(list(node["inputs"]), rule["field"]):
                        del node["inputs"][key]
        for key, value in values.items():
            rule = rules["inputs"].get(key)
            if rule is None:
                continue
            nodes = [n for n in graph.values() if n["class_type"] == rule["class"]]
            if not nodes:
                raise ValueError(f"工作流里没有 {rule['class']}，map.yaml 和 workflow.api.json 对不上")
            for node in nodes:
                node["inputs"][rule["field"]] = value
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
        names = re.findall(prefix + r'[^"&/\\]*?\.mp4', json.dumps(outputs))
        names += [f"{prefix}_00001{end}.mp4" for end in ("", "_", "-audio")]
        return found + [{"filename": n, "subfolder": "", "type": "output"} for n in names]
```

接 `reference` 时：`map.yaml` 里加上参考图和参考视频的格子，`submit` 里多传几个文件。视频也用 `/api/upload/image` 这个接口上传，字段名同样是 `image`。
