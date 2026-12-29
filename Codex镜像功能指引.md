# Codex 镜像功能指引（Zealman ComfyUI v9.49）

> 面向 **Codex / Cursor Agent** 连接本镜像后的快速导航：先定位能力 → 再选工作流 / API → 再按约定修改与验证。  
> **API 制作与并发调用是本指引重点，见 §9。** 本指引不列具体工作流和 API 名称：画布在 ComfyUI 左侧工作流浏览器按分类查看，API 用 `GET /api/workflow/list` 查看。  
> **仅使用镜像内用户可见路径**（`/root/zealman-app`、`/root/ComfyUI` 等），勿依赖或写入用户不可见的开发目录。

---

## 0. 30 秒决策树

| 用户意图 | 优先入口 | 工作流目录 / 页面 |
|----------|----------|-------------------|
| 文生图 / 写真 / 三视图 / 改图 / 换脸 / 分镜图 | ComfyUI 工作流 | `A图像类/` |
| **视频生成 / 短剧成片** | ComfyUI 工作流 | `U视频-H3专项/`；见 §4 |
| 其他视频：图生视频 / 动作迁移 / 人物替换 / 对口型 / 数字人 | ComfyUI 工作流 | `B视频类/` |
| 声音克隆 / TTS / 配乐 | ComfyUI 工作流 | `N声音类/` |
| 放大 / 去水印 / 去字幕 / 修复 | ComfyUI 工作流 | `M超分类/` |
| 补帧 / 反推 / API 联调工具 | ComfyUI 工作流 | `Z功能类/` |
| 封装 HTTP API / 单机调用 | 面板「API 生成」 | `/root/zealman-app/workflows/API-*.json`；见 §9.2–§9.3 |
| 多机并发生成 / 批量调度 | 面板「并发生成」 | `concurrent-generate`；接口见 §9.5 |
| 改工作流实现功能 | ComfyUI 工作流目录 | 见 §10 |

**默认服务**：面板 `6008`，ComfyUI `6006`（非 8188）。外网：`u…:8443`→面板，`a…:8443`→ComfyUI。

---

## 1. 环境与路径（用户可见）

| 用途 | 路径 |
|------|------|
| 管理面板 / 服务 | `/root/zealman-app/` |
| ComfyUI | `/root/ComfyUI/` |
| 预制工作流（UI JSON） | `/root/ComfyUI/user/default/workflows/` |
| API 工作流（`_api_config`） | `/root/zealman-app/workflows/` |
| 插件目录 | `/root/ComfyUI/custom_nodes/` |
| 输出 | `/root/ComfyUI/output/` |
| 并发输入资产 | `/root/并发/` |
| 模型 | ComfyUI `models/`。`modellink/` 与 `user_models.json` 已废弃 |
| 面板配置 | `/root/zealman-app/config.json` |

```bash
# 健康检查
curl -s http://localhost:6008/api/health
curl -s http://localhost:6008/api/comfy/status
curl -s http://localhost:6008/api/comfy/external-url
```

服务启停（生产）：

```bash
cd /root/zealman-app && bash start-services.sh
```

---

## 2. 怎么找到合适的工作流

画布按用途分在 6 个目录里，文件名以「编号-用途」开头，编号前缀相同的是同一系列：

| 目录 | 内容 |
|------|------|
| `A图像类/` | 文生图、写真、角色三视图、二次元、文字排版、图像编辑、换装换脸、分镜图 |
| `B视频类/` | 非 H3 的视频：图生视频、首尾帧、动作迁移、人物替换、对口型、数字人 |
| `U视频-H3专项/` | MiniMax H3 视频：文生、图生、多参考、二采放大、长视频、提示词生成 |
| `N声音类/` | 声音克隆、TTS、音乐歌曲、音效 |
| `M超分类/` | 图像 / 视频放大、去水印、去字幕、修复 |
| `Z功能类/` | 补帧、提示词反推、API 节点示例、清缓存等工具 |

挑流的做法：

1. 按用户意图选目录，读文件名里的用途说明。
2. 同一系列有多版时，优先版本号最高或标了「优化版」「V2」等的那份。
3. 打开画布看顶部横幅和备注节点，确认输入、显存要求与推荐参数。
4. 需要对外调用时，先在 `GET /api/workflow/list` 里找有没有已封装的 API；没有再按 §9.2 自己封装。

