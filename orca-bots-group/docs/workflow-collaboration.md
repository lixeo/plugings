# 5 阶段端到端协作流与防死锁协议

本文档定义 `orca-bots-group` 的单主干 Slice Packet 机制、Phase 1–5 端到端协作流、9 类跨角色防死锁协议以及 Lead 单点不可用规则。角色权限细则见 [capability-permission-matrix.md](capability-permission-matrix.md)，群内四要素表达与 Orca 1.4.311 通信边界见 [interaction-communication-guide.md](interaction-communication-guide.md)，区块字段模板见 [slice-packet-templates.md](../protocols/slice-packet-templates.md)。

---

## 1. Slice Packet 单主干机制

每个任务切片只建立**唯一一条主干上下文**，杜绝多处复制和群聊考古：

- **1 个 Lead Item**：由 Lead 创建并维护的常规所有者任务单（群内一律用原生可点击 `[事项标题](item:<n>)` 引用，实际发送裸写、不包反引号/代码块；裸文本 `item:<n>` 不会自动变链接），所有 `worker-start` 必须绑定 `--item <Lead Item>`。
- **1 个 plan scope**：在 Context Hub 中对应单一 scope 的 SSOT（由 Lead 独占写入，按 R1 执行）；无 MCP 时对应单一共享目录中的 `ssot.md`。
- **1 个证据目录**：同 scope 下的版本化 `ctx_put` 证据句柄集合（`ctx://<scope>/<key>` 仅 Context Hub 检索键，宿主不可点击；群内只以纯文本或行内代码输出，严禁 Markdown/HTML 链接；无 MCP 时回退 `<shared-context-dir>/<topic>/` + Item `--file` 附件）。

所有角色只在这一条 Slice Packet 上追加对应类型的结构化区块（7 种内部交付/裁决区块：`plan_freeze`、`builder_delivery`、`review_verdict`、`verify_verdict`、`adversarial_verdict`、`steward_gate`、`slice_retro_feedback`，外加面向用户群屏同步的 `public_summary`），不另起并行文档或新群线程。

> **本地资源、安全并发与代码复用（所有者 2026-12-21，硬约束）**：不强制串行；派工前按本机可用内存/CPU/负载设定安全并发度并预留安全余量，允许资源安全范围内并行；运行态写入/发布/合入等共享状态变更保持既有互斥串行边界；禁止本地 `sleep` 轮询/循环监控/周期自动监控，改用事件唤醒或 Orca 等待；内存压力/卡顿/OOM 立即降并发并回收残留；代码复用优先单一 canonical 仓库与共享 worktree，临时 worktree/旧版本用后按登记清理。详见 [repo-agents-baseline.md](../protocols/repo-agents-baseline.md) 第 7 节。

---

## 2. 5 阶段端到端协作流

### Phase 1：需求收敛与门禁前置

1. **Lead 收敛目标**：将所有者意图拆解为可验证切片，明确范围、验收标准与非目标。
2. **Researcher 独立查证**：读取真实代码与外部资料，使用 `ctx_put` 写入**版本化不可覆盖证据文档**，同步产出：
   - 事实依据与反例风险清单；
   - **QA 测试种子**（给 Verifier）与 **Reviewer 关注点**（给 Reviewer）。
   - 明确声明：种子只是风险假设，不是唯一验收或审查范围；下游产出裁决时必须区分**“采用种子”**与**“独立新增发现”**。
3. **双签冻结 `plan_version`（按 R1）**：Lead 在 SSOT 中通过 `add_*` 引用 Researcher 的不可覆盖证据句柄与哈希，生成 `plan_freeze` 区块并冻结 `plan_version`（如 `v2.0-r1`）。严禁声称乐观锁保证双签。
4. **Repo Steward 预审门禁条件（按需触发）**：当切片涉及**架构变更、公共接口、依赖调整、schema、数据迁移、CI 门禁、引入新依赖、或 800 行例外申请**之一时，触发 Steward 预审并落盘 `steward_gate` 区块。Steward 仅对硬不变量阻断，**不是第三通用签字**，不干预常规业务实现细节。
5. **Phase 1 交接信封**：Lead 与 Researcher / Steward 的计划讨论与双签均围绕 `[事项标题](item:<n>)` 与版本化证据句柄收敛，收到核实提问或双签请求严禁回 `NO_REPLY`；方案冻结后由 Lead 按 `public_summary` 四要素向用户发出简明同步。

