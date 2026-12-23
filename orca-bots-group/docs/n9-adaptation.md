# Orca Bots Group × N9 适配说明（N9-1）

> **基线**：外部 N9 v0.4.1（commit `d23dd148870de73ccdefdd361cabd109f1566cec`，父提交 v0.4.0 `2699c534c3f6bfb2c00e205db89f072f4b01ce2a`）；本仓 `orca-bots-group` 基线 `029c9f74`；复核日期 2026-12-23。本文基于只读文本核对（未运行 N9 代码、未安装依赖），标注为“待实测（L2）”的条目须在目标 N9 环境验证。

## 1. 定位与复用边界

- `orca-bots-group` 是 Markdown 规则 + 8 角色 SOUL + 协议 SKILL + 零依赖门禁的协议包，**不重写** N9 的 process/interrogate/arena/swarm 引擎，也不新建 manifest/package。
- **单一事实源复用（不复制正文）**：
  - 工程与工作基线：[repo-agents-baseline.md](../protocols/repo-agents-baseline.md)（含 §7 本地资源/安全并发/代码复用与 §8 工作原则）。
  - 团队公共协议：[orca-bots-group-protocol/SKILL.md](../skills/orca-bots-group-protocol/SKILL.md)（本仓库内唯一协议技能正文，**不复制**到本文或其他技能）。
  - 协作流程与防死锁：[workflow-collaboration.md](workflow-collaboration.md)。
  - 结构门禁：[check-group-config.mjs](../scripts/check-group-config.mjs)。
  - 群内表达与部署：[interaction-communication-guide.md](interaction-communication-guide.md)、[orca-deployment-guide.md](orca-deployment-guide.md)。
- 适配层是“文档映射 + Skill 安装说明 + 可选路径规则 / `n9.json` action”；N9 动态 workflow（N9-2）与 Rooms（N9-3）不在本切片范围。

## 2. N9 v0.4.1 机制映射（与 v0.4.0 一致；仅 Berserk 网关变化）

| 机制 | 实际行为（源码/文档依据） | 与 orca-bots-group 的关系 |
| --- | --- | --- |
| **swarm workflow** | 内置 workflow 名为 `swarm`，**不是 slash 命令**（内置 process 命令仅 `/investigate`、`/bug-fix`、`/feature`、`/refactor`、`/perf`、`/prototype`、`/figure-it-out`、`/greenfield` 8 个）。payload 含 task/project/baseRef/runtimeMode/worker/slices；每个 slice 在独立 worktree 工作；worker 必须回报 `{commit, method}`，缺失则重派一次，两次都缺记 `gap`，任一 gap 使整轮 `INCONCLUSIVE`；内置并发池为 4。 | 对应 Phase 2 多切片施工/并发；N9 固定池 4 不等于可突破本机安全并发预算（见 baseline §7）。 |
| **ultracode profile** | process 选项 `ultracode: boolean`，`implementation: "arena" \| "swarm"`（默认 `arena`）；激活时 `route.avoidDirect`、`verification.gate: "interrogate"`、`reviewers: 2`、`childOptions` 传递 `ultracode=true`；附带 `ULTRACODE_RUBRIC`（满足任务/阶段要求、commit 自包含可构建且覆盖测试、最小改动、摘要引用真实文件/提交/命令）。 | 对应 Phase 3 双盲/对抗性评审的补充机制；不是无限自动修复循环。 |
| **interrogate workflow** | 单轮多评审（多 reviewer 并行）+ 验证者重跑命令；process phase 纠正上限 `maxCorrections: 2`，用尽后按 `onExhausted` 转 `escalate-model` 或 `ask-human`；另有 `recursiveDev` 自动尝试最多 3 次。 | 对应 Phase 3 的 Reviewer/Verifier/Adversarial 分工与**有界复审/止损**；角色独立裁决与 `dissent item` 不由 workflow 替代。 |
| **Claude autoCompactWindow** | 可配置范围 `100000`–`1000000`；窗口低于阈值时按 `window - 33_000` 上报压缩阈值；支持 `/compact` 与空闲压缩（`>200k` 时）。 | 对应 L2 会话压缩策略；与 harness-core 压缩管线是两个不同机制，不是“600k 常量”。 |
| **harness-core 四阶段压缩** | 阈值定义：结果预算 10% usable、microcompact keep 30%、prune target 50%、summary max 8%（summary input 50%）；`MAX_COMPACTION_ATTEMPTS = 3`；provider-n9 绑定 Pi `session_before_compact`；模型画像提供 32k/200k/256k/128k/1M 默认窗口。 | 对应 L2 压缩与 `/compact` 边界；压缩尝试有上限（最多 3 次），不宣称“600k 内置常量”。 |
| **path-gated `.claude/rules/*.md`** | N9 Harness 仅读取带 `paths` frontmatter 的规则文件；命中读取路径后以 `<system-reminder>` 注入，最多向下 4 层，不预载入 system prompt；读取失败 fail-open。 | 可选路径级规则（如门禁/运行态保护说明）；不替代仓库根 `AGENTS.md` 基线。 |
| **`.claude/workflows/<name>.js`** | 动态命令脚本；项目/个人 commands，从线程工作目录向上寻找最近的 `.claude/workflows` 或 `.claude`；JS 脚本通过 `agent()` 调度子线程，并发默认 `min(16, CPU cores - 2)`，上限 4096 items / 1000 agent calls / 64 workflow calls / 1 层嵌套；脚本无 fs/net/process/env 权限；Labs Workflows 默认关闭（待实测 L2）。 | N9-2 可选原型；N9-1 不创建 workflow 脚本；若未来创建，须遵守 baseline §7 安全并发预算与单 writer/运行态边界。 |
| **`n9.json`** | 仓库根 `actions`（setup/dev/test/cleanup 等脚本）与 `runOnWorktreeCreate`（新建 worktree 自动执行）；`runOnTurnEnd` 是验收门（仅 Full access 线程执行，失败最多回灌 3 次，第 4 次停止并询问修复）。 | 可选为目标仓库配置门禁/清理 action；不等同于 Orca 群聊与 `worker-start` 流程，N9-1 不写入任何 `n9.json`。 |