---

## 3. 图像类要点

- 写实、写真、角色设定优先用双采 / 三采的流；要快再换单采。
- 改图、换装、换脸用编辑类流，参考图越清晰结果越稳。
- 角色多视图、做剧多视图适合先出角色设定，再进视频流。

---

## 4. 视频（MiniMax H3）

新视频成片默认走 `U视频-H3专项/`。其他视频需求在 `B视频类/`。

联合出画面 + 音频；分辨率按兆像素 × 画幅对齐到 **32 倍数**（如 0.7MP / 16:9 ≈ 1152×640）；时长按 **24fps、`17k+5` 帧网格**向上取整，输入秒数只是请求值。连续重跑前后清显存：`POST /api/comfy/proxy/free`。并发多机用 `plugin_series: ["U"]` 或 `plugin_profile: "minimax-h3"`。

**参考位：示例连线 ≠ 上限**

所有 H3 示例工作流都可以在画布上手动加参考图 / 参考视频 / 参考音频。预制连线只是示意功能（有的只接 1 图、2 图、5 图），**不代表最大参考数量**。模型侧上限是 **9 图 + 3 视频 + 3 音频**。空位用空白占位即可，远程 API 没传的槽也会自动填空白。

**通常不要加视频参考。** 接参考视频很容易 OOM，建议只用图 + 可选音频。

**OOM 常见原因（按出现频率）**

| 原因 | 怎么避 |
|------|--------|
| 参考图像素过大 | 先缩小再喂；大图是最常见的爆显存来源 |
| 显卡低于 5090、显存不够 | 换更小量化 / 加速档，或减参考张数、降分辨率与秒数 |
| 模型档大于当前卡的临界值 | 按该机显存选 pruned INT8 / 更低档，不要上超出临界的底模 |
| 双采流一采过大 | 一采兆像素通常建议 **0.4**；二采再提清 |
| 单采分辨率过大 | 单采不要拉满兆像素表；建议不超过约 1MP |
| 单次时长超过 H3 上限 | **单次生成不要超过 15 秒**（请求秒数仍会按帧网格向上取整） |

**按意图选流**（在 `U视频-H3专项/` 里按文件名找对应用途）

| 意图 | 找什么样的流 |
|------|--------------|
| 先写提示词 | 只输出文本的提示词流，结果再贴进多参考流 |
| 文生、不要参考图 | 文生视频流，有加速版和基础版 |
| 单图 / 首尾帧 | 图生视频、首尾帧流；要音画同步选带音频的版本 |
| 多图角色 / 服装 / 场景 | 多参考流 |
| 要快 | 极速、加速、单采流 |
| 二采提清 | 双采、二采放大流 |
| 高动态 / 武戏 / 文戏 | 标了武戏、文戏、高动态的流 |
| 双卡 | 标了双卡的流，单卡不要开 |
| 长视频 / 接续 | 长视频、无缝衔接流 |
| 数字人 / 换装 / 替换 / 图像编辑 | 标了带货、换装、动作替换、Remake、图像编辑的流 |
| HTTP / 并发 | §9 已封装的 API，`workflow_id` 必须带 `API-` |

远程调多参考流时，没传的 `ref_image` / `ref_video` / `ref_audio` 会自动填空白占位；封装 API 的接线条数同样只是示意，需要更多参考就在画布加加载节点（仍不超过 9+3+3）。缺 OpenVDN 时节点报 `OpenVDN/vdn-minimax-h3` 找不到，下载地址由用户自行取，不要在本机代下模型。

---

## 5. 影视 / 短剧流水线

成片优先走 H3（§4）。顺序一般是：角色 / 场景图（`A图像类/` 的短剧文生图、三视图、多视图流）→ 提示词流 → H3 多参考成片 → 配音或对口型（`N声音类/`、`B视频类/`）→ 二采提清或放大（`U视频-H3专项/`、`M超分类/`）。改流时复制新文件名，不要覆盖用户已调好的 JSON。

---

## 6. 动作迁移 / 人物替换 / 数字人

