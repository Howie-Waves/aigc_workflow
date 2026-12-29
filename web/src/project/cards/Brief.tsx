import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { api, type Project, type Question } from "../../api/client";
import { useChange } from "../../api/hooks";
import { cx, trim } from "../../ui/format";
import { Dialog } from "../../ui/Dialog";
import { Icon } from "../../ui/icons";
import type { CardProps } from "../Canvas";
import { Notes } from "../Canvas";
import { busy, lengthOf } from "../flow";

const MODES = { auto: "AI 来想", guided: "按你的回答", script: "照你的脚本", raw: "照你的提示词" };

export function Brief({ p, card }: CardProps) {
  const [open, setOpen] = useState(false);
  if (p.questions) return <Questions key={p.questions.map((q) => q.options.join()).join()} p={p} questions={p.questions} />;
  const { brief } = p;
  const text = brief.mode === "script" ? brief.script : brief.mode === "raw" ? brief.raw_prompt : null;
  const length = lengthOf(p);
  const talks = brief.speak ?? brief.mode === "script";
  return (
    <>
      <ul className="tags">
        <li>{MODES[brief.mode]}</li>
        <li>{length ? `${trim(length)} 秒` : "多长看脚本"}</li>
        {p.storyboard && <li>{p.storyboard.shots.length} 个镜头</li>}
        {brief.resolution && <li>{brief.resolution.toUpperCase()}</li>}
        <li>{talks ? brief.voice || "念出来" : "没有旁白"}</li>
      </ul>
      {Object.keys(p.models).length > 0 && (
        <p className="hint">
          {Object.entries(p.models)
            .map(([work, name]) => `${work}用 ${name}`)
            .join("，")}
        </p>
      )}
      {Object.values(brief.answers).length > 0 && <p className="clip3">{Object.values(brief.answers).join("；")}</p>}
      {text && (
        <>
          <p className="quote">{text}</p>
          <button className="btn small" disabled={busy(p)} onClick={() => setOpen(true)}>
            <Icon name="edit" />
            {brief.mode === "script" ? "看全部，改脚本" : "看全部，改提示词"}
          </button>
        </>
      )}
      <Notes card={card} />
      {open && text && <Rewrite p={p} text={text} onClose={() => setOpen(false)} />}
    </>
  );
}

function Rewrite({ p, text, onClose }: { p: Project; text: string; onClose: () => void }) {
  const [now, setNow] = useState(text);
  const script = p.brief.mode === "script";
  const save = useChange(p.id, () => api.saveBrief(p.id, script ? { script: now } : { raw_prompt: now }));
  return (
    <Dialog title={script ? "脚本" : "提示词"} onClose={onClose}>
      <textarea className="text" rows={16} value={now} onChange={(e) => setNow(e.target.value)} aria-label={script ? "脚本" : "提示词"} />
      <div className="actions">
        <p className="hint left">改了以后，分镜和后面的都会重做</p>
        <button className="btn main" disabled={now === text || !now.trim() || save.isPending} onClick={() => save.mutate(undefined, { onSuccess: onClose })}>
          改好了，重新做
        </button>
      </div>
    </Dialog>
  );
}

function Questions({ p, questions }: { p: Project; questions: Question[] }) {
  const [answers, setAnswers] = useState<Record<string, string>>({});
  const answer = (id: string, change: (old?: string) => string) => setAnswers((all) => ({ ...all, [id]: change(all[id]) }));
  const store = useQueryClient();
  const send = useChange(p.id, () => api.saveBrief(p.id, { answers: Object.fromEntries(Object.entries(answers).filter(([, v]) => v.trim())) }));
  const more = useMutation({
    mutationFn: () => api.moreIdeas(p.id),
    onSuccess: (next) => store.setQueryData(["project", p.id], { ...p, questions: next }),
  });
  const missing = questions.find((q) => q.required && !answers[q.id]?.trim());
  return (
    <form className="questions" onSubmit={(e) => (e.preventDefault(), send.mutate())}>
      {questions.map((q) => (
        <fieldset key={q.id}>
          <legend>
            {q.ask}
            {!q.required && <small>可以不答</small>}
          </legend>
          {q.options.length > 0 && (
            <div className="options">
              {q.options.map((x) => (
                <button key={x} type="button" className={cx(answers[q.id] === x && "on")} aria-pressed={answers[q.id] === x} onClick={() => answer(q.id, (old) => (old === x ? "" : x))}>
                  {x}
                </button>
              ))}
            </div>
          )}
          {(q.type === "text" || q.allow_custom) && (
            <input
              type="text"
              value={q.options.includes(answers[q.id]) ? "" : (answers[q.id] ?? "")}
              onChange={(e) => answer(q.id, () => e.target.value)}
              placeholder={q.hint ?? (q.options.length ? "都不是，自己写" : "写在这里")}
              aria-label={`${q.ask}，自己写`}
            />
          )}
        </fieldset>
      ))}
      <div className="actions">
        <button type="button" className="btn left" disabled={more.isPending} onClick={() => more.mutate()}>
          <Icon name="redo" />
          {more.isPending ? "正在想" : "换一批选项"}
        </button>
        <button className="btn main" disabled={!!missing || send.isPending} title={missing && `还差：${missing.ask}`}>
          就按这个来
        </button>
      </div>
    </form>
  );
}
