"""定妆照：开拍前先把产品、人物、场景和光线各画一张标准像。后面每一格画面、每一段视频都照着它们来，换了镜头才不会变样。

以前做的分镜里没有写场景，就没有定妆照，还照原来的走。
"""
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from app import settings
from app.media import grid
from app.pipelines import quality
from app.pipelines.quality import Extra, fitting, joined, spell, spoken
from app.pipelines.run import Run
from app.schemas import Brief, Person, ProductCard, Shot, Storyboard

Part = tuple[str, Path]                         # 切开的一格：是什么，图


@dataclass
class Looks:
    """哪一样没有就是空的，后面照样能做。"""
    product: Path | None = None                 # 产品的四个角度，拼在一张上
    views: list[Part] = field(default_factory=list)                 # 一个角度一张
    people: dict[str, Path] = field(default_factory=dict)           # 名字 → 一张
    faces: dict[str, list[Part]] = field(default_factory=dict)      # 名字 → 一个角度一张
    places: Path | None = None                  # 所有场景拼在一张上
    scenes: dict[int, Path] = field(default_factory=dict)           # 第几个场景 → 那一格

    @property
    def files(self) -> list[Path]:
        return [p for p in (self.product, *self.people.values(), self.places) if p]


def photo_of(r: Run, shot: Shot) -> Path:
    """这个镜头拍到的那一面，照哪张产品图。"""
    return r.images[shot.photo - 1] if 1 <= shot.photo <= len(r.images) else r.images[0]


def near(r: Run, looks: Looks, board: Storyboard, shot: Shot) -> list[Extra]:
    """画这一格要对着看的标准像，要紧的排前面。产品图另外给，不在里面。"""
    out = [(looks.people[x], spoken("person").format(n="{n}", name=x)) for x in shot.people if x in looks.people]
    if shot.scene in looks.scenes:
        out.append((looks.scenes[shot.scene], spoken("scene").format(n="{n}", **_words(board.scenes[shot.scene - 1]))))
    if looks.product:
        out.append((looks.product, spoken("product")))
    return out + [(p, spoken("photo")) for p in r.images if p != photo_of(r, shot)] if out else []


def whole(looks: Looks) -> list[Extra]:
    """画九宫格、把所有画面排在一起比的时候，要对着看的标准像。"""
    out = [(looks.places, spoken("places"))] if looks.places else []
    out += [(looks.product, spoken("product"))] if looks.product else []
    return out + [(p, spoken("person").format(n="{n}", name=x)) for x, p in looks.people.items()]


def filming(r: Run, looks: Looks, shots: list[Shot]) -> list[Part]:
    """拍视频时给的参考图：产品的几个角度，和这几个镜头里出镜的人。定妆照没画成的，就给产品图。"""
    main = Counter(photo_of(r, s) for s in shots).most_common(1)[0][0]
    out = [(f"产品，{what}", p) for what, p in looks.views] or [("产品图", p) for p in [main, *(p for p in r.images if p != main)]]
    names = [x for x in looks.faces if any(x in s.people for s in shots)]
    return out + [(f"{x}，{what}", p) for x in names for what, p in looks.faces[x][:2 if len(names) == 1 else 1]]


def setting(board: Storyboard, group: list[Shot] | None = None) -> str:
    """场景、光线和人物，写成给大模型看的几行。group：只说这几格，从 1 重新数。"""
    rows = [(n, s) for n, s in enumerate(group, 1)] if group else [(s.index, s) for s in board.shots]
    lines = [f"- 第 {'、'.join(where)} 格在“{x.name}”。{x.place.rstrip('。')}。光：{x.light.rstrip('。')}。" for n, x in enumerate(board.scenes, 1) if (where := [str(i) for i, s in rows if s.scene == n])]
    return "\n".join(lines + [f"- 出镜的人，{p.name}：{p.look.rstrip('。')}。" for p in board.cast] + ([f"- 产品真实的大小：{board.size.rstrip('。')}。"] if board.size else []))


def _words(scene) -> dict[str, str]:
    return {"name": scene.name, "place": scene.place.rstrip("。"), "light": scene.light.rstrip("。")}