### Phase 2：切片实现与契约联动

1. **独占隔离 worktree 施工**：Builder-1 在从基准分支创建的独占 worktree 内按冻结 `plan_version` 施工与自测，产出冻结 commit SHA，追加 `builder_delivery` 区块（含 `dispatch_id`/`run_id`、`base_sha`、`head_sha`、`git diff --name-only`、测试实测命令与结果、文件物理行数统计）。**诚实声明**：Orca 平台层不提供原生单 worktree 写锁，单 writer 独占由 `new-child` 隔离 worktree + 写域白名单 + 接管前 `worker-stop` 的团队协议落实，**严禁宣称平台自动互斥拦截**。
2. **阻塞分级（`stop-and-ask` vs `hard-stop`）**：
   - `stop-and-ask`：遇到轻微歧义、边界取舍或未明确细节，先停下向 Lead 询问并保持当前改动可复现，不凭猜测扩大写域。
   - `hard-stop`：遇到写域越界、硬红线冲突（800 行无法合规、要求削弱测试、缺少外部写授权、契约自相矛盾或安全泄露风险），立即停止施工并向 Lead 上报阻塞。
3. **Builder-2 并行切片条件（资源安全前提下允许并发）**：只有同时满足以下全部条件，Lead 才可点名激活静默的 Builder-2 并行施工：
   - 接口契约与数据格式已先行冻结；
   - Builder-1 与 Builder-2 的写域**零重叠**（显式白名单）；
   - 指定唯一一名 Builder 作为**集成 owner**，负责汇总集成并交统一冻结 SHA；
   - 满足本地资源安全并发预算（按当前可用内存/CPU/负载设定并发度并预留余量；不得并行叠加全量测试/构建/快照；需要额外并发或重任务时优先使用所有者提供的远程开发服务器，公开文档仅用占位符 `<owner-remote-dev-root>`，凭据不入库/群聊/公开文档）；
   - 优先单一 canonical 仓库与共享 worktree，避免多仓/多版本并存；临时 worktree/旧版本用后按登记清理（详见 [repo-agents-baseline.md](../protocols/repo-agents-baseline.md) 第 7 节）。
4. **连续 2 轮无净进展接管协议**：当原 Builder 连续 2 轮返工或排查无净进展（同一根因反复出现或测试无实质收敛），按以下四步接管：
   1. Lead 凭登记的 `dispatch_id` / `run_id` 先执行 `worker-stop` 停止原 writer；
   2. 在 Slice Packet 记录**接管审计说明**（停写时间、原 SHA、阻塞根因、移交范围）；
   3. 激活 Builder-2 在干净隔离 worktree 续做或重写；
   4. 接管后产出的**新 SHA 必须全量复审与全量复验**，不得复用原 SHA 的部分通过结论。
5. **Phase 2 交接信封与子 Worker 静默**：Lead 派单携带 `plan_version`、`[事项标题](item:<n>)`、`base_sha` 与写域白名单；Builder 仅在群内回传极简交付/阻塞信封（含工作区标识与证据句柄，首屏禁贴改行明细、文件清单、diff 与命令全文）；所有施工子 worker 仅回传父 Bot，严禁直接群发、`@成员` 或调用 `orchestration send`。

### Phase 3：双盲把关（资源安全前提下并行/串行自适应）

1. **资源安全下的双盲启动**：Builder 交付冻结 SHA 后，Lead 先按本机可用内存/CPU/负载评估并发预算并预留安全余量：预算内可同时向 4 号 Reviewer 与 5 号 Verifier 派发同一冻结 SHA 并行工作；资源紧张或任务较重时改为串行先后派发，或优先派往所有者提供的远程开发服务器（仅限所有者指定目录；公开文档只写占位符 `<owner-remote-dev-root>`，不写真实主机路径、地址或凭据）。
2. **双盲输入隔离**：
   - 向 Reviewer 和 Verifier 仅提供冻结 `plan_version`、冻结 SHA / diff 范围、客观测试入口以及 Researcher 的种子清单；
   - 隔离群聊拉扯历史，避免群史污染与 **Builder 自述锚定**；
   - Builder 在 `builder_delivery` 中的自述与通过宣称仅视为**未验证声明**，审验双方必须独立读取代码并运行命令。
