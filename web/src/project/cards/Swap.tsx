import { useState } from "react";
import { api, fileUrl, type Project, type Still } from "../../api/client";
import { useChange } from "../../api/hooks";
import { cx, trim } from "../../ui/format";
import { Icon } from "../../ui/icons";
import type { CardProps } from "../Canvas";
import { Notes } from "../Canvas";
import { busy } from "../flow";

/** 参考视频拆出来的每个镜头。自己的视频可以挑哪个镜头不换。 */
export function Source({ p, card }: CardProps) {
  const video = p.uploads.find((x) => x.kind === "video");
  const source = p.analysis;
  return (
    <>
      {video && <video className={cx("film small", p.ratio === "16:9" ? "wide" : "tall")} src={fileUrl(video.url)} poster={fileUrl(video.url, { w: 640 })} controls playsInline preload="none" />}
      {source && <Plan key={JSON.stringify(source.shots.map((s) => s.plan))} p={p} source={source} />}
      <Notes card={card} />
    </>
  );
}

function Plan({ p, source }: { p: Project; source: NonNullable<Project["analysis"]> }) {
  const own = p.source_rights === "own";
  const [plan, setPlan] = useState<Record<number, "keep" | "swap">>({});
  const [old, setOld] = useState(source.old_product);
  const save = useChange(p.id, () => api.saveAnalysis(p.id, { plan, old_product: old === source.old_product ? null : old }));
  const changed = Object.keys(plan).length > 0 || old !== source.old_product;
  return (
    <>
      {own && (
        <label className="field">
          <span>要换掉的是</span>
          <textarea className="text" rows={2} value={old} disabled={busy(p)} onChange={(e) => setOld(e.target.value)} />
        </label>
      )}
      <ol className="source">
        {source.shots.map((s) => {
          const now = plan[s.index] ?? s.plan;
          return (
            <li key={s.index}>
              <time>
                {trim(s.start_s)}–{trim(s.end_s)} 秒
              </time>
              <p className="clip2">{s.action}</p>
              {own && s.product_visible && (
                <label className="tick">
                  <input type="checkbox" checked={now !== "keep"} disabled={busy(p)} onChange={(e) => setPlan({ ...plan, [s.index]: e.target.checked ? "swap" : "keep" })} />换
                </label>
              )}
            </li>
          );
        })}
      </ol>
      {changed && (
        <button className="btn main small" disabled={save.isPending} onClick={() => save.mutate()}>
          按这个来，重新换
        </button>
      )}
    </>
  );
}

export function Stills({ p, card }: CardProps) {
  if (!p.stills.length) return <div className="ghost grid tall" aria-hidden="true"><i /></div>;
  return (
    <>
      <div className="stills">
        {p.stills.map((s) => (
          <Compare key={s.after} p={p} still={s} />
        ))}
      </div>
      <Notes card={card} />
    </>
  );
}

/** 左右拖，对比换之前和换之后。 */
function Compare({ p, still }: { p: Project; still: Still }) {
  const [at, setAt] = useState(50);
  const redo = useChange(p.id, () => api.redoShot(p.id, still.shot, "picture"));
  return (
    <figure>
      <div className={cx("compare", p.ratio === "16:9" ? "wide" : "tall")} style={{ "--at": `${at}%` } as React.CSSProperties}>
        <img src={fileUrl(still.after, { w: 640 })} alt="换之后" />
        <img src={fileUrl(still.before, { w: 640 })} alt="换之前" />
        <i />
        <input type="range" min={0} max={100} value={at} onChange={(e) => setAt(Number(e.target.value))} aria-label="左右拖，对比换之前和换之后" />
      </div>
      <figcaption>
        第 {still.shot} 个镜头 · {trim(still.at_s)} 秒
        <button className="btn small plain" disabled={busy(p) || redo.isPending} onClick={() => redo.mutate()}>
          <Icon name="redo" />
          重画
        </button>
      </figcaption>
    </figure>
  );
}