def make(r: Run, card: ProductCard, brief: Brief, board: Storyboard) -> Looks:
    if not board.scenes:
        return Looks()
    size, again = tuple(r.entry("image")["sheet"][brief.ratio]), r.nonce("looks")
    common = {"ratio": brief.ratio, "must_keep": joined(card.must_keep) or "照产品图", "look": card.look}
    cells, notes = settings.table("looks/cells.yaml"), []

    def split(page: Path, names: list[str]) -> list[Part]:
        """一格一张。视频模型见了拼在一起的，会照着拍成分屏。"""
        outs = [r.path(f"looks/{page.stem.removesuffix(quality.FIXED)}-{n}.png") for n in range(1, len(names) + 1)]
        return list(zip(names, grid.split(page, len(names), brief.ratio, outs, studio=True)))

    def drawn(name: str, prompt: str, refs: list[Path], how: str = "", around: list[Extra] = []) -> tuple[Path, list[str]]:
        """画一张，要检查的检查一遍。返回用哪张、还剩什么毛病。"""
        out = r.path(f"looks/{name}.png")

        def work():
            r.draw("looks", prompt, size, out, refs, item=name)
            return {"files": {name: f"looks/{name}.png"}}

        r.step("looks", [prompt, refs, brief.ratio, again], work, item=name)
        if not how:
            return out, []
        best, left, fixed = quality.mend(r, card, name, out, size, "looks", photo=album(r), around=around, how=how)
        notes.extend([f"{TITLE[how]}画错了，已经自动重画：{joined(fixed)}"] if fixed else [])
        return best, left

    def product() -> tuple[Path, list[str]]:
        text = settings.prompt("looks/product.md", **common, views=numbered(board.views))
        return drawn("product", text, r.images[:r.entry("image").get("max_refs", 1)], "check_views")

    def person(n: int, p: Person) -> tuple[Path, list[str]]:
        return drawn(f"person-{n}", settings.prompt("looks/person.md", ratio=brief.ratio, look=p.look, cells=numbered(cells["face" if p.face else "hands"])), [])

    def places(refs: list[Extra]) -> tuple[Path, list[str]]:
        text = settings.prompt("looks/places.md", **common, grid=f"{side}x{side}", cells=numbered([f"{board.scenes[n - 1].name}，{how}" for n, how in spots]), setting=setting(board),
                               people=joined([f"“{x.name}”里有{'、'.join(who)}，在用这个产品" for n, x in enumerate(board.scenes, 1) if (who := list(dict.fromkeys(p for s in board.shots if s.scene == n for p in s.people)))]) or "画面里没有人")
        given = fitting(r, refs, 0)
        return drawn("places", text + spell(given, 1, "sheet"), [p for p, _ in given], "check_places", refs)

    # 几个场景画在同一张上，光才是同一套。每个场景至少一格，有空位就换个机位再画
    count = min(len(board.scenes), 9)
    side = grid.layout(count)
    spots = sorted(((n % count + 1, cells["place"][n // count]) for n in range(side * side)), key=lambda x: x[0])

    def work():
        first = r.each(lambda job: job(), [product, *(lambda n=n, p=p: person(n, p) for n, p in enumerate(board.cast, 1))])
        (sheet, left), people = first[0], first[1:]
        files, looks = {}, Looks()
        views = split(sheet, board.views)
        looks.views = [x for n, x in enumerate(views, 1) if n not in wrong_cells(left, len(views))]
        if len(looks.views) == len(views):
            looks.product = sheet
        elif len(looks.views) > 1:              # 标准像自己都不对，照着它只会错得更整齐。所以画错的那几格不要，用剩下的重新拼一张
            looks.product = grid.strip([("", p) for _, p in looks.views], r.path("looks/product-good.png"), 2, size[0] // 2)
            notes.append(f"产品的定妆照有几格没画准，没用它们：{joined(left)}")
        else:
            looks.views = []
            notes.append(f"产品的定妆照没画准（{joined(left)}），这次只照你给的产品图")
        for p, (page, _) in zip(board.cast, people):
            looks.people[p.name], looks.faces[p.name] = page, split(page, cells["face" if p.face else "hands"])
        refs = [*whole(looks), *((p, spoken("photo")) for p in r.images)]
        looks.places, left = places(refs)
        notes.extend([f"场景的定妆照可能还有问题：{joined(left)}"] if left else [])
        parts = split(looks.places, [str(n) for n, _ in spots])
        looks.scenes = {int(n): p for n, p in reversed(parts)}          # 每个场景取第一格，正面那一张
        if len(r.images) == 1:
            notes.append("只有一张产品图，别的角度是推出来的。多放几张不同角度的，会更准")
        name = lambda p: str(p.relative_to(r.dir))
        files = {name(p): name(p) for p in [*looks.files, *(p for _, p in looks.views), *(p for x in looks.faces.values() for _, p in x), *looks.scenes.values()]}
        return {"files": files, "notes": notes, "looks": {
            "product": looks.product and name(looks.product), "views": [[what, name(p)] for what, p in looks.views], "places": name(looks.places), "scenes": {n: name(p) for n, p in looks.scenes.items()},
            "people": {x: name(p) for x, p in looks.people.items()}, "faces": {x: [[what, name(p)] for what, p in v] for x, v in looks.faces.items()}}}

    who = [[s.scene, s.people] for s in board.shots]        # 只改某一格的画面，不用重画定妆照
    got = r.step("looks", [card.look, card.must_keep, board.scenes, board.cast, board.views, board.size, sorted({(a, *b) for a, b in who}), brief.ratio, r.images], work, gate=lambda o: r.app["gates"]["looks"])["looks"]
    return Looks(product=got["product"] and r.dir / got["product"], views=[(what, r.dir / p) for what, p in got["views"]], places=r.dir / got["places"], scenes={int(n): r.dir / p for n, p in got["scenes"].items()},
                 people={x: r.dir / p for x, p in got["people"].items()}, faces={x: [(what, r.dir / p) for what, p in v] for x, v in got["faces"].items()})


TITLE = {"check_views": "产品的定妆照", "check_places": "场景的定妆照"}


def wrong_cells(faults: list[str], count: int) -> set[int]:
    """毛病出在第几格。没说是哪一格的，就当每一格都有。"""
    out = set()
    for x in faults:
        said = {"一二三四五六七八九".find(n) + 1 or int(n) for part in re.findall(r"第([^格]{1,12})格", x) for n in re.findall(r"[一二三四五六七八九]|\d+", part)}
        out |= said & set(range(1, count + 1)) or set(range(1, count + 1))
    return out


def numbered(lines: list[str]) -> str:
    return "\n".join(f"第 {n} 格：{x}" for n, x in enumerate(lines, 1))


def album(r: Run) -> Path:
    """几张产品图拼成一张，一眼看全。只有一张的就用它。"""
    if len(r.images) == 1:
        return r.images[0]
    out = r.path("looks/photos.jpg")
    return grid.strip([(f"照片 {n}", p) for n, p in enumerate(r.images, 1)], out, min(3, len(r.images)), 700)