3. **独立裁决**：
   - Reviewer 输出 `review_verdict`（`approve` / `changes_requested` / `blocked`），并标明哪些问题来自种子、哪些属于独立新增发现；
   - Verifier 输出 `verify_verdict`（`PASS` / `FAIL` / `BLOCKED` / `NOT_TESTED`），附上真实命令与实测输出。
4. **按需激活 8 号 Adversarial Verifier**：出现以下任一情况时，由 Lead 点名激活静默的 Adversarial Verifier：
   - 高危里程碑（权限/安全边界、并发状态机、持久化迁移、公开仓库脱敏发布、门禁脚本变更）；
   - Reviewer 与 Verifier 裁决出现分歧（如审过验挂或验过审挂）。
   - Adversarial Verifier 专注**负面路径、并发竞争、防作弊检查与失败注入**，输出 `adversarial_verdict`，**绝不重复** 5 号 Verifier 的常规功能验收。
5. **Phase 3 交接信封**：审验双盲派单与裁决回传仅携带冻结 SHA、标准裁决枚举、阻塞定性与 `[事项标题](item:<n>)`/证据指针，长篇评审与报错堆栈一律落盘；收到审验派单或复核追问严禁回 `NO_REPLY`，子 worker 严禁群发。

### Phase 4：整仓门禁与规范合入

1. **低风险激活矩阵**：
   - **单模块低风险切片**（不触及架构、公共接口、依赖、schema、迁移、CI 门禁、800 行例外或安全边界）：可免除 Steward 逐片人工审批，但仍**必须经过至少 1 名独立 Reviewer + 1 名独立 Verifier 把关**，除非所有者给出书面豁免。
   - **高影响切片 / 发布 / 合入 `main`**：必须走独立特性分支 + PR + Steward 整仓门禁终检（`steward_gate`）+ 所有者显式授权合入。
2. **分支保护诚实声明**：若目标仓库的 `main` 分支未在托管平台开启服务端分支保护与必需检查，则“独立分支 + PR + 门禁终检 + 所有者授权”属于**团队强约定协议**，不得宣称由平台强制拦截。
3. **门禁验证硬要求**：每次 Phase 4 终检均基于最终冻结 SHA 执行，禁止在签发裁决后再静默追加未审查提交。
4. **合入后清理与工作原则**：特性分支合入 `main` 后及时删除分支，并按登记清理临时 worktree；合入、清理与并发/代码复用遵循 [repo-agents-baseline.md](../protocols/repo-agents-baseline.md) 第 7 节（本地资源、安全并发与代码复用）与第 8 节（工作原则）；未获所有者授权不得合入或删除远端分支。
5. **Phase 4 交接信封**：Steward 仅输出 `PASS`/`BLOCK` 裁决、硬不变量摘要与证据句柄；需要所有者授权合入或发布时，由 Lead 统一以四要素模板发出，唯一事项入口由详情行承载（不另放第二个 item 链接）。

### Phase 5：3 条轻量反馈回路

切片收尾时，不要求各角色撰写长篇复盘，统一在 Slice Packet 末尾追加 1 行结构化登记（`slice_retro_feedback`），按三类归口，由 Lead 决定是否升级为后续任务或门禁规则：

1. **缺陷 -> 门禁**：逃逸或反复出现的缺陷，转化为自动化检查规则或回归单测需求，交 Repo Steward 立项验收。
2. **踩坑 -> 调研清单**：环境陷阱、宿主差异或 API 隐蔽行为，补入 Researcher 的预调研核对清单。
3. **旧债 -> Backlog**：本次按最小改动原则暂未重构的技术债或 grandfather 超行文件，登记至 Backlog 供后续排期。
4. **Phase 5 收尾表达**：收尾登记直接追加至 Slice Packet 证据，由 Lead 以四要素向用户发出终态同步，其余成员无需客套确认、直接静默 `NO_REPLY`（弹性 2 岗同步恢复静默）。

---

## 3. 9 类跨角色防死锁协议

### 1. Lead vs Reviewer/Verifier

