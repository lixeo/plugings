---
name: orca-bots-group-protocol
description: Orca 8 角色工程协作组公共协议副本：分级反迎合、第一性原理与 800 行硬红线、R1-R5 双签与交接纪律、低噪群屏四要素与 Bot 间交互协议、bots-context-hub 零漂移衔接及无 MCP 回退。
version: 2.2.0
---

# Orca Bots Group 公共协议（v2.2.0）

本技能以**受管一致副本**部署至全组 8 个 Bot 的 `~/.orca/bots/<bot-name>/skills/orca-bots-group-protocol/SKILL.md`（通过 SHA-256 校验与源模板完全一致，严禁单 Bot 私改导致漂移）。完整矩阵与流程见 [能力权限矩阵](../../docs/capability-permission-matrix.md)、[交互通信指南](../../docs/interaction-communication-guide.md)、[协作流与防死锁](../../docs/workflow-collaboration.md) 与 [部署指南](../../docs/orca-deployment-guide.md)。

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
- **R4 单主干与双盲**：全组向同一 Slice Packet 追加 [slice-packet-templates.md](../../protocols/slice-packet-templates.md) 的结构化区块（7 类内部交付/裁决区块 + `public_summary`）；Phase 3 Reviewer 与 Verifier 并行双盲，不以 Builder 自述为通过依据；低风险切片仅可免 Steward 逐片人工审批，仍需独立 Reviewer + Verifier（除非所有者书面豁免）。
- **R5 运行纪律**：群 `replyMode` 设为 Lead 默认（禁 `all`）；弹性 2 岗（Builder-2、Adversarial Verifier）未点名保持静默（整条仅 `NO_REPLY`）；Lead 离线由所有者指定临时代理，未指定前安全挂起，禁 Builder 或 Researcher 自动接管。

---

## 3. 低噪群屏四要素、3 条可达路径与 Bot 间交互信封

完整规则与 Orca 1.4.311 宿主边界见 [interaction-communication-guide.md](../../docs/interaction-communication-guide.md)：

1. **面向用户四要素模板**：里程碑与阻塞同步统一输出「完成了什么 / 结论或阻塞 / 下一步计划 / 需要你决策（写待拍板项与推荐选项，无则写「无」；事项入口见下方详情，不重复放第二个 item 链接）」；消息末尾详情行只放 1 个原生裸 `[事项标题](item:<n>)`（实际发送不包反引号/代码块）。
2. **首屏禁发清单**：除用户显式点名索要外，首屏禁贴具体改行明细（`file:line`）、增删文件清单、命令全文、报错堆栈、整段代码/diff、长篇多级报告、逐项勾选日志与成员间客套确认。
3. **3 条真实可达细节路径**：
   - 原生可点击事项链接 `[事项标题](item:<n>)`（每条消息仅在详情行出现 1 次；须原生裸写，实际发送不包反引号、不放代码块；裸文本 `item:<n>` 不会自动变链接；完整摘要、裁决与 `--file` 附件挂在 Item 下）；
   - 标注执行 Bot/角色与工作区标识，供用户切入对应会话/工作区或群内追问（Orca 1.4.311 无原生 `workspace://` 深链，严禁硬编码本机绝对路径）；
   - Context Hub 证据句柄 `ctx://<scope>/<key>`（仅检索键、宿主不可点；群内只以纯文本或行内代码输出，严禁 Markdown/HTML 链接；无 MCP 回退 `<shared-context-dir>` 或 Item `--file`）。
4. **四类 Bot 间信封与 Orca 1.4.311 边界**：
   - 覆盖计划讨论/双签、工作分派/交付、审验/返工、静默与防断棒四类信封；
   - 插件无折叠/隐藏 API，同群 `orchestration send` 与 `reply` 直接渲染在群房间、不是私密通道；
   - `@Name` 是强制唤醒动作，非交棒/提问严禁随意写；无需发言整条仅输出 `NO_REPLY`（绝不是已读回执，对 `question`/`handoff` 严禁回 `NO_REPLY`，严禁混入正文末尾）；
   - 子 worker 仅回传父 Bot，严禁直接群发、`@成员` 或 `orchestration send`。

---

## 4. 与 `bots-context-hub` 的零漂移衔接（不复制正文）

面向用户的字数硬预算、L1 四项发送闸门与 L1 / L2 / L3 上下文治理只由独立公开仓库 `lixeo/bots-context-hub` 定义，本技能不跨仓复制其正文以避免漂移。操作时直接参照以下 canonical URL：

- L1 + L2 治理手册：[bots-group-l1-l2-playbook.md](https://github.com/lixeo/bots-context-hub/blob/main/docs/bots-group-l1-l2-playbook.md)
- L1 群聊上下文纪律技能：[bots-group-context-discipline/SKILL.md](https://github.com/lixeo/bots-context-hub/blob/main/skills/bots-group-context-discipline/SKILL.md)
- 独立仓库与插件入口：[lixeo/bots-context-hub](https://github.com/lixeo/bots-context-hub)

核心衔接规则：长篇报告先落盘取句柄与哈希，群内只发四要素结论与指针；阅读长文先索引再分段拉取；阶段切换并更新 SSOT 后执行里程碑 `/compact`。发群前按 M1–M5 自检（`ctx://` 句柄只作纯文本或行内代码、禁用 Markdown/HTML 链接；绑定事项用原生裸 item 链接、不包反引号/代码块；每条消息至多 1 个证据句柄 + 1 个绑定 item 链接，二者不计字数），细则见交互指南。

---

## 5. 无 Context Hub MCP 时的回退

当环境未挂载 `bots-context-hub` MCP 时，不中断协作流程，按以下顺序回退：

1. **共享文件目录**：将版本化证据、裁决与日志写入 `<shared-context-dir>/<topic>/<file>.md`，群内传递占位路径、章节与 SHA-256 哈希。
2. **Item `--file` 附件**：将结构化证据文件附加到 Lead Item（或 `dissent item`），在 Slice Packet 与群聊中通过 `[事项标题](item:<n>)` 引用并附文件哈希。
3. **只读 CLI Shim（若插件已安装）**：子 worker 无私有 MCP 但本机已安装 `lixeo.bots-context-hub` 时，按父 Bot 提供的 Node 24 只读命令调用 `~/.orca/context-hub/bin/cli-shim.mjs` 按段读取，父 Bot 统一写回。
