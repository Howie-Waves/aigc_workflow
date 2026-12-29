import { useState } from "react";
import { fileUrl } from "../../api/client";
import { cx, trim } from "../../ui/format";
import { Dialog } from "../../ui/Dialog";
import { Icon } from "../../ui/icons";
import type { CardProps } from "../Canvas";
import { Notes } from "../Canvas";
import { timesOf } from "../flow";

/** 还没画好时的样子：几个格子轮流亮。 */
function Grid({ count, ratio }: { count: number; ratio: string }) {
  const side = Math.ceil(Math.sqrt(count));
  return (
    <div className={cx("ghost grid", ratio === "16:9" ? "wide" : "tall")} style={{ gridTemplateColumns: `repeat(${side}, 1fr)` }} aria-hidden="true">
      {Array.from({ length: count }, (_, n) => (
        <i key={n} style={{ animationDelay: `${n * 0.16}s` }} />
      ))}
    </div>
  );
}

const count = (p: CardProps["p"]) => p.storyboard?.shots.length ?? p.brief.shot_count;

export function Sheet({ p, card }: CardProps) {
  const [big, setBig] = useState<string>();
  if (!p.sheets.length) return <Grid count={count(p)} ratio={p.ratio} />;
  return (
    <>
      {p.sheets.map((url) => (
        <button key={url} className={cx("zoom", card.now.status === "running" && "redoing")} onClick={() => setBig(url)} aria-label="放大看">
          <img className={p.ratio === "16:9" ? "wide" : "tall"} src={fileUrl(url, { w: 1280 })} alt="分镜图" />
          <Icon name="zoom" />
        </button>
      ))}
      <Notes card={card} />
      {big && (
        <Dialog title="分镜图" wide onClose={() => setBig(undefined)}>
          <img className="whole" src={fileUrl(big)} alt="分镜图" />
        </Dialog>
      )}
    </>
  );
}

export function Pictures({ p, card, onOpen }: CardProps) {
  const list = Object.entries(p.pictures);
  const times = timesOf(p);
  if (!list.length) return <Grid count={count(p)} ratio={p.ratio} />;
  return (
    <>
      <ol className={cx("frames", p.ratio === "16:9" ? "wide" : "tall")}>
        {list.map(([index, url]) => (
          <li key={index} className={cx(card.now.doing.includes(`第 ${index} 格`) && "redoing")}>
            <button onClick={() => onOpen({ what: "shot", index: Number(index) })}>
              <img src={fileUrl(url, { w: 640 })} alt={`第 ${index} 个镜头`} />
              <span>
                <b>{index}</b>
                {times[Number(index) - 1] && `${trim(times[Number(index) - 1][0])} 秒`}
              </span>
            </button>
          </li>
        ))}
      </ol>
      <Notes card={card} />
    </>
  );
}

export function Clips({ p, card }: CardProps) {
  if (!p.clips.length) return <Grid count={1} ratio={p.ratio} />;
  return (
    <>
      <ol className={cx("clips", p.ratio === "16:9" ? "wide" : "tall")}>
        {p.clips.map((c) => (
          <li key={c.url}>
            <video src={fileUrl(c.url)} poster={fileUrl(c.url, { w: 640 })} controls playsInline preload="none" />
            {p.clips.length > 1 && <span>{c.title}</span>}
          </li>
        ))}
      </ol>
      <Notes card={card} />
    </>
  );
}

export function Final({ p, card }: CardProps) {
  if (!p.final) return <Grid count={1} ratio={p.ratio} />;
  return (
    <>
      <video className={cx("film", p.ratio === "16:9" ? "wide" : "tall")} key={p.final} src={fileUrl(p.final)} poster={fileUrl(p.final, { w: 1280 })} controls playsInline preload="metadata" />
      <div className="actions">
        {p.downloads.map((d) =>
          d.url === p.final ? null : (
            <a key={d.url} className="btn small" href={fileUrl(d.url, { save: `${p.title} ${d.title}` })} download>
              <Icon name="down" />
              {d.title}
            </a>
          ),
        )}
      </div>
      <Notes card={card} />
      {p.must_show.map((x) => (
        <p key={x} className="hint">
          由 {x} 生成
        </p>
      ))}
    </>
  );
}