- **冲突场景**：Lead 因进度压力或理解分歧，试图推翻、改写或绕过 Reviewer / Verifier 的独立裁决。
- **触发条件**：Lead 要求强行放行未通过审验的提交，或试图代替 Reviewer / Verifier 签发结论。
- **裁决人**：独立裁决权归 04 Reviewer 与 05 Verifier；豁免权仅归所有者。
- **硬规则**：Lead 不得推翻或代替独立的 `approve | changes_requested | blocked` 与 `PASS | FAIL | BLOCKED | NOT_TESTED` 裁决；任何压力放行默认阻断，仅所有者可签发书面豁免。
- **升级路径**：Lead 将争议点与审验裁决一并呈报所有者决定；若 Lead 拒绝呈报或强行绕过阻断，独立角色走有证据 `dissent item` 通道直报所有者。

### 2. Lead 压制 Researcher 阻断

- **冲突场景**：Phase 1 需求收敛中 Lead 与 Researcher 对事实、反例或风险边界存在分歧，Lead 试图跳过双签强行推进。
- **触发条件**：Researcher 保留实质异议、要求补证或拒绝双签，而 Lead 准备单方冻结 `plan_version`。
- **裁决人**：所有者（凭双方证据裁决）。
- **硬规则**：Lead 不得在 Researcher 保留异议或拒绝双签时单方冻结 `plan_version`；Researcher 的不可覆盖证据必须通过 `ctx_put` 版本化落盘，Lead 在 SSOT 中仅以 `add_*` 引用该句柄与哈希；严禁声称乐观锁保证双签。
- **升级路径**：双方持续 2 轮无法收敛时，Lead 汇总带句柄与哈希的双方证据提交所有者拍板；若 Lead 压制阻断并强行冻结，Researcher 通过有证据 `dissent item` 直报所有者。

### 3. Reviewer vs Verifier 冲突

- **冲突场景**：Phase 3（资源安全范围内并行或串行）双盲审验产出相反结论，或任一方因阻塞无法放行。
- **触发条件**：出现 `approve` + `FAIL`、`changes_requested` + `PASS`，或任一方给出 `blocked` / `BLOCKED`。
- **裁决人**：08 Adversarial Verifier 负责独立复现定性；最终放行需审验双通过；无法收敛时归所有者。
- **硬规则**：审验分歧或任一方 `blocked` / `BLOCKED` 时默认不放行；由 Lead 激活 8 号 Adversarial Verifier 独立复现定性（专攻负面路径、并发、防作弊与失败注入，不重复 5 号常规验收），并在修复后基于最新冻结 SHA 重审重验。
- **升级路径**：引入 8 号对抗验证后仍无法收敛或存在不可消除风险时，Lead 附三方证据句柄呈报所有者裁决。

### 4. Steward 范围蔓延

- **冲突场景**：Repo Steward 将个人风格偏好或尚未立项的新规则带入当前切片审批，超出硬不变量边界。
- **触发条件**：Steward 对非硬不变量（如常规业务实现风格）提出阻断，或以尚未生效的新增门禁规则追溯卡停当前切片。
- **裁决人**：Lead 按冻结 `plan_version` 与硬不变量清单界定边界；硬不变量争议归所有者。
- **硬规则**：Steward 是门禁规则的需求方、验收方与整仓审计方，但仅可对硬不变量阻断，预审门禁条件不是第三通用签字；新增门禁规则统一走 Phase 5 单行反馈登记 / Backlog，不得追溯阻断当前切片（安全泄露或硬红线即时阻断除外）。
- **升级路径**：对“是否属于硬不变量”仍有争议时，Lead 整理冻结方案与 Steward 审计证据呈报所有者裁决；若确属硬红线阻断，仅所有者可书面豁免。

### 5. 双 Builder 集成死锁

