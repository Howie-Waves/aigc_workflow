import type { Project, Step } from "../api/client";

/**
 * 后端的步骤怎么归到画布上的卡片。
 * 后端以后加了新步骤，这里没认出来的会自己变成一张普通卡片，不会丢，也不会报错。
 */
const HOME: Record<string, string> = {
  product_card: "product",
  brief: "brief",
  ingest: "source",
  cut: "source",
  analyze: "source",
  plan: "source",
  storyboard: "story",
  looks: "looks",
  sheet: "sheet",
  keyframes: "pictures",
  proof: "stills",
  clips: "clips",
  swap_clips: "clips",
  conform: "clips",
  assemble: "final",
};
const TITLES: Record<string, string> = {
  product: "产品",
  brief: "要求",
  source: "原来的视频",
  story: "分镜",
  looks: "定妆照",
  sheet: "分镜图",
  pictures: "每个镜头的画面",
  stills: "换好的画面",
  clips: "拍出来的视频",
  final: "成片",
};
const FIRST: Step["status"][] = ["failed", "needs_confirm", "running", "stale", "waiting", "done"];

export interface CardData {
  id: string;
  title: string;
  steps: Step[];
  now: Step; // 这张卡里最要紧的那一步
}

export function cardsOf(p: Project): CardData[] {
  const groups = new Map<string, Step[]>();
  for (const s of p.steps) {
    const id = HOME[s.name] ?? s.name;
    groups.set(id, [...(groups.get(id) ?? []), s]);
  }
  return [...groups].map(([id, steps]) => ({
    id,
    steps,
    title: TITLES[id] ?? steps[0].title,
    now: [...steps].sort((a, b) => FIRST.indexOf(a.status) - FIRST.indexOf(b.status))[0],
  }));
}

/** 现在该看哪一张。 */
export function focusOf(p: Project, cards: CardData[]) {
  const waiting = p.waiting_for && cards.find((c) => c.steps.some((s) => s.name === p.waiting_for));
  const on = (status: Step["status"]) => cards.find((c) => c.steps.some((s) => s.status === status));
  return waiting || on("failed") || on("running") || (p.status === "done" ? cards.at(-1) : cards.find((c) => c.now.status !== "done")) || cards.at(-1);
}

export const busy = (p: Project) => p.status === "queued" || p.status === "running";

/** 每个镜头从第几秒到第几秒。 */
export function timesOf(p: Project) {
  let at = 0;
  return (p.storyboard?.shots ?? []).map((s) => [at, (at += s.duration_s)] as const);
}

/** 片子多长。照脚本拍的，要等分镜写出来才知道，之前是 null。 */
export function lengthOf(p: Project) {
  if (p.seconds) return p.seconds;
  if (p.storyboard) return p.storyboard.shots.reduce((sum, s) => sum + s.duration_s, 0);
  return p.brief.mode === "script" ? null : p.brief.duration_s;
}
