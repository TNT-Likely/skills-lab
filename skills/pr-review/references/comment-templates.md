# 评审汇报、GitHub 批注与仓内 `.agents/review.md` 模板

---

## 1. 会话内汇报模板

### 1.1 Mode A · 多 PR 批量盘点与合并顺序总表

```markdown
盘点了 `<org>/<repo>` 待审 PR 共 **N 个**（已剔除已关闭/被取代的 `#<old>`）：

| 建议顺序 | PR | 标题 | CI / 冲突状态 | 架构合理性 | 评审结论 |
| :---: | --- | --- | --- | --- | --- |
| **1** | [#<num>](<url>) | `<title>` | 全绿 / 无冲突 | 合理 | **Approve（建议最先合入）** |
| **2** | [#<num>](<url>) | `<title>` | 全绿 / 无冲突 | 过渡桥接（可控） | **Request Changes / 建议转 Draft** |

---

### 逐单深度评审

#### 1. [PR #<num>](<url>) —— <一句话意图>
- **结论**：**<Approve | Approve + 上线前置门禁 | Hold · 建议转 Draft | Request Changes>**
- **架构与合理性判断**：<1–3 句回答「PR 本身合理吗」：职责边界、跨仓时序、有无 SPOF/半提交/部署尾巴>
- **问题与建议（按优先级）**：
  1. **【P0 · 阻塞】<问题标题>**
     - **位置**：`<相对路径>:<行号>`（本地已存在文件附可点击链接）
     - **根因链路**：<简明复现与触发条件>
     - **修复建议**：<最小可行修法与需补测试>
```

### 1.2 Mode C · 增量复审回执模板

```markdown
复审 [#<num>](<url>) 最新提交 `<new_sha>`（对比前次 `<prev_sha>`）：**代码层面已可合入 / 仍有 N 项未闭环**。

- **前序问题核销**：
  - [x] `<问题 1>`：已在 `<file>:<line>` 修复，新增 `<test>` 覆盖，无跷跷板回归；
- **门禁与冲突**：`<new_sha>` 远端必跑门禁全绿，与最新 `<base>`（`<base_sha>`）`merge-tree` 零冲突。
- **上线前置提醒（若有）**：<仅列不阻塞合入主干、但发版前必做的环境/数据动作>。
```

---

## 2. 发往 GitHub 的 Review 评论与行级批注规范

发往 GitHub 的评审 JSON（供 `check-review-hygiene.py` 校验）结构示例：

```json
{
  "verdict": "comment",
  "expectedHeadSha": "0123456789abcdef0123456789abcdef01234567",
  "body": "## 评审意见（结论：暂缓合入，建议先处理 P0/P1）\n\n### 做得好的地方\n- ...\n\n### 需处理的问题（按优先级）\n1. **【P0 · 阻塞】...**\n   - 位置：`server/example.ts:120-135`\n   - 原因与修法：...",
  "comments": [
    {
      "path": "server/example.ts",
      "startLine": 120,
      "line": 135,
      "side": "new",
      "body": "【P0】此处拦截了全局入口，会导致 `POST /api/users` 新建用户回滚失败。建议改为在路由层精准拦截重置密码端点，并补充新建用户回归测试。"
    }
  ]
}
```

### 写作硬约束
1. **零本机痕迹与零私有泄漏**：GitHub 评论中一律使用仓库相对路径 `` `path/to/file.ts:120-135` ``，**严禁**出现 `file://`、`/Users/...`、内部飞书链接、真实密钥/IP 口令或任何 AI 工具署名。
2. **先肯定有效工作，再给可执行证据链**：指出问题时写清「触发路径 → 实际后果 → 具体修复方向 → 建议补充的测试」，不发空洞套话。
3. **行级批注精准挂点**：只对 P0/P1（及极易顺手修的明确代码瑕疵）挂 inline thread，方便作者逐条回复与核销（Resolve）；架构讨论与跨文件部署提醒放在顶层 Review `body` 中。

---

## 3. 双区项目评审档案上半区提炼模板（供 `update-review-profile.py --upper-file` 使用）

当 `collect-pr-context.py` 提示 `[PROFILE_NEEDS_SYNTHESIS]`（`MISSING` 或 `STALE_CHARTER`）时，精读目标仓库宪章后按以下 30–50 行高密度结构写入临时文件并传给 `update-review-profile.py --upper-file`（脚本会自动包上 frontmatter `charter_hash`、双区标记并保留下半区历史暗坑）：

```markdown
## 1. 项目极性开关（Polarity Switches）

- **协议与接口兼容性**：<例如：对外 SDK 严守 SemVer 向后兼容 | 上位机/内部联调期不留旧字段兼容死代码，直接净替换并同步文档>
- **存储与 Schema 演进**：<例如：投产后仅允许追加前向兼容迁移并配可逆 `down` | 投产前原地维护唯一单文件基线迁移，发版需注意存量库 checksum 切流 | 无数据库>
- **分层与依赖红线**：<例如：`packages/contracts` 与 `packages/web-sdk` 保持零后端运行时与零重框架泄漏；核心源码单文件硬上限 800 行>
- **故障容错与降级**：<例如：鉴权与付费调用一律 Fail-Closed（未知结果进 `uncertain` 禁盲重试）；外部遥测摘要查询优雅降级为 `unavailable` 且记录原因>

## 2. 常驻透镜、门禁与跨仓拓扑

- **常驻领域透镜**：`<从 L1-ui-client / L2-backend-data / L3-ai-agent / L4-hardware-protocol / L5-sdk-library / L6-infra-deploy 中选 1-3 项>`
- **必过硬门禁**：`<例如：pnpm typecheck、pnpm contracts:check、node scripts/check-arch.mjs>`
- **核心咽喉路径**：`<例如：server/config/auth.ts、database/main/migrations/*、deploy/*>`
- **跨仓关联拓扑**：`<单仓独立 | 关联上游 org/upstream-repo 与下游客户端 org/client-repo，改协议必查三端对齐与滚动上线顺序>`
```
