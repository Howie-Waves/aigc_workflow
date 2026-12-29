"""把镜头换算成要向视频模型要几段、每段几秒、用哪一截。各家时长限制只影响这个文件。

分镜格数、剪辑刀数、生成段数是三回事：
    镜头  九宫格里的一格，一个关键画面
    硬切  观众看到的一刀。同一个场景里只变远近、角度的相邻镜头不切，用运镜连过去
    段    调一次视频模型。一段里可以有好几个镜头，由模型在内部切，接缝才自然
"""
import math

from app.schemas import SegmentPlan, Shot, SourceShot, Storyboard, TakePlan, TakeShot, VideoCaps, VideoMode

# 把一段断在这种地方要付的代价。断在本来就要硬切的地方几乎不可惜
SPLIT_COST = {"cut_away": 0.0, "match_action": 3.0, "flow": 6.0}
TAKE_COST = 10.0          # 多一段的代价：比什么断法都贵，所以能少一段就少一段


def plan_takes(board: Storyboard, caps: VideoCaps, strategy: str = "smooth", head: float = 0.5, tail: float = 0.8,
               max_take_s: float | None = None) -> list[TakePlan]:
    """smooth：能一段出完就一段出完，非断不可时断在最不显眼的地方。per_shot：一个镜头一段。

    max_take_s 是用户自己设的单段上限（显存不够、或想让重做便宜些时调小），空着就用模型的上限。
    """
    shots = board.shots
    many = VideoMode.multi_shot in caps.modes and strategy == "smooth"
    gen = caps.for_mode(VideoMode.multi_shot) if many else caps
    top = min(gen.max_s, max_take_s or gen.max_s)
    if top < gen.min_s:
        raise ValueError(f"单段上限设成了 {top:g} 秒，这个模型一段最少 {gen.min_s:g} 秒")
    starts = _starts(shots, gen.cut_step_s if many else 0)
    length = [b - a for a, b in zip(starts, starts[1:])]
    for s, d in zip(shots, length):
        if d > top + 1e-6:
            raise ValueError(f"第 {s.index} 个镜头 {d:g} 秒，一段最多 {top:g} 秒，把它拆成两个镜头")

    groups = _group(shots, starts, top, caps) if many else [(i, i + 1) for i in range(len(shots))]
    seams = ["first"]
    for i, _ in groups[1:]:
        want = _seam(shots[i - 1], caps, strategy)
        # 两头都要和邻段共用一帧的话，多要的时间没处放，只能放弃一头
        seams.append("cut" if want == seams[-1] == "shared_frame" else want)
    plans: list[TakePlan] = []
    for n, (i, j) in enumerate(groups):
        seam, follow = seams[n], seams[n + 1] if n + 1 < len(seams) else "cut"
        content = starts[j] - starts[i]
        lead = caps.lead_in_s if seam == "extend" else 0.0
        # 接着上一段拍、或和上一段共用一帧时，开头不能去掉；和下一段共用一帧时，结尾不能去掉
        room = max(0.0, top - lead - content)
        step = gen.cut_step_s if many else 0
        want_head = (math.ceil(head / step - 1e-6) * step if step else head) if seam in ("first", "cut") else 0.0
        want_tail = tail if follow != "shared_frame" else 0.0
        scale = min(1.0, room / (want_head + want_tail)) if want_head + want_tail else 0.0
        spare = want_head * scale
        begin = lead + (math.floor(spare / step + 1e-6) * step if step else spare)     # 切点只认整秒的，余量也取整
        ask = begin + content + want_tail * scale
        if follow == "shared_frame":            # 结尾要正好落在下一段的第一帧，多要的时间放到开头去
            generate = gen.fit(ask)
            begin = generate - content
        else:
            generate = gen.fit(ask)
        plans.append(TakePlan(
            take=n + 1, generate_s=generate, use_from=round(begin, 3), use_to=round(begin + content, 3), seam_in=seam,
            pin_end=follow == "shared_frame" or follow == "extend" and shots[j - 1].flows_into_next,
            shots=[TakeShot(shot=shots[k].index, start_s=round(starts[k], 3), duration_s=round(length[k], 3),
                            at_s=round(0.0 if k == i and seam in ("first", "cut", "shared_frame") else begin + starts[k] - starts[i], 3),
                            cut_in=k == 0 or not shots[k - 1].flows_into_next) for k in range(i, j)]))
    return plans


