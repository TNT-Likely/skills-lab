---
name: pr-review
description: Use when reviewing, re-checking, triaging, or orchestrating merges for one or more Pull Requests across any repository, evaluating both architectural soundness and code-level correctness without polluting local working trees.
---

# PR Review（跨项目自适应的架构与代码深度评审工作流）

一套跨项目、跨技术栈通用的 Pull Request 深度评审与合并编排工作流：通过 `~/.config/pr-review/profiles/<owner>__<repo>.md` **宪章指纹缓存 + 上下双区自动合成机制**（同时兼容叠加仓库内 `.agents/review.md`）校准**项目极性**，按改动面动态挂载**领域透镜**，依次完成**第一维「战略与架构合理性」**与**第二维「跳出 Diff 的战术正确性」**双重审查，并在人工授权下执行脱敏评论、行级批注、线程核销、转草稿或按序 Squash 合入。

配套脚本与参考手册：
- 零污染取证、指纹缓存读取、断层反查与冲突预演：[scripts/collect-pr-context.py](scripts/collect-pr-context.py)
- 评论脱敏与行级批注 Diff 行号门禁：[scripts/check-review-hygiene.py](scripts/check-review-hygiene.py)
- 双区项目评审档案自动合成与暗坑演进：[scripts/update-review-profile.py](scripts/update-review-profile.py)
- 通用元框架、双区自动合成方案与极性开关：[references/universal-framework.md](references/universal-framework.md)
- 6 大可插拔技术域审查透镜：[references/domain-lenses.md](references/domain-lenses.md)
- 汇报模板、GitHub 批注规范与 `.agents/review.md` 模板：[references/comment-templates.md](references/comment-templates.md)

---

## 三条核心铁律

1. **先断「PR 本身合理吗」，再查「代码写对了吗」**：任何测试全绿的 PR 都可能存在可用性倒挂（下游变 SPOF）、双真源手工同步、本地事务与外部调用半提交分裂或职责错位。必须先给出架构层面的独立判断，再列代码缺陷。
2. **零工作区污染**：全程只用 `git fetch`、`git diff <base>...<head>`、`git show <rev>:<path>`、`git merge-tree --write-tree` 取证，**严禁在用户当前工作目录 `git checkout` 切分支或触碰未提交改动**。仅当远端 CI 未覆盖或需实证疑似 P0 假设时，才在系统临时目录创建 `--detach` 只读 worktree 跑定向测试，跑完立即销毁。
3. **读写分离与动作分级授权**：
   - 用户只说“review / 看看”时：**默认只做只读深审并在会话中汇报结论与建议动作**，严禁擅自往 GitHub 发评论、Approve、转草稿或 Merge，也不要将仅作阅读评审的 PR 绑定（link）到当前会话；
   - 只有在用户明确下达“先评论 / Approve / 改为草稿 / 能合的先合”指令后，才执行外部写操作，且发评论前必过 `check-review-hygiene.py` 硬门禁。

---

## 三种运行模式

- **Mode A · 批量盘点与合并编排**（如“review 下某人的几个 PR”或给 `/pulls` 列表）：盘点全部 Open PR（剔除已关闭或被新 PR 取代的旧单）→ 跑多分支 `merge-tree` 冲突矩阵 → 结合跨仓前置与风险排出**最佳合并顺序** → 逐单深审。
- **Mode B · 单 PR 深度初审**（给单个 PR 链接、编号或分支）：装配项目画像 → 战略四问 → 动态挂载 1–3 个领域透镜 + 跳出 Diff 查逆向调用链 → 输出 P0–P3 分级报告。
- **Mode C · 增量复审与闭环合入**（如“#58 看下能合入了吗”）：同时核对 `prev_head..new_head` 增量修复（有无引入新回归或靠删断言假修）与 `base...new_head` 净变更 → 核查最新 Head SHA 的真实 CI 结果 → 按授权 Resolve 线程、Approve、转 Draft 或串行 Squash 合入。

---

## 标准 6 步评审流水线

### 第 0 步：选择工具链与发现目标 PR

