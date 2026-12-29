import { useMutation } from "@tanstack/react-query";
import { type ReactNode, useState } from "react";
import { useNavigate } from "react-router";
import { api, type NewProject, type Options, type Picked, type Role } from "../api/client";
import { useModels, useOptions } from "../api/hooks";
import { cx, useStored } from "../ui/format";
import { Icon } from "../ui/icons";
import { notify } from "../ui/notice";
import { Segmented } from "../ui/Segmented";
import { Stage } from "./Stage";
import { useUploads } from "./uploads";

type Kind = "create" | "swap";
type Mode = "auto" | "guided" | "script" | "raw";
type Rights = "own" | "others";

const MODES: { value: Mode; show: string; about: string }[] = [
  { value: "auto", show: "AI 来想", about: "有产品图就行。它会先认清你的产品，再写分镜、画画面、拍成片。" },
  { value: "guided", show: "问我几个问题", about: "先看产品，再给你几道选择题：想让人记住什么、卖给谁、怎么开头。" },
  { value: "script", show: "我有脚本", about: "照你写的拍，台词一个字不改。口播稿、分镜表都行。" },
  { value: "raw", show: "我有提示词", about: "原样交给模型，适合已经写惯提示词的人。" },
];

const SAMPLE = `清晨的第一束光，落在瓶身上。
我每天出门前，都会用它。
送自己，也送给在意的人。

也可以写细一点：
镜头 1｜特写｜晨光里，香水放在窗边｜3 秒
旁白：清晨的第一束光，落在瓶身上。
花字：新品立减 50 元`;

const LENGTHS = [5, 10, 15, 30];

