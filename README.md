# oldwinter/skills

我在用的 agent skills，大多是自己写的，少数是改过名的 fork。只收在用的：第三方 skill 直接从上游装，不在这里留副本。

## 装

按需安装单个 skill，不要整包安装：这个仓库只收在用的 skill，整包会把互为替代的条目一起装进去。

根目录的 skill 不需要 `--full-depth`：

```bash
npx --yes skills@latest add oldwinter/skills --skill done change-evidence
```

只有 `obsidian-skills/` 是嵌套目录，装其中的 skill 才需要带 `--full-depth`；要指定 harness 加 `--agent`，要装到全局加 `--global`：

```bash
npx --yes skills@latest add oldwinter/skills --skill to-note vault-moc canvas-atlas --global --agent claude-code --full-depth
```

- 下方 **手动引用** 类 skill（如 `done`、`oldwinter-mode`、`agent-autoresearch`、`loop-*` 等）只在显式 `/name` 或 `$name` 时触发；安装后不要去掉它们的 `disable-model-invocation: true`。
- `tdd-pstack` / `teach-pstack` 是上游 `tdd` / `teach` 的改名 fork，和同名上游能力二选一，不要同时安装。
- 装完在新会话里确认目标 skills 目录下有该 skill；模型自动上下文里看不到手动引用类 skill 属于预期。

### Loop 套装（唯一要整组装的一组）

`loop-kit` 是底座，另外三个是它驱动的一拍循环，四个必须装在同一个 skills 目录下（它们互相用相对路径引用）。一键装齐：

```bash
npx --yes skills@latest add oldwinter/skills --skill loop-kit loop-triage-github loop-watch-social loop-nightly-review --agent claude-code
```

然后在目标项目里初始化一次（幂等，可重复跑）：

```bash
python3 .claude/skills/loop-kit/scripts/loopkit.py init
python3 .claude/skills/loop-kit/scripts/loopkit.py doctor
```

`init` 从 `git remote` 认出仓库名，要覆盖就加 `--repo owner/name`；它会写 `.loop/config.json`、`LESSONS.md`、验收规则文件、`AGENTS.md` 里的接线块，并在仓库外建状态目录和 Reply Desk。`doctor` 逐行 `PASS`/`WARN`/`FAIL`/`SKIP`，有 `FAIL` 就别急着开定时器。之后每个循环一个会话：

```text
/loop 30m /loop-triage-github
/loop 60m /loop-watch-social
/loop 24h /loop-nightly-review
```

调度器换成别的 harness 也行，见 `loop-kit/references/harnesses.md`（Claude Code `/loop`、DSH 定时任务、cron、systemd、任务计划程序）。

## Skills

每个 skill 二选一，规则和两处标记见 [AGENTS.md](AGENTS.md) 的 **Skill invocation**：

- **自动引用**（model-invoked）——模型可在合适时机自行触发；`SKILL.md` 不写 `disable-model-invocation`，`agents/openai.yaml` 里 `policy.allow_implicit_invocation: true`。
- **手动引用**（user-invoked）——只有你显式 `/name` 或 `$name` 才会跑；`SKILL.md` 写 `disable-model-invocation: true`，`agents/openai.yaml` 里 `policy.allow_implicit_invocation: false`。

### 自动引用（模型可自行触发）

- **agent-harness-repair** — 诊断并修复本机 coding-agent CLI/harness 安装：自更新、npm/pnpm 鉴权、hook、PATH、MCP、配置解析。
- **skills-doctor** — 诊断 skill 执行所需的工具、身份、权限与运行时依赖；默认离线扫描，支持明确授权的只读探测，方便把工作流交给同事。
- **change-evidence** — 为非视觉交互、无障碍或行为类 bug 复现做轻量单路录屏或无头/CI trace 取证（不需要改前/改后并排视觉对比时使用；常规 UI/布局/视觉对比走 `visual-change-proof`）。
- **visual-change-proof** — 对 UI/UX、Web 与桌面/移动端视觉改动做改前/改后多视口真实渲染取证，输出并排对比图与 H.264 MP4 录屏；附 `scripts/compose-comparison.sh`。
- **visual-design-styles** — 11 套去 AI 味的精选视觉设计体系（Porcelain Editorial、Raycast、Linear、Terminal Grid TUI、Notion、Swiss Bold、Blueprint、Health Report、Lab Notes、Stepflow、Calm Green），含精确色板、字体、签名元素与前端/视频/PPT 落地手册。
- **ci-speed** — 审计 CI 的 queue/setup/work 三段耗时，再按数据削掉最大的一段：runner 与 job 图、更快的 lint/typecheck、测试分片、cache 预热、只跑受影响范围；附 `scripts/ci_audit.py`。
- **disk-cleanup** — 巡检 Linux 系统盘空间分布、按证据分级候选项并执行显式授权范围内的安全清理或 NAS 归档；附只读扫描脚本 `scripts/scan.py`。
- **nas-archive** — 将选定本地数据归档至 NAS 或挂载归档盘，先做完整性与恢复验证，再由独立授权决定是否清理源数据。
- **worktree-cleanup** — 审计并清理未使用的 Git / Orca worktree，保护活跃进程、本地数据与提交历史，遵循异步删除验收门禁。
- **orca-repo-consolidate** — 跨多机与 Orca 环境盘点并整理 GitLab/GitHub 仓库：统一根路径、扁平布局、symlink 回指、重复副本标记 `.stale`、按机归一化 remote 并修复失效的 Orca setup。
- **longform-fiction** — 长篇小说规划、起草与扩写：故事圣经、章节合同、并行写手、连续性合并、字数验收门。
- **tdd-pstack** — pstack 的 bug 修复 TDD：先写失败的回归测试再修（pstack-claude `tdd` 的改名 fork；与上游 `tdd` 二选一安装）。
- **teach-pstack** — pstack 的 teach：借 `how`、`why` 与 `unslop` 把代码讲明白（pstack-claude `teach` 的改名 fork；与上游 `teach` 二选一安装）。
- **windows-leftover-cleanup** — 清理已卸载软件或已消失磁盘留下的 Windows 残留：卸载项、Steam 库配置、防火墙规则、服务注册、文件关联、路径缓存和空目录。
- **windows-storage-audit** — 从卷根扫描 Windows 磁盘并解释物理占用与清理可行性，在显式授权下执行限定范围清理并输出前后取证；附只读扫描脚本 `scripts/scan_storage.py` 与系统采集脚本 `scripts/collect_system_storage.ps1`。
- **windows-junk-sweep** — Windows 全盘垃圾大扫除：并行分区扫描、四档风险分级、机械清单门禁与不跟随 junction/reparse point 的安全删除及逐项回执；附 `scripts/safe_delete.py`。
- **canvas-atlas** — 把代码仓库、笔记或研究材料整理成可逐层阅读的 Obsidian Canvas 知识地图。
- **to-note** — 把内容存成 Obsidian 库里的 Markdown 笔记。
- **vault-moc** — 在已有 Obsidian 库中生成或刷新 MOC 索引笔记，用真实 wikilink/backlink 取证。
- **orch-claude-pi-codex** — 固定四段 Orca 编排流水线（Claude 架构设计 → 多个 pi worker 并行实现 → codex 独立审查 → Claude 收口汇总）；仅在显式 `/orch-claude-pi-codex` 或明确指定该流水线时使用（其他多模型/多家族编排选角走 `swarm-cast`）。
- **swarm-cast** — 按 harness 能力与模型家族为多角色任务选角并通过 Orca 编排执行，保证单一产物单一写手与跨家族独立评审。

