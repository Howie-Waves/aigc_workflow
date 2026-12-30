"""用户能对一个项目做的事，和一个项目现在是什么样。接口和命令行共用这一份。

here=True 是由当前这个程序自己接着跑（命令行）；False 是排队等 worker 来取（接口）。
"""
import math
import os
import traceback
from collections.abc import Callable

from pydantic import ValidationError

from app import db, policy, settings, storage
from app.media.ffmpeg import MediaError
from app.pipelines import create, quality, swap
from app.pipelines.run import ROLE, TITLES, Pause, Run, choose, order, straight
from app.providers import registry
from app.providers.common import ProviderError, log_detail
from app.providers.registry import MissingInfo
from app.schemas import Brief, ProductCard, Storyboard

ROLES = registry.ROLES
MADE = ("done", "stale", "needs_confirm")


class NotFound(LookupError):
    """没有这个项目、文件、步骤或镜头。"""


class Busy(RuntimeError):
    """正在跑，这时候改了也不算数。"""


# ---------- 新建和运行 ----------
def new(kind: str, files: list[str], brief: Brief, models: dict[str, str] = {}, rights: str | None = None, here: bool = False) -> str:
    cfg, found = settings.load(), [db.asset(x) for x in files]
    if missing := [x for x, a in zip(files, found) if a is None]:
        raise NotFound(f"没有这个文件：{'、'.join(missing)}")
    kinds = [a["kind"] for a in found]
    if "image" not in kinds:
        raise ValueError("至少要一张产品图")
    if kind == "swap" and kinds.count("video") != 1:
        raise ValueError("换产品要正好一条参考视频")
    if kind == "swap" and rights not in ("own", "others"):
        raise ValueError("先说清这条参考视频是自己的或有授权的（own），还是别人的（others）")
    if kind == "create" and "video" in kinds:
        raise ValueError("从零生成只要产品图。想照着一条视频做，用换产品")
    if brief.mode == "raw" and not (brief.raw_prompt or "").strip():
        raise ValueError("选了用自己的提示词，要把提示词也带上")
    if brief.mode == "script":
        _check_script(brief.script, cfg.app)
    if brief.voice and brief.voice not in cfg.app["voices"]:
        raise ValueError(f"没有“{brief.voice}”这种声音，可以选 {'、'.join(cfg.app['voices'])}")
    if brief.answers:
        _check_answers(brief.answers, cfg.form)
    if kind == "create" or not policy.may_swap(rights):
        create.check_config(cfg.app)
    if len(found) - kinds.count("video") > (most := cfg.app["limits"]["images"]):
        raise ValueError(f"产品图最多 {most} 张")
    brief = _filled(brief, cfg.app) if kind == "create" else _chosen(brief, cfg.app)
    wanted = create.needs(create.straight(brief)) if kind == "create" else swap.needs(rights)
    if kind == "create" and models.get("image"):         # 直接生视频的本来不画图。但提示词写的要只是要求，会改成先写分镜，所以点了名的先记着
        wanted = {"image": [set()]} | wanted
    chosen = {role: choose(cfg, role, w, models.get(role), brief.market) for role, w in wanted.items()}
    return db.add_project(kind=kind, status="running" if here else "queued", runner=os.getpid() if here else None, source_rights=rights if kind == "swap" else None,
                          brief=brief.model_dump(mode="json"), models=chosen, assets=files)


def _chosen(brief: Brief, app: dict) -> Brief:
    """清晰度、字体和要不要逐步确认，两种项目都有。没选的用默认值。"""
    want = brief.resolution or app["video"]["resolution"]
    if want not in (some := app["video"]["resolutions"]):
        raise ValueError(f"没有 {want} 这一档，可以选 {'、'.join(some)}")
    if brief.font and brief.font not in app["fonts"]:
        raise ValueError(f"没有“{brief.font}”这种字体，可以选 {'、'.join(app['fonts'])}")
    return brief.model_copy(update={"resolution": want, "review": app["review"] if brief.review is None else brief.review})


