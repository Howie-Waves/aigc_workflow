"""命令行。运行 python -m app.cli -h 看有哪些命令。

项目就在这个窗口里跑，不用另开 worker。要确认时会停下，告诉你看哪个文件、接着敲什么。
"""
import argparse
import sys
from pathlib import Path

from app import db, documents, projects, setup, storage
from app.pipelines.run import TITLES, order
from app.schemas import Brief

ME = "uv run python -m app.cli"
STATE = {"queued": "排队中", "running": "正在跑", "needs_confirm": "等你确认", "done": "做完了", "failed": "停下了"}
MARK = {"done": "✓", "needs_confirm": "？", "failed": "✗", "running": "…", "stale": "↻", "waiting": " "}
LOOK = {"looks": "looks/", "sheet": "sheet.png", "keyframes": "frames/", "proof": "proof/", "plan": "analysis.json", "storyboard": "storyboard.md", "clips": "clips/", "swap_clips": "swap/"}


def show_models(a) -> None:
    for role, x in projects.models().items():
        print(f"\n{x['title']}（{role}）：" + (f"默认用 {x['default']}" if x["default"] else "还没有能用的"))
        for m in x["models"]:
            print(f"  {'✓' if m['usable'] else ' '} {m['name']:<20}{m['reason'] or ''}" + (f"  换产品还{m['swap_reason']}" if m["usable"] and m.get("swap_reason") else ""))
    print("\n缺的东西去哪拿、填到哪，看 配置说明.md")


def create(a) -> None:
    mode = a.mode or ("script" if a.script_file else "raw" if a.prompt_file else "auto")
    given = {"raw_prompt": Path(a.prompt_file).read_text(encoding="utf-8") if a.prompt_file else None, "raw_target": a.target, "ratio": a.ratio, "duration_s": a.seconds, "shot_count": a.shots,
             "script": documents.read(Path(a.script_file).expanduser(), Path(a.script_file).name) if a.script_file else None, "voice": a.voice, "speak": {"yes": True, "no": False}.get(a.speak), **both(a)}
    brief = Brief(mode=mode, **{k: v for k, v in given.items() if v is not None})
    follow(projects.new("create", upload(a.images), brief, chosen(a), here=True))


def swap(a) -> None:
    follow(projects.new("swap", upload([a.source, *a.images]), Brief(**both(a)), chosen(a), a.rights, here=True))


def status(a) -> None:
    if a.id:
        return report(projects.get(a.id))
    for p in db.recent():
        print(f"{p['id']}  {'从零生成' if p['kind'] == 'create' else '换产品'}  {STATE[p['status']]}" + (f"  {p['error']}" if p["error"] else ""))


def confirm(a) -> None:
    step = a.step or projects.waiting_for(projects.get(a.id))
    if step is None:
        raise ValueError("这个项目现在没有要确认的")
    if step == "brief":
        return follow(a.id, resume=False)
    projects.confirm(a.id, step, here=True)
    follow(a.id)


def redo(a) -> None:
    if a.shot is not None:
        projects.redo_shot(a.id, a.shot, a.what, a.model, here=True)
    else:
        projects.redo(a.id, a.step, a.model, here=True)
    follow(a.id)


def keep(a) -> None:
    projects.edit_analysis(a.id, a.old_product, {i: "keep" for i in a.keep} | {i: "swap" for i in a.swap}, here=True)
    follow(a.id)


# ---- 帮手 ----
def upload(paths: list[str]) -> list[str]:
    return [storage.add_upload(Path(p).expanduser(), Path(p).name) for p in paths]


def both(a) -> dict:
    return {"resolution": a.resolution, "review": a.review, "font": a.font}


def chosen(a) -> dict[str, str]:
    return {role: name for role in projects.ROLES if (name := "fake" if a.fake else getattr(a, role))}


def follow(pid: str, resume: bool = True) -> None:
    """跑到停下为止。引导模式的问题就在这里问。"""
    if resume:
        print(f"项目 {pid}，文件在 {storage.project_dir(pid)}")
        projects.run(pid)
    p = projects.get(pid)
    if projects.waiting_for(p) == "brief" and sys.stdin.isatty():
        projects.edit_brief(pid, {"answers": ask(projects.questions(pid))}, here=True)
        return follow(pid)
    report(p)


def ask(questions: list[dict]) -> dict[str, str]:
    out = {}
    for q in questions:
        options = q.get("options", [])
        print(f"\n{q['ask']}" + ("（必答）" if q.get("required") else "（直接回车跳过）") + (f"　{q['hint']}" if q.get("hint") else ""))
        for n, text in enumerate(options, 1):
            print(f"  {n}. {text}")
        while True:
            said = input("选一个数字，或者自己写：" if options else "写在这里：").strip()
            if said.isdigit() and 0 < int(said) <= len(options):
                said = options[int(said) - 1]
            if said or not q.get("required"):
                break
        if said:
            out[q["id"]] = said
    return out


def fill(a: argparse.Namespace) -> None:
    try:
        setup.ask(a.if_needed)
    except (KeyboardInterrupt, EOFError):
        sys.exit("\n先停在这里，填过的都留着。想接着填，再运行一次就行")


