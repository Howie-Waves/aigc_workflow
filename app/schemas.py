"""所有模块之间传的数据格式。照 HANDOFF 第 4 节抄的，标着“新增”的是为了解决分镜衔接和换产品补的。原来的 ClipPlan 换成了 TakePlan。"""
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
    mode: Literal["auto", "guided", "raw", "script"] = "auto"      # 新增 script：用户自己写好了脚本
    template_id: str = "director_9"
    answers: dict[str, str] = {}                # guided：每道题的回答
    raw_prompt: str | None = None               # raw：用户粘贴的原文
    raw_target: Literal["storyboard", "video"] = "storyboard"   # 粘贴的是写分镜的提示词，还是直接生视频的
    style: str = "高端的创意产品展示"
    duration_s: float = Field(15, gt=0)
    shot_count: int = Field(9, ge=1)
    ratio: Ratio = "16:9"
    language: str = "zh"
    platform: str | None = None                 # INFO-11
    market: str | None = None                   # INFO-11，两位国家代码
    max_cuts: int | None = None                 # 新增：最多硬切几次，由程序按时长算。空着就不限制（用户说了要快切、照别人的视频重拍）
    script: str | None = None                   # 新增。script：脚本原文
    speak: bool | None = None                   # 新增：旁白和台词要不要念出来。空着就是自带脚本的念，其他的不念
    subtitles: bool | None = None               # 新增：旁白和台词要不要打成字幕。空着同上
    voice: str = ""                             # 新增：用哪种声音念，名字见 config/app.yaml 的 voices。空着用第一种
    resolution: str | None = None               # 新增：拍多清晰，成片也是这么大。能选的见 config/app.yaml 的 video.resolutions，空着用默认的
    review: bool | None = None                  # 新增：true 逐步确认，false 一键完成。空着用默认的

    @property
    def talks(self) -> bool:
        return self.mode == "script" if self.speak is None else self.speak

    @property
    def subtitled(self) -> bool:
        if self.mode != "script" and not self.talks:            # AI 写的旁白没人念，就不打出来，不然跟花字说两遍一样的话
            return False
        return self.mode == "script" if self.subtitles is None else self.subtitles


class MusicIdea(BaseModel):
    """配乐要什么感觉。"""
    tags: str                                   # 英文，逗号隔开
    bpm: int = Field(ge=60, le=160)
    key: str = Field(pattern=r"^[A-G][#b]? (major|minor)$")


class Shot(BaseModel):
    index: int = Field(ge=1)
    shot_size: str                              # 景别
    camera: str                                 # 运镜
    picture: str                                # 画面详细描述，写清产品的状态
    motion: str                                 # 这个镜头里什么在动
    duration_s: float = Field(gt=0)
    voiceover: str = ""                         # 旁白，或者画面里的人说的话
    speaker: str = ""                           # 新增：谁在说。空着是画外旁白
    sfx: str = ""                               # 音效
    on_screen_text: str = ""                    # 字幕，由程序叠加，不让视频模型画
    product_visible: bool = True
    joint_to_next: Literal["cut_away", "match_action", "end"] = "cut_away"
    flows_into_next: bool = False               # 新增：和下一个镜头之间不切，一个运镜连过去
    bridge: str = ""                            # 新增：靠什么接到下一个镜头（没做完的动作、运镜方向、遮挡、对得上的形状）


class Outline(BaseModel):
    """新增。分镜分两次写，每次都短：先写这一份，定节奏、运镜和衔接，画面只有一句话。"""
    title: str
    concept: str
    shots: list[Shot] = Field(min_length=1)

    def problems(self, brief: Brief) -> list[str]:
        """不合格的地方。非空就带着这些话让模型改，最多两次。"""
        out = []
        if [s.index for s in self.shots] != list(range(1, brief.shot_count + 1)):
            out.append(f"镜头要正好 {brief.shot_count} 个，序号从 1 连续排下来")
        total = sum(s.duration_s for s in self.shots)
        if abs(total - brief.duration_s) > 0.1:
            out.append(f"时长加起来是 {total:g} 秒，要正好 {brief.duration_s:g} 秒")
        if brief.max_cuts is not None:
            cuts = len(self.runs()) - 1
            if cuts > brief.max_cuts:
                out.append(f"硬切了 {cuts} 次，太碎了，最多 {brief.max_cuts} 次。把同一个场景里只是远近或角度不同的相邻镜头改成 flows_into_next: true")
            if missing := [str(s.index) for s in self.shots[:-1] if not s.bridge.strip()]:
                out.append(f"镜头 {'、'.join(missing)} 没写 bridge，要写清靠什么接到下一个镜头")
        return out

    def runs(self) -> list[list[Shot]]:
        """连续镜头：中间不切的几格算一组。组与组之间才是硬切。"""
        out: list[list[Shot]] = [[]]
        for s in self.shots:
            out[-1].append(s)
            if not s.flows_into_next and s is not self.shots[-1]:
                out.append([])
        return out

    def to_markdown(self) -> str:
        """给用户看的五列表格。"""
        rows = ["| 镜头序号 | 景别与运镜 | 画面详细描述 | 时长 | 旁白/音效 |", "| --- | --- | --- | --- | --- |"]
        for s in self.shots:
            sound = "；".join(x for x in (s.voiceover and f"{s.speaker or '旁白'}：{s.voiceover}", s.sfx and f"音效：{s.sfx}") if x)
            cells = (str(s.index), f"{s.shot_size} / {s.camera}", s.picture, f"{s.duration_s:g} 秒", sound or "无")
            rows.append("| " + " | ".join(c.replace("|", "／").replace("\n", " ") for c in cells) + " |")
        return "\n".join(rows)


