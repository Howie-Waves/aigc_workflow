import { type ReactNode, useEffect, useRef } from "react";
import { Icon } from "./icons";
import { hush, notify } from "./notice";

const UNSAVED = "改的字还没保存。再点一次就不要了";

/** 字改了没保存就要走：先拦一次，几秒内再点才放行。 */
export function useLeave(changed: boolean) {
  const warned = useRef(-Infinity);
  useEffect(() => () => hush(UNSAVED), []);
  return (go: () => void) => {
    if (!changed || performance.now() - warned.current < 7000) return hush(UNSAVED), go();
    warned.current = performance.now();
    notify(UNSAVED);
  };
}

/** 弹窗。用浏览器自带的 dialog：Esc 能关，焦点不会跑到后面去。 */
export function Dialog({ title, wide, onClose, children }: { title: string; wide?: boolean; onClose: () => void; children: ReactNode }) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const box = ref.current!;
    box.showModal();
    return () => box.close();
  }, []);
  return (
    <dialog
      ref={ref}
      className={wide ? "dialog wide" : "dialog"}
      aria-label={title}
      onCancel={(e) => (e.preventDefault(), onClose())}
      onPointerDown={(e) => e.target === ref.current && onClose()}
    >
      <div className="dialog-in">
        <header>
          <h2>{title}</h2>
          <button className="icon" onClick={onClose} aria-label="关掉">
            <Icon name="close" />
          </button>
        </header>
        {children}
      </div>
    </dialog>
  );
}
