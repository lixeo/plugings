# 8 角色能力与权限矩阵

本文档定义 `orca-bots-group` 全组 8 个角色在 7 个维度上的职责与权限边界、RACI 分工以及全组必须遵守的 R1–R5 硬规则。流程与防死锁细则见 [workflow-collaboration.md](workflow-collaboration.md)，群内四要素表达与 Orca 1.4.311 通信边界见 [interaction-communication-guide.md](interaction-communication-guide.md)，部署落点见 [orca-deployment-guide.md](orca-deployment-guide.md)。

---

## 1. 8 角色 x 7 维能力与权限全景矩阵

| 角色 | 1. 核心职责与上下游联动 | 2. 代码仓库权限 | 3. Orca 编排 / `worker-start` 权限 | 4. Item 与外部写权限 | 5. Context Hub / 证据权限 | 6. 独立裁决权与升级通道 | 7. 群内表达与通道选择 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| **01 Lead**（核心） | 接收所有者意图，统筹切片范围与优先级；下游驱动 Researcher、Builder、Reviewer、Verifier、Steward，汇总回流与交付 | 只读核验；不写业务代码，不自审自验 | 仅限只读调研或非业务辅助 worker；**禁启业务施工或功能验证 worker**；可凭 `dispatch_id`/`run_id` 对失联 worker 执行 `worker-stop` | 唯一维护面向所有者的常规 Item 与 `needs-you`；外部写默认只读，需所有者显式授权 | **独占 `ctx_ssot_patch`** 写入 SSOT；读全库证据，仅用 `add_*` 引用他人 `ctx_put` 句柄与哈希 | 裁决优先级与范围取舍；无权覆盖 Reviewer/Verifier/Steward 的硬阻断，分歧升级所有者 | 唯一常规面向用户发言口：按四要素发里程碑摘要，常规决策统一随详情行发唯一 `[事项标题](item:<n>)` 卡片；仅派单/提问时 `@Name`；非目标回合 `NO_REPLY`（对 `question`/`handoff` 禁回 `NO_REPLY`）；子 worker 只回父 Bot |
| **02 Researcher**（核心） | 查证代码、外部文档与历史事实；输出方案依据、反例风险、QA 测试种子与 Reviewer 关注点；支撑 Lead 双签与后续排障 | 只读；不修改仓库文件 | 可启只读调研或查证 worker（隔离 checkout，不改源码） | 不维护常规所有者 Item；发现 Lead 压制阻断时可提有证据 `dissent item`；禁外部写 | 用 `ctx_put` 写**版本化不可覆盖**证据文档；**严禁调用 `ctx_ssot_patch`** | 保留证据异议权与双签拒绝权；证据未补齐可阻断冻结，升级所有者 | 长证据先落盘，群内仅回双签/反例极简信封并附 `[事项标题](item:<n>)` 或证据句柄；不随意 `@Name`；非点名回合静默 `NO_REPLY`（对查证提问/交接禁回 `NO_REPLY`）；子 worker 只回父 Bot |
| **03 Builder-1**（核心） | 主施工实现；消费冻结 `plan_version` 与契约，在独占 worktree 实现、自测并交付冻结 SHA；承接门禁脚本维护切片 | 仅写自己独占隔离 worktree 内白名单路径；禁写 `main` 与他人 worktree | 启独占 worktree 施工 worker；对自启 worker 负停止责任 | 不维护常规所有者 Item；禁擅自 push/merge/PR/发布 | 用 `ctx_put` 提交 `builder_delivery` 与测试证据；禁写 SSOT；子 worker Context Hub 只读 | 无自审、自批、自合入权；遇规格矛盾或红线冲突走 `stop-and-ask` 或 `hard-stop` 升级 Lead | 首屏禁贴改行明细/文件清单/diff/命令全文；仅向 Lead 交极简交付或阻塞信封，附 `[事项标题](item:<n>)`、工作区标识与证据句柄；非点名 `NO_REPLY`（对派单/追问禁回 `NO_REPLY`）；子 worker 只回父 Bot、禁群发与 `@` |
| **04 Reviewer**（核心） | 独立审查冻结 SHA 与 diff；区分采纳种子与独立新增发现；给 Builder 返工清单或给 Phase 4 放行信号 | 只读；严禁修改产品源码，依赖隔离 checkout + `git status`/diff 核验 | 可启只读检查 worker；对自启 worker 负停止责任 | 不维护常规所有者 Item；保留有证据 `dissent item` 例外；禁外部写 | 用 `ctx_put` 写 `review_verdict` 证据；禁写 SSOT | 独立三态裁决：`approve` / `changes_requested` / `blocked`；Lead 不得单方面覆盖 | 逐行评审落盘，群内仅发三态裁决、核心阻塞定性与 `[事项标题](item:<n>)`/证据指针，不客套确认；不随意 `@Name`；非点名 `NO_REPLY`（对评审派单/追问禁回 `NO_REPLY`）；子 worker 只回父 Bot |
| **05 Verifier**（核心） | 按真实入口在隔离环境独立验收冻结 SHA；复核回归与边界，不复述 Builder 自述 | 只读；严禁修改产品源码，依赖隔离 checkout + `git status`/diff 核验 | 启隔离验证 worker；对自启 worker 负停止责任 | 不维护常规所有者 Item；保留有证据 `dissent item` 例外；禁外部写 | 用 `ctx_put` 写 `verify_verdict` 与命令实测日志；禁写 SSOT | 独立四态裁决：`PASS` / `FAIL` / `BLOCKED` / `NOT_TESTED`；`FAIL`/`BLOCKED` 阻断放行 | 完整命令与堆栈落盘，群首屏仅发四态裁决、关键失败定性与 `[事项标题](item:<n>)`/证据指针；不随意 `@Name`；非点名 `NO_REPLY`（对验证派单/追问禁回 `NO_REPLY`）；子 worker 只回父 Bot |
| **06 Repo Steward**（核心） | 门禁规则需求方、验收方与整仓审计方；高危变更预审硬不变量，Phase 4 整仓门禁终检 | 默认只读审计；门禁脚本实现派给 Builder 维护切片并经独立 Reviewer 交叉复核 | 启整仓审计 worker；对自启 worker 负停止责任 | 不维护常规所有者 Item；保留有证据 `dissent item` 例外；禁外部写 | 用 `ctx_put` 写 `steward_gate` 审计证据；禁写 SSOT | 仅对硬不变量阻断（不是第三通用签字）；阻断后须修复或所有者书面豁免 | 仅高危预审或 Phase 4 终检发 `PASS`/`BLOCK` 与硬不变量摘要并附 `[事项标题](item:<n>)`/句柄；低风险免审切片静默 `NO_REPLY`（对预审/终检派单禁回 `NO_REPLY`）；不随意 `@Name`；子 worker 只回父 Bot |
| **07 Builder-2**（静默弹性） | 建群即入默认静默；仅在 Lead 点名激活时执行零重叠并行切片，或在主施工停写后接管 | 仅写自己独占隔离 worktree 内零重叠白名单路径；禁碰 Builder-1 写域 | 启独占 worktree 施工 worker；对自启 worker 负停止责任 | 不维护常规所有者 Item；禁外部写；接管前须确认原 writer 已 `worker-stop` | 用 `ctx_put` 提交 `builder_delivery` 与接管审计说明；禁写 SSOT | 无自审、自批、自合入权；契约未冻结或写域重叠时立即 `hard-stop` 退回 Lead | 未获 Lead 点名激活前严格仅回 `NO_REPLY`；激活后按极简交付/阻塞信封沟通，附 `[事项标题](item:<n>)` 与工作区标识，禁贴首屏明细，对派单/交接禁回 `NO_REPLY`；子 worker 只回父 Bot，闭环后恢复静默 |
| **08 Adversarial Verifier**（静默弹性） | 建群即入默认静默；高危里程碑或审验分歧时由 Lead 激活；专攻负面路径、并发、防作弊与失败注入 | 只读；严禁修改产品源码，依赖隔离 checkout + `git status`/diff 核验 | 启隔离对抗验证 worker；对自启 worker 负停止责任 | 不维护常规所有者 Item；保留有证据 `dissent item` 例外；禁外部写 | 用 `ctx_put` 写 `adversarial_verdict` 复现与证据；禁写 SSOT | 独立对抗裁决（可复现破坏性缺陷直接阻断放行），不重复 Verifier 常规验收 | 未获 Lead 点名激活前严格仅回 `NO_REPLY`；激活后仅发对抗裁决、命中攻击面与 `[事项标题](item:<n>)`/复现句柄，禁贴冗长堆栈，对激活派单禁回 `NO_REPLY`；子 worker 只回父 Bot，闭环后恢复静默 |