都在 `B视频类/`：

- 动作迁移、人物替换：Wan Animate、SCAIL 系列；有循环长视频和多参考版本。
- 对口型、数字人：InfiniteTalk、LTX 口播系列；有单人 / 双人、图 / 视频驱动、长视频版本。

---

## 7. 音频

在 `N声音类/`：多人 / 单人声音克隆、TTS 音色工坊、音乐与歌曲、翻唱、音效。

---

## 8. 放大 / 去水印 / 工具

- `M超分类/`：图像超分、视频修复放大、去水印、去字幕。视频超分优先选高速超分流，再按显存挑档。
- `Z功能类/`：补帧、提示词反推、API 节点示例、清缓存。

---

## 9. API 制作与并发调用（重点）

面板对外有两套 HTTP：**工作流 API**（单机跑一条已保存流）和 **并发接口**（把本机 + 多台 AutoDL 镜像机当成算力池批跑）。可复制示例也在面板「接口说明」（pageId `api-docs`）。

### 9.1 两层「API」不要混

| 含义 | 位置 | 何时用 |
|------|------|--------|
| **面板 WorkflowToAPI** | `/root/zealman-app/workflows/API-*.json`，内含 `_api_config` | 封装 HTTP、并发生成的 `workflow_id` |
| **ComfyUI UI 工作流** | `/root/ComfyUI/user/default/workflows/<分类>/` | 画布调试；**不能直接导入「API 生成」** |
| **节点示例** | `Z功能类/` 里的 API 节点示例 | 插件节点演示，不是 HTTP 封装 |

调用时 `workflow_id` = `/root/zealman-app/workflows/` 里的文件名去掉 `.json`，**必须带 `API-` 前缀**，形如 `API-<编号>-<用途>`。只写 `<编号>-<用途>` 无法匹配。

```bash
# 列出当前已封装 API（id 即 workflow_id）
curl -s http://localhost:6008/api/workflow/list | python3 -c "import sys,json; d=json.load(sys.stdin); print('\n'.join(w['id'] for w in d.get('workflows',[])))"
```

### 9.2 制作一条 API（从画布到可调用）

必须先在 ComfyUI 里跑通，再导出 **API 格式** JSON。普通「保存」的 UI JSON（含 `nodes` 数组 / 画布坐标）导入会失败。

```
1. ComfyUI 打开/复制工作流，改到能成功出图或出视频
2. 菜单「保存（API 格式）」导出 JSON（节点是 {"123":{"inputs":{...},"class_type":"..."}}）
3. 面板 →「API 生成」(pageId workflow-to-api) →「导入工作流」选该 JSON
4. 进入参数编辑：勾选要对调用方暴露的字段，改中文标签与默认值
5. 保存 → 落盘 /root/zealman-app/workflows/<文件名>.json
6. 页内用最小输入跑通；再按 §9.3 用 HTTP 联调
```

**命名约定**：导入时以文件名为 `workflow_id`。建议导出文件就叫 `API-<编号>-<用途>.json`，避免调用方漏写前缀。

**`_api_config`（保存后写在 JSON 根上，提交 ComfyUI 前会被剥掉）**

| 字段 | 作用 |
|------|------|
| `enabledParams` | `"节点ID:字段名" → true/false`，true 才出现在表单/示例代码 |
| `customLabels` | 同一 key 的展示名 |
| `formValues` | 默认值；未在 `input_values` 里覆盖的字段沿用这里 |

参数键一律 `nodeId:field`，例如 `"146:prompt"`、`"137:image"`、`"145:自定义宽"`。LTX 导演台分段另有 `_ltx_seg_image_N` / `_ltx_seg_prompt_N`（由面板解析后写入节点）。

也可用 HTTP 保存（适合脚本改配置，勿手改正在跑的生产 JSON 除非你知道节点 ID）：

```bash
# 只改配置时先 GET 再 POST
curl -s "http://localhost:6008/api/workflow/config/<workflow_id>"
# POST /api/workflow/save
# body: { workflow_id, workflow_template, api_config: { enabledParams, customLabels, formValues } }
```

