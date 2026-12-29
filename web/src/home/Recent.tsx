import { useState } from "react";
import { Link } from "react-router";
import { fileUrl, type ProjectRow } from "../api/client";
import { useProjects } from "../api/hooks";
import { cx, trim } from "../ui/format";

export function Recent() {
  const { data } = useProjects();
  if (!data?.length) return null;
  return (
    <section className="recent">
      <h2>最近的片子</h2>
      <ul>
        {data.map((p) => (
          <Film key={p.id} p={p} />
        ))}
      </ul>
    </section>
  );
}

const SAY: Record<ProjectRow["status"], string> = { queued: "排队中", running: "正在做", needs_confirm: "等你看", done: "", failed: "停下了" };

function Film({ p }: { p: ProjectRow }) {
  const [play, setPlay] = useState(false);
  const done = p.status === "done" && p.cover;
  return (
    <li className={p.ratio === "16:9" ? "wide" : "tall"}>
      <Link to={`/p/${p.id}`} onPointerEnter={() => setPlay(true)} onPointerLeave={() => setPlay(false)}>
        {p.cover && <img src={fileUrl(p.cover, { w: 640 })} alt="" loading="lazy" />}
        {done && play && <video src={fileUrl(p.cover!)} muted loop autoPlay playsInline />}
        <span className={cx("state", p.status)}>{p.status === "done" ? (p.seconds ? `${trim(p.seconds)} 秒` : "做好了") : p.status === "running" ? (p.now ?? SAY.running) : SAY[p.status]}</span>
      </Link>
      <strong>{p.title}</strong>
    </li>
  );
}