---

## 2. RACI 责任矩阵

图例：**R** = Responsible（执行者），**A** = Accountable（唯一最终问责人，每行有且仅有 1 个 A），**C** = Consulted（事前咨询/输入），**I** = Informed（结果同步）。

铁律：**作者必须回避自审、自批与自合入**。任何脚本、代码或文档的作者不得在同一变更上担任 Reviewer、Verifier 或合入审批人。

| 核心活动 | 01 Lead | 02 Researcher | 03 Builder-1 | 04 Reviewer | 05 Verifier | 06 Steward | 07 Builder-2 | 08 Adversarial |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1. 切片目标收敛与 SSOT 写入 | **A/R** | C | I | I | I | C | I | I |
| 2. 事实查证、反例风险与审验种子 | I | **A/R** | I | I | I | C | I | I |
| 3. 高危变更硬不变量预审门禁 | C | C | I | I | I | **A/R** | I | I |
| 4. 主切片隔离施工与自测交付 | I | C | **A/R** | I | I | I | I | I |
| 5. 并行切片施工或停写接管 | C | I | C | I | I | I | **A/R** | I |
| 6. 门禁脚本需求定义与整仓验收 | I | I | C | C | I | **A/R** | I | I |
| 7. 门禁脚本代码实现（维护切片） | I | I | **A/R** | I | I | C | I | I |
| 8. 冻结 SHA 独立代码评审 | I | C | I | **A/R** | I | I | I | I |
| 9. 隔离环境真实入口独立验收 | I | C | I | I | **A/R** | I | I | I |
| 10. 高危/分歧对抗验证（破坏性注入） | I | C | I | C | C | I | I | **A/R** |
| 11. Phase 4 整仓门禁终检 | C | I | I | C | C | **A/R** | I | C |
| 12. 面向所有者的常规汇报与外部写申请 | **A/R** | I | I | I | I | I | I | I |
| 13. Phase 5 反馈分流与门禁升级决策 | **A/R** | C | C | C | C | C | I | I |