export function Composer() {
  const { data: options } = useOptions();
  const { data: roles } = useModels();
  const go = useNavigate();
  const [kind, setKind] = useState<Kind>("create");
  const { list, add, drop } = useUploads(options);

  const [mode, setMode] = useStored<Mode>("mode", "auto");
  const [script, setScript] = useStored("script", "");
  const [prompt, setPrompt] = useStored("prompt", "");
  const [target, setTarget] = useState<"storyboard" | "video">("storyboard");
  const [look, setLook] = useStored<{ ratio?: "16:9" | "9:16"; seconds?: number; resolution?: string; review?: boolean; voice?: string; subtitles: boolean; person?: boolean; models?: Picked }>("look", { subtitles: true });
  const [rights, setRights] = useState<Rights>();

  const ratio = look.ratio ?? options?.ratio ?? "16:9";
  const seconds = look.seconds ?? options?.seconds.default ?? 15;
  const sizes = options?.resolutions ?? [];
  const resolution = sizes.find((x) => x === look.resolution) ?? options?.resolution; // 以前选过、现在没有了的那档，不算数
  const review = look.review ?? options?.review ?? false;
  const voice = look.voice ?? (mode === "script" ? (options?.voices[0] ?? "") : ""); // 自己带脚本的，默认念出来
  const straight = mode === "raw" && target === "video";
  const works = (Object.entries(roles ?? {}) as [keyof Picked, Role][]).filter(([, r]) => r.pick);
  const models: Picked = Object.fromEntries(works.map(([k]) => [k, look.models?.[k]] as const).filter(([k, name]) => name && open(roles![k], kind).includes(name))); // 以前挑过、现在用不了的，不算数

  const start = useMutation({
    mutationFn: (body: NewProject) => api.create(body),
    onSuccess: (p) => go(`/p/${p.id}`),
  });

  function submit() {
    const images = list.filter((x) => x.kind === "image");
    const video = list.find((x) => x.kind === "video");
    const used = kind === "swap" && video ? [video, ...images] : images;
    if (kind === "swap" && !video) return notify("先放一条参考视频");
    if (!images.length) return notify("先放一张产品图");
    if (used.some((x) => !x.asset)) return notify("文件还在上传，稍等一下");
    if (kind === "swap" && !rights) return notify("先说一下这条视频是谁的");
    if (kind === "create" && mode === "script" && !script.trim()) return notify("把脚本贴进来，或者上传一个文件");
    if (kind === "create" && mode === "raw" && !prompt.trim()) return notify("把提示词贴进来");
    const assets = used.map((x) => x.asset!.id);
    if (kind === "swap") return start.mutate({ kind, assets, models, source_rights: rights, brief: { resolution, review } });
    start.mutate({
      kind,
      assets,
      models,
      brief: {
        mode,
        ratio,
        ...((mode === "auto" || mode === "guided") && { person: look.person }),
        resolution,
        review,
        speak: !!voice,
        ...(voice && { voice }),
        subtitles: look.subtitles,
        ...(mode === "script" ? { script } : { duration_s: seconds }),
        ...(mode === "raw" && { raw_prompt: prompt, raw_target: target }),
      },
    });
  }

  return (
    <section className="composer">
      <Stage kind={kind} list={list} options={options} onAdd={add} onDrop={drop} />
      <form className="form" onSubmit={(e) => (e.preventDefault(), submit())}>
        <Segmented
          name="kind"
          label="做什么"
          value={kind}
          onPick={setKind}
          items={[
            { value: "create", show: "拍一条新的" },
            { value: "swap", show: "换掉视频里的产品" },
          ]}
        />
        <h1>{kind === "create" ? "给一张产品图，拍一条带货片" : "视频照旧，产品换成你的"}</h1>

        {kind === "swap" ? (
          <Whose value={rights} onPick={setRights} />
        ) : (
          <>
            <div className="modes" role="radiogroup" aria-label="片子怎么来">
              {MODES.map((m) => (
                <label key={m.value} className={cx(m.value === mode && "on")}>
                  <input type="radio" name="mode" checked={m.value === mode} onChange={() => setMode(m.value)} />
                  {m.show}
                </label>
              ))}
            </div>
            <p className="about">{MODES.find((m) => m.value === mode)!.about}</p>
            {mode === "script" && <Script value={script} onChange={setScript} options={options} />}
            {mode === "raw" && (
              <>
                <textarea className="text" rows={7} value={prompt} onChange={(e) => setPrompt(e.target.value)} placeholder="把提示词贴在这里" aria-label="提示词" />
                <Segmented
                  name="target"
                  label="提示词用来做什么"
                  value={target}
                  onPick={setTarget}
                  items={[
                    { value: "storyboard", show: "先写成分镜再拍" },
                    { value: "video", show: "直接拍成视频" },
                  ]}
                />
              </>
            )}
          </>
        )}
        <dl className="settings">
          {kind === "create" && (
            <>
              <Row name="比例">
                <Segmented
                  name="ratio"
                  label="比例"
                  value={ratio}
                  onPick={(v) => setLook({ ...look, ratio: v })}
                  items={(options?.ratios ?? ["16:9", "9:16"]).map((v) => ({ value: v, show: <Shape ratio={v} /> }))}
                />
              </Row>
              <Row name="时长">
                {mode === "script" ? (
                  <p className="hint">跟着脚本走，保证每句话念得完</p>
                ) : (
                  <Segmented
                    name="seconds"
                    label="时长"
                    value={seconds}
                    onPick={(v) => setLook({ ...look, seconds: v })}
                    items={LENGTHS.filter((n) => !options || (n >= options.seconds.min && n <= options.seconds.max)).map((n) => ({ value: n, show: `${n} 秒` }))}
                  />
                )}
              </Row>
              {(mode === "auto" || mode === "guided") && (
                <Row name="人物">
                  <Segmented
                    name="person"
                    label="要不要人物出镜"
                    value={look.person === undefined ? "auto" : look.person ? "yes" : "no"}
                    onPick={(v) => setLook({ ...look, person: v === "auto" ? undefined : v === "yes" })}
                    items={[
                      { value: "auto", show: "AI 来定" },
                      { value: "yes", show: "要出镜" },
                      { value: "no", show: "不露脸" },
                    ]}
                  />
                </Row>
              )}
              {!straight && (
                <Row name="声音">
                  <select value={voice} onChange={(e) => setLook({ ...look, voice: e.target.value })} aria-label="旁白的声音">
                    <option value="">{mode === "script" ? "不念出来" : "不要旁白"}</option>
                    {options?.voices.map((v) => (
                      <option key={v}>{v}</option>
                    ))}
                  </select>
                  {(voice || mode === "script") && (
                    <label className="tick">
                      <input type="checkbox" checked={look.subtitles} onChange={(e) => setLook({ ...look, subtitles: e.target.checked })} />
                      打上字幕
                    </label>
                  )}
                </Row>
              )}
            </>
          )}
          {sizes.length > 1 && (
            <Row name="清晰度">
              <Segmented
                name="resolution"
                label="清晰度"
                value={resolution ?? ""}
                onPick={(v) => setLook({ ...look, resolution: v })}
                items={sizes.map((v) => ({ value: v, show: v.toUpperCase() }))}
              />
            </Row>
          )}
          {works.length > 0 && (
            <Row name="模型">
              {works.map(([k, r]) => (
                <label key={k} className="model">
                  {WORK[k]}
                  <select value={models[k] ?? ""} onChange={(e) => setLook({ ...look, models: { ...look.models, [k]: e.target.value || undefined } })}>
                    <option value="">{r.default ?? "还没有能用的"}</option>
                    {r.models
                      .filter((m) => m.title !== r.default)
                      .map((m) => (
                        <option key={m.title} value={m.title} disabled={!open(r, kind).includes(m.title)}>
                          {m.title}
                          {!m.usable ? "（还没开通）" : !open(r, kind).includes(m.title) && "（不能换产品）"}
                        </option>
                      ))}
                  </select>
                </label>
              ))}
            </Row>
          )}
          <Row name="过程">
            <Segmented
              name="review"
              label="过程"
              value={review ? "review" : "straight"}
              onPick={(v) => setLook({ ...look, review: v === "review" })}
              items={[
                { value: "straight", show: "一键完成" },
                { value: "review", show: "逐步确认" },
              ]}
            />
          </Row>
        </dl>

        <div className="go">
          <button className="btn main big" disabled={start.isPending}>
            <span className="lamp" />
            {start.isPending ? "正在开机" : "开拍"}
          </button>
          <p>{review ? "画面和视频做好时会停下，等你点头再往下做" : kind === "create" && mode === "guided" ? "先答几个问题，之后一路做到成片" : "中间不停，做好直接看成片"}</p>
        </div>
      </form>
    </section>
  );
}

