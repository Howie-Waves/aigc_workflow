import { useEffect, useRef, useSyncExternalStore } from "react";

interface Note {
  id: number;
  text: string;
}
let notes: Note[] = [];
let count = 0;
const listeners = new Set<() => void>();
const set = (next: Note[]) => {
  notes = next;
  listeners.forEach((f) => f());
};

/** 在页面上方说一句话，过几秒自己消失。 */
export function notify(text: string) {
  const id = ++count;
  set([...notes.filter((n) => n.text !== text), { id, text }]);
  setTimeout(() => set(notes.filter((n) => n.id !== id)), 7000);
}

/** 这句话已经用不上了，提前收掉。 */
export const hush = (text: string) => set(notes.filter((n) => n.text !== text));

export function Notices() {
  const list = useSyncExternalStore(
    (f) => (listeners.add(f), () => listeners.delete(f)),
    () => notes,
  );
  const box = useRef<HTMLDivElement>(null);
  // 弹窗开着时，普通的东西都压在它下面。每次有新话说，就重新放到最上面一层
  useEffect(() => {
    box.current!.hidePopover();
    if (list.length) box.current!.showPopover();
  }, [list]);
  return (
    <div ref={box} popover="manual" className="notices" role="status">
      {list.map((n) => (
        <button key={n.id} onClick={() => set(notes.filter((x) => x.id !== n.id))} aria-label={`${n.text}。点一下关掉`}>
          {n.text}
        </button>
      ))}
    </div>
  );
}