1. **宿主 PR 工具优先**：
   - 若宿主环境提供 `pull_request_read / pull_request_review / pull_request_respond / pull_request_update / pull_request_merge / ci_logs` 工具，优先使用它们而非 `gh` CLI；
   - 当跨仓评审的目标仓库不在当前会话工作区、而 `pull_request_list` 不支持传 `repository` 参数时，先在本地目标仓执行 `git fetch origin --prune` 与 `git ls-remote origin 'refs/pull/*/head'`，按分支提交 SHA 反查 PR 编号后再调用 `pull_request_read({ repository, number })`。
   - 若宿主未挂载上述 MCP 工具，使用 `gh pr list / view / checks / diff`。
2. **定位本地仓库与兄弟仓**：确认目标仓本地克隆路径（用于零污染源码级调用链追踪），并留意同级目录下是否存在上下游关联仓库。

---

### 第 1 步：装配项目画像与零污染取证

对每个待审 PR 运行上下文采集脚本：

```bash
python3 <skill-dir>/scripts/collect-pr-context.py \
  --repo /path/to/repo \
  --base origin/<pr-base-branch> \
  --head origin/<head-branch> \
  --hunks-out /tmp/pr-hunks-<num>.json
```

> **注意多主线仓库**：`--base` 必须传入该 PR 实际的目标基线分支 `origin/<pr.baseBranch>`（例如有的 Monorepo 同时维护主干 `origin/dev` 与子应用长周期主线 `origin/feat/<app>`），不可盲目写死 `origin/main`。若该仓档案配置了 `branch_scopes` 目录隔离规则，脚本会自动排除从主干同步合入的提交并硬拦截跨目录越界改动。

（Mode A 批量评审附加 `--peers origin/branch-a,origin/branch-b` 生成两两冲突矩阵；Mode C 增量复审附加 `--prev-head <old-sha>`。）

按脚本输出与 [references/universal-framework.md](references/universal-framework.md) 完成**三层项目画像装配**：

1. **检查 `~/.config/pr-review/profiles/<owner>__<repo>.md` 指纹缓存（`HIT` vs `MISSING / STALE_CHARTER`）**：
   - 脚本根据 `<base>` 分支上的 `AGENTS.md`、`.agents/rules/*`、ADR、包清单与 `.github/workflows/*` 计算联合哈希 `charter_hash`：
     - **`HIT`（命中缓存）**：直接使用输出的双区项目画像（并叠加 `<base>:.agents/review.md`，若目标仓内也提供了团队共享档），无需重复通读全仓长文档；
     - **`MISSING` 或 `STALE_CHARTER`（首次审该仓，或仓库近期更新过规范/门禁）**：精读脚本列出的仓库宪章文件，提炼 30–50 行**上半区（4 个极性开关具体结论 + 常驻透镜/硬门禁 + 咽喉文件与跨仓拓扑）**写入临时文件，调用 `update-review-profile.py --repo /path/to/repo --upper-file /tmp/upper.md --charter-hash <hash>` 刷新缓存（脚本会自动保留下半区的历史实战暗坑账本，零污染业务仓库）。
2. **动态挂载 1–3 个领域透镜**：根据项目画像与本次变更文件分布，打开 [references/domain-lenses.md](references/domain-lenses.md) 中**仅命中的透镜章节**（未触及的领域不套用、不空转）。

---

### 第 2 步：第一维审查 —— 战略与架构合理性（「PR 本身合理吗？」）

对照 [references/universal-framework.md](references/universal-framework.md) 的「战略四问」独立评估设计质量：

1. **问题定位与方案性质**：解的是根因还是症状？职责放对系统与模块了吗？若是受上下游既有约束逼出的**短期过渡缝合方案**，是否诚实划清了边界与技术债回收路径？
2. **依赖方向与故障半径**：是否让下游/弱依赖反过来变成核心系统登录或主链路的单点故障（SPOF / 可用性倒挂）？
3. **单一真源与跨边界一致性**：是否引入双库/双状态手工对齐？本地事务提交与外部 RPC 的先后顺序是否会产生「本地已落库、远端报错返回、重试撞冲突」的半提交分裂窗口？
4. **单 PR 交付闭环与范围纯度**：运行时代码、契约/文档生成物、部署启动脚本（`deploy/*`）、环境变量/密钥注入与运维手册是否同批自洽可部署？是否混入了无关改动？

---

### 第 3 步：第二维审查 —— 战术正确性与「跳出 Diff」逆向追踪

