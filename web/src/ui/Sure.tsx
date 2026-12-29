import { type ButtonHTMLAttributes, type ReactNode, useEffect, useRef, useState } from "react";

type Props = Omit<ButtonHTMLAttributes<HTMLButtonElement>, "onClick" | "aria-label"> & { ask: string; label?: string; onYes: () => void; children: ReactNode };

/** 要花几分钟，或者不好反悔的按钮：点第一下把话说清楚，点第二下才做。 */
export function Sure({ ask, label, onYes, children, className = "btn", ...rest }: Props) {
  const [asked, setAsked] = useState(false);
  const since = useRef(0);
  useEffect(() => {
    if (!asked) return;
    const timer = setTimeout(() => setAsked(false), 6000);
    return () => clearTimeout(timer);
  }, [asked]);
  const click = () => {
    if (!asked) {
      since.current = performance.now();
      return setAsked(true);
    }
    if (performance.now() - since.current < 400) return; // 手快双击，不算答应
    setAsked(false);
    onYes();
  };
  return (
    <button type="button" {...rest} className={asked ? "btn sure" : className} aria-label={asked ? undefined : label} title={asked ? undefined : label} onClick={click} onBlur={() => setAsked(false)}>
      {asked ? ask : children}
    </button>
  );
}
