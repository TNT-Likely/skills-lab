---
name: pr-evidence
description: Use when creating, updating, reviewing, or merging a GitHub Pull Request that requires real verification evidence, inline screenshots/recordings, baseline net-change descriptions, hygiene checks, and squash-merge cleanup across any repository.
---

# PR Evidence（带真实证据与零污染截图的 PR 交付工作流）

一套跨项目通用的 Pull Request 交付工作流：自动探测目标仓库的基线分支与门禁规范，将实机截图/录屏通过**孤立临时 worktree（`pr-assets/<slug>`）**上传生成不可变内联链接（不污染业务代码 diff、不触发主仓 git hooks），以基线分支编写自洽的**净变更 + 真实证据**描述，执行脱敏与标题自检后开 PR、关联会话，并按需盯完 CI 自动 Squash merge。

配套脚本与模板：
- 零污染媒体上传脚本：[scripts/upload-pr-assets.sh](scripts/upload-pr-assets.sh)
- 标题与正文脱敏合规检查：[scripts/check-pr-hygiene.py](scripts/check-pr-hygiene.py)
- 净变更与证据正文模板：[references/pr-body-template.md](references/pr-body-template.md)

---

## 标准 6 步交付流水线

### 第 1 步：探测目标仓库约定与基线分支

进入实际要提 PR 的 Git 子仓库（多仓库工作区下先确认 `git rev-parse --show-toplevel`），按优先级读取仓库自身约定：

1. **读仓库级规则**：检查仓库根或上级工作区的 `AGENTS.md`、`CLAUDE.md`、`CONTRIBUTING.md`、`.github/pull_request_template.md` 以及 `.github/workflows/`：
   - **基线分支（Base）**：用户显式指定优先；否则按仓库分支模型（如 Gitflow 的 `dev`、长周期特性总分支或主干 `main`）。
   - **标题校验器**：检查是否存在 `scripts/ci/check-pr-title.mjs`、`commitlint.config.*` 或 `.github/workflows/*title*`（注意区分英文半角冒号加空格 `type(scope): summary` 与全角冒号规则）。
   - **语言与禁令**：默认与仓库约定一致（中文团队仓库统一中文，严禁写入任何 AI 工具署名或 `Co-Authored-By`）。
2. **确认净变更范围**：
   - 运行 `git status --short` 与 `git diff --stat <base>...HEAD`；
   - 严禁把构建产物（`.apk`、`dist/`）、本地环境文件（`.env*`）或无关子包改动带入提交。

---

### 第 2 步：跑齐真实门禁并收集可复现证据

按仓库 `package.json` / `Makefile` / `AGENTS.md` 跑完受影响范围与仓库必跑门禁，记录**真实命令、通过数字与耗时**（未跑或受硬件条件限制未覆盖的项必须在 PR 中如实写明，严禁写“应该没问题”）：

- **静态与架构门禁**：`typecheck`、`lint`、架构循环/边界检查、契约漂移检查（如 `contracts:verify`）、文档检查（`docs:check`）。
- **自动化测试**：单元测试、集成测试（记录 `N suites / M tests PASS`）。
- **端到端 / 实机 / 浏览器验证**：
  - 接口/后端变更：贴关键请求与响应摘要（隐去真实 Token / 密钥）；
  - 客户端 / Web UI 变更：在模拟器、真机或浏览器实测走通主路径，截取关键状态截图或录屏（`.png` / `.gif` / `.mp4`）。

---

### 第 3 步：零污染上传截图/录屏（仅当有视觉或实机证据时）

**不要把二进制截图直接提交进业务代码分支**。使用内置脚本通过临时孤立 worktree 推送到 `origin/pr-assets/<slug>`，拿到锁定 commit SHA 的 GitHub `?raw=true` 链接与排版好的双列 HTML 表格：

```bash
bash <skill-dir>/scripts/upload-pr-assets.sh \
  --repo /path/to/repo \
  --slug my-feature-276 \
  "01-step-verify.png=核身通过与只读核对" \
  "02-write-done.png=写入完成与读回校验"
```

脚本保证：
- 在系统临时目录创建 `--orphan` worktree，**不改动当前工作区一分一毫**；
- 提交与推送该孤立资产分支时自动带 `--no-verify`，**不会误触发业务仓的 `lint-staged` / `typecheck` 钩子**；
- 推送成功后自动销毁临时 worktree 与本地临时分支，直接向 stdout 输出可粘贴进 PR 正文的 `<table>...</table>` 片段。

---

### 第 4 步：按「基线净变更」撰写 PR 正文并跑合规自检

参照 [references/pr-body-template.md](references/pr-body-template.md) 将正文写到临时文件（如 `/tmp/pr-body.md`），核心写作准则：

1. **只以 `<base>` 分支为参照描述净变更**：Reviewer 只看 `<base>` 上已存在的代码；当前分支开发途中经历过几次试错、重命名或折返，一律不写进 PR。
2. **先写意图，再按模块分组写净变更**：不按 commit 流水账罗列，不贴大段源码；引用仓库代码统一用 `` `仓库名:相对路径` ``，**严禁出现本机绝对路径**。
3. **开 PR 前必跑合规自检脚本**：

```bash
python3 <skill-dir>/scripts/check-pr-hygiene.py \
  --repo /path/to/repo \
  --title "refactor(scope): 一句话中文净变更摘要" \
  --body /tmp/pr-body.md
```

自检脚本退出码为 `0` 后才允许创建 PR（自动拦截：标题格式不符、本机绝对路径泄漏、疑似密钥/Token 泄漏、AI 署名残留、缺少验证章节）。

---

### 第 5 步：推送分支、创建 PR 并关联当前会话

1. 推送特性分支：`git push -u origin <head-branch>`（正常走仓库 pre-push 钩子，不加 `--no-verify`）。
2. 创建并关联 PR：
   - 若宿主环境提供 `pull_request_create` 工具且支持当前仓库（单仓工作区），优先调用它（自动完成推送、创建与关联）；
   - 多仓库工作区下在子仓内使用 `gh pr create --base <base> --head <head> --title "<title>" --body-file /tmp/pr-body.md`，创建成功后**立即**调用宿主的 `link_pull_request({ url: "<完整 PR URL>" })`（若该工具可用），并删除临时 `/tmp/pr-body.md`。

---

### 第 6 步：按用户指令交接或盯完 CI 自动 Squash Merge

- **仅要求开 PR**：贴出完整 PR URL、基线←特性分支、净变更文件数与已贴证据摘要，直接交接给用户。
- **要求“check 通过后合并”**：
  1. 先查一次当前 CI 状态（单仓用 `pull_request_read`，多仓子目录用 `gh pr view <num> --json state,mergeable,mergeStateStatus,statusCheckRollup` 及 `gh run list --branch <head>`）；
  2. 若检查仍在运行：优先调用宿主 `watch_pull_request({ url, until: "merged" })` 并结束当前轮次等待系统唤醒（**严禁在终端用 `sleep` 轮询或 `gh pr checks --watch` 死等**）；
  3. 全部必跑检查通过且 `MERGEABLE` 后：**统一使用 Squash merge 并清理分支**（`gh pr merge <num> --squash --delete-branch`），切回 `<base>` 分支 `git pull --ff-only`，若之前开启过 `watch_pull_request` 则在交接前调用 `unwatch_pull_request`。