def _filled(brief: Brief, app: dict) -> Brief:
    """没说的用默认值。没说几个镜头的，按默认的疏密算，不然 5 秒里塞 9 个镜头会碎得没法看；有旁白的，镜头要长到念得完一句话。"""
    said, rules, limits = brief.model_fields_set, app["create"], app["limits"]
    more = {k: rules[k] for k in ("ratio", "duration_s", "shot_count", "style") if k not in said}
    if "shot_count" not in said:
        each = app["talk"]["shot_s"] if brief.talks else rules["duration_s"] / rules["shot_count"]
        more["shot_count"] = max(1, round(more.get("duration_s", brief.duration_s) / each))
    brief = _chosen(brief.model_copy(update=more), app)
    if not limits["min_s"] <= brief.duration_s <= limits["max_s"]:
        raise ValueError(f"一条片子要在 {limits['min_s']}～{limits['max_s']} 秒之间，你要 {brief.duration_s:g} 秒")
    if brief.shot_count > brief.duration_s * 2:
        raise ValueError(f"{brief.duration_s:g} 秒里放 {brief.shot_count} 个镜头，太碎了，最多 {math.floor(brief.duration_s * 2)} 个")
    return brief


def run(pid: str, say: Callable[[str], None] = print) -> dict:
    """一直跑到做完、要确认或者出错。返回项目停下时的样子。"""
    p, status, error = get(pid), "done", None
    try:
        (create if p["kind"] == "create" else swap).start(Run(p, say))
    except Pause:
        status = "needs_confirm"
    except KeyboardInterrupt:
        db.change_project(pid, status="failed", error="中途停下了，再运行一次会接着做")
        raise
    except Exception as e:
        ours = isinstance(e, (MissingInfo, ProviderError, MediaError, ValueError)) and not isinstance(e, ValidationError)
        status, error = "failed", str(e) if ours else f"程序自己出错了（{type(e).__name__}）。{log_detail('errors', traceback.format_exc())}"
    db.change_project(pid, status=status, error=error)
    return get(pid)


def _go(pid: str, here: bool, passed: str | None = None, keep: list[str] = [], **values) -> None:
    """接着跑。passed：刚过的是哪一关。keep：哪几步照用做好的。"""
    choices = values["choices"] if "choices" in values else get(pid)["choices"]
    values |= {"status": "running" if here else "queued", "runner": os.getpid() if here else None, "error": None,
               "choices": {k: v for k, v in choices.items() if k != "keep"} | ({"keep": keep} if keep else {})}
    db.pass_gate(pid, passed, **values) if passed else db.change_project(pid, **values)


def working() -> bool:
    """干活的程序（worker）开着没有。它一开就把自己的编号写在这个文件里。"""
    note = settings.DATA / "worker.pid"
    return note.exists() and (text := note.read_text().strip()).isdigit() and db.alive(int(text))


# ---------- 查 ----------
def get(pid: str) -> dict:
    if p := db.project(pid):
        return p
    raise NotFound(f"没有 {pid} 这个项目")


def _idle(pid: str) -> dict:
    p = get(pid)
    if p["status"] == "running":
        raise Busy("这个项目正在跑，等它停下来再改")
    return p


def _row(p: dict, step: str) -> dict | None:
    if step not in order(p):
        raise NotFound(f"这个项目没有 {step} 这一步。有的是：{'、'.join(order(p))}")
    return db.step(p["id"], step)


def _result(p: dict, step: str) -> dict:
    row = _row(p, step)
    if not row or not row["outputs"]:
        raise ValueError(f"还没做到“{TITLES[step]}”这一步")
    return row["outputs"]


def waiting_for(p: dict, steps: list[dict] | None = None) -> str | None:
    """停在哪一步等确认。steps：手上已经有各步的状态，就不再查一次。"""
    if p["status"] != "needs_confirm":
        return None
    held = {s["name"] for s in steps or db.steps(p["id"]) if s["status"] == "needs_confirm" and not s["item"]}
    return next((s for s in order(p) if s in held), None)


