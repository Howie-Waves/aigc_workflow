import { type ReactNode } from "react";
import { Link } from "react-router";
import { api, fileUrl, type Project } from "../api/client";
import { useChange } from "../api/hooks";
import { about, clock, useNow } from "../ui/format";
import { Icon } from "../ui/icons";

/** 停下来时问用户什么。没列出来的步骤用最后那一句，后端多一道关也不会卡住。 */
const ASK: Record<string, { ask: string; yes: string; again?: string }> = {
  storyboard: { ask: "分镜改好了，再看一眼", yes: "满意，接着做" },
  looks: { ask: "后面每个镜头的产品、人和光线都照着这几张来，像不像？", yes: "像，接着画", again: "重画一套" },
  sheet: { ask: "这些画面行不行？满意就拍成视频，拍一次要几分钟", yes: "满意，开始拍", again: "重画一张" },
  keyframes: { ask: "有的格子要你看一眼。哪格不像，点开它单独重画", yes: "满意，开始拍" },
  proof: { ask: "换成这样行不行？满意就换整条视频", yes: "满意，开始换", again: "全部重画" },
  clips: { ask: "拍好了，看看行不行", yes: "满意，去剪辑", again: "重拍" },
  swap_clips: { ask: "换好了，看看行不行", yes: "满意，去合成", again: "重新换" },
};
const OTHER = { ask: "看看行不行，满意就接着做", yes: "满意，接着做", again: undefined };

/** 底下这一条：现在在做什么，要你做什么。 */
export function Bar({ p }: { p: Project }) {
  const step = p.waiting_for ?? "";
  const yes = useChange(p.id, () => api.confirm(p.id, step));
  const again = useChange(p.id, () => api.redo(p.id, step));
  const resume = useChange(p.id, () => api.resume(p.id));
  const wait = yes.isPending || again.isPending || resume.isPending;

  if (p.status === "queued") return <Line lamp>{p.ahead ? `排队中，前面还有 ${p.ahead} 个` : "马上开始"}</Line>;
  if (p.status === "running") return <Running p={p} />;
  if (p.status === "failed")
    return (
      <Line
        buttons={
          <button className="btn main" disabled={wait} onClick={() => resume.mutate()}>
            接着做
          </button>
        }
      >
        <strong>停下了。</strong>
        {p.error}
      </Line>
    );
  if (p.status === "needs_confirm") {
    if (step === "brief") return <Line>答完上面的题就接着做。带“可以不答”的，空着就由 AI 来定</Line>;
    const said = ASK[step] ?? OTHER;
    return (
      <Line
        buttons={
          <>
            {said.again && (
              <button className="btn" disabled={wait} onClick={() => again.mutate()}>
                <Icon name="redo" />
                {said.again}
              </button>
            )}
            <button className="btn main" disabled={wait} onClick={() => yes.mutate()}>
              {said.yes}
            </button>
          </>
        }
      >
        {said.ask}
      </Line>
    );
  }
  return (
    <Line
      buttons={
        <>
          <Link className="btn" to="/">
            再拍一条
          </Link>
          {p.final && (
            <a className="btn main" href={fileUrl(p.final, { save: p.title })} download>
              <Icon name="down" />
              下载成片
            </a>
          )}
        </>
      }
    >
      {p.storyboard ? "拍好了。想改哪个镜头，点开它就能改字、重画、重拍" : "换好了。哪张画面不满意就重画它，视频会跟着重做"}
    </Line>
  );
}

function Running({ p }: { p: Project }) {
  const now = useNow(true);
  const step = p.steps.find((s) => s.status === "running");
  if (!step) return <Line lamp>正在做</Line>;
  const spent = step.since ? now - step.since : 0;
  return (
    <Line lamp done={Math.min(0.96, spent / step.usual_s)}>
      <strong>{step.title}</strong>
      <span className="time">
        {clock(spent)}，平时{about(step.usual_s)}
      </span>
      {step.doing.length > 0 && <span className="doing">{step.doing.join("、")}</span>}
    </Line>
  );
}

function Line({ children, buttons, lamp, done }: { children: ReactNode; buttons?: ReactNode; lamp?: boolean; done?: number }) {
  return (
    <footer className="bar" aria-live="polite">
      {done !== undefined && <i className="progress" style={{ transform: `scaleX(${done})` }} />}
      <p>
        {lamp && <i className="lamp on" />}
        <span>{children}</span>
      </p>
      {buttons && <div className="actions">{buttons}</div>}
    </footer>
  );
}