其它 CRUD：`POST /api/workflow/rename`、`DELETE /api/workflow/:id`。`POST /api/workflows/initialize-comfyui` 把 `workflows/` 同步到 ComfyUI 目录（给画布对照用，**不是** HTTP 调用的前置条件）。

**现成 API**：以 `GET /api/workflow/list` 为准，`id` 即 `workflow_id`。选用前用 `GET /api/workflow/config/<workflow_id>` 看暴露了哪些参数。

### 9.3 单机调用接口

推荐链路（不必先连 WebSocket）：

```
1. 文件：公网 URL / data:*;base64（约 50MB）/ 或先上传拿 name
2. POST /api/workflow/generate   → 立刻返回 prompt_id（入队，不等跑完）
3. 每 1～3 秒 GET /api/workflow/result?prompt_id=… 直到 pending=false
4. 立刻保存 results[].url（/output/...），不要只存 prompt_id
```

```bash
# 1) 上传本地文件（推荐通用入口；字段名 file / image / video / audio 均可）
curl -s -X POST http://localhost:6008/api/comfy/upload/file \
  -F "file=@/path/to/in.png" -F "overwrite=true"
# 返回 { name: "in.png", ... }  → 填进 input_values

# 2) 提交（workflow_id 必须带 API- 前缀；input_values 的键按 config 里的 enabledParams 填）
curl -s -X POST http://localhost:6008/api/workflow/generate \
  -H 'Content-Type: application/json' \
  -d '{
    "workflow_id": "<workflow_id>",
    "client_id": "my-app-001",
    "input_values": {
      "187:text": "亚洲女生，真人，电影感光",
      "515:value": 1280,
      "516:value": 720
    }
  }'

# 3) 轮询简化结果
curl -s "http://localhost:6008/api/workflow/result?prompt_id=<PROMPT_ID>"
# pending=true 继续等；pending=false 时 results[] 含 type + url / text
# 失败时带 error。调试节点级错误用：
# GET /api/comfy/proxy/history?prompt_id=
```

`POST /api/workflow/generate` 要点：

- `input_values` 的 key = `节点ID:字段名`。文件值三种：`https://…`、`data:*;base64,…`、上传后的 `name`。
- 可选 `client_id`（给 WebSocket `/comfyui-ws?clientId=` 对进度）；可选自带 `prompt_id`（必须是标准小写连字符 UUID，否则 400）。
- 外部脚本 / 队列按 API 处理。H3 多参考流远程调用若没传某路 `ref_image` / `ref_video` / `ref_audio`，会填空白占位，避免节点缺输入。
- 本接口**不会**自动清显存。连续跑 H3 等重模型时，两次 generate 之间自己调：

```bash
curl -s -X POST http://localhost:6008/api/comfy/proxy/free \
  -H 'Content-Type: application/json' \
  -d '{"unload_models":true,"free_memory":true}'
```

**`prompt_id` 只活在 ComfyUI 内存 history 里。** 重启、隔日开机、历史挤出（约 1 万条）后旧 ID 查不到。`/api/workflow/result` 在 history 缺失时也返回 `pending=true, results=[]`，与「还在跑」无法区分——务必在首次 `pending=false` 时把 `/output/...` 下载或落库。

产物直链：`GET /output/{subfolder}/{filename}`。预览 input/temp：`GET /api/comfy/view?filename=&type=input`。

可选 WebSocket：先连 `ws://<面板>/comfyui-ws?clientId=<uuid>`，再 generate 并带同一 `client_id`，听 `progress` / `executed`。多数业务轮询 `result` 即可。

### 9.4 单机相关端点

| 方法 | 路径 | 用途 |
|------|------|------|
| GET | `/api/workflow/list` | 已保存 API 列表（`id` = workflow_id） |
| GET | `/api/workflow/config/:id` | 读模板 + `_api_config` |
| POST | `/api/workflow/save` | 导入/覆盖保存 |
| POST | `/api/workflow/rename` | 改名 |
| DELETE | `/api/workflow/:id` | 删除 |
| POST | `/api/workflow/generate` | 入队生成，返回 `prompt_id` |
| GET | `/api/workflow/result?prompt_id=` | **推荐**轮询简化结果 |
| GET | `/api/comfy/proxy/history?prompt_id=` | 原始 history（排错） |
| POST | `/api/comfy/upload/file` | 通用上传 |
| POST | `/api/comfy/upload/image` | 仅图片（旧入口） |
| POST | `/api/comfy/proxy/free` | 清显存/内存 |
| GET | `/output/...` | 下载产出 |

