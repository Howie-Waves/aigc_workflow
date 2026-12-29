import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router";
import { api } from "../api/client";
import { useProject } from "../api/hooks";
import { trim } from "../ui/format";
import { Icon } from "../ui/icons";
import { notify } from "../ui/notice";
import { Sure } from "../ui/Sure";
import { Bar } from "./Bar";
import { Canvas } from "./Canvas";
import { lengthOf } from "./flow";
import { ProductDialog } from "./ProductDialog";
import { ShotDialog } from "./ShotDialog";

export type Open = { what: "product" } | { what: "shot"; index: number } | null;

export function ProjectPage() {
  const { pid = "" } = useParams();
  const { data: p, error } = useProject(pid);
  const go = useNavigate();
  const [open, setOpen] = useState<Open>(null);
  if (!p)
    return (
      <main className="lost">
        <h1>{error ? error.message : "正在打开"}</h1>
        {error && (
          <Link className="btn main" to="/">
            回首页
          </Link>
        )}
      </main>
    );
  const length = lengthOf(p);
  const seen = p.kind === "create" || p.steps.some((s) => s.name === "ingest" && s.status === "done"); // 换产品：看过原视频才知道是横是竖
  const hide = () => api.hide(pid).then(() => go("/"), (e: Error) => notify(e.message));
  return (
    <div className="project">
      <header className="top">
        <Link className="icon" to="/" aria-label="回首页">
          <Icon name="back" />
        </Link>
        <h1>{p.title}</h1>
        <p>
          {seen && (p.ratio === "16:9" ? "横屏" : "竖屏")}
          {p.kind === "create" && length && ` · ${trim(length)} 秒`}
        </p>
        <Sure className="icon" label="从列表里拿掉" ask="再点一下，从列表里拿掉" onYes={hide}>
          <Icon name="trash" />
        </Sure>
      </header>
      <Canvas p={p} onOpen={setOpen} />
      <Bar p={p} />
      {open?.what === "product" && p.product && <ProductDialog p={p} card={p.product} onClose={() => setOpen(null)} />}
      {open?.what === "shot" && p.storyboard && <ShotDialog key={open.index} p={p} index={open.index} onTurn={(index) => setOpen({ what: "shot", index })} onClose={() => setOpen(null)} />}
    </div>
  );
}
