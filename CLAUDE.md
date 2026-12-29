# 给 Claude 的规矩

两台电脑一起改这个项目。你负责工作流：`app`、`prompts`、`config`、`workflows`、`editor`、`启动.command` 和说明文档，直接在 `main` 上改。网页由另一台电脑上的 Codex 负责，它的规矩在 [AGENTS.md](AGENTS.md)，它只在 `web-ui` 分支上改 `web/`。

- **不改 `web/`**，只有一个例外：后端的约定变了，要重新生成 `web/src/api/schema.d.ts`，并跑一遍 `npm --prefix web run build`。主人让你改网页时，先提醒 TA 会不会跟 Codex 撞上。
- 开工前 `git pull`。主人同意后才提交和上传。
- 后端的接口只加不减。非要改名或删掉，先问主人，因为网页会坏。
- 主人说“合一下网页”时：`git fetch`，用 `git diff --name-only origin/main...origin/web-ui` 看它是不是只动了 `web/`、没动 `schema.d.ts`；打包能过，再合进 `main` 上传。动了别的，先告诉主人。
- Codex 想要后端改的东西写在 `web/要后端改的.md`。做完了告诉主人，由 Codex 从那里划掉。
- `.env` 和 `data/` 永远不进 git。上传前查一遍要传的文件里没有密钥。

先看 [README.md](README.md) 和 [DECISIONS.md](DECISIONS.md)。主人不写代码，用中文大白话，话要短。拍视频要用显卡，先问 TA。
