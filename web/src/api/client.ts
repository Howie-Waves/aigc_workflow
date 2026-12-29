/**
 * 跟后端说话的唯一出口。页面里不直接用 fetch，后端的网址、格式变了只改这个文件夹。
 * schema.d.ts 是从后端的 /openapi.json 生成的，不要手改，运行 npm run api 更新。
 */
import createClient from "openapi-fetch";
import { API_BASE } from "../config";
import type { components, paths } from "./schema";

type S = components["schemas"];
export type Project = S["Project"];
export type ProjectRow = S["ProjectRow"];
export type Step = S["Step"];
export type Options = S["Options"];
export type Asset = S["Asset"];
export type Question = S["Question"];
export type Storyboard = S["Storyboard"];
export type Shot = S["Shot"];
export type ProductCard = S["ProductCard"];
export type SourceShot = S["SourceShot"];
export type Still = S["Still"];
export type BriefChange = S["BriefChange"];
export type Role = S["Role"];
/** 用户挑的模型：哪个位置 → 模型的名字。没挑的不带，后端用默认的。 */
export type Picked = Partial<Record<"vision" | "writer" | "image" | "video", string>>;
/** 只带用户选过的，没带的由后端用默认值。 */
export type NewProject = Pick<S["NewProject"], "kind" | "assets" | "source_rights"> & { brief?: BriefChange; models?: Picked };

const http = createClient<paths>({ baseUrl: API_BASE });

export class ApiError extends Error {
  constructor(message: string, readonly status = 0) {
    super(message);
  }
}

/** 成功就给结果，不成功就抛出后端写好的、给用户看的那句话。 */
async function ask<T>(sent: Promise<{ data?: T; error?: unknown; response: Response }>): Promise<T> {
  let got;
  try {
    got = await sent;
  } catch {
    throw new ApiError("连不上后端，看看它开着没有");
  }
  if (got.response.ok) return got.data as T;
  const said = (got.error as { detail?: unknown } | undefined)?.detail;
  const lost = got.response.status >= 500 && !said;
  throw new ApiError(typeof said === "string" ? said : lost ? "连不上后端，看看它开着没有" : "出了点问题，再试一次", got.response.status);
}

function form(name: string, files: File[]) {
  const body = new FormData();
  files.forEach((f) => body.append(name, f));
  return body;
}

/** 文件的网址。w：要一张这么宽的小图，视频会给其中一帧。save：下载时用的文件名。 */
export function fileUrl(url: string, more: { w?: 320 | 640 | 1280; save?: string } = {}) {
  const query = new URLSearchParams();
  if (more.w) query.set("w", String(more.w));
  if (more.save) query.set("save", more.save);
  const tail = query.toString();
  return API_BASE + url + (tail ? (url.includes("?") ? "&" : "?") + tail : "");
}

const at = (pid: string) => ({ params: { path: { pid } } });

export const api = {
  health: () => ask(http.GET("/api/health")),
  options: () => ask(http.GET("/api/options")),
  models: () => ask(http.GET("/api/models")),
  projects: (offset = 0) => ask(http.GET("/api/projects", { params: { query: { limit: 24, offset } } })),
  project: (pid: string) => ask(http.GET("/api/projects/{pid}", at(pid))),

  upload: (files: File[]) => ask(http.POST("/api/assets", { body: { files: [] }, bodySerializer: () => form("files", files) })),
  readScript: (file: File) => ask(http.POST("/api/scripts", { body: { file: "" }, bodySerializer: () => form("file", [file]) })),
  create: (body: NewProject) => ask(http.POST("/api/projects", { body: body as S["NewProject"] })),

  confirm: (pid: string, step: string) => ask(http.POST("/api/projects/{pid}/steps/{step}/confirm", { params: { path: { pid, step } } })),
  redo: (pid: string, step: string) => ask(http.POST("/api/projects/{pid}/steps/{step}/redo", { params: { path: { pid, step } } })),
  redoShot: (pid: string, index: number, what: "picture" | "video") =>
    ask(http.POST("/api/projects/{pid}/shots/{index}/redo", { params: { path: { pid, index } }, body: { what } })),
  resume: (pid: string) => ask(http.POST("/api/projects/{pid}/resume", at(pid))),
  hide: (pid: string) => ask(http.DELETE("/api/projects/{pid}", at(pid))),

  saveBrief: (pid: string, body: BriefChange) => ask(http.PUT("/api/projects/{pid}/brief", { ...at(pid), body })),
  saveProduct: (pid: string, body: ProductCard) => ask(http.PUT("/api/projects/{pid}/product", { ...at(pid), body })),
  saveStoryboard: (pid: string, body: Storyboard) => ask(http.PUT("/api/projects/{pid}/storyboard", { ...at(pid), body })),
  saveAnalysis: (pid: string, body: S["Analysis"]) => ask(http.PUT("/api/projects/{pid}/analysis", { ...at(pid), body })),
  moreIdeas: (pid: string) => ask(http.POST("/api/projects/{pid}/suggestions", at(pid))),
};
