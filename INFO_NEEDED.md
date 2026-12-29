# 还缺什么信息

**第一次用，看 [配置说明.md](配置说明.md) 就够了。** 这里是给维护的人看的清单，和想多开几个模型时去哪拿密钥。

编号和 HANDOFF 第 12 节一致。

**怎么填：** 密钥和地址填进项目文件夹里的 `.env`，**不要贴在聊天里**。这个文件已经建好了，用这一句打开：

```bash
open -e .env
```

填完存好，运行这一句，能看到哪些模型可以用了：

```bash
uv run python -m app.cli models
```

## 要紧的都齐了

从零生成和换产品都能做了。现在靠这两样：

| 靠什么 | 做什么 | 要注意 |
| --- | --- | --- |
| 这台 Mac 上的 ChatGPT 应用，登录着就行 | 看图、写分镜、画图 | 花的是你订阅的额度，用完要等它恢复。换账号就在应用里换 |
| `.env` 里的 `COMFY_URL` | 生视频，你 5090 上的 ComfyUI | 换了机器，网址会变，要重新填 |

其他空着的不用管，以后要用哪家再填。**填上哪家的密钥，网页上那家的模型就能选了，** 不用改代码，也不用重启。

**上线给别人用之前，一定要补的：** 一把正式的密钥，填到 `API_BASE_URL` 和 `API_KEY`（看 配置说明.md 的方式二）。ChatGPT 应用只适合自己用。

## 全部清单

| 编号 | 要什么 | 去哪拿 | 填到哪 | 现在 |
| --- | --- | --- | --- | --- |
| INFO-01 | ComfyUI 地址 | AutoDL 控制台，这台机器那一行，点“WebUI-6006”，复制浏览器地址栏 | `COMFY_URL` | 已填好 |
| INFO-02 | H3 首尾帧工作流 | 你给的 U02 | `workflows/h3_fl2va/` | 已放好 |
| INFO-03 | H3 多图参考、改视频的工作流 | 你给的 U01 和 U45 | `workflows/h3_ref2va/`、`workflows/h3_edit/` | 已放好 |
| INFO-04 | 火山方舟密钥；用 2.6 还是 flash；个人还是企业账号 | 火山方舟控制台 | `ARK_API_KEY`、`config/models.yaml` | 缺，有 INFO-01 可以先不给 |
| INFO-05 | 对象存储，要能给出公网链接 | 火山 TOS、阿里 OSS 或任何 S3 兼容的 | `S3_ENDPOINT`、`S3_BUCKET`、`S3_ACCESS_KEY`、`S3_SECRET_KEY`、`S3_PUBLIC_BASE` | 缺，用 Seedance 换产品才需要 |
| INFO-06 | 千问密钥、业务空间编号、地域 | 阿里云百炼 | `DASHSCOPE_API_KEY`、`DASHSCOPE_BASE_URL` | 缺。想让用户在网页上选千问生图，就要填 |
| INFO-07 | OpenAI 密钥，看图写分镜一把，生图一把 | OpenAI 平台 | `OPENAI_API_KEY`、`OPENAI_IMAGE_API_KEY`、`OPENAI_BASE_URL` | 填的是中转站的，现在不用。想让用户在网页上选 GPT Image，就换成官方的 |
| INFO-08 | Claude 密钥 | Claude Console，先确认所在地区能用 | `ANTHROPIC_API_KEY`、`ANTHROPIC_BASE_URL` | 缺，上线前看图写分镜有一家就行 |
| INFO-09 | DeepSeek 密钥 | DeepSeek 开放平台 | `DEEPSEEK_API_KEY` | 缺，同上 |
| INFO-10 | MiniMax 官方密钥和站点 | MiniMax 开放平台 | `MINIMAX_API_KEY`、`MINIMAX_BASE_URL` | 可以不要 |
| INFO-11 | 卖到哪些国家、发哪些平台 | 你定 | `config/app.yaml` 的 `markets` | 上线前再定 |
| INFO-12 | 默认画幅、镜头数、时长要不要改 | 你定 | `config/app.yaml` 的 `create` | 先用默认的：16:9、9 个镜头、15 秒 |
| INFO-13 | 字体、背景音乐、Logo，要有商用授权 | 你给 | `data/brand/` | 缺，没有也能出片 |
| INFO-14 | 产品图 1～3 张，自己拍的参考视频 1 条 | 你给 | `data/samples/` | 产品图有了。参考视频用 AI 做了一条 |
| INFO-15 | 放大用的工作流 | ComfyUI 里导出（API） | `workflows/upscale/` | 不用了 |

