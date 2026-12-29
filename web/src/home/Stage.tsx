import { type DragEvent, useRef, useState } from "react";
import type { Options } from "../api/client";
import { cx } from "../ui/format";
import { Icon } from "../ui/icons";
import { type Local, useCutout } from "./uploads";

interface Props {
  kind: "create" | "swap";
  list: Local[];
  options?: Options;
  onAdd: (files: File[], take: Local["kind"][]) => void;
  onDrop: (key: number) => void;
}

/** 影棚：把产品放到台子上。文件拖进来、点一下选，都行。 */
export function Stage({ kind, list, options, onAdd, onDrop }: Props) {
  const [over, setOver] = useState(false);
  const images = list.filter((x) => x.kind === "image");
  const video = list.find((x) => x.kind === "video");
  const swap = kind === "swap";
  const take: Local["kind"][] = swap ? ["image", "video"] : ["image"];
  const drag = (on: boolean) => (e: DragEvent) => (e.preventDefault(), setOver(on));
  return (
    <section
      className={cx("stage", swap && "two", over && "over")}
      aria-label={swap ? "参考视频和产品图" : "产品图"}
      onDragOver={drag(true)}
      onDragLeave={drag(false)}
      onDrop={(e) => (drag(false)(e), onAdd([...e.dataTransfer.files], take))}
    >
      <Studio aside={swap} />
      {swap && (
        <div className="monitor">
          {video ? (
            <>
              <video src={video.src} muted loop autoPlay playsInline />
              <Busy show={!video.asset} />
              <button className="icon off-it" onClick={() => onDrop(video.key)} aria-label="拿掉这条视频">
                <Icon name="close" />
              </button>
            </>
          ) : (
            <Pick accept={options?.video_types} onPick={(f) => onAdd(f, ["video"])} title="放参考视频" hint={`最长 ${options?.source_seconds ?? 60} 秒`} />
          )}
        </div>
      )}
      <div className="plinth">
        {images[0] ? <Prop item={images[0]} /> : <Pick accept={options?.image_types} many onPick={(f) => onAdd(f, ["image"])} title={swap ? "放你的产品图" : "把产品放上来"} hint="点一下选图，或者拖进来" />}
      </div>
      {images.length > 0 && (
        <ul className="thumbs">
          {images.map((x) => (
            <li key={x.key}>
              <img src={x.src} alt={x.name} />
              <button className="icon off-it" onClick={() => onDrop(x.key)} aria-label={`拿掉 ${x.name}`}>
                <Icon name="close" />
              </button>
            </li>
          ))}
          {images.length < (options?.most_images ?? 5) && (
            <li>
              <Pick small accept={options?.image_types} many onPick={(f) => onAdd(f, ["image"])} title="再加一个角度" />
            </li>
          )}
        </ul>
      )}
    </section>
  );
}

function Prop({ item }: { item: Local }) {
  const cut = useCutout(item.src);
  return (
    <div className={cx("prop", cut ? "cutout" : "print")} key={item.key}>
      <img src={item.src} alt="你的产品" />
      <Busy show={!item.asset} />
    </div>
  );
}

const Busy = ({ show }: { show: boolean }) => (show ? <span className="busy">正在上传</span> : null);

export function Pick(props: { accept?: string[]; many?: boolean; small?: boolean; title: string; hint?: string; onPick: (files: File[]) => void }) {
  const input = useRef<HTMLInputElement>(null);
  return (
    <>
      <button className={cx("pick", props.small && "small")} onClick={() => input.current?.click()} aria-label={props.title} title={props.small ? props.title : undefined}>
        <Icon name="plus" />
        {!props.small && <strong>{props.title}</strong>}
        {props.hint && <span>{props.hint}</span>}
      </button>
      <input
        ref={input}
        type="file"
        hidden
        multiple={props.many}
        accept={props.accept?.join(",")}
        onChange={(e) => (props.onPick([...(e.target.files ?? [])]), (e.target.value = ""))}
      />
    </>
  );
}

/** 布景：一张从墙面弯到地面的背景纸，左上一盏柔光箱，中间一个圆台。aside：左边要放视频，圆台让到右边。 */
function Studio({ aside }: { aside: boolean }) {
  return (
    <svg className="studio" viewBox="0 0 600 640" preserveAspectRatio="xMidYMax slice" aria-hidden="true">
      <defs>
        <linearGradient id="wall" x1="0" y1="0" x2="1" y2="1">
          <stop offset="0" stopColor="#fbfbf8" />
          <stop offset="1" stopColor="#cfd0ca" />
        </linearGradient>
        <linearGradient id="ground" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0" stopColor="#e6e6e1" />
          <stop offset="1" stopColor="#c4c5be" />
        </linearGradient>
        <linearGradient id="beam" x1=".2" y1="0" x2=".42" y2="1">
          <stop offset="0" stopColor="#fff" stopOpacity=".95" />
          <stop offset="1" stopColor="#fff" stopOpacity="0" />
        </linearGradient>
        <linearGradient id="side" x1="0" y1="0" x2="1" y2="0">
          <stop offset="0" stopColor="#fdfdfb" />
          <stop offset=".45" stopColor="#e3e3de" />
          <stop offset="1" stopColor="#a5a69f" />
        </linearGradient>
        <linearGradient id="face" x1="0" y1="0" x2="1" y2="1">
          <stop offset="0" stopColor="#fff" />
          <stop offset="1" stopColor="#dcdcd6" />
        </linearGradient>
      </defs>
      <rect width="600" height="640" fill="url(#wall)" />
      <path d="M0 470C160 452 440 452 600 470V640H0z" fill="url(#ground)" />
      <g transform={aside ? "translate(144 0)" : undefined}>
        <path d="M58 92L190 26 560 560 120 600z" fill="url(#beam)" />
        <ellipse cx="392" cy="566" rx="210" ry="30" fill="#8d8e87" opacity=".34" />
        <path d="M150 500v66c0 21 67 38 150 38s150-17 150-38v-66z" fill="url(#side)" />
        <ellipse cx="300" cy="500" rx="150" ry="38" fill="url(#face)" />
      </g>
      <g transform={`translate(${aside ? 144 : 0} 0) rotate(-27 96 40)`}>
        <rect x="14" y="4" width="166" height="62" rx="7" fill="#1b1c1f" />
        <rect x="20" y="42" width="154" height="24" rx="4" fill="#fff" />
      </g>
    </svg>
  );
}