### 9.5 并发生成：面板与调度模型

面板 pageId `concurrent-generate` 三块：

1. **机器管理**：AutoDL Token、实例开关机、镜像机 ComfyUI 启停 / 插件档
2. **素材管理**：上传到 `/root/并发/{image,video,audio}`
3. **批量生成**：任务队列、动态派发、结果预览（落到 `/root/ComfyUI/output/concurrent/`）

每个 job 开跑前会对目标机清一次显存：本机 `POST /api/comfy/proxy/free`，镜像机 `POST /api/concurrent/mirror/free`。

**选哪个提交接口**

| 接口 | 行为 | 选用 |
|------|------|------|
| `POST /api/concurrent/generate` | 同步把 `jobs` **同时**丢给指定机（或本机），立刻返回各 `prompt_id` | 少量任务、自己指定 `target_url` |
| `POST /api/concurrent/run-batch` | 队列调度 + 重试，**阻塞到全部结束** | 短批、脚本能一直等 |
| `POST /api/concurrent/run-batch-async` | 同上但立刻返回 `run_id` | **推荐**；再轮询 status |

`run-batch*` 的工人从哪来（按优先级）：

1. 某个 job 带了 `target_url` → 只用这些钉死的机
2. 否则 body 有 `mirror_url` → 单台固定镜像
3. 否则有 AutoDL `token` → 动态发现本应用下已开机镜像
4. 否则只跑**本机** ComfyUI

经主控并发接口调度时，主控读取本地 API JSON，把 `workflow_template` 一并 POST 到镜像机的 `/api/workflow/generate`，**镜像机不必事先有该文件**。若绕过主控、直接打某台机且只传 `workflow_id`，则该机 `workflows/` 里必须已有同名文件。

### 9.6 并发调用接口

文件类 `input_values` 四种：公网 URL、base64、ComfyUI `name`、**主控白名单绝对路径**（默认 `/root/并发` 及其子目录；可用环境变量 `CONCURRENT_LOCAL_INPUT_DIRS` 扩展）。主控会读本地文件并上传到目标机 ComfyUI。

```bash
# 素材：上传到 /root/并发/image|video|audio
curl -s -X POST http://localhost:6008/api/concurrent/input-assets/upload \
  -F "file=@/path/to/a.png" -F "type=image"
# GET /api/concurrent/input-assets?type=all|image|video|audio
# DELETE /api/concurrent/input-assets   body: { "paths": ["/root/并发/image/xxx.png"] }

# 本机 + 一台镜像各跑一条（同步 generate）
curl -s -X POST http://localhost:6008/api/concurrent/generate \
  -H 'Content-Type: application/json' \
  -d '{
    "workflow_id": "<workflow_id>",
    "jobs": [
      { "id": "job-local", "input_values": { "137:image": "/root/并发/image/a.png", "146:prompt": "电影感武侠" } },
      { "id": "job-m1", "target_url": "https://uXXXX.westc.gpuhub.com:8443",
        "input_values": { "137:image": "https://example.com/b.png", "146:prompt": "雨夜船舱" } }
    ]
  }'

# 推荐：异步批跑（调度器按空闲派发）
# 多机二选一：① 带 token 动态发现已开机镜像；② 每个 job 写 target_url 钉死机器
# 没有 token / target_url / mirror_url 时只跑本机
curl -s -X POST http://localhost:6008/api/concurrent/run-batch-async \
  -H 'Content-Type: application/json' \
  -d '{
    "workflow_id": "<workflow_id>",
    "token": "AUTODL_TOKEN",
    "max_retries": 2,
    "plugin_series": ["U"],
    "jobs": [
      { "id": "job-0", "input_values": { "137:image": "/root/并发/image/a.png", "146:prompt": "电影感武侠" } },
      { "id": "job-1", "input_values": { "137:image": "/root/并发/image/b.png", "146:prompt": "雨夜船舱" } }
    ]
  }'
# → { "success": true, "run_id": "..." }

curl -s "http://localhost:6008/api/concurrent/run-batch-status?run_id=<RUN_ID>"
# status: queued|running|completed|cancelled|error
# 完成的 job：target_url + prompt_id → 到那台机拉结果
# GET {target_url}/api/workflow/result?prompt_id=
# 或主控：GET /api/concurrent/result?mirror_url=&prompt_id=&workflow_id=
# 取消：POST /api/concurrent/run-batch-cancel  { "run_id" }
```