- **冲突场景**：并行施工（以满足本地资源安全并发预算为前提，允许资源安全范围内并行）中 Builder-1 与 Builder-2 发生写域冲突、契约漂移，或主施工连续多轮卡死导致集成停滞。
- **触发条件**：并行切片触碰重叠路径、共享接口未冻结即开工、超出本地资源安全并发预算，或同一 writer 连续 2 轮返工无净进展。
- **裁决人**：Lead（统筹停写、契约重冻结与接管）；无法收敛时升级所有者。
- **硬规则**：允许在本地资源安全并发预算内并行：仅在接口契约已冻结、双方写域零重叠、指定唯一集成 owner 并满足本地资源安全并发预算（可用内存/CPU/负载评估并留安全余量；重任务/全量测试/构建/快照不得超预算并行；资源不足或需额外并发时优先使用所有者提供的远程开发服务器）后允许并行；一旦越界立即 `hard-stop`；连续 2 轮无净进展时，必须先由 Lead 凭 `dispatch_id` / `run_id` 执行 `worker-stop` 停止原 writer，记录接管审计说明后再交 07 Builder-2 接管，接管后的新 SHA 必须全量复审与复验。**诚实声明**：Orca 平台层不提供原生单 worktree 写锁，单 writer 独占由 `new-child` 隔离 worktree + 写域白名单 + 接管前 `worker-stop` 的团队协议落实，**严禁宣称平台自动互斥拦截**。
- **升级路径**：并行契约重冻结失败或接管后仍无进展时，Lead 暂停并行施工并附接管审计记录呈报所有者决定拆解或缩减范围；若出现内存压力、卡顿、负载过高、OOM 或崩溃/重启，立即降并发，回收残留 worker/进程/锁/临时文件/未提交改动，记录残留清单并上报 Lead/所有者。

### 6. 群内回合链与刷屏

