# AI 电商视频

- **拍一条新的**：给一张产品图，出一条带货片。
- **换掉视频里的产品**：给一条视频和一张产品图，把里面的产品换成你的。

想不靠程序、自己手动走一遍，打开 [手动操作指南/打开这个.html](手动操作指南/打开这个.html)。

## 1. 打开

1. 登录这台 Mac 上的 ChatGPT 应用。看图、写分镜、画图都用它。
2. 去 AutoDL 开机。视频在那台显卡电脑上拍。
3. 双击 [启动.command](启动.command)，网页会自己打开。

用的时候别关那个黑色窗口。关掉它就全部停下，没做完的，下次打开会接着做。

**拍完记得去 AutoDL 关机。**

## 2. 用网页拍一条

1. 放一张产品图，选片子怎么来：
   - **AI 来想**：什么都不用写。
   - **问我几个问题**：先答几道选择题。
   - **我有脚本**：贴进来，或者上传 Word、Excel、PDF、文本。台词一个字不改。
   - **我有提示词**：原样交给模型。
2. 选好这几样：
   - **比例**：16:9 横屏，9:16 竖屏。
   - **时长**：5、10、15、30 秒。自己带脚本的，跟着脚本走。
   - **清晰度**：480P 或 720P。成片就是这么大，不另外放大。
   - **过程**：**一键完成**，中间不停，直接出成片；**逐步确认**，画面和视频做好时会停下来等你点头。
3. 点“开拍”。选了逐步确认的，满意就点“满意，开始拍”；哪格不像，点开它单独重画。
   开拍前会自动检查每张画面：产品走样、道具或手画错了，自动重画一次。没改好的留着原来那张，在旁边提醒你。
4. 拍好了点“下载成片”。想改某个镜头，点开它就能改字、重画、重拍。

换产品也一样：放参考视频和产品图，选清晰度和过程就行。比例和时长跟着参考视频走。

## 3. 搬到另一台 Mac

**旧电脑上：**

1. 关掉 `启动.command` 的黑色窗口。
2. 打包。桌面上会多出一个 `aigc_workflow.zip`，片子、设置、密钥都在里面：

   ```bash
   cd ~/Projects/aigc_workflow && zip -qry ~/Desktop/aigc_workflow.zip . -x ".venv/*" "web/node_modules/*" "editor/node_modules/*" "web/dist/*" "data/worker.pid"
   ```

3. 用隔空投送或 U 盘传过去。里面有密钥，不要走微信、网盘，传完把两边的压缩包都删掉。

**新电脑上：**

1. 装 ChatGPT 应用，放进“应用程序”，登录。
2. 双击压缩包解开。
3. 双击里面的 `新电脑先点这个.command`。它会装好需要的工具，再打开网页。中间会要一次开机密码。

以后每次用，双击 `启动.command` 就行。

片子不会在两台电脑之间同步。代码会，靠 GitHub 上的私有仓库：Claude 改工作流，规矩在 [CLAUDE.md](CLAUDE.md)；Codex 改网页，规矩在 [AGENTS.md](AGENTS.md)。网页改好了，跟 Claude 说“合一下网页”。

显卡在 AutoDL 上，不用搬。

## 4. 出问题了

| 看到什么 | 怎么办 |
| --- | --- |
| 双击打不开，说无法验证 | 系统设置，隐私与安全性，拉到最下面点“仍要打开” |
| 双击打不开，说没有权限 | 在终端里敲 `chmod +x `（后面有个空格），把文件拖进去，回车 |
| “ChatGPT 这台电脑上没装” | 装好 ChatGPT 应用，放进“应用程序”，登录，再试一次 |
| “ChatGPT 的额度用完了” | 等到它写的时间，再点“接着做”。做好的不会重来 |
| “连不上……先看服务器开机了没有” | 去 AutoDL 开机。换过机器的话，网址变了，要重新填 `.env` 里的 `COMFY_URL` |
| “这个地址打开的不是 ComfyUI” | 要填点 WebUI-6006 打开的那个网址，不是 6008 |
| “显存不够” | 把 `config/app.yaml` 里的 `create.max_take_s` 改成 8 |
| “连不上后端”“干活的程序没开” | 关掉黑色窗口，重新双击 `启动.command` |
| “程序自己出错了” | 把 `data/logs/errors.log` 最后一段发给我 |