const WORK: Record<keyof Picked, string> = { vision: "认产品", writer: "写分镜", image: "画图", video: "拍视频" };

/** 现在能挑的模型。 */
const open = (role: Role, kind: Kind) => role.models.filter((m) => m.usable && (kind === "create" || m.can_swap !== false)).map((m) => m.title);

const Row = ({ name, children }: { name: string; children: ReactNode }) => (
  <div>
    <dt>{name}</dt>
    <dd>{children}</dd>
  </div>
);

const Shape = ({ ratio }: { ratio: string }) => (
  <>
    <i className={cx("shape", ratio === "16:9" ? "wide" : "tall")} />
    {ratio}
  </>
);

function Whose({ value, onPick }: { value?: Rights; onPick: (v: Rights) => void }) {
  const items: { value: Rights; title: string; text: string }[] = [
    { value: "own", title: "视频是我的，或者有授权", text: "只换产品。人、动作、背景和声音都不动。" },
    { value: "others", title: "视频是别人的", text: "不动他的画面，只学镜头顺序和节奏，用你的产品重新拍一条。" },
  ];
  return (
    <div className="whose" role="radiogroup" aria-label="这条视频是谁的">
      {items.map((x) => (
        <label key={x.value} className={cx(x.value === value && "on")}>
          <input type="radio" name="rights" checked={x.value === value} onChange={() => onPick(x.value)} />
          <strong>{x.title}</strong>
          <span>{x.text}</span>
        </label>
      ))}
    </div>
  );
}

function Script({ value, onChange, options }: { value: string; onChange: (v: string) => void; options?: Options }) {
  const read = useMutation({
    mutationFn: api.readScript,
    onSuccess: (got) => (onChange(got.text), notify(`“${got.name}”读进来了，可以直接在框里改`)),
  });
  const most = options?.script_chars ?? 2400;
  return (
    <div className={cx("script", value.length > most && "over")}>
      <textarea className="text" rows={9} value={value} onChange={(e) => onChange(e.target.value)} placeholder={SAMPLE} aria-label="脚本" />
      <div>
        <label className="btn small">
          <Icon name="file" />
          {read.isPending ? "正在读" : "上传脚本文件"}
          <input type="file" hidden accept={options?.script_types.join(",")} onChange={(e) => (e.target.files?.[0] && read.mutate(e.target.files[0]), (e.target.value = ""))} />
        </label>
        <span>Word、Excel、PDF、文本都行</span>
        <output>
          {value.length} / {most}
        </output>
      </div>
    </div>
  );
}