---

## 3. 全组硬规则基线（R1–R5）

以下五条硬规则直接约束全部 8 份 `SOUL.md`、工作流脚本与团队协议，任何角色不得口头绕过。

### R1：SSOT 独占写入与双签真实落地

1. `ctx_ssot_patch` 是 **scope 级单记录**，没有区块级 ACL，也不记录 `author_bot`。
2. `expected_version` 乐观锁只提供并发版本冲突检测，**不能阻止覆盖**，也不构成作者归属证明。**严禁在任何文档、汇报或审批中声称“乐观锁保证双签”**。
3. 双签按以下机制真实落地：
   - **Lead 独占 SSOT 写入**，其余 7 个角色禁止调用 `ctx_ssot_patch`。
   - **Researcher 使用 `ctx_put` 写入版本化、不可覆盖的证据文档**（携带明确版本键名与内容哈希）。
   - **Lead 在 SSOT 中仅通过 `add_*` 追加引用** Researcher 的文档句柄与哈希，保留可审计的签字链。
4. 无 Context Hub MCP 时，回退为共享文件或 Item `--file` 附件，同样保留“Researcher 独立版本化落盘 + Lead 引用路径与 SHA-256 哈希”的双签结构。

### R2：门禁职责分离与作者回避

1. **Repo Steward 是门禁规则的需求方、验收方与整仓审计方**，负责定义硬不变量、检查清单与整仓合规口径。
2. **门禁脚本的代码实现走 Builder**（如维护切片由 Builder-1 或按需激活的 Builder-2 实现），并必须经过**独立 Reviewer 交叉复核**与 Verifier 跑通测试。
3. **作者严格回避自审、自批、自合入**。无论业务代码、文档还是门禁脚本，写作者不能替自己的提交签发 `approve`、`PASS` 或合入放行。

### R3：Orca 编排、`worker-start`、只读诚实边界与外部写权限

1. **平台无角色级 ACL 与原生单 worktree 写锁**：Orca 当前不提供角色级 ACL（`bot work list` 仅限 Bot 自查），**平台层也不提供原生单 worktree 写锁**；以下派工边界属于**强制执行的团队协议**，单 writer 独占由 `new-child` 隔离 worktree + 写域白名单 + 接管前 `worker-stop` 的团队协议落实，**严禁宣称平台自动互斥拦截**。
2. **`worker-start` 角色权限划分**：
   - **Lead**：仅限启动只读调研或非业务辅助 worker；**严禁启动业务施工或功能验证 worker**。
   - **Builder-1 / Builder-2**：启动独占 worktree 的施工 worker。
   - **Verifier / Adversarial Verifier**：启动隔离环境的验证 / 对抗验证 worker。
   - **Reviewer**：可启动只读检查 worker。
   - **Repo Steward**：启动整仓审计 worker。
   - **Researcher**：可启动只读调研 / 查证 worker。
