import { type ComponentType, type PointerEvent, useEffect, useRef } from "react";
import type { Project } from "../api/client";
import { cx } from "../ui/format";
import { Icon } from "../ui/icons";
import { Brief } from "./cards/Brief";
import { Clips, Final, Looks, Pictures, Sheet } from "./cards/Films";
import { Product } from "./cards/Product";
import { Source, Stills } from "./cards/Swap";
import { Story } from "./cards/Story";
import { type CardData, cardsOf, focusOf } from "./flow";
import type { Open } from "./ProjectPage";

export interface CardProps {
  p: Project;
  card: CardData;
  onOpen: (what: Open) => void;
}

/** 每张卡片里面画什么。换个样子、加一张新卡片，改这里。 */
const INSIDE: Record<string, ComponentType<CardProps>> = { product: Product, brief: Brief, source: Source, story: Story, looks: Looks, sheet: Sheet, pictures: Pictures, stills: Stills, clips: Clips, final: Final };

/** 画布：一步一张卡片，用线连起来，从左往右走。手机上从上往下。 */
export function Canvas({ p, onOpen }: { p: Project; onOpen: (what: Open) => void }) {
  const box = useRef<HTMLDivElement>(null);
  const cards = cardsOf(p);
  const focus = focusOf(p, cards)?.id;
  const seen = useRef<string>(undefined);
  useEffect(() => {
    const now = `${focus} ${p.status}`;
    if (seen.current === now) return;
    const el = box.current?.querySelector(`[data-card="${focus}"]`);
    el?.scrollIntoView({ behavior: seen.current ? "smooth" : "instant", inline: "center", block: "nearest" }); // 刚打开直接到位，之后才慢慢滑过去
    seen.current = now;
  }, [focus, p.status]);
  return (
    <main className="canvas" ref={box} {...pan(box)}>
      <ol>
        {cards.map((c) => {
          const Inside = INSIDE[c.id];
          return (
            <li key={c.id} data-card={c.id} className={cx("card", `is-${c.now.status}`, `for-${c.id}`, c.id === focus && "focus")}>
              <div>
                <header>
                  <h2>{c.title}</h2>
                  <Mark card={c} asks={c.id === "brief" && !!p.questions} />
                </header>
                {Inside ? <Inside p={p} card={c} onOpen={onOpen} /> : <Notes card={c} />}
              </div>
            </li>
          );
        })}
      </ol>
    </main>
  );
}

const SAY = { waiting: "还没开始", running: "正在做", needs_confirm: "等你看", done: "", stale: "前面改过，要重做", failed: "停下了" };

const Mark = ({ card, asks }: { card: CardData; asks: boolean }) =>
  card.now.status === "done" ? (
    <span className="mark done">
      <Icon name="check" />
      <span className="off">做好了</span>
    </span>
  ) : (
    <span className="mark">
      {card.now.status === "running" && <i className="lamp on" />}
      {asks ? "等你答" : SAY[card.now.status]}
    </span>
  );

/** 后端要告诉用户的话，一行一条。 */
export function Notes({ card }: { card: CardData }) {
  const lines = card.steps.flatMap((s) => s.note?.split("\n") ?? []).filter(Boolean);
  if (!lines.length) return null;
  return (
    <ul className="notes">
      {lines.map((x) => (
        <li key={x}>{x}</li>
      ))}
    </ul>
  );
}

/** 按住空白的地方可以拖着走。 */
function pan(box: React.RefObject<HTMLDivElement | null>) {
  const from = { x: 0, left: 0, on: false };
  return {
    onPointerDown(e: PointerEvent) {
      if (e.pointerType !== "mouse" || (e.target as Element).closest(".card")) return;
      Object.assign(from, { x: e.clientX, left: box.current!.scrollLeft, on: true });
      box.current!.setPointerCapture(e.pointerId);
    },
    onPointerMove(e: PointerEvent) {
      if (from.on) box.current!.scrollLeft = from.left - (e.clientX - from.x);
    },
    onPointerUp() {
      from.on = false;
    },
  };
}
