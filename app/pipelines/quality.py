"""自动检查：产品、道具、手画对没有，前后几格像不像同一天拍的。画错了照着毛病重画一次。"""
from collections.abc import Callable
from pathlib import Path

from app import settings
from app.media import grid
from app.pipelines.run import Run
from app.providers.common import ProviderError
from app.schemas import LineupCheck, ProductCard, ProductCheck, RepairCheck

SAME_VIEW = 0.8         # 原样放大的都在 0.93 以上，取景变了的在 0.7 以下
NEAR_VIEW = 0.6         # 改错的时候，手和道具可能要挪地方，放宽一些
FIXED = "-fix"
Extra = tuple[Path, str]                        # 一张标准像，和跟模型怎么说它。话里的 {n} 是它排第几张


def joined(words: list[str]) -> str:
    """几句话连成一句。模型写的有时自带句号，先去掉。"""
    return "；".join(w.strip().rstrip("。.；;，,") for w in words)


def spoken(name: str) -> dict | str:
    """prompts/looks/refs.yaml 里的一句。"""
    return settings.table("looks/refs.yaml")[name]


def spell(extras: list[Extra], first: int, intro: str) -> str:
    """把一起给过去的标准像逐张说清楚，接在提示词后面。first：第一张排第几。"""
    lines = "\n".join(f"- {say.replace('{n}', str(n))}" for n, (_, say) in enumerate(extras, first))
    return f"\n{spoken('intro')[intro]}\n{lines}" if extras else ""


def fitting(r: Run, extras: list[Extra], taken: int) -> list[Extra]:
    """画图的模型一次收不了几张，放不下的就不给了。taken：已经占了几张。"""
    return extras[:max(0, r.entry("image").get("max_refs", 1) - taken)]


def wrong(r: Run, name: str | int) -> str:
    """用户点重画的时候，上一张被挑出了什么毛病。告诉画图的，它才知道改哪里。"""
    diffs = r.choices.get("faults", {}).get(str(name))
    return "\n" + settings.prompt("image/_wrong.md", wrong=joined(diffs)) if diffs else ""


def check(r: Run, card: ProductCard, name: str | int, image: Path, step: str = "keyframes", picture: str = "", photo: Path | None = None, how: str = "check_product") -> list[str]:
    """让看图的模型挑毛病：产品跟产品图比；picture 是这一格本来要画什么，给了就连道具和手一起看。没毛病就是空。photo：跟哪张产品图比。"""
    photo = photo or r.images[0]

    def work():
        prompt = settings.prompt(f"analysis/{how}.md", props=settings.prompt("analysis/_check_props.md", picture=picture) if picture else "", must_keep="；".join(card.must_keep) or "整体样子", schema=ProductCheck)
        got = r.ask(step, prompt, ProductCheck, [photo, image], role="vision", item=f"check-{name}")
        return {"diffs": ([] if got.same else got.diffs or ["看着不是同一个产品"]) + (got.props if picture else [])}

    return r.step(step, [image, photo, card.must_keep, *([picture] if picture else [])], work, item=f"check-{name}")["diffs"]


def mend(r: Run, card: ProductCard, name: str | int, image: Path, size: tuple[int, int], step: str = "keyframes", picture: str = "", photo: Path | None = None,
         around: list[Extra] = [], more: Callable[[], list[str]] = list, how: str = "check_product") -> tuple[Path, list[str], list[str]]:
    """检查一张图，有毛病就照着毛病自动重画一次。只画一次，没变好就留原来那张。返回用哪张、还剩什么毛病、改好了什么。

    photo：跟哪张产品图比，不说就是第一张。around：一起对着看的标准像。more：别处挑出来的毛病，跟这里的一起改。
    """
    faults = check(r, card, name, image, step, picture, photo, how)
    faults += [x for x in more() if x not in faults]
    if not faults or not r.app["auto_redraw"]:
        return image, faults, []
    out = image.with_name(f"{image.stem}-fix.png")
    listed = "\n".join(f"- {x}" for x in faults)
    real, extras = [photo] if photo else r.images, fitting(r, around, 2)
    prompt = settings.prompt("image/repair.md", wrong=listed, picture=f"这一格要表现的是：{picture}" if picture else "", must_keep="；".join(card.must_keep) or "照产品图") + spell(extras, 3, "draw")

    def work():
        r.draw(step, prompt, size, out, [image, *real, *(p for p, _ in extras)], item=f"fix-{name}")
        return {"files": {"frame": str(out.relative_to(r.dir))}}

    def compare():                              # 要两张放一起比。单独看新的那张，会挑出一堆原来就有的小毛病
        beside = [x for x in around if x[0] not in r.images]
        asked = settings.prompt("analysis/compare_repair.md", wrong=listed, schema=RepairCheck) + ("" if how == "check_product" else f"\n{spoken('grid')}") + spell(beside, 4, "check")
        got = r.ask(step, asked, RepairCheck, [real[0], image, out, *(p for p, _ in beside)], role="vision", item=f"check-{name}{FIXED}")
        return {"diffs": got.left, "worse": got.worse}

    try:
        r.step(step, [image, real, prompt] + ([[p for p, _ in extras]] if extras else []), work, item=f"fix-{name}")
        after = r.step(step, [image, out, real[0], faults], compare, item=f"check-{name}{FIXED}")
    except ProviderError:                       # 重画是锦上添花，画不成就用原来的，不能让整条片子停下
        return image, faults, []
    if after["worse"] or len(after["diffs"]) >= len(faults) or grid.alike(image, out) < NEAR_VIEW:
        return image, faults, []
    return out, after["diffs"], [x for x in faults if x not in after["diffs"]]


def lineup(r: Run, step: str, pictures: list[tuple[int, Path]], told: str, around: list[Extra], tall: bool) -> dict[int, list[str]]:
    """把所有画面排在一起看：光线、产品、人物、场景，哪一格跟大家对不上。单看一格看不出来，要放在一起比。返回第几格 → 毛病。"""
    def work():
        strip = grid.strip([(str(i), p) for i, p in pictures], r.path(f"{step}-lineup.jpg"), 5 if tall else 4 if len(pictures) > 9 else 3, 360 if tall else 640)
        prompt = settings.prompt("analysis/lineup.md", shots=told, schema=LineupCheck) + spell(around, 2, "check")
        return {"odd": r.ask(step, prompt, LineupCheck, [strip, *(p for p, _ in around)], role="vision", item="lineup").model_dump()["odd"]}

    out: dict[int, list[str]] = {}
    for x in r.step(step, [pictures, told, [p for p, _ in around]], work, item="lineup")["odd"]:
        if x["shot"] in {i for i, _ in pictures}:
            out.setdefault(x["shot"], []).append(x["what"])
    return out