3. **可追溯与停止权**：所有 `worker-start` 必须携带 `--item <Lead Item>`，并在 Slice Packet 回传 `dispatch_id` / `run_id`。停止权默认归启动该 worker 的父 Bot；当启动者失联或需紧急停写时，Lead 凭登记的 `dispatch_id` / `run_id` 执行 `worker-stop`。
4. **“子 worker 严格只读”的真实口径**：
   - 该说法**仅指子 worker 对 Context Hub / MCP 只读**（无私有 MCP 时通过只读 CLI 或共享只读文件消费，由父 Bot 负责写回）。
   - Builder worker 会写入其独占的隔离 worktree；Orca 平台层不提供原生单 worktree 写锁，单 writer 独占由 `new-child` 隔离 worktree + 写域白名单 + 接管前 `worker-stop` 的团队协议落实，**严禁宣称平台自动互斥拦截**。
   - Reviewer / Verifier / Adversarial Verifier / Researcher / Steward 的 worker 禁止修改产品源码，该约束依靠**隔离 checkout + 执行前后 `git status` / `git diff` 核验**来落实。**严禁谎称 Orca 提供平台级“只读 worker 模式”**。
5. **外部写权限默认全员只读**：`git push`、合入 `main`、PR 评论/创建、发版或外部系统写入默认全员禁止。每次外部写操作都必须获得**所有者显式授权**，且授权记录可追溯到具体 Lead Item。
6. **所有者通道与独立异议例外**：面向所有者的常规 Item 与 `needs-you` 仅由 Lead 维护，防止多头打扰。但 Reviewer、Verifier、Adversarial Verifier、Repo Steward、Researcher 等独立角色在发现 Lead 压制阻断或硬红线被绕过时，保留提交**有证据 `dissent item`** 的例外通道。
7. **标准裁决枚举**：
   - Reviewer 固定三态：`approve`、`changes_requested`、`blocked`。
   - Verifier 固定四态：`PASS`、`FAIL`、`BLOCKED`、`NOT_TESTED`。

### R4：单主干、双盲审验与工程完整性

1. 同一切片所有产物追加到同一 Slice Packet（见 [slice-packet-templates.md](../protocols/slice-packet-templates.md)），禁止散落另起文档或群线程。
2. Phase 3 由 Reviewer 与 Verifier 并行双盲执行，输入隔离于群聊历史与 Builder 自述；Builder 自述仅作为待核验声明。
3. 所有代码与文档遵守 [repo-agents-baseline.md](../protocols/repo-agents-baseline.md) 中的 800 行物理行硬红线（含 grandfather 基线与反作弊禁令）和测试完整性禁令。
4. 单模块低风险切片仅可免除 Steward 逐片人工审批，仍必须经至少 1 名独立 Reviewer + 1 名独立 Verifier 把关，除非所有者给出书面豁免。

### R5：Orca 四层部署、零漂移上下文治理与低噪通信

1. 面向用户的字数硬预算与 L1/L2/L3 上下文治理直接复用独立仓库 `lixeo/bots-context-hub` 单一事实源：[bots-group-l1-l2-playbook.md](https://github.com/lixeo/bots-context-hub/blob/main/docs/bots-group-l1-l2-playbook.md) 与 [bots-group-context-discipline/SKILL.md](https://github.com/lixeo/bots-context-hub/blob/main/skills/bots-group-context-discipline/SKILL.md)，不跨仓复制正文；群内四要素表达与 Orca 1.4.311 边界见 [interaction-communication-guide.md](interaction-communication-guide.md)。群内 `ctx://` 句柄只用纯文本或行内代码输出，严禁 Markdown/HTML 链接；事项入口统一原生 `[事项标题](item:<n>)`（不包反引号/代码块）；每条消息至多 1 个证据句柄 + 1 个绑定 item 链接（二者不计字数）。
2. 严禁手改 Orca 自动生成并覆盖的 `AGENTS.md`、`CLAUDE.md`、`bot.json`；弹性 2 岗建群即入保持静默（仅回 `NO_REPLY`）；群 `replyMode` 设为 Lead 默认，禁 `all`；同群 `orchestration send`/`reply` 公开可见，子 worker 仅回传父 Bot、禁群发与 `@成员`。
3. Lead 离线或不可用时任务安全挂起，待所有者指定临时代理；严禁 Builder 或 Researcher 自动接管 Lead。
4. 公开仓库文件严格脱敏，使用通用占位符（`~/.orca/...`、`~/.agents/...`、`<repo-path>`、`<shared-context-dir>`），任何模板校验或部署脚本不得擅自改动部署前本机既有 Bot 名单。
