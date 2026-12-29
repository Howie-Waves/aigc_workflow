import { useCallback, useEffect, useRef, useState } from "react";
import { type Asset, type Options, api } from "../api/client";
import { notify } from "../ui/notice";

/** 用户放上来的一个文件。先在本机显示出来，同时在后台上传，点“开拍”时就不用等。 */
export interface Local {
  key: number;
  name: string;
  kind: "image" | "video";
  src: string;
  asset?: Asset;
}
let count = 0;

const kindOf = (f: File, o: Options): Local["kind"] | null => {
  const end = "." + (f.name.split(".").pop() ?? "").toLowerCase();
  return o.image_types.includes(end) ? "image" : o.video_types.includes(end) ? "video" : null;
};

export function useUploads(options: Options | undefined) {
  const [list, set] = useState<Local[]>([]);
  const kept = useRef<Local[]>([]);
  kept.current = list;
  useEffect(() => () => kept.current.forEach((x) => URL.revokeObjectURL(x.src)), []);

  const drop = useCallback((key: number) => {
    set((old) => old.filter((x) => x.key !== key || (URL.revokeObjectURL(x.src), false)));
  }, []);

  const add = useCallback(
    (files: File[], take: Local["kind"][]) => {
      if (!options) return notify("连不上后端，先把它打开");
      for (const f of files) {
        const kind = kindOf(f, options);
        const most = kind === "video" ? options.video_mb : options.image_mb;
        if (!kind || !take.includes(kind)) {
          const can = take.flatMap((k) => (k === "image" ? options.image_types : options.video_types));
          notify(`“${f.name}”用不了，这里只收 ${can.map((x) => x.slice(1)).join("、")}`);
          continue;
        }
        if (f.size > most * 1024 * 1024) {
          notify(`“${f.name}”太大了，最大 ${most} MB`);
          continue;
        }
        if (kind === "image" && kept.current.filter((x) => x.kind === "image").length >= options.most_images) {
          notify(`产品图最多 ${options.most_images} 张`);
          continue;
        }
        const one: Local = { key: ++count, name: f.name, kind, src: URL.createObjectURL(f) };
        kept.current = [...kept.current.filter((x) => kind !== "video" || x.kind !== "video"), one]; // 参考视频只要一条，新的换掉旧的
        set(kept.current);
        api.upload([f]).then(
          ([asset]) => set((old) => old.map((x) => (x.key === one.key ? { ...x, asset } : x))),
          (e: Error) => (notify(`“${f.name}”没传上去：${e.message}`), drop(one.key)),
        );
      }
    },
    [options, drop],
  );
  return { list, add, drop };
}

/** 白底或透明底的产品图能直接“站”到台子上；带背景的当成一张照片摆上去。看四个角就知道。 */
export function useCutout(src: string | undefined) {
  const [cut, set] = useState(false);
  useEffect(() => {
    if (!src) return;
    let live = true;
    const img = new Image();
    img.onload = () => {
      const c = document.createElement("canvas");
      c.width = c.height = 24;
      const pen = c.getContext("2d", { willReadFrequently: true })!;
      pen.drawImage(img, 0, 0, 24, 24);
      const corners = [[0, 0], [23, 0], [0, 23], [23, 23]].map(([x, y]) => pen.getImageData(x, y, 1, 1).data);
      if (live) set(corners.every(([r, g, b, a]) => a < 20 || Math.min(r, g, b) > 232));
    };
    img.src = src;
    return () => void (live = false);
  }, [src]);
  return cut;
}