### 手动引用（只在显式 `/name` 或 `$name` 时触发）

- **done** — 收尾一次改动：验证、提交、开并合并 PR/MR、对齐 issue。
- **draft** — 将当前改动提交、rebase 到默认分支并推送为草稿 PR/MR，做轻量校验并关联或创建跟踪 issue，不等待远端 CI 也不合并。
- **oldwinter-mode** — oldwinter 的 agent 工作风格：极简中文指令、端到端执行、外科手术式改动、证据驱动验证与真源纪律。
- **deck-style-gallery** — 把一套中英双语 PPT 做成 HTML→PNG：先出第 1 页约 10 种风格让你挑，再把选中的风格做满全部页并打包 PPTX。用 Opus 5.5 效果最好，在 Codex 里用时记得切模型。
- **add-just-doctor** — 给仓库加 `just doctor`，检查本地 env 文件和它依赖的服务。
- **agent-autoresearch** — 与 harness 无关的 autoresearch 循环：改、量、留或回退、记录。
- **loop-kit** — 维护循环的公共底座：写 `.loop/config.json`、生成 `LESSONS.md` 与验收规则模板、接线 `AGENTS.md`，带 Reply Desk（对外动作的人工审批闸门）、`doctor` 自检和 tick 锁。装 loop 套装的第一个入口。
- **loop-triage-github** — GitHub 维护循环的一拍：只读自己的 PR，先复现、先写会失败的测试再修，跟到 CI/评审/合并，所有对外动作先落 Reply Desk 等批准；附事件监听脚本 `scripts/watch-prs.py`。
- **loop-watch-social** — 社区反馈循环的一拍：X/Discord/Reddit 先收集，用小模型过滤后再进主会话，修复真正上线后才回帖；对外回复同样走 Reply Desk。
- **loop-nightly-review** — 复盘循环的一拍：每晚看合并进 main 的提交，把踩过的坑写进 `LESSONS.md`，同一教训在 3 个不同日子出现就升级成硬规则，并顺手开一次清理 PR。

## Statistics

- **Skill directories**: 31
- **Unique names**: 31

## 校验

```bash
just check-all   # 全部门禁：check + doctor + test-skills，提 PR 前跑这个
just check        # README 列表与分组、frontmatter/描述/全量相对链接/openai.yaml/个人路径/脚本测试覆盖审计 + 纯 Python 夹具测试
just doctor       # 本地工具链健康：python3 / bash / git / just / CLAUDE.md 符号链接
just test-skills  # 通过 scripts/run-skill-tests 自动发现并运行所有 skill unittest 套件
```

`doctor` 每行一个检查项，状态为 `PASS` / `WARN` / `FAIL` / `SKIP`；有任何 `FAIL` 时退出码非零。`scripts/test-*` 已改为纯 Python（不再依赖 bash），但 `bash` 行仍会检查本机解析路径：Windows 上使用 skill hook 或 shell launcher 时需用 Git Bash，WSL 的 `bash` 不共享文件系统会触发 `WARN`。本仓库没有本地环境文件和环境化服务，对应行恒为 `SKIP`。

## License

[MIT](LICENSE). Skills are written for this repository unless a skill's own `LICENSE` or `NOTICE.md` says otherwise — the `tdd-pstack` and `teach-pstack` forks carry their own upstream MIT license and attribution.