1. **按激活的领域透镜深查代码**：逐条核对所挂载透镜的高频故障点（并发竞态、权限隔离、资源泄漏、预算幂等、协议超时、跨层依赖泄漏等）。
2. **强制跳出 Diff 做两项逆向核查**（常规 AI 评审最易漏检区）：
   - **未改动文件断层核查**：逐条核实 `collect-pr-context.py` 扫出的「被删改环境变量/配置/符号在未改动文件中的残留引用」（重点盯 `deploy/`、`iac/`、`scripts/`、`docs/`、`client/`）；
   - **框架钩子与公共入口副作用追踪**：凡新增/修改全局中间件、认证/ORM `databaseHooks`、全局错误映射或共享基类，必须翻阅底层框架源码（含 `node_modules` 或依赖库源码）及未改动的兄弟路由（如后台建号、CLI、邀请、回滚路径），确认没有误杀既有正常流程。
3. **跨仓契约与滚动发布顺序**（仅多仓协同时激活）：在本地上下游兄弟仓 `git fetch` 后核对真实路径、Header、错误码、字段类型，以及多仓 PR 的先后合入与滚动发布兼容窗口。

---

### 第 4 步：测试真实性与远端 CI 穿透核查

1. **穿透 Check Runs 明细**：核查最新 `headSha` 上的每一项检查（区分真实 `passed` 与因路径过滤/账单熔断产生的 `skipped`；若存在自托管兜底或发布包冒烟门禁，确认其已运行通过）。有失败项时用 `ci_logs` 或 `gh run view --log-failed` 读取尾部日志定位根因。
2. **审计测试含金量**：核对新增测试是否覆盖真实负向路径（`401/403/400/409` 及本地故障不吞异常为假成功），拒绝通过删旧断言、`skip` 或过度 Mock 核心存储/权限层换取假绿。

---

### 第 5 步：分级汇报、受控评论与有序合入

参照 [references/comment-templates.md](references/comment-templates.md) 输出评审结论（四档：`Approve` / `Approve + 上线前置门禁` / `Hold · 建议转 Draft` / `Request Changes`；问题按 `P0 阻塞` / `P1 上线风险或架构硬伤` / `P2 质量一致性` / `P3 顺手优化` 分级）：

1. **在会话内汇报**：本地已有文件用可点击链接，尚未合入主干的远端分支新增行用清晰的 `` `相对路径:起始行-结束行` `` 标注。
2. **发往 GitHub 前必跑合规与行号门禁**：
   将拟发送的评审载荷写入临时 JSON（如 `/tmp/pr-review-<num>.json`）后执行：

   ```bash
   python3 <skill-dir>/scripts/check-review-hygiene.py \
     --review-json /tmp/pr-review-<num>.json \
     --hunks /tmp/pr-hunks-<num>.json
   ```

   退出码为 `0` 后才调用 `pull_request_review`（始终传 `expectedHeadSha` 防止期间代码变动；校验完删除 `/tmp` 临时文件）。
3. **复审闭环与有序 Squash Merge**：
   - Mode C 复审确认问题已真修后，先将已解决的行级线程标记 `resolved: true`；
   - 用户授权合并多单时，按排定的顺序**串行**执行：`pull_request_review(approve)` → `pull_request_merge(method="squash", expectedHeadSha)`（严禁并发合并抢主干引用），合完后在本地主干 `git pull --ff-only` 并复核其余打开 PR 的最新 `mergeability`；
   - 若某 PR 代码虽绿但架构方案待重议或跨仓/部署链路未闭环，按用户指令调用 `pull_request_update(ready=false)` 转为 Draft。
4. **静默演进项目评审档案下半区（零打扰飞轮）**：
   - 若本次评审抓到了新的跨文件漏改、框架钩子副作用，或用户在会话中明确/纠偏了某条项目专属审核偏好，直接运行 `python3 <skill-dir>/scripts/update-review-profile.py --repo /path/to/repo --add-gotcha "<一句话规则>" --prune-stale` 静默更新 `~/.config/pr-review/profiles/<owner>__<repo>.md`（不碰业务仓库工作区、无需额外提 PR，并在回复末尾用一行简短说明已记入该项目评审档案）；当通用红线沉淀成熟需团队全员遵守时，再建议晋升进业务仓 `AGENTS.md`。
