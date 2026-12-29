import { useState } from "react";
import { api, fileUrl, type Project, type Shot } from "../api/client";
import { useChange } from "../api/hooks";
import { Dialog, useLeave } from "../ui/Dialog";
import { cx, trim } from "../ui/format";
import { Icon } from "../ui/icons";
import { Sure } from "../ui/Sure";
import { busy, timesOf } from "./flow";

const FIELDS: { key: "picture" | "motion" | "camera" | "voiceover" | "on_screen_text"; name: string; rows: number }[] = [
  { key: "picture", name: "画面", rows: 4 },
  { key: "motion", name: "什么在动", rows: 2 },
  { key: "camera", name: "镜头怎么走", rows: 2 },
  { key: "voiceover", name: "说的话", rows: 2 },
  { key: "on_screen_text", name: "屏幕上的字", rows: 1 },
];

/** 一个镜头：看大图，改字，单独重画、重拍。 */
export function ShotDialog({ p, index, onTurn, onClose }: { p: Project; index: number; onTurn: (index: number) => void; onClose: () => void }) {
  const board = p.storyboard!;
  const shot = board.shots.find((s) => s.index === index)!;
  const [now, setNow] = useState<Shot>(shot);
  const changed = FIELDS.some((f) => now[f.key] !== shot[f.key]);
  const save = useChange(p.id, () => api.saveStoryboard(p.id, { ...board, shots: board.shots.map((s) => (s.index === index ? now : s)) }));
  const redo = useChange(p.id, (what: "picture" | "video") => api.redoShot(p.id, index, what));
  const wait = busy(p) || save.isPending || redo.isPending;
  const picture = p.pictures[String(index)];
  const [from, to] = timesOf(p)[index - 1];
  const close = { onSuccess: onClose };
  const leave = useLeave(changed);
  return (
    <Dialog title={`第 ${index} 个镜头`} wide onClose={() => leave(onClose)}>
      <div className={cx("shot", p.ratio === "16:9" ? "wide" : "tall")}>
        <figure>
          {picture ? <img src={fileUrl(picture)} alt={`第 ${index} 个镜头的画面`} /> : <div className="ghost">还没画出来</div>}
          <figcaption>
            <button className="icon" disabled={index === 1} onClick={() => leave(() => onTurn(index - 1))} aria-label="上一个镜头">
              <Icon name="back" />
            </button>
            {trim(from)}–{trim(to)} 秒，{shot.shot_size}
            <button className="icon next" disabled={index === board.shots.length} onClick={() => leave(() => onTurn(index + 1))} aria-label="下一个镜头">
              <Icon name="back" />
            </button>
          </figcaption>
        </figure>
        <form className="sheet-form" onSubmit={(e) => (e.preventDefault(), save.mutate(undefined, close))}>
          {FIELDS.map((f) => (
            <label className="field" key={f.key}>
              <span>
                {f.name}
                {f.key === "voiceover" && now.speaker && `（${now.speaker}）`}
              </span>
              <textarea className="text" rows={f.rows} disabled={wait} value={now[f.key]} onChange={(e) => setNow({ ...now, [f.key]: e.target.value })} />
            </label>
          ))}
          {busy(p) ? <p className="hint">正在做，等它停下来就能改</p> : changed && <p className="hint">改了字就先保存。保存后点下面的“满意，接着做”，只重做改过的地方</p>}
          <div className="actions">
            {picture && !changed && (
              <button type="button" className="btn left" disabled={wait} onClick={() => redo.mutate("picture", close)}>
                <Icon name="redo" />
                重画这一格
              </button>
            )}
            {p.clips.length > 0 && !changed && (
              <Sure disabled={wait} ask="要拍几分钟。再点一下就开拍" onYes={() => redo.mutate("video", close)}>
                <Icon name="redo" />
                重拍这个镜头
              </Sure>
            )}
            <button className="btn main" disabled={wait || !changed}>
              保存修改
            </button>
          </div>
        </form>
      </div>
    </Dialog>
  );
}