点“接着做”不会重复花钱：已经交出去的视频，会接着等它的结果。

## 5. 调效果

都在 `config/app.yaml` 里，改完马上生效，不用重启。

| 想要 | 改哪一项 |
| --- | --- |
| 更顺，少切几刀 | `create.cut_every_s` 调大，例如 5 |
| 节奏更快 | `create.cut_every_s` 调小，例如 2 |
| 默认竖屏 | `create.ratio` 改成 `"9:16"` |
| 默认更清楚，但更慢 | `video.resolution` 改成 `720p`。以后要加 1080p，写进 `video.resolutions` 就能选 |
| 不要配乐 | `edit.bgm` 改成 `null`。默认 `auto`，按片子现做一首 |
| 用自己的音乐、加 Logo | 文件放进 `data/brand/`，再把位置写到 `edit.bgm`、`edit.logo` |
| 配乐响一点、轻一点 | `edit.bgm_loud`；有人说话的片子是 `edit.bgm_loud_talk`。数字越小越轻 |
| 画错了只提醒，不自动重画 | `auto_redraw` 改成 `false` |
| 不要动态字幕和转场 | `edit.motion` 改成 `false` |
| 默认逐步确认 | `review` 改成 `true`。在哪几步停，改 `gates` |

换模型改 `config/models.yaml` 最上面的 `prefer`，排前面的先用。提示词都在 `prompts/` 里，一段一个文件。

## 6. 东西都在哪

片子在 `data/projects/编号/`。编号就是网页地址最后那一串。

| 文件 | 是什么 |
| --- | --- |
| `final.mp4` | 成片 |
| `storyboard.md` | 分镜表 |
| `sheet.png`、`frames/` | 九宫格、每个镜头的画面 |
| `clips/` | 拍出来的视频。同名的 `.txt` 是当时用的提示词 |
| `proof/`、`swap/` | 换产品：换好的画面、换好的视频 |

网页上删掉一个项目，只是不显示，文件都还在。

项目文件夹里：

| 文件夹 | 是什么 |
| --- | --- |
| `手动操作指南/` | 自己动手做一遍的说明，带例子和工作流 |
| `web/` | 网页（前端）。以后要大改，看 [web/README.md](web/README.md) |
| `app/` | 后端程序 |
| `editor/` | 动态字幕和转场的样子，都在 `film.html` 里 |
| `config/`、`prompts/` | 设置、提示词 |
| `workflows/` | 显卡电脑用的工作流，拍视频的和做配乐的 |
| `data/` | 你的文件、片子、日志 |

## 7. 不用网页，用命令也行

先进到项目文件夹：

```bash
cd ~/Projects/aigc_workflow
```

拍一条，直接出成片。想逐步确认就在后面加 `--review`，要更清楚就加 `--resolution 720p`：

```bash
uv run python -m app.cli create 产品.jpg
```

照你的脚本拍：

```bash
uv run python -m app.cli create 产品.jpg --script-file 脚本.docx
```

换产品。`--rights` 必须写：`own` 是你自己的视频，`others` 是别人的，只学它的节奏重新拍：

```bash
uv run python -m app.cli swap 视频.mp4 产品.jpg --rights own
```

空跑一遍看流程，不花钱：

```bash
uv run python -m app.cli create 产品.jpg --fake
```

其他命令，在后面加 `--help` 就能看到：`status` 看进度，`confirm` 满意接着做，`redo` 重做，`plan` 改换产品的方案，`models` 看哪些模型能用。

## 8. 先别给别人用

现在没有登录，只能在这台电脑上打开。放到网上之前，要先加登录，把 ChatGPT 应用换成正式接口，再把合规检查打开。

还缺什么信息，看 [INFO_NEEDED.md](INFO_NEEDED.md)。为什么这样做，看 [DECISIONS.md](DECISIONS.md)。