class Pictures(BaseModel):
    """新增。再写这一份：照着定好的节奏，把每一格画什么写细。"""
    pictures: list[str]
    sheet_prompt: str


class Storyboard(Outline):
    """两份合起来，就是完整的分镜。"""
    sheet_prompt: str                           # 九宫格的生图提示词。用户改了镜头，这段要重写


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
    best_frame: int = 3                         # 新增：5 张截图里产品最清楚的是第几张，换静态图就用它
    mismatch: str = ""                          # 新增：新旧产品外形或用法差太多、换了会穿帮时，写原因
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
    multi_shot = "multi_shot"                   # 新增：一段里有好几个镜头，模型自己切
    extend = "extend"                           # 新增：接着上一段的结尾往下拍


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
    # 下面都是新增
    limits: dict[VideoMode, tuple[float, float]] = {}   # 某个模式的时长上下限跟 min_s、max_s 不一样时写这里
    pins_keyframes: bool = False                # 能把图钉在指定的时间点。不能的，就按顺序当参考图给
    max_pins: int = 9                           # 改视频时，一段最多给几张换好的静态图
    cut_step_s: float = 0                       # 一段里的切点要落在几秒的整数倍上，0 是随意
    lead_in_s: float = 0                        # extend 时把上一段结尾的几秒钉在开头，成片里要去掉。0 表示模型只返回新内容
    speaks: bool = False                        # 能把台词念出来

    def for_mode(self, mode: VideoMode) -> VideoCaps:
        lo, hi = self.limits.get(mode, (self.min_s, self.max_s))
        return self.model_copy(update={"min_s": lo, "max_s": hi})

    def fit(self, seconds: float) -> float:
        """不短于 seconds、模型又允许的最短时长。"""
        want = max(seconds, self.min_s)
        got = self.min_s + math.ceil((want - self.min_s) / self.step_s - 1e-6) * self.step_s
        if got > self.max_s + 1e-6:
            raise ValueError(f"要 {seconds:g} 秒，这个模型一段最多 {self.max_s:g} 秒")
        return got


class Keyframe(BaseModel):
    """新增：视频到第 at_s 秒时，画面就是这张图。"""
    at_s: float
    image: Path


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
    keyframes: list[Keyframe] = []              # 新增：multi_shot 和 extend 用分镜图，edit 用换好产品的静态图
    lead_in: Path | None = None                 # 新增：extend 用，上一段的结尾（带声音）
    seed: int | None = None
    audio: bool = False


class VideoJob(BaseModel):
    status: Literal["queued", "running", "succeeded", "failed"]
    error: str | None = None


class TakeShot(BaseModel):
    """新增：一个镜头在成片里、在它所属的那一段里，各在什么位置。"""
    shot: int
    start_s: float                              # 成片的第几秒开始
    duration_s: float
    at_s: float                                 # 分镜图钉在这一段的第几秒
    cut_in: bool                                # 它前面是硬切


class TakePlan(BaseModel):
    """新增：一段。调一次视频模型出一段，一段里可以有好几个镜头。"""
    take: int
    shots: list[TakeShot]
    generate_s: float
    use_from: float
    use_to: float
    seam_in: Literal["first", "cut", "extend", "shared_frame"] = "first"   # 怎么接上一段
    pin_end: bool = False                       # 用到的最后一刻，画面正好是下一段的第一张分镜图


class SegmentPlan(BaseModel):
    """换产品时，从原片里截哪一段去改，改完用其中哪一截。"""
    shots: list[int]
    clip_from: float
    clip_to: float
    use_from: float
    use_to: float
    blend_in_s: float = 0                       # 新增：长镜头拆成两段时，和前一段重叠几秒，剪的时候淡化过去


# ---------- 大模型填的小表（新增） ----------

class TakeScript(BaseModel):
    """一段视频的提示词内容。时间点和固定格式由程序拼，免得模型写错。"""
    style: str                                  # 整体的影像风格和光线
    subjects: list[str] = []                    # 每个主体一句：产品、人物、场景
    summary: str = ""
    shots: list[str]                            # 每个连续镜头一段话，按顺序
    soundscape: str = ""                        # 环境音和动作音


class Suggestions(BaseModel):
    audience: list[str]
    hook: list[str]


class ProductCheck(BaseModel):
    same: bool
    diffs: list[str] = []                       # 产品哪里不一样
    props: list[str] = []                       # 道具、手哪里画错了。没让看就空着


class RepairCheck(BaseModel):
    """重画过的跟原来的比。"""
    left: list[str] = []                        # 还没改好的
    worse: list[str] = []                       # 反而变差的


class SourceOverview(BaseModel):
    old_product: str
    style: str = ""


class ScriptShot(BaseModel):
    """用户脚本里的一个镜头。除了 seconds，都是原文，一个字不改。"""
    text: str                                   # 这个镜头在脚本里的整段原文
    line: str = ""                              # 要念出来的话
    speaker: str = ""                           # 谁在说。空着是画外旁白
    caption: str = ""                           # 脚本写明要打在画面上的字
    seconds: float | None = Field(None, gt=0)


class Script(BaseModel):
    shots: list[ScriptShot] = Field(min_length=1)
    notes: str = ""                             # 不属于哪个镜头的话：标题、整体要求、音乐
    fast_cuts: bool = False


class RawNumbers(BaseModel):
    """从用户自己的提示词里读出来的数，没写就是空。"""
    shot_count: int | None = Field(None, ge=1)
    duration_s: float | None = Field(None, gt=0)
    fast_cuts: bool = False                     # 明确要求快切
