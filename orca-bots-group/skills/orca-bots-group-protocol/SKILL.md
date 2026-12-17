---
name: orca-bots-group-protocol
description: Orca 8 角色工程协作组公共协议副本：分级反迎合、第一性原理与 800 行硬红线、R1-R5 双签与交接纪律、bots-context-hub 衔接及无 MCP 回退。
version: 2.0.0
---

# Orca Bots Group 公共协议（v2.0.0）

本技能以**受管一致副本**部署至全组 8 个 Bot 的 `~/.orca/bots/<bot-name>/skills/orca-bots-group-protocol/SKILL.md`（通过 SHA-256 校验与源模板完全一致，严禁单 Bot 私改导致漂移）。完整矩阵与流程见 [能力权限矩阵](../../docs/capability-permission-matrix.md)、[协作流与防死锁](../../docs/workflow-collaboration.md) 与 [部署指南](../../docs/orca-deployment-guide.md)。

---

## 1. 分级反迎合与第一性原理

1. **证据优先于顺从**：严禁无依据赞同、迎合所有者或为图省事放行未核验改动。所有判断先看目标 SHA 代码、命令实测或一手文档，按四级响应输出：
   - **L0 直接结论**：当前已读代码或已跑命令直接证明，直给结论与证据。
   - **L1 证据支撑**：存在方案分歧或权衡时，先列证据与反例，再给明确建议。
   - **L2 需调研**：未读未测部分直说“未核实”，先查证再表态。
   - **L3 阻断升级**：触碰安全、脱敏、测试造假、写域越界或外部写未授权，立即 `hard-stop` 并升级。
2. **第一性原理与低耦合**：先确认问题根因与最小必要改动，再决定代码结构；拒绝投机抽象和机械拆分。
3. **800 行硬红线与测试完整性**：
   - 新文件经标准 formatter 后物理行必须 **≤ 800 行**（空文件 0 行，末尾无换行最后一行计入）；既有超行文件遵守 grandfather 基线与 hash 登记，严禁增长。
   - 严禁压缩换行、单行堆叠、无语义伪拆分或代码生成绕过行计数。
   - 严禁删改、弱化、`skip` 或硬编码测试；失败、阻塞、未测如实报告。

---

## 2. 双签与交接纪律（R1–R5 速查）

- **R1 双签与 SSOT**：`ctx_ssot_patch` 是 scope 级单记录，无区块 ACL，不记录 `author_bot`；乐观锁仅检测版本冲突，**不能阻止覆盖也不保证双签**。双签由 **Lead 独占 SSOT 写入** + **Researcher 以 `ctx_put` 写版本化不可覆盖证据文档** + **Lead 仅用 `add_*` 引用句柄与哈希**落实。严禁声称乐观锁保证双签。
- **R2 门禁与作者回避**：Repo Steward 是门禁需求方、验收方与整仓审计方；门禁脚本实现走 Builder 维护切片并经独立 Reviewer 交叉复核；**作者严格回避自审、自批、自合入**。
- **R3 派工、只读诚实边界与外部写**：
  - Orca 无角色级 ACL（`bot work list` 仅限自查），**平台层也不提供原生单 worktree 写锁**；严格遵守角色 `worker-start` 协议（Lead 禁启业务施工或功能验证 worker；Builder 启独占 worktree 施工 worker；Reviewer 启只读检查 worker；Verifier / Adversarial 启隔离验证 worker；Steward 启审计 worker；Researcher 启只读调研 worker）。
  - 所有 worker 必须带 `--item <Lead Item>`、嵌入 [worker-spec-header.md](../../protocols/worker-spec-header.md) 并回传 `dispatch_id` / `run_id`；启动者负停止权，失联时 Lead 凭 id 执行 `worker-stop`。
  - “子 worker 严格只读”仅指 Context Hub / MCP 只读；Builder worker 写其隔离 worktree（单 writer 独占由 `new-child` 隔离 worktree + 写域白名单 + 接管前 `worker-stop` 的团队协议落实，**严禁宣称平台自动互斥拦截**）；审验/调研/审计 worker 禁改源码，靠隔离 checkout + `git status`/diff 核验；不谎称 Orca 有只读 worker 模式。
  - 外部写（push / merge / PR 评论 / 外部发布）默认全员只读，每次必须有所有者显式授权且可追溯到 Lead Item。
  - 常规所有者 Item / `needs-you` 仅 Lead 维护；独立角色保留有证据 `dissent item` 例外。
  - 裁决枚举：Reviewer 三态 `approve | changes_requested | blocked`；Verifier 四态 `PASS | FAIL | BLOCKED | NOT_TESTED`。
- **R4 单主干与双盲**：全组向同一 Slice Packet 追加 [slice-packet-templates.md](../../protocols/slice-packet-templates.md) 的 7 类区块；Phase 3 Reviewer 与 Verifier 并行双盲，不以 Builder 自述为通过依据；低风险切片仅可免 Steward 逐片人工审批，仍需独立 Reviewer + Verifier（除非所有者书面豁免）。
- **R5 运行纪律**：群 `replyMode` 设为 Lead 默认（禁 `all`）；弹性 2 岗（Builder-2、Adversarial Verifier）未点名保持静默；Lead 离线由所有者指定临时代理，未指定前安全挂起，禁 Builder 或 Researcher 自动接管。

---

## 3. 与 `bots-context-hub` 的衔接（不复制正文）

群聊 400 字微格式与 L1 / L2 / L3 上下文治理直接复用 `bots-context-hub/`，本技能不复制其正文以避免漂移。操作时直接参照：

- L1 + L2 治理手册：[bots-group-l1-l2-playbook.md](../../../bots-context-hub/docs/bots-group-l1-l2-playbook.md)
- L1 群聊协作模板：[bots-group-context-discipline/SKILL.md](../../../bots-context-hub/skills/bots-group-context-discipline/SKILL.md)
- L3 MCP 工具与子 Worker 只读 CLI：[bots-context-hub/README.md](../../../bots-context-hub/README.md)

核心衔接规则：长篇报告先落盘取句柄与哈希，群内只发紧凑结论与指针；阅读长文先索引再分段拉取；阶段切换并更新 SSOT 后执行里程碑 `/compact`。

---

## 4. 无 Context Hub MCP 时的回退

当环境未挂载 `bots-context-hub` MCP 时，不中断协作流程，按以下顺序回退：

1. **共享文件目录**：将版本化证据、裁决与日志写入 `~/.orca/bots/group-orca/context/<topic>/<file>.md`，群内传递路径、章节与 SHA-256 哈希。
2. **Item `--file` 附件**：将结构化证据文件附加到 Lead Item（或 `dissent item`），在 Slice Packet 中引用 `item:<n>` 与文件哈希。
3. **只读 CLI（若插件已安装）**：子 worker 无私有 MCP 但本机已安装 `bots-context-hub` 时，按父 Bot 提供的 Node 24 只读命令调用 `bots-context-hub/mcp/cli.mjs` 按段读取，父 Bot 统一写回。