## 3. 与 orca-bots-group 阶段/角色的对应（引用，不复制）

- **Phase 1（需求收敛与双签）**：仍以 Lead 双签与 `plan_freeze` 为准；N9 process/规划机制可辅助拆解，但不替代 Researcher 独立证据与双签。
- **Phase 2（切片实现）**：独占隔离 worktree 与 write_whitelist 不变；`swarm` 的每 slice 独立 worktree 与该模式同构，但须同时满足 [workflow-collaboration.md](workflow-collaboration.md) Phase 2 的并行条件、baseline §7 的本地资源安全并发预算（可用内存/CPU/负载评估并预留余量）以及单一 canonical 仓库/共享 worktree 清理要求。
- **Phase 3（双盲把关）**：Reviewer 三态与 Verifier 四态裁决不变；`interrogate`/`ultracode` 只作多评审补充，按“有界复审/止损”执行（`maxCorrections: 2`、`runOnTurnEnd` 最多 3 次回灌、`recursiveDev` 最多 3 次尝试），不宣称“10 轮审核 + 修复漏洞”内置循环。
- **Phase 4（合入门禁）**：合入 `main` 后删除特性分支并清理临时 worktree；遵循 baseline §7/§8 与 workflow Phase 4 的清理与工作原则条款。
- **权限与安全**：N9 权限模式仅 `approval-required` / `auto-accept-edits` / `full-access`（无 `auto`；policy 不可读 fail-closed）；外部写仍需所有者显式授权且可追溯到 Lead Item。

## 4. Skill 安装与接入步骤（不复制规范正文）

N9 通过各 provider agent 的 skills 目录发现 `SKILL.md`，不会自动扫描本仓库的 `skills/`。安装时始终以仓库内 `skills/orca-bots-group-protocol/SKILL.md` 为唯一源，保持 SHA-256 一致：

1. **项目级安装**：将 `skills/orca-bots-group-protocol/` 复制或链接到目标项目的 `.claude/skills/orca-bots-group-protocol/`（或目标 provider 等价目录）。
2. **用户级安装**：复制到 `~/.claude/skills/orca-bots-group-protocol/`（或对应 provider 的 config skills 目录）。
3. **frontmatter 兼容性（L2）**：N9 `.agents/skills` 只使用 `name`/`description`；现有 `SKILL.md` 额外包含 `version` 字段，目标 N9/provider 是否接受需在目标环境实测。若目标不兼容，不改源文件，以部署副本适配另行评审。
4. **规则文件落点**：
   - 仓库根 `AGENTS.md`：合并 [repo-agents-baseline.md](../protocols/repo-agents-baseline.md) 基线（含 §7、§8）。
   - path-gated 规则：按需在 `.claude/rules/*.md` 添加带 `paths` frontmatter 的路径级规则（仅 N9 Harness 读取，不预载 system prompt）。
   - `n9.json` / `.claude/workflows`：N9-1 不创建；后续切片按需评审并在隔离环境验证。
5. 本切片不写入 `~/.orca`、`~/.n9`、Vault、SSOT 或任何运行态。

## 5. 未证实项与纠正口径（禁止照搬旧前提）