def report(p: dict) -> None:
    pid, folder = p["id"], storage.project_dir(p["id"])
    print(f"\n项目 {pid}：{STATE[p['status']]}")
    for name in order(p):
        row = db.step(pid, name) or {}
        print(f"  {MARK[row.get('status', 'waiting')]} {TITLES[name]}（{name}）")
        for line in (row.get("note") or "").splitlines():
            print(f"      {line}")
    at = projects.waiting_for(p)
    if p["status"] == "done":
        print(f"成片：{folder / 'final.mp4'}")
    elif at == "brief":
        print(f"回答几个问题再接着做：{ME} confirm {pid}")
    elif at:
        print(f"看一眼 {folder / LOOK.get(at, '')}\n满意就接着做：{ME} confirm {pid}\n不满意就重做：{ME} redo {pid} --step {at}" + ("　或只重画一格：--shot 几" if at in ("keyframes", "proof") else ""))
    elif p["error"]:
        print(f"原因：{p['error']}\n处理好以后接着做：{ME} redo {pid}")
    elif p["status"] == "queued":
        print(f"在这里接着做：{ME} redo {pid}　或者另开一个窗口运行 python -m app.worker")


def main() -> None:
    top = argparse.ArgumentParser(prog=ME, description="AI 电商视频")
    subs = top.add_subparsers(required=True, metavar="命令")

    def command(name: str, what, text: str, *args: tuple) -> None:
        sub = subs.add_parser(name, help=text, description=text)
        for names, options in args:
            sub.add_argument(*names.split(), **options)
        sub.set_defaults(run=what)

    pick = [(f"--{role}", {"metavar": "模型", "help": f"{text}用哪个模型，名字见 models 命令"}) for role, text in projects.ROLES.items()]
    pick.append(("--fake", {"action": "store_true", "help": "四个位置都用假模型，空跑一遍看流程，不花钱"}))
    pick += [("--resolution", {"metavar": "清晰度", "help": "480p 或 720p，能选的写在 config/app.yaml 的 video.resolutions"}),
             ("--font", {"metavar": "字体", "help": "画面上的字用哪种字体，能选的写在 config/app.yaml 的 fonts"}),
             ("--review", {"action": argparse.BooleanOptionalAction, "default": None, "help": "逐步确认。--no-review 是一键完成，中间不停"})]
    pid = ("id", {"help": "项目编号"})
    command("setup", fill, "第一次用：一步一步问你，把 .env 填好", ("--if-needed", {"action": "store_true", "help": "没填过用什么拍视频才问，填过就什么也不做。双击打开程序时用的"}))
    command("check", lambda a: setup.check(), "查一遍配置：密钥对不对、显卡电脑连不连得上、缺不缺东西")
    command("models", show_models, "四个位置各有哪些模型、哪个缺密钥")
    command("create", create, "从产品图生成一条视频", ("images", {"nargs": "+", "metavar": "图", "help": "产品图，一张或几张"}),
            ("--mode", {"choices": ["auto", "guided", "raw", "script"], "help": "auto 只给图；guided 回答几个问题；raw 用自己的提示词；script 用自己写好的脚本"}),
            ("--script-file", {"metavar": "文件", "help": "自己写好的脚本，txt、md、Word、Excel、csv、PDF 都行。台词一个字不改"}),
            ("--speak", {"choices": ["yes", "no"], "help": "旁白和台词要不要念出来。不写的话，自带脚本的念，其他的不念"}),
            ("--voice", {"metavar": "声音", "help": "用哪种声音念，名字在 config/app.yaml 的 voices 里"}),
            ("--prompt-file", {"metavar": "文件", "help": "自己的提示词，存成文本文件"}),
            ("--target", {"choices": ["storyboard", "video"], "help": "自己的提示词是用来写分镜的（默认），还是直接生视频的"}),
            ("--ratio", {"choices": ["16:9", "9:16"], "help": "画幅"}), ("--seconds", {"type": float, "metavar": "秒", "help": "总时长"}),
            ("--shots", {"type": int, "metavar": "个", "help": "镜头数"}), *pick)
    command("swap", swap, "把参考视频里的产品换成自己的", ("source", {"metavar": "视频", "help": "参考视频"}), ("images", {"nargs": "+", "metavar": "图", "help": "新产品的图"}),
            ("--rights", {"required": True, "choices": ["own", "others"], "help": "own：视频是自己的或有授权；others：别人的，只学结构重拍"}), *pick)
    command("status", status, "看进度。不写编号就列出最近的项目", ("id", {"nargs": "?", "help": "项目编号"}))
    command("confirm", confirm, "确认停下来的那一步，接着做", pid, ("step", {"nargs": "?", "help": "哪一步，不写就是现在停着的那一步"}))
    command("redo", redo, "重做。什么都不加，就从停下的地方接着做", pid, ("--step", {"help": "重做哪一步，名字见 status"}), ("--shot", {"type": int, "metavar": "几", "help": "只重做第几个镜头"}),
            ("--what", {"choices": ["picture", "video"], "help": "配合 --shot：重画图，还是重新生成视频。不写就看现在做到哪了"}), ("--model", {"metavar": "模型", "help": "顺便换一个模型"}))
    command("plan", keep, "换产品时，指定某个镜头换不换，或者改旧产品的说法", pid, ("--keep", {"type": int, "nargs": "+", "default": [], "metavar": "几", "help": "这几个镜头保留原样"}),
            ("--swap", {"type": int, "nargs": "+", "default": [], "metavar": "几", "help": "这几个镜头要换"}), ("--old-product", {"metavar": "说法", "help": "要被换掉的是哪个东西"}))
    a = top.parse_args()
    db.requeue_interrupted()
    try:
        a.run(a)
    except KeyboardInterrupt:
        sys.exit("\n停下了。接着做：" + ME + " redo 项目编号")
    except (ValueError, LookupError, RuntimeError, OSError) as e:       # 这些都写好了给人看的话
        sys.exit(f"做不了：{e}")


if __name__ == "__main__":
    main()
