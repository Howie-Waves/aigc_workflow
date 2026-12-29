# 给 Codex 的规矩

这个项目有两台电脑在一起改。你（Codex）在其中一台上，**只负责网页**。另一台上的 Claude 负责工作流：分镜、画图、拍、剪。

项目的主人不写代码。跟 TA 说话用中文大白话，话要短，先说结果；遇到卡住的事早点说；要 TA 做决定时，把选项和你的建议一起给出来。

## 1. 你能动哪里

- **能改：** `web/` 里的东西，除了下面这个文件。
- **不能改：** `web/src/api/schema.d.ts`。它是按后端自动生成的，由 Claude 更新。
- **不能改：** `web/` 以外的任何文件，一个字也不改。包括 `app`、`prompts`、`config`、`workflows`、`editor`、`启动.command` 和所有说明文档。

需要后端配合时（少一个字段、想加一个接口、发现后端的错），不要自己动手改后端，也不要在网页里绕过去。写进 `web/要后端改的.md`：想要什么、为什么、页面上哪里用。然后告诉主人一声，由 Claude 来做。

## 2. 开工和收工

你一直在 `web-ui` 这个分支上干活，不碰 `main`。

开工前，先确认没有没提交的改动，再拿最新的：

```bash
git switch web-ui
git pull
git fetch origin
git merge origin/main
```

合并时有冲突：`web/` 以外的文件和 `schema.d.ts` 一律用 `main` 的；`web/` 里拿不准的，停下来问主人。

收工前，检查、提交、上传：

```bash
npm --prefix web run build
git diff --name-only origin/main...HEAD
git push
```

第二条列出来的文件，必须全都在 `web/` 里。有别的，先退掉再上传。

不要强制推送，不要改写已经上传的历史，不要自己把 `web-ui` 合进 `main`。合并由主人让 Claude 做。

## 3. 绝对不能做的

1. **密钥只在 `.env` 里。** 不打印、不提交、不写进代码和日志，也不发给任何人。不要用 `git add -f`。
2. **不花主人的钱。** 用真模型新建项目、点“开拍”“重画”“重拍”“重做”“接着做”，都会用掉 ChatGPT 额度或显卡时间。没得到主人当次的同意，不要点，也不要用命令去调。
3. **不碰 `data/`。** 主人的片子和数据库都在里面，不删、不改、不提交。
4. 不用中转站，不改密钥，不登录 AutoDL 服务器。
5. 不把程序放到公网上，现在还没有登录功能。

## 4. 怎么看效果，又不花钱

先双击 `启动.command`，后端就开了。再开一份改了马上能看到的网页，地址看终端里写的：

```bash
npm --prefix web run dev
```

- 看页面：打开已经做好的老项目就行，横屏、竖屏、换产品的都有。
- 要看“正在做”“停下来等确认”这些状态：用假模型新建一个，全程不花钱。`.env` 里要有 `USE_FAKE=1`。下面的 `产品图编号` 换成第一条命令返回的 `id`：

```bash
curl -s -F files=@手动操作指南/例子/产品图.png http://127.0.0.1:8000/api/assets
```

```bash
curl -s -X POST http://127.0.0.1:8000/api/projects -H 'content-type: application/json' -d '{"kind":"create","assets":["产品图编号"],"brief":{"duration_s":5,"review":true},"models":{"vision":"fake","writer":"fake","image":"fake","video":"fake"}}'
```

四个模型都要写 `fake`，漏一个就会用真的。

每次改完，电脑宽度和手机宽度（375）都看一遍。

## 5. 网页怎么写

先看 [web/README.md](web/README.md)，里面有文件分工和五条规矩。最要紧的：

- 请求都走 `web/src/api/client.ts`，页面里不直接用 `fetch`。
- 能选什么都从 `/api/options` 拿，能用哪些模型从 `/api/models` 拿，不写死。
- 出错时原样显示后端给的 `detail`。
- 页面上不出现 ComfyUI、工作流、节点名、服务器地址、模型的内部名字。
- 产品要“小而美”：主打一键完成，页面上的话短、好懂，不堆功能。
- 不加新的依赖。真要加，先跟主人说清楚为什么。
- 不在项目里放测试文件。
