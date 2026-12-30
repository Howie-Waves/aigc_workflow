"""假模型：不联网、不花钱，四个位置都能顶。用来把两条流程空跑一遍，看步骤、时间和剪辑对不对。

出来的画面故意做得好认：九宫格每格一个颜色加编号，视频里会写第几秒、现在该是哪一格。
"""
import colorsys
import json
import re
import subprocess
import time
import uuid
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from app import settings
from app.media import ffmpeg
from app.media.captions import find_font
from app.providers.common import ProviderError
from app.schemas import VideoCaps, VideoJob, VideoMode, VideoRequest


# ---------- 大模型 ----------
def _number(pattern: str, text: str, default: float) -> float:
    found = re.findall(pattern, text)
    return float(found[-1]) if found else default


def _storyboard(prompt: str) -> dict:
    count = int(_number(r"镜头正好 (\d+) 个", prompt, 9))
    total = _number(r"时长加起来正好 ([\d.]+) 秒", prompt, 15)
    cuts = int(_number(r"硬切次数上限：(\d+)", prompt, count))
    given = [float(x) for x in re.findall(r"第 \d+ 个镜头，([\d.]+) 秒", prompt)]       # 照别人的视频重拍时，时长跟原片一样
    lengths = given if len(given) == count else [round(total / count * (1.2 if i % 2 == 0 else 0.8), 1) for i in range(count)]
    lengths[-1] = round(total - sum(lengths[:-1]), 3)
    joined = max(0, count - 1 - cuts)
    shots = [{
        "index": i + 1, "shot_size": ["远景", "中景", "特写"][i % 3], "camera": ["缓慢推近", "向右平移", "轻微上摇"][i % 3], "picture": f"第 {i + 1} 格：产品立在石台上，水面映着光",
        "motion": "水波正在向外荡开", "duration_s": lengths[i], "voiceover": f"第 {i + 1} 句旁白", "sfx": "水声", "on_screen_text": f"第 {i + 1} 句字幕" if i % 3 == 0 else "",
        "joint_to_next": "end" if i == count - 1 else "match_action" if i % 4 == 3 else "cut_away", "flows_into_next": i % 2 == 0 and i // 2 < joined and i < count - 1,
        "bridge": "" if i == count - 1 else "水波荡开的方向一致"} for i in range(count)]
    # 按要求来：前一半在一个地方，后一半在另一个地方；要人物的，隔一个镜头有一个人
    two = count > 3 and _number(r"最多 (\d+) 个，换得越多越散", prompt, 2) > 1
    turn = next((i for i in range(count // 2, count) if not shots[i - 1]["flows_into_next"]), None) if two else None
    for i, s in enumerate(shots):
        s["scene"], s["people"] = 2 if turn and i >= turn else 1, ["小样"] if "一定要有人物露脸" in prompt and i % 2 == 0 else []
    scenes = [{"name": f"样品间{n}", "place": "浅灰石台，后面是素色墙", "light": "左上方一盏柔光灯，偏冷，高光窄而柔和"} for n in range(1, 3 if turn else 2)]
    return {"title": "假模型的分镜", "concept": "空跑用", "scenes": scenes, "cast": [{"name": "小样", "look": "二十多岁，黑色短发，米色毛衣", "face": True}] if shots[0]["people"] else [],
            "views": ["正面平视", "侧前方 45 度", "正侧面", "斜上方俯拍"], "size": "立着比成年人的手掌矮一点", "shots": shots}


def _tags(prompt: str, count: int) -> list[list[str]]:
    """每个连续镜头里要写进去的台词编号。"""
    parts = re.split(r"连续镜头 \d+（", prompt)[1:]
    return [re.findall(r"(\[Line \d+\])：", x) for x in parts] if len(parts) == count else [[]] * count


def _numbers(text: str) -> dict:
    """用户自己的提示词。写着“帮我”的当成要求，写着“步骤”的当成任务书。"""
    return {"kind": "idea" if "帮我" in text else "task" if "步骤" in text else "prompt", "shot_count": int(_number(r"(\d+) ?个镜头", text, 0)) or None,
            "duration_s": _number(r"([\d.]+) ?秒", text, 0) or None, "fast_cuts": "快切" in text}


def _parts(prompt: str) -> dict:
    """太长的提示词分成几段：每段都抄一遍原文。写着“换镜头”的，第二段从新镜头开始，其余的接着上一段拍。"""
    rules, lengths = prompt.split("原文：\n", 1)[0], re.findall(r"第 \d+ 段大约 ([\d.]+) 秒", prompt)
    text = _shorter(prompt, _number(r"每一段最多 (\d+) 个字符", rules, 1e6) - 600)
    pictures, joins = " ".join(sorted(set(re.findall(r"<Picture \d+>", rules)))), "goes_on 是 true" in rules
    on = [joins and n > 0 and not (n == 1 and "换镜头" in text) for n in range(len(lengths))]
    return {"parts": [{"seconds": float(x), "goes_on": go, "prompt": f"{'[video continuation] <Video 1> ' if go else ''}{pictures if n else ''} {re.sub(r'[0-9]{2}:[0-9]{2}[.][0-9]+', '00:00.500', text)}"} for n, (x, go) in enumerate(zip(lengths, on))]}


def _shorter(prompt: str, most: float) -> str:
    """原文太长就压短：从最长的一句删起，有编号、时间和台词的不删。"""
    text = prompt.split("原文：\n", 1)[1].split("\n\nJSON 的格式")[0]
    while len(text) > most and (spare := [x for x in re.split(r"(?<=[.。])\s|\n", text) if len(x) > 5 and not re.search(r"[<\[@]|\d:\d", x)]):
        text = text.replace(max(spare, key=len), "", 1)
    return text


def _edit(prompt: str) -> dict:
    """剪辑的主意：快慢轮着来，能冲、能放光晕的第一个镜头就用上，花字整句当大字。"""
    return {"pace": [("short", "normal", "long")[n % 3] for n in range(int(_number(r"正好 (\d+) 个，照镜头", prompt, 9)))], "titles": [{"shot": int(n), "big": t} for n, t in re.findall(r"^- (\d+)，.*花字：([^；\n]+)", prompt, re.M)],
            **{k: int((re.findall(rf"- {k}：.*?只能写 (\d+)", prompt) or [0])[0]) for k in ("reveal", "turn")}}


def _script_shot(row: str) -> dict:
    """一行一个镜头。引号里的是要念的话，方括号里的是花字。"""
    line, caption, seconds = re.search(r"“(.+?)”", row), re.search(r"【(.+?)】", row), re.search(r"([\d.]+) ?秒", row)
    return {"text": row, "line": line[1] if line else "", "speaker": "", "caption": caption[1] if caption else "", "seconds": float(seconds[1]) if seconds else None}


SAMPLES = {
    "ProductCard": lambda p, n: {"name": "样品精华液", "category": "护肤", "look": "圆柱形磨砂玻璃瓶，银色泵头", "label_text": ["SAMPLE"], "must_keep": ["银色泵头", "磨砂瓶身", "白色标签"],
                                 "real_size": None, "selling_point_ideas": ["磨砂瓶身", "按压泵头", "小巧好带"], "unsure": ["标签下面一行小字看不清"]},
    "Outline": lambda p, n: _storyboard(p),
    "Pictures": lambda p, n: {"pictures": [f"第 {i + 1} 格：产品立在石台上，水面映着光" for i in range(int(_number(r"pictures 正好 (\d+) 条", p, 9)))], "photos": [1] * int(_number(r"photos 正好 (\d+) 个数", p, 9)),
                               "sheet_prompt": f"{re.search(r'[0-9]x[0-9]', p)[0]} 等分网格。空跑用的九宫格"},
    "TakeScript": lambda p, n: {"style": "Clean premium commercial look.", "light": "A soft cool key light from the upper left.", "subjects": ["the frosted glass serum bottle in <Picture 1>, with a silver pump"],
                                "summary": "The bottle is revealed on a wet stone.", "soundscape": "Gentle water ripples.",
                                "shots": [f"a close view of <Subject 1>, water already rippling outward, a slow small push-in (take {i + 1})." + "".join(f" {t}." for t in tags)
                                          for i, tags in enumerate(_tags(p, int(_number(r"正好 (\d+) 段", p, 1))))]},
    "Suggestions": lambda p, n: {"audience": ["换季皮肤干的上班族", "刚开始护肤的学生", "常出差、要带小瓶的人"], "hook": ["水滴落下砸开水面", "手从画外按下泵头", "水雾散开，瓶子露出来"]},
    "RepairCheck": lambda p, n: {"left": [], "worse": []},
    "LineupCheck": lambda p, n: {"odd": []},
    "EditIdea": lambda p, n: _edit(p),
    "MusicIdea": lambda p, n: {"tags": "instrumental, dry run", "bpm": 120, "key": "C major"},
    "ProductCheck": lambda p, n: {"same": True, "diffs": []},
    "Script": lambda p, n: {"shots": [_script_shot(x) for x in p.split("脚本：\n", 1)[1].split("\n\nJSON 的格式")[0].splitlines() if x.strip()], "notes": "", "fast_cuts": False},
    "SourceOverview": lambda p, n: {"old_product": "旧款精华液", "style": "明亮的日光，干净的浅色背景"},
    "RawNumbers": lambda p, n: _numbers(p.split("提示词：\n", 1)[1].split("\nJSON 的格式")[0]),
    "PromptParts": lambda p, n: _parts(p),
    "ShortPrompt": lambda p, n: {"prompt": _shorter(p, _number(r"压短到 (\d+) 个字符", p, 6000))},
    # 参考视频：每三个镜头里有一个没有产品
    "SourceShotLook": lambda p, n: {"shot_size": "中景", "camera": "固定", "lighting": "柔光", "materials": "玻璃", "transition_out": "硬切", "action": "手正在拿起瓶子", "burned_text": [],
                                    "product_visible": _number(r"第 (\d+) 个镜头", p, 1) % 3 != 0, "product_pose": "在手里，正面", "hand_overlap": True, "real_face": False, "best_frame": 3, "mismatch": ""},
}


class FakeLLM:
    def ask(self, prompt, schema, images=[], check=None):
        got = schema.model_validate(SAMPLES[schema.__name__](prompt, len(images)))
        if check and (bad := check(got)):
            raise ProviderError(f"假模型的样例不合格：{'；'.join(bad)}")
        return got

    def write(self, prompt: str) -> str:
        return "3x3 等分网格。空跑用的九宫格" if "网格" in prompt else "integrated_multimodal_description: [Shot 1] a dry run."


# ---------- 生图 ----------
def _tint(n: int) -> tuple[int, int, int]:
    return tuple(round(c * 255) for c in colorsys.hsv_to_rgb(n * 0.381966 % 1, 0.45, 0.75))


class FakeImage:
    def draw(self, prompt: str, size: tuple[int, int], out: Path, refs: list[Path] = []) -> Path:
        grid = re.search(r"([23])x\1 等分网格", prompt)
        if grid or not refs:
            img = self._sheet(size, int(grid[1]) if grid else 1)
        else:                                   # 重画、换产品：在第一张参考图上贴一块“新产品”
            img = Image.open(refs[0]).convert("RGB").resize(size, Image.LANCZOS)
            w, h = size
            pen = ImageDraw.Draw(img)
            pen.rounded_rectangle((w * 0.42, h * 0.3, w * 0.58, h * 0.75), radius=w * 0.02, fill=(235, 60, 60), outline="white", width=max(2, w // 300))
            pen.text((w / 2, h * 0.52), "新", fill="white", font=find_font(round(h * 0.12))[0], anchor="mm")
        out.parent.mkdir(parents=True, exist_ok=True)
        img.save(out)
        return out

    @staticmethod
    def _sheet(size: tuple[int, int], side: int) -> Image.Image:
        w, h = size
        img = Image.new("RGB", size, "white")
        pen, gap = ImageDraw.Draw(img), max(4, w // 240)
        for n in range(side * side):
            # 分隔线故意偏一点，真的生图模型也画不准
            x0, y0 = w * (n % side) // side + gap + side, h * (n // side) // side + gap
            x1, y1 = w * (n % side + 1) // side - gap + side, h * (n // side + 1) // side - gap
            pen.rectangle((x0, y0, min(x1, w - 1), min(y1, h - 1)), fill=_tint(n))
            pen.ellipse((x0 + (x1 - x0) * 0.35, y0 + (y1 - y0) * 0.2, x0 + (x1 - x0) * 0.65, y0 + (y1 - y0) * 0.8), fill="white")
            pen.text(((x0 + x1) / 2, (y0 + y1) / 2), str(n + 1), fill="black", font=find_font(round((y1 - y0) * 0.35))[0], anchor="mm")
        return img


# ---------- 生视频 ----------
class FakeVideo:
    """任务存在 data/fake/ 里，程序断了重启也能接着查，跟真的一样。"""

    def __init__(self, caps: VideoCaps, wait_s: float):
        self.caps, self.wait_s, self.dir = caps, wait_s, settings.DATA / "fake"

    def tier(self, mode: VideoMode, want: str) -> str:
        return want

    def submit(self, req: VideoRequest) -> str:
        if req.mode not in self.caps.modes:
            raise ProviderError(f"假模型不会 {req.mode}")
        job = f"fake-{uuid.uuid4().hex[:8]}"
        self.dir.mkdir(parents=True, exist_ok=True)
        (self.dir / f"{job}.json").write_text(json.dumps({"at": time.time(), "req": req.model_dump(mode="json")}, ensure_ascii=False, indent=1), encoding="utf-8")
        return job

    def poll(self, job_id: str) -> VideoJob:
        path = self.dir / f"{job_id}.json"
        if not path.exists():
            return VideoJob(status="failed", error="没有这个任务")
        return VideoJob(status="succeeded" if time.time() - json.loads(path.read_text(encoding="utf-8"))["at"] >= self.wait_s else "running")

    def download(self, job_id: str, out: Path) -> Path:
        req = VideoRequest(**json.loads((self.dir / f"{job_id}.json").read_text(encoding="utf-8"))["req"])
        out.parent.mkdir(parents=True, exist_ok=True)
        part = out.with_name(f".{out.stem}.part.mp4")
        fps, count = 24, 5 + max(0, -(-(round(req.duration_s * 24) - 5) // 17)) * 17
        if req.source_video:
            info = ffmpeg.probe(req.source_video)
            size = (info.width // 2 * 2, info.height // 2 * 2)
            frames = self._edited(req, size, count)
        else:
            size = (864, 480) if req.ratio == "16:9" else (480, 864)
            frames = self._made(req, size, count)
        tone, said = 220 + sum(job_id.encode()) % 440, re.findall(r"<d>(?:\[\w+\])? *(.+?)</d>", req.prompt)
        slot, hum = count / fps / max(1, len(said)), f"0.004*sin(2*PI*{tone}*t)"         # 每句台词响一串短音，长短跟字数一样，好看字幕和剪辑跟不跟得上
        for n, line in enumerate(said):
            begin = (n + 0.1) * slot
            hum += f"+0.3*between(t,{begin:.2f},{begin + min(0.75 * slot, 0.2 * len(line)):.2f})*abs(sin(PI*4*(t-{begin:.2f})))*sin(2*PI*{tone}*t)"
        p = subprocess.Popen(["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{size[0]}x{size[1]}", "-r", str(fps), "-i", "-",
                              "-f", "lavfi", "-t", f"{count / fps}", "-i", f"aevalsrc='{hum}':s=48000", *ffmpeg.DRAFT, *ffmpeg.SOUND, str(part)], stdin=subprocess.PIPE)
        for img in frames:
            p.stdin.write(np.asarray(img, dtype=np.uint8).tobytes())
        p.stdin.close()
        if p.wait():
            raise ProviderError("假模型没画出来")
        part.replace(out)
        return out

    def _made(self, req: VideoRequest, size: tuple[int, int], count: int):
        """到了哪张分镜图的时间，就显示哪张，慢慢推近。"""
        marks = [(k.at_s, k.image) for k in req.keyframes] or [(0.0, p) for p in [req.first_frame or (req.ref_images or [None])[0]] if p]
        if req.last_frame:
            marks.append((count / 24 - 0.5, req.last_frame))
        stills = [(t, Image.open(p).convert("RGB").resize(size, Image.LANCZOS)) for t, p in marks] or [(0.0, Image.new("RGB", size, "gray"))]
        lead = [] if not req.lead_in else ffmpeg.read(req.lead_in, size[0])[: round(self.caps.lead_in_s * 24)]
        if len(lead) and not req.keyframes:     # 没有分镜图的，就从上一段最后一帧接着推近
            stills = [((len(lead) - 1) / 24, Image.fromarray(lead[-1]).resize(size))]
        font = find_font(round(size[1] * 0.05))[0]
        for k in range(count):
            t = k / 24
            if k < len(lead):
                img = Image.fromarray(lead[k]).resize(size)
            else:
                at, still = [m for m in stills if m[0] <= t + 0.02][-1] if stills[0][0] <= t + 0.02 else stills[0]
                grow = 1 + 0.02 * (t - at)
                w, h = size[0] / grow, size[1] / grow
                img = still.transform(size, Image.EXTENT, ((size[0] - w) / 2, (size[1] - h) / 2, (size[0] + w) / 2, (size[1] + h) / 2), Image.BILINEAR)
            ImageDraw.Draw(img).text((12, 8), f"{t:.2f} s", fill="black", font=font)
            yield img

    def _edited(self, req: VideoRequest, size: tuple[int, int], count: int):
        """原片照放，中间贴上静态图里的新产品，颜色故意偏一点，看后面校不校得回来。"""
        still = Image.open((req.keyframes[0].image if req.keyframes else req.ref_images[-1])).convert("RGB").resize(size, Image.LANCZOS)
        box = (round(size[0] * 0.42), round(size[1] * 0.3), round(size[0] * 0.58), round(size[1] * 0.75))
        source = ffmpeg.read(ffmpeg.cut(req.source_video, self.dir / "source.mp4", 0, count / 24, fps=24, pad=True), size[0])
        for k in range(count):
            img = Image.fromarray(np.clip(source[min(k, len(source) - 1)] * np.array([0.92, 1.0, 1.06]), 0, 255).astype(np.uint8)).resize(size)
            img.paste(still.crop(box), box[:2])
            yield img


class FakeMusic:
    def compose(self, tags: str, bpm: int, key: str, seconds: float, out: Path) -> Path:
        """嘀嗒嘀嗒，每拍响一下，好听出对没对上切口。"""
        beat = 60 / bpm
        ffmpeg.run(["-f", "lavfi", "-i", f"aevalsrc='0.4*sin(2*PI*220*t)*exp(-12*mod(t,{beat:.5f}))':s=44100:d={seconds}", out])
        return out


def make(entry: dict, settings, role: str):
    if role == "music":
        return FakeMusic()
    if role == "video":
        return FakeVideo(VideoCaps(**entry["caps"]), float(settings.env.get("USE_FAKE", 1)))
    return FakeImage() if role == "image" else FakeLLM()