def _starts(shots: list[Shot], step: float) -> list[float]:
    """每个镜头从成片第几秒开始，最后一个数是总长。有的模型切点只认整秒，就近取整，但不许把镜头挤没。"""
    out = [0.0]
    for s in shots:
        out.append(round(out[-1] + s.duration_s, 3))
    if not step:
        return out
    total, n = out[-1], len(shots)
    if n * step > total + 1e-6:                 # 镜头太多，取整就排不下，只好照原样给
        return out
    for i in range(1, n):
        lo, hi = out[i - 1] + step, total - (n - i) * step
        out[i] = round(min(max(round(out[i] / step) * step, lo), hi), 3)
    return out


def _group(shots: list[Shot], starts: list[float], top: float, caps: VideoCaps) -> list[tuple[int, int]]:
    """把镜头分成几段，总代价最小。best[j] 是排好前 j 个镜头的最小代价。"""
    best, back = [0.0] + [math.inf] * len(shots), [0] * (len(shots) + 1)
    for j in range(1, len(shots) + 1):
        for i in range(j):
            lead = caps.lead_in_s if i and _seam(shots[i - 1], caps, "smooth") == "extend" else 0.0
            if starts[j] - starts[i] + lead > top + 1e-6:
                continue
            prev = shots[i - 1] if i else None
            split = 0.0 if prev is None else SPLIT_COST["flow" if prev.flows_into_next else prev.joint_to_next if prev.joint_to_next != "end" else "cut_away"]
            uneven = (starts[j] - starts[i]) ** 2 / 1000      # 代价一样时，几段尽量一样长
            if (cost := best[i] + TAKE_COST + split + uneven) < best[j]:
                best[j], back[j] = cost, i
    if math.isinf(best[-1]):
        raise ValueError(f"这个模型一段最多 {top:g} 秒，接着上一段拍又要占 {caps.lead_in_s:g} 秒，排不下。把最长的镜头拆短")
    out, j = [], len(shots)
    while j:
        out.append((back[j], j))
        j = back[j]
    return out[::-1]


def _seam(prev: Shot, caps: VideoCaps, strategy: str) -> str:
    """上一个镜头和下一个镜头分在两段时，怎么接。"""
    if not prev.flows_into_next and prev.joint_to_next != "match_action":
        return "cut"
    if VideoMode.extend in caps.modes and strategy == "smooth":
        return "extend"
    # 首尾帧模式不能再带别的分镜图，所以一段里有好几个镜头时用不了，只能硬切
    single = VideoMode.multi_shot not in caps.modes or strategy == "per_shot"
    return "shared_frame" if single and VideoMode.first_last in caps.modes else "cut"


def plan_segments(shots: list[SourceShot], caps: VideoCaps, video_s: float, blend: float = 0.0, whole: bool = False) -> list[SegmentPlan]:
    """只管要换产品的镜头。相邻的并成一段；太长就拆开；太短就往两边多带一点，做完再切回原来的长度。

    一个长镜头拆成两段时，后一段往前多带 blend 秒，剪的时候淡化过去，不然中间会跳一下。
    whole：重新生成而不是改原片的模型，时长只认几秒的整数倍，两边再多带一点凑整。
    """
    if video_s < caps.min_s:
        raise ValueError(f"整条视频只有 {video_s:g} 秒，这个模型至少要 {caps.min_s:g} 秒")
    runs: list[tuple[float, float, list[int]]] = []
    for s in (s for s in shots if s.plan == "swap"):
        if runs and abs(runs[-1][1] - s.start_s) < 0.05 and s.end_s - runs[-1][0] <= caps.max_s \
                and len(runs[-1][2]) < caps.max_pins:
            runs[-1] = (runs[-1][0], s.end_s, runs[-1][2] + [s.index])
            continue
        long = s.end_s - s.start_s
        parts = 1 if long <= caps.max_s + 1e-6 else math.ceil(long / (caps.max_s - blend) - 1e-6)
        step = (s.end_s - s.start_s) / parts
        runs += [(s.start_s + i * step, s.start_s + (i + 1) * step, [s.index]) for i in range(parts)]
    out = []
    for a, b, ids in runs:
        lo = max(0.0, a - max(0.0, caps.min_s - (b - a)) / 2)
        hi = min(video_s, max(b, lo + caps.min_s))
        lo = min(lo, max(0.0, hi - caps.min_s))
        joined = blend if out and out[-1].shots[-1] == ids[0] else 0.0     # 和前一段是同一个镜头
        lo = min(lo, a - joined)
        if whole:
            more = caps.min_s + math.ceil((hi - lo - caps.min_s) / caps.step_s - 1e-6) * caps.step_s - (hi - lo)
            later = min(more, video_s - hi)
            hi, lo = hi + later, max(0.0, lo - (more - later))
        out.append(SegmentPlan(shots=ids, clip_from=round(lo, 3), clip_to=round(hi, 3), use_from=round(a - lo, 3),
                               use_to=round(b - lo, 3), blend_in_s=joined))
    return out