## 几样要多说两句的

### INFO-01 ComfyUI

网址这样找：

1. AutoDL 开机，要选有显卡的，不能选“无卡模式”。
2. 在 AutoDL 控制台找到这台机器，右边“访问应用服务”下面有两个图标。点 **WebUI-6006**，这个就是 ComfyUI。
3. 打开后能看到一张画布，就把浏览器地址栏里的网址整个复制下来，填到 `COMFY_URL`。
4. 打不开，是 ComfyUI 还没启动：点旁边的 **WebUI-6008**，这个是控制面板，在“启动 ComfyUI”那一页启动它，等好了再点 WebUI-6006。
5. 设过 IP 白名单的，把这台电脑加进去。

6008 的网址不要填，它是控制面板，不是 ComfyUI。

现在这台核对过了：版本是 0.49.0（要 0.34 以上），三个工作流要的插件和模型文件都在。换了机器或镜像，交第一个任务时 ComfyUI 会先核对，缺什么会直接说，不占显卡时间。

改过工作流才能跑的，把改好的重新导出（API）给我，我来替换和核对，不要自己覆盖 `workflows/` 里的文件。

用完记得关机，AutoDL 开着就在计费。

### INFO-04 Seedance

- 2.6 最低 720p，flash 有 480p，更便宜。默认先用 2.6。
- 个人账号最多同时跑 3 个任务，企业 10 个。现在按 3 个设的。
- 它不收带真人脸的图和视频。程序发现有真人脸，会自动换成别的模型。

### INFO-05 对象存储

- 地址要填“S3 兼容”的那一个，中间带 `s3`。火山北京是 `https://tos-s3-cn-beijing.volces.com`，阿里杭州是 `https://s3.oss-cn-hangzhou.aliyuncs.com`，换成你自己的地域。
- `S3_PUBLIC_BASE` 可以空着。空着时，程序给每个文件一个 24 小时后失效的临时链接。

### INFO-06 千问

`DASHSCOPE_BASE_URL` 写成 `https://业务空间编号.cn-beijing.maas.aliyuncs.com`，把编号和地域换成你自己的。

### INFO-07 OpenAI

- 你给的中转站不用了：它的文字模型一次回答超过一分钟就断。密钥还留在 `.env` 里，不想留就自己删掉那三行的内容。
- 换成官方的：填上官方的两把密钥，把 `OPENAI_BASE_URL` 清空。GPT 的几个模型就能在网页上选了。
- 想让它们当默认：到 `config/models.yaml` 最上面的 `prefer`，把 `gpt-sol` 加到 `vision`、`writer` 的最前面，`gpt-image-quality` 加到 `image` 的最前面。
- 官方的生图模型可能要先做组织验证，在 OpenAI 后台的组织设置里。

### INFO-08 Claude

默认用 Sonnet 5.6。想换成 Opus 5.6 的话，Anthropic 会把请求数据保留 30 天。

### INFO-10 MiniMax 官方

地址空着时用国际站。国内站的接口地址我没核对成，它的文档站在这台电脑上打不开。你要用国内站，以控制台里写的为准。

### INFO-11、INFO-12 你来定的

- 主要发抖音、小红书、TikTok，建议把 `create.ratio` 改成 `"9:16"`。
- 觉得还是切得太多，把 `create.cut_every_s` 从 3 调到 5。
- 合规检查现在是关的。上线前把 `compliance.enabled` 改成 `true`，再填好 `markets`。

### INFO-13 字体、音乐、Logo

- 字体（`.ttf`、`.otf`、`.ttc`）放进 `data/brand/` 就自动用上。没放时用思源黑体，可以免费商用。
- 音乐不给也行，会按片子现做一首。想用自己的音乐和 Logo，放进去以后还要在 `config/app.yaml` 的 `edit.bgm` 和 `edit.logo` 写上文件路径。

### INFO-14 测试素材

- **产品图：** 清楚、不反光。**正面、侧面、背面、俯拍都来一张最好**：只有一张时，别的角度是 AI 推出来的，会不准。有一张拿在手里的更好，模型才知道产品多大。
- **参考视频：** 5～60 秒，里面有的镜头有产品，有的没有。现在这条是 AI 做的，换得很顺；真人实拍的还没试过，你有了放进来再试一次。

### INFO-15 放大

不用给了。现在不放大，拍多清晰成片就多清晰。