def models() -> dict:
    """四个位置各有哪些模型、能不能用、缺什么。"""
    cfg, out = settings.load(), {}
    for role, title in ROLES.items():
        wanted = {"sees_images"} if role == "vision" else set()
        rows = []
        for name, entry in cfg.models["models"].items():
            if role not in entry["roles"]:
                continue
            why = registry.blocked(entry, cfg.env, wanted) or (policy.blocked(entry, cfg.app) if role == "video" else None)
            row = {"name": name, "usable": why is None, "reason": why, "hidden": entry.get("hidden", False)}
            if role == "video":
                caps = entry["caps"]
                swap_why = min((registry.blocked(entry, cfg.env, w) or "" for w in swap.VIDEO), key=len)
                row |= {"modes": caps["modes"], "min_s": caps["min_s"], "max_s": caps["max_s"], "can_swap": why is None and not swap_why, "swap_reason": swap_why or None,
                        "must_show": policy.show_in_ui(entry, cfg.app)}
            rows.append(row)
        usable = {x["name"] for x in rows if x["usable"]}
        out[role] = {"title": title, "default": next((n for n in cfg.models["prefer"][role] if n in usable), None), "pick": role in cfg.app["pick"], "models": rows}
    return out


# ---------- 引导模式 ----------
def questions(pid: str) -> list[dict]:
    """题目，选项已经按这个产品填好。"""
    p, form = get(pid), settings.load().form
    card, ideas = _result(p, "product_card")["data"], ((db.step(pid, "brief", "suggestions") or {}).get("outputs") or {}).get("data", {})
    filled = {"product": lambda q: card["selling_point_ideas"], "writer": lambda q: ideas.get(q["id"], [])}
    return [q | ({"options": filled[q["options_from"]](q)} if "options_from" in q else {}) for q in form["questions"]]


def suggestions(pid: str) -> list[dict]:
    """换一批选项。"""
    p = _idle(pid)
    create.suggest(Run(p, lambda text: None), ProductCard(**_result(p, "product_card")["data"]), again=True)
    return questions(pid)


def _check_answers(answers: dict[str, str], form: dict) -> None:
    ids = {q["id"] for q in form["questions"]}
    if odd := set(answers) - ids:
        raise ValueError(f"没有这些题：{'、'.join(sorted(odd))}")
    if empty := [q["ask"] for q in form["questions"] if q.get("required") and not answers.get(q["id"], "").strip()]:
        raise ValueError(f"还没回答：{'、'.join(empty)}")


def script_limit(app: dict) -> int:
    """脚本最多几个字。描述画面的字比台词多得多，这里只拦贴错了东西的。"""
    return round(app["limits"]["max_s"] * 40)


def _check_script(text: str | None, app: dict) -> None:
    if not (text or "").strip():
        raise ValueError("选了自带脚本，要把脚本也带上")
    if len(text) > script_limit(app):
        raise ValueError(f"脚本有 {len(text)} 个字，太长了，最多 {script_limit(app)} 个字。一条片子一份脚本，分开做")


def _merged(p: dict, change: dict) -> Brief:
    if p["kind"] != "create":
        raise ValueError("换产品不用填这些")
    if "script" in change:
        _check_script(change["script"], settings.load().app)
        change = {"mode": "script"} | change
    elif "raw_prompt" in change:                  # 改过拼好的提示词，之后就按用户自己的提示词走
        change = {"mode": "raw"} | change
    elif change.get("answers"):
        _check_answers(change["answers"], settings.load().form)
        change = {"mode": "guided"} | change
    kept = {k: v for k, v in p["brief"].items() if k != "shot_count" or not {"duration_s", "speak"} & change.keys()}      # 时长或要不要旁白改了，镜头数重新算
    return _filled(Brief(**{**kept, **change}), settings.load().app)