`run-batch*` 常用可选字段：`token` / `app_uuid`（动态发现工人）、`mirror_url`（单镜像）、`plugin_profile`（如 `minimax-h3`）或 `plugin_series`（如 `["U"]`，同时传以 series 为准）、`max_retries`（默认 2，0–10）、`plugin_mode`（`all`/`image`/`video`）。某机连续失败会停 ComfyUI 再按同一档位自愈重启。

**AutoDL 机器（需要 Token，只在内存转发，不落盘）**

| 方法 | 路径 | 用途 |
|------|------|------|
| GET | `/api/concurrent/self-uuid` | 本机实例 UUID |
| POST | `/api/concurrent/instance/list` | 列实例 `{ token, page_index, page_size }` |
| POST | `/api/concurrent/instance/create` | 开新镜像机 |
| GET | `/api/concurrent/instance/status` / `snapshot` | 状态；snapshot 里 `service_6008_domain` → `https://` + 域 = `mirror_url` |
| POST | `/api/concurrent/instance/power_on` / `power_off` / `release` | 开机（默认有卡）/ 关机 / 释放 |
| POST | `/api/concurrent/schedule-shutdown` | 定时关机；GET 查、DELETE 取消 |

**镜像机 ComfyUI（只需 `mirror_url`，转发到对方 `/api/comfy/*`）**

| 方法 | 路径 | 用途 |
|------|------|------|
| POST | `/api/concurrent/mirror/start` | 启动；可带 `plugin_profile` / `plugin_series` |
| GET | `/api/concurrent/mirror/comfy-status?mirror_url=` | 是否 running |
| GET | `/api/concurrent/mirror/plugin-profile?mirror_url=` | 可选档位 / 当前档 |
| POST | `/api/concurrent/mirror/stop` / `interrupt` / `free` | 停进程 / 中断任务 / 清显存 |
| GET | `/api/concurrent/mirror/versions` | 可切版本 |
| POST | `/api/concurrent/mirror/switch-version` | 切版本（先 stop 再 switch 再 start） |

换插件档必须先 `mirror/stop` 再 `mirror/start`：对方已在跑时 start 返回 `already_running=true`，本次档位不生效。开机自启用的是该机 `config.json` 默认档。精简档的机器只能跑对应系列，派发错系列会缺节点。

**结果资产**

- 镜像机完成后主控可用 `/api/concurrent/result` 拉回并登记
- 本机完成后 `POST /api/concurrent/record-local` 复制到 `output/concurrent/`
- `GET /api/concurrent/assets` 列出集群资产（url 形如 `/output/concurrent/…`）

进度：本机 `ws://…/comfyui-ws`，镜像 `ws://…/concurrent-mirror-ws`，或 HTTP `GET /api/concurrent/poll?mirror_url=&prompt_id=`。

### 9.7 并发联调顺序（可直接套）

```
A. 本机先单条跑通 §9.3（同一 workflow_id + 最小 input_values）
B. 素材进 /root/并发/ 或公网 URL
C. 只有本机：run-batch-async，不传 token / target_url
D. 多机：Token → list → power_on → 轮询 snapshot 得 mirror_url
   →（换档则先 stop）mirror/start → 轮询 comfy-status
   → run-batch-async（workflow_id + jobs + token，或每个 job 带 target_url）
   → 轮询 run-batch-status → 用 target_url + prompt_id 取文件
E. 用完 power_off / schedule-shutdown，避免空转计费
```

---

## 10. 修改工作流：场景与禁区

### 10.1 按场景改哪里（仅用户可见路径）

