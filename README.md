# skills-lab

一个可以持续收集、验证和分享 Agent Skills 的小仓库。每个 Skill 都放在 `skills/<name>/` 下，默认中文，英文说明放在对应的 `README.en.md` 或仓库级英文文档中。

当前收录的 Skills：

- [`portal-dashboard`](skills/portal-dashboard/SKILL.md)：一套「Clash 面板风」的文档优先门户视觉系统（暖灰底、近白卡片、iOS 蓝、大圆角胶囊、tabular 数字），用于本地知识库 / 脚本门户首页。附带 [`assets/starter.html`](skills/portal-dashboard/assets/starter.html) 自包含起步模板（零依赖、file:// 直开）与 [`references/measurements.md`](skills/portal-dashboard/references/measurements.md) 采样记录。
- [`pr-evidence`](skills/pr-evidence/SKILL.md)：跨项目通用的 Pull Request 交付工作流——自动探测仓库基线与门禁、通过临时孤立 worktree（`pr-assets/<slug>`）零污染上传实测截图/录屏、按基线净变更组织证据正文、跑脱敏/路径/标题自检（[`scripts/check-pr-hygiene.py`](skills/pr-evidence/scripts/check-pr-hygiene.py)），并按需盯完 CI 自动 Squash merge。
- [`pr-review`](skills/pr-review/SKILL.md)：跨项目自适应的 Pull Request 深度评审与合并编排工作流——零工作区污染提取净变更与冲突矩阵、反向扫描删改配置在未改动文件中的残留断层（[`scripts/collect-pr-context.py`](skills/pr-review/scripts/collect-pr-context.py)）、按技术栈动态挂载 6 大领域透镜、通过宪章指纹缓存自动合成与增量演进 `~/.config/pr-review/profiles/` 双区项目评审档案（[`scripts/update-review-profile.py`](skills/pr-review/scripts/update-review-profile.py)），并在发送评论前执行脱敏与 Diff 行号合法性硬校验（[`scripts/check-review-hygiene.py`](skills/pr-review/scripts/check-review-hygiene.py)）。

## 参考示例（Archify）

[`examples/mfg-procurement-to-assembly.html`](examples/mfg-procurement-to-assembly.html) 与 [`examples/mfg-vcu-after-sales-replacement.html`](examples/mfg-vcu-after-sales-replacement.html) 是两张脱敏的制造流程示例，由开源 [`archify`](https://github.com/tt-a1i/archify) 3.x 生成，作为交互式架构图 / 流程图的视觉与交互基线。它们不是本仓库维护的 Skill；安装与用法见 Archify 仓库：

```bash
npx -y skills@latest add https://archify.si --skill archify --agent claude-code --global --copy --yes
node <installed-path>/bin/archify.mjs doctor
```

示例只使用合成业务数据，不包含飞书地址、访问令牌或内部路径。本地预览：

```bash
python3 -m http.server 8792 --directory examples
# 浏览器打开 http://127.0.0.1:8792/mfg-procurement-to-assembly.html
```

## 安装

### 通用安装（推荐）

跨 Agent 用 [`npx skills`](https://skills.sh)，默认软链：一份 canonical 副本在 `~/.agents/skills/<name>`，Claude Code 通过 `~/.claude/skills/<name>` 链过去。

```bash
# 全部技能 → Claude Code + Codex
npx skills add TNT-Likely/skills-lab -g -a claude-code -a codex --skill '*' -y

# 只装 portal-dashboard
npx skills add TNT-Likely/skills-lab --skill portal-dashboard -g -a claude-code -a codex -y

# 仓库更新后（全局安装）
npx skills update -g
```

`--copy` 可改为复制；复制模式同样用 `npx skills update` 同步，不是重新安装。

### Claude Code 插件市场

```text
/plugin marketplace add TNT-Likely/skills-lab
/plugin install portal-dashboard@skills-lab
```

由 Claude Code 的 `/plugin` 管理更新；Claude Code 用户不需要再跑 `npx skills`。

### 本地开发（直链仓库）

```bash
git clone https://github.com/tnt-likely/skills-lab.git
cd skills-lab
./scripts/install.sh                   # 全部技能 → ~/.agents / ~/.claude / ~/.codex / ~/.gemini/config
./scripts/install.sh pr-evidence       # 只装一个
./scripts/install.sh --copy            # 需要独立副本时
```

工作树就是源：改文件或 `git pull` 后，新开 Agent 会话即生效，**不需要 update**。适合自己持续编辑；对外分发用上面的 `npx skills` 或插件市场。

- 默认软链而不是硬链：git 拉取/切换会替换文件 inode，硬链会失效，也覆盖不了之后新增的 `assets/`、`references/`。
- 同名目录已存在时脚本拒绝覆盖；确认后用 `--force`。
- 多技能仓库不保留根 `SKILL.md`：`npx skills` 遇到根技能时只识别它、忽略 `skills/`。每个技能都在 `skills/<name>/SKILL.md`。

## 目录

```text
skills-lab/
├── README.md
├── README.en.md
├── .claude-plugin/
│   └── marketplace.json
├── skills/
│   ├── portal-dashboard/
│   │   ├── SKILL.md
│   │   ├── assets/
│   │   │   └── starter.html
│   │   └── references/
│   │       └── measurements.md
│   ├── pr-evidence/
│   │   ├── SKILL.md
│   │   ├── references/
│   │   │   └── pr-body-template.md
│   │   └── scripts/
│   │       ├── check-pr-hygiene.py
│   │       └── upload-pr-assets.sh
│   └── pr-review/
│       ├── SKILL.md
│       ├── references/
│       │   ├── comment-templates.md
│       │   ├── domain-lenses.md
│       │   └── universal-framework.md
│       └── scripts/
│           ├── check-review-hygiene.py
│           ├── collect-pr-context.py
│           └── update-review-profile.py
├── examples/
│   ├── demo.gif
│   ├── mfg-procurement-to-assembly.html
│   ├── mfg-vcu-after-sales-replacement.html
│   ├── mfg-vcu-after-sales-implementation-plan.md
│   └── mfg-vcu-after-sales-implementation-plan.en.md
└── scripts/
    ├── install.sh
    └── validate.py
```

## 发布约定

示例必须使用合成数据。提交前检查 HTML、文档、图片和脚本中是否包含私有 URL、令牌、个人路径或未授权业务资料。

## License

MIT
