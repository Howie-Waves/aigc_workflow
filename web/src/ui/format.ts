import { useEffect, useState } from "react";

export const cx = (...names: (string | false | null | undefined)[]) => names.filter(Boolean).join(" ");

/** 83 → 1:23 */
export const clock = (s: number) => `${Math.floor(Math.max(0, s) / 60)}:${String(Math.floor(Math.max(0, s) % 60)).padStart(2, "0")}`;

/** 280 → 约 5 分钟 */
export const about = (s: number) => (s < 50 ? "不到 1 分钟" : `约 ${Math.round(s / 60)} 分钟`);

export const trim = (n: number) => String(Math.round(n * 10) / 10);

/** 每秒动一下，用来显示已经做了多久。 */
export function useNow(on: boolean) {
  const [now, set] = useState(() => Date.now() / 1000);
  useEffect(() => {
    if (!on) return;
    set(Date.now() / 1000);
    const id = setInterval(() => set(Date.now() / 1000), 1000);
    return () => clearInterval(id);
  }, [on]);
  return now;
}

/** 跟 useState 一样，但关掉网页再打开还在。 */
export function useStored<T>(key: string, first: T) {
  const [value, set] = useState<T>(() => {
    try {
      return JSON.parse(localStorage.getItem(key) ?? "") as T;
    } catch {
      return first;
    }
  });
  useEffect(() => {
    try {
      localStorage.setItem(key, JSON.stringify(value));
    } catch {
      /* 存不了就算了，不影响用 */
    }
  }, [key, value]);
  return [value, set] as const;
}