- **冲突场景**：多 Bot 在群聊中互相客套确认、首屏倾倒改行明细/文件清单/报错堆栈/diff、随意 `@Name` 误唤醒、把同群 `orchestration send`/`reply` 当私密通道、子 worker 越级群发，或误用 `NO_REPLY` 导致交接断棒。
- **触发条件**：违反 `bots-context-hub` L1 发送闸门、首屏出现禁发清单内容、触发 `all` 广播或无故 `@Name`、子 worker 直接群发、把 `NO_REPLY` 当已读回执或混在正文末尾、跨成员滥用 peer request 或使用 `--chat new`。
- **裁决人**：Lead（执行群聊路由收敛与叫停）。
- **硬规则**：
  - 字数硬预算与 L1 四项发送闸门直接复用单一事实源 [bots-group-l1-l2-playbook.md](https://github.com/lixeo/bots-context-hub/blob/main/docs/bots-group-l1-l2-playbook.md) 与 [bots-group-context-discipline/SKILL.md](https://github.com/lixeo/bots-context-hub/blob/main/skills/bots-group-context-discipline/SKILL.md)（不跨仓复制正文）；面向用户同步严格遵守 [interaction-communication-guide.md](interaction-communication-guide.md) 的四要素模板与首屏禁发清单，长文先落盘再发 `[事项标题](item:<n>)`、执行 Bot/工作区标识与证据句柄。发群前按交互指南 M1–M5 自检：`ctx://` 句柄只用纯文本或行内代码（禁 Markdown/HTML 链接），绑定事项用原生裸 item 链接（不包反引号/代码块），每条消息至多 1 个证据句柄 + 1 个绑定 item 链接。
  - **Orca 1.4.311 真实边界**：无群消息折叠/隐藏 API；同群 `orchestration send` 与 `reply` 直接渲染在群房间、不是私密通道；`@Name` 是强制唤醒动作，非交棒/提问严禁随意写；纯静默必须整条仅输出 `NO_REPLY`（绝不是已读回执，对 `question`/`handoff` 严禁回 `NO_REPLY`，也不得混在正文末尾）；子 worker 仅回传父 Bot，严禁直接群发、`@成员` 或调用 `orchestration send`。
  - peer request 仅限当前成员并锚定原始 owner 指令，严禁 `--chat new`；`status` / `task-update` 不唤醒；常规所有者 Item / `needs-you` 仅 Lead 维护（保留有证据 `dissent item` 例外）。
- **升级路径**：Lead 立即叫停刷屏并要求改发四要素摘要与句柄，必要时凭 id 执行 `worker-stop` 止损；若群配置异常持续触发广播，上报所有者修正群配置。

### 7. 环境/模型不可用

- **冲突场景**：底层模型限流或不可用、worker 启动失败、Context Hub MCP / CLI 缺失或外部测试依赖不可达，或出现内存压力、卡顿、负载过高、OOM 或崩溃/重启，导致流程受阻。
- **触发条件**：`worker-start` 失败、worker 失联超时、目标模型不可用、MCP 不可达、验证环境缺失，或出现内存压力/卡顿/OOM/崩溃/重启。
- **裁决人**：Lead（调度备用通道与停写重试）；无法恢复时归所有者。
- **硬规则**：若出现内存压力、卡顿、负载过高、OOM 或崩溃/重启，立即降并发并回收残留 worker/进程/锁/临时文件与未提交改动，记录残留清单并上报 Lead；环境或工具缺失导致无法完成实测时，必须如实记录 `BLOCKED` / `NOT_TESTED`，严禁伪造结果或改写为 `PASS`；优先切换备用模型/agent、离线夹具，或回退至共享文件与 Item `--file` 传递证据；失联 worker 必须由 Lead 凭已登记 `dispatch_id` / `run_id` 执行 `worker-stop` 后再重试或接管。
- **升级路径**：备用模型、离线夹具与共享文件回退仍无法恢复执行时，Lead 汇总失败日志、影响范围、降并发与残留回收清单升级所有者处理或批准风险接收。

### 8. Owner `needs-you` 刷屏

- **冲突场景**：多个 Bot 同时向所有者发送零散求助、重复状态或碎片化决策请求，造成高频打扰。
- **触发条件**：非 Lead 角色发起常规所有者 Item / `needs-you`，或同一议题短时间连续弹出多条未合并的决策项。
- **裁决人**：Lead（唯一常规所有者接口）；异常或 Lead 离线时归所有者。
- **硬规则**：面向所有者的常规 Item 与 `needs-you` 仅由 Lead 统一合并、去重并附推荐选项后呈报；独立角色仅在硬红线被压制时保留有证据 `dissent item` 例外；Lead 单点不可用期间任务安全挂起，严禁 Builder 或 Researcher 自动接管。
- **升级路径**：出现多头提单时由 Lead 立即合并为单条结构化汇总 Item；若因 Lead 不可用导致挂起，等待所有者指定临时代理后恢复。

### 9. 上下文锚定与伪独立验证

- **冲突场景**：Reviewer 或 Verifier 暴露在冗长群聊争论或 Builder 自述中，复述对方结论而丧失双盲独立性。
- **触发条件**：审验输入混入群聊历史、裁决仅照搬 Builder 自述或 Researcher 种子清单、未区分独立新增发现，或疑似未实跑即签发通过。
- **裁决人**：Lead（触发干净重派或激活 08 Adversarial Verifier）；独立性争议升级所有者。
- **硬规则**：审验输入必须隔离于群史与 Builder 自述，仅提供冻结 `plan_version`、冻结 SHA / diff 与客观测试入口；Builder 自述只算未验证声明；裁决必须明确区分“采用种子”与“独立新增发现”；疑似锚定污染时以干净上下文重派或激活 8 号 Adversarial Verifier，并保留原证据句柄与哈希。
- **升级路径**：干净重派或 8 号对抗复核仍确认存在伪独立验证或关键盲区遗漏时，作废原通过裁决退回 Phase 2，必要时附全部证据句柄与哈希上报所有者。

---

## 4. Lead 单点不可用规则

Lead 是 SSOT 唯一写入者与所有者常规唯一接口，一旦 Lead 离线、会话损坏或长时间无响应，必须遵循**安全挂起**原则：

1. **禁止自动接管**：严禁 Builder-1、Builder-2 或 Researcher 自动接管 Lead 职责，禁止其他角色代写 SSOT、代发常规 `needs-you` 或自行批准合并。
2. **安全挂起**：未获所有者指令前，进行中的施工若已拿到冻结 `plan_version` 可完成本地隔离自测并停在本地 commit，不得扩大范围、不得启动新一轮外部派工或外部写。
3. **临时代理任命**：仅由**所有者**显式指定临时代理并界定代理权限与有效期；交接前先只读核对当前 SSOT 版本与未结 worker 列表。
4. **异常止损**：若 Lead 离线期间出现失控 worker，独立角色可通过 `dissent item` 直接上报所有者处理，不私自越权改动其他成员状态。