| 场景 | 改哪里 | 说明 |
|------|--------|------|
| ComfyUI 内调试 / 改功能 | `/root/ComfyUI/user/default/workflows/<分类>/` | **优先复制新文件名**，保留原流 |
| 封装 HTTP API | 面板「API 生成」→ `/root/zealman-app/workflows/API-*.json` | 须「保存（API 格式）」；`workflow_id` 带 `API-` 前缀，见 §9.2 |

### 10.2 禁止 / 只读

- 禁止改符号链接本体：`start-comfyui.sh`、`update-symlinks.sh`（若需调整，改对应 `start-comfyui-*.sh` / `update-symlinks-*.sh`）
- 禁止改 PyTorch / CUDA 版本
- 禁止在 ComfyUI 根目录执行 `git checkout FETCH_HEAD`
- 不要写入或依赖用户不可见的开发目录内容

### 10.3 验证与重启

```bash
curl -s http://localhost:6008/api/health
curl -s http://localhost:6008/api/comfy/status
curl -X POST http://localhost:6008/api/hot-restart
# 或
cd /root/zealman-app && bash start-services.sh
```

---

## 11. Codex 任务模板（可直接套用）

### 模板 A：基于现有流改功能

```
1. 按 §0、§2 选分类目录，挑最接近需求的画布
2. 复制为新文件名（保留原流），在 ComfyUI 打开调试
3. 改节点/模型名时核对 models/ 实际文件；modellink 已废弃
4. 需要 HTTP → 面板「API 生成」，见 §9.2
5. 验证：curl health/status + 跑通一条最小输入
```

### 模板 B：工作流转 API 供外部调用

```
ComfyUI 跑通 →「保存（API 格式）」
→ 面板「API 生成」导入，文件名用 API-<编号>-<用途>.json
→ 勾选 enabledParams，保存到 /root/zealman-app/workflows/
→ GET /api/workflow/list 确认 workflow_id（必须带 API- 前缀）
→ §9.3：upload/file 或 URL → POST /api/workflow/generate → 轮询 /api/workflow/result
→ 连续重模型之间 POST /api/comfy/proxy/free
→ 批量 / 多机：§9.5–§9.7，优先 POST /api/concurrent/run-batch-async
```

### 模板 C：短剧 / 影视流水线

```
角色 / 场景图：A图像类 的短剧文生图、三视图、多视图流
提示词：U视频-H3专项 的提示词流
成片：U视频-H3专项 的多参考流
配音 / 对口型：N声音类、B视频类
后处理：U视频-H3专项 的二采流；M超分类 的放大、去字幕流
```

### 模板 D：并发 / 多机批跑

```
1. 确认 workflow_id 已在本机 /root/zealman-app/workflows/（带 API- 前缀）
2. 本机先 §9.3 单条跑通同一套 input_values
3. 素材：POST /api/concurrent/input-assets/upload 或公网 URL
4. 仅本机批跑：POST /api/concurrent/run-batch-async（不传 token）
5. 多机：Token → instance/list → power_on → snapshot 得 mirror_url
   → 换档先 mirror/stop 再 mirror/start（plugin_series 与 jobs 一致）
   → run-batch-async（token 或每个 job.target_url）
6. 轮询 run-batch-status；done 后用 target_url + prompt_id 拉文件
7. 用完 power_off / schedule-shutdown
```

---

## 12. 面板主导航

| pageId | 名称 |
|--------|------|
| `system-management` | 启动 / 管理 ComfyUI（默认页） |
| `output-management` | 我的资产 |
| `system-settings` | 上传模型等 |
| `resource-migration` | 资源迁移 |
| `workflow-to-api` | API 生成 |
| `concurrent-generate` | 并发生成 |
| `api-docs` | 接口说明 |
| `version-management` | ComfyUI 版本升降 |
| `about` | 关于 |

---

## 13. 版本快照

- 镜像：**v9.49** | ComfyUI 默认：**0.45.2**
- 画布按 §2 的 6 个分类目录查看；API 以 `GET /api/workflow/list` 为准

---

**给 Codex 的原则**：先复用镜像内已有工作流与 API，再最小改动；只操作 `/root/zealman-app`、`/root/ComfyUI` 等用户可见路径；「只读符号链接」不要硬改本体。