def preview(pid: str, change: dict = {}) -> str:
    """看拼好的提示词，不保存。"""
    p, cfg = get(pid), settings.load()
    brief, _ = create.apply_answers(_merged(p, change), ProductCard(name="", category="", look=""), cfg.app, cfg.form)
    return create.preview(brief, cfg.form)


def edit_brief(pid: str, change: dict, here: bool = False) -> None:
    p = _idle(pid)
    _go(pid, here, brief=_merged(p, change).model_dump(mode="json"), choices=_forget(p, "brief"))


# ---------- 改中间结果 ----------
def edit_product(pid: str, card: ProductCard, here: bool = False) -> None:
    p = _idle(pid)
    out = _result(p, "product_card")
    (storage.project_dir(pid) / "product.json").write_text(card.model_dump_json(indent=2), encoding="utf-8")
    db.save_step(pid, "product_card", status="done", outputs=out | {"data": card.model_dump(mode="json")}, note=None)
    _go(pid, here, choices=_forget(p, "product_card"))


def edit_storyboard(pid: str, board: Storyboard) -> None:
    """改完停在这一步，用户确认了再往下做。不然每改一个字就花一次钱。"""
    p = _idle(pid)
    _result(p, "storyboard")
    folder = storage.project_dir(pid)
    db.save_step(pid, "storyboard", status="needs_confirm", outputs=create.save_board(lambda name: folder / name, create.tidy(board), edited=True), note="分镜改过了，确认后接着做")
    db.change_project(pid, status="needs_confirm", error=None)


def edit_analysis(pid: str, old_product: str | None = None, plan: dict[int, str] = {}, here: bool = False) -> None:
    """换产品时，改旧产品的说法，或者指定某个镜头换不换。"""
    p = _idle(pid)
    shots = {s["index"] for s in _result(p, "analyze")["data"]["shots"]}
    if p["source_rights"] != "own" and plan:
        raise ValueError("别人的视频每个镜头都要重拍，不能单独设置")
    if odd := set(plan) - shots:
        raise NotFound(f"没有第 {'、'.join(map(str, sorted(odd)))} 个镜头")
    choices = p["choices"] | {"plan": p["choices"].get("plan", {}) | {str(k): v for k, v in plan.items()}}
    _go(pid, here, choices=choices | ({"old_product": old_product} if old_product else {}))


def confirm(pid: str, step: str, here: bool = False) -> None:
    p = _idle(pid)
    row, at = _row(p, step), waiting_for(p)
    if step != at:
        raise ValueError(f"“{TITLES[step]}”现在不用确认" + (f"，在等的是“{TITLES[at]}”（{at}）" if at else ""))
    if step == "brief" and not row["outputs"]:
        raise ValueError("先回答那几个问题")
    _go(pid, here, passed=step)


# ---------- 重做 ----------
def redo(pid: str, step: str | None = None, model: str | None = None, here: bool = False) -> None:
    """重做一步，后面受影响的会跟着重做。不说哪一步，就从停下的地方接着跑。"""
    p = _idle(pid)
    if step is None:
        return _go(pid, here, keep=_kept(p))
    row = _row(p, step)
    changes = {}
    if model:
        if step not in ROLE:
            raise ValueError(f"“{TITLES[step]}”不用模型，没法换")
        changes["models"] = p["models"] | {ROLE[step]: _usable(p, ROLE[step], model)}
    choices = _forget(p, step)
    if model and ROLE[step] == "video":         # 整步换了模型，以前给某个镜头单独点名的就不算了
        choices.pop("shot_model", None)
    if row and row["status"] in MADE:           # 上次失败的不用记：接着跑就行，已经提交的视频会接着等，不会重复花钱
        choices = _again(choices, step)
    _go(pid, here, keep=[] if model else _kept(p, step), choices=choices, **changes)


