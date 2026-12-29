import type { ReactNode } from "react";

/** 几选一。真的单选框，键盘也能选。 */
export function Segmented<T extends string | number>(props: { name: string; label: string; value: T; items: { value: T; show: ReactNode }[]; onPick: (v: T) => void }) {
  return (
    <fieldset className="segmented">
      <legend className="off">{props.label}</legend>
      {props.items.map((x) => (
        <label key={x.value}>
          <input type="radio" name={props.name} checked={x.value === props.value} onChange={() => props.onPick(x.value)} />
          <span>{x.show}</span>
        </label>
      ))}
    </fieldset>
  );
}
