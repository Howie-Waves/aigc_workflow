# 网页（前端）

这个文件夹只管样子和操作，可以整个推倒重做，后端不用动。前后端只靠一份约定说话：后端的 `/openapi.json`。

## 开起来

平时双击上一层的 `启动.command` 就行。改网页的时候，先把后端开着，再敲：

```bash
npm --prefix web run dev
```

打开 <http://127.0.0.1:5173>，改了文件，网页马上跟着变。5173 被 `启动.command` 占着的话，它会自动换一个，看终端里写的地址。

其他命令：

| 命令 | 作用 |
| --- | --- |
| `npm --prefix web run build` | 检查类型，打包到 `web/dist` |
| `npm --prefix web run api` | 后端的约定变了，重新生成 `src/api/schema.d.ts` |

用的是 Vite、React、TypeScript、React Router、TanStack Query。

## 哪里是什么

| 位置 | 是什么 | 大改时 |
| --- | --- | --- |
| `src/api/` | 跟后端说话的唯一出口：地址、类型、错误提示、问进度 | 留着，换框架也能抄走 |
| `src/config.ts` | 产品名字、后端地址 | 留着 |
| `src/styles/base.css` | 颜色、字、圆角、按钮，全站都从这里拿 | 换样子先改这里 |
| `src/home/` | 首页：放素材、选怎么拍、最近的片子 | 随便改 |
| `src/project/` | 一个项目：画布、卡片、底部那一条 | 随便改 |
| `src/project/flow.ts` | 后端的步骤归到哪张卡片 | 加了新步骤，不改也能显示 |
| `src/ui/` | 弹窗、提示、分段按钮这些小零件 | 随便改 |

## 几条规矩

1. 页面里不直接用 `fetch`，都走 `src/api/client.ts`。
2. 能选什么、文件最大多大、有哪些声音，都从 `/api/options` 拿，不写死。
3. 出错时把后端给的 `detail` 原样显示。它已经是给用户看的话。
4. 网页里不出现模型的内部名字、服务器地址和密钥。后端也不会给。
5. 改动的接口都会还回项目最新的样子，直接用它，不用再问一遍。

## 一个项目怎么走

`POST /api/assets` 传文件，`POST /api/projects` 新建，然后每 2 秒问一次 `GET /api/projects/{id}`，看 `status`：

| `status` | 意思 | 网页要做什么 |
| --- | --- | --- |
| `queued` | 在排队 | 显示前面还有几个（`ahead`） |
| `running` | 正在做 | 显示做到哪一步 |
| `needs_confirm` | 停下来等用户 | 看 `waiting_for` 是哪一步，给他看，满意就 `POST …/steps/{step}/confirm` |
| `failed` | 停下了 | 显示 `error`，给一个“接着做”，`POST …/resume` |
| `done` | 做好了 | 成片在 `final` |

全部接口和格式，后端开着的时候看 <http://127.0.0.1:8000/docs>。

## 放到别的网址

网页和后端不在同一个网址时：在 `web/.env` 里填 `VITE_API_BASE`（照 `.env.example`），再把网页的网址写进后端 `config/app.yaml` 的 `web.origins`。

现在没有登录，不要直接放到公网上。