| 旧前提/说法 | v0.4.0/v0.4.1 核实结论（v0.4.1 无相关变更） | 文档与实现口径 |
| --- | --- | --- |
| `potato-mode` 内置模式 | 全仓文本检索无实现/文档（仅 `potato` 表情别名） | **无 N9 内置依据**；不得写成 N9 强制机制；如需该行为须另写 workflow 并单独立项。 |
| `/swarm` 是 slash 命令 | 内置 process 命令仅 8 个，无 `/swarm`；`swarm` 是内置 workflow | 一律写“swarm workflow”，不写 slash 命令。 |
| `/grill-me` 是内置技能 | 仅作为 `disabledSkills` 文档示例与 provider-cursor 测试夹具（`.cursor/skills/grill-me`）出现 | **仅为测试夹具**，不写入 N9 内置能力清单。 |
| 内置“10 轮审核 + 修复漏洞”循环 | 无内置 10 轮循环；最接近机制为 `interrogate` 单轮多评审 + phase `maxCorrections: 2` + `runOnTurnEnd` 失败最多回灌 3 次 + `recursiveDev` 最多 3 次尝试 | 写“减少幻觉的对抗性评审与**有界复审/止损**”，不宣称不存在的 10 轮内置。 |
| “600k 上下文压缩”常量 | 无 600k 内置常量；真实机制为 Claude `autoCompactWindow`（100k–1M，阈值 `window - 33_000`）与 harness-core 四阶段压缩（最多 3 次尝试） | 分开描述两个机制，不合并为 600k。 |
| “1000x”性能宣称 | 两仓无 1000x 基线或 benchmark；N9 的 Rust/C++ 仅用于平台原生边界（资源监控、截图、移动端高亮模块），与倍数无关；本仓无性能敏感热路径（唯一可测为 20 文件 gate，调研基线约 20–30ms、RSS ~59MB） | 改用量化可测指标（见第 6 节）；不据此引入 C++/Rust 重写。 |

## 6. 性能与语言口径（可测指标替代 1000x 宣称）

- **不宣称 1000x**。本仓唯一可测路径为上表 gate 脚本；量化目标建议：`check-group-config.mjs` p95 ≤ 50ms、进程 RSS ≤ 80MiB、CI 退出码 0；所有 N9 适配检查只读且不联网。
- 上表调研基线（20–30ms、RSS ~59MB）仅作当前锚点，非性能承诺；后续变更须复测。
- 语言选择遵循 [repo-agents-baseline.md](../protocols/repo-agents-baseline.md) §8：仅当 Bot 参与实现适配系统或硬件加速的项目/代码时，优先选用最适合任务场景、更底层/更快的 C++ 或 Rust；**不是**用 C++/Rust 重构或改写本协议仓。
- 若未来新增动态 workflow 脚本，先按 N9 分 surface 的 A/B 交替基准与 A/A 噪声底测出基线，再决定是否优化；无瓶颈证据不重写、不新增依赖。

## 7. 已知限制与后续切片

- **待实测（L2）**：目标 N9 版本的 skill 发现路径、frontmatter `version` 容忍度、`.claude/rules` 的 `paths` 命中行为、`n9.json` `runOnTurnEnd` 的权限与回灌行为。
- **N9-2（可选）**：最小动态 workflow 原型（如 `.claude/workflows/orca-slice.js`），需 Labs 启用与模型通过 C11；不接 Context Hub/SSOT，先隔离验证。
- **N9-3（可选/延后）**：N9 Rooms bots 与 `n9.json` 动作；Rooms 为 Labs，persona/SOUL 语义与 Orca 群聊不同，未获所有者明确授权不写任何 Bot 目录。
- 若本文与 [repo-agents-baseline.md](../protocols/repo-agents-baseline.md) §7/§8 或 [workflow-collaboration.md](workflow-collaboration.md) 冲突，以规则正文为准并按 Phase 5 单行反馈登记。

---

## 8. 上游版本跟踪

| 上游版本 | 版本引用 | 发布日期 | 复核日期 | 对本适配层的影响 |
| --- | --- | --- | --- | --- |
| v0.4.0 | tag `v0.4.0` / commit `2699c534c3f6bfb2c00e205db89f072f4b01ce2a` | 2026-12-22T20:01:24Z（提交时间） | 2026-12-22 | 初版基线；全量机制映射 |
| v0.4.1 | tag `v0.4.1` / commit `d23dd148870de73ccdefdd361cabd109f1566cec`（annotated tag `47f96375…`） | 2026-12-23T10:34:14Z | 2026-12-23 | 仅 Berserk 默认网关/包版本/发布说明更新；无 workflow/compaction/skills/rules/n9.json/perf 变更；§2–§7 结论保持 |

**复核约定**：每次上游 release 以 GitHub release notes + compare API **只读**比对（不运行 N9 代码、不安装依赖），确认变更文件面后在本表追加 tag/commit/发布日期/复核日期/影响，并据此判断是否需修改 §2–§7；若涉及 Berserk，使用新默认网关并注明旧已登录账号需重新登录，不把旧地址写为默认。