def redo_shot(pid: str, index: int, what: str | None = None, model: str | None = None, here: bool = False) -> None:
    """只重做一个镜头。what：picture 重画这一格的图，video 重新生成这个镜头的视频。不说就看现在做到哪了。"""
    p = _idle(pid)
    steps = order(p)
    film = "swap_clips" if "swap_clips" in steps else "clips"
    draw = "proof" if "proof" in steps else "keyframes"
    if draw not in steps:                       # 提示词直接生视频的，只有一段
        return redo(pid, film, model, here)
    shots = [s["index"] for s in _result(p, "plan" if film == "swap_clips" else "storyboard")["data"]["shots"] if s.get("plan") != "keep"]
    if index not in shots:
        raise NotFound(f"没有第 {index} 个镜头，或者它保留原样、不用重做")
    early = waiting_for(p) in ("sheet", draw) or not (_row(p, film) or {}).get("outputs")
    what = what or ("picture" if early else "video")
    step = film if what == "video" else draw
    _result(p, step)
    choices, changes = _again(p["choices"], f"{step}:{index}"), {}
    if what == "picture":                       # 检查的时候挑出过什么毛病，重画时告诉画图的
        seen = {}
        for s in db.steps(pid):                 # 自动重画过的，两次挑的都算：再画是从最早那张画起的
            if s["name"] == step and s["item"] == "lineup":         # 跟别的格放在一起比，挑出来的
                seen[str(index)] = [*seen.get(str(index), []), *(x["what"] for x in (s["outputs"] or {}).get("odd", []) if x["shot"] == index)]
            name = s["item"].removeprefix("check-")
            if s["name"] == step and name != s["item"] and int(name.split("-")[0]) == index:
                name = name.removesuffix(quality.FIXED)
                seen[name] = list(dict.fromkeys([*seen.get(name, []), *((s["outputs"] or {}).get("diffs") or [])]))
        choices |= {"faults": choices.get("faults", {}) | seen}
    if model and what == "video":
        choices = choices | {"shot_model": choices.get("shot_model", {}) | {str(index): _usable(p, "video", model)}}
    elif model:
        changes["models"] = p["models"] | {"image": _usable(p, "image", model)}
    _go(pid, here, keep=[] if model else _kept(p, step), choices=choices, **changes)


def _usable(p: dict, role: str, name: str) -> str:
    wanted = create.needs(straight(p)) if p["kind"] == "create" else swap.needs(p["source_rights"])
    return choose(settings.load(), role, wanted[role], name, p["brief"].get("market"))


def hide(pid: str) -> None:
    """从列表里拿掉。文件都还在 data/ 里，没有真删。"""
    p = _idle(pid)
    stop = {"status": "failed", "error": "已经从列表里拿掉了"} if p["status"] == "queued" else {}       # 还在排队的，不要再去花钱
    db.change_project(pid, choices=p["choices"] | {"hidden": True}, **stop)


def _kept(p: dict, step: str | None = None) -> list[str]:
    """片子已经做完、只重做其中一步的，它前面那几步照用，程序和配置更新过也不重做。不然重剪一次，可能连视频都重拍。上次没跑完的，还照上次说的。顺便换了模型的不能照用：每家一段拍得了多长不一样，分镜可能也要改。"""
    steps = order(p)
    before = steps[:steps.index(step)] if step else steps
    if p["status"] == "done":
        return before if step else []
    return [s for s in p["choices"].get("keep", []) if s in before]


def _again(choices: dict, name: str) -> dict:
    counts = choices.get("redo", {})
    return choices | {"redo": counts | {name: counts.get(name, 0) + 1}}


def _forget(p: dict, step: str) -> dict:
    """重做前面的步骤后，以前针对某一格、某个镜头说的“重做”就不算数了。"""
    steps, choices = order(p), dict(p["choices"])
    if "sheet" not in steps or steps.index(step) > steps.index("sheet"):
        return choices
    old = ("keyframes:",) if step == "sheet" else ("keyframes:", "clips:")
    choices["redo"] = {k: v for k, v in choices.get("redo", {}).items() if not k.startswith(old)}
    choices.pop("faults", None)
    if step != "sheet":
        choices.pop("shot_model", None)
    return choices
