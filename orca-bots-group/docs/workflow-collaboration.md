# 5 阶段端到端协作流与防死锁协议

本文档定义 `orca-bots-group` 的单主干 Slice Packet 机制、Phase 1–5 端到端协作流、9 类跨角色防死锁协议以及 Lead 单点不可用规则。角色权限细则见 [capability-permission-matrix.md](capability-permission-matrix.md)，区块字段模板见 [slice-packet-templates.md](../protocols/slice-packet-templates.md)。

---

## 1. Slice Packet 单主干机制

每个任务切片只建立**唯一一条主干上下文**，杜绝多处复制和群聊考古：

- **1 个 Lead Item**：由 Lead 创建并维护的常规所有者任务单，所有 `worker-start` 必须绑定 `--item <Lead Item>`。
- **1 个 plan scope**：在 Context Hub 中对应单一 scope 的 SSOT（由 Lead 独占写入，按 R1 执行）；无 MCP 时对应单一共享目录中的 `ssot.md`。
- **1 个证据目录**：同 scope 下的版本化 `ctx_put` 证据句柄集合（或共享回退目录 `~/.orca/bots/group-orca/context/<topic>/` + Item `--file` 附件）。

所有角色只在这一条 Slice Packet 上追加对应类型的结构化区块（共 7 种：`plan_freeze`、`builder_delivery`、`review_verdict`、`verify_verdict`、`adversarial_verdict`、`steward_gate`、`slice_retro_feedback`），不另起并行文档或新群线程。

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

### Phase 2：切片实现与契约联动

1. **独占隔离 worktree 施工**：Builder-1 在从基准分支创建的独占 worktree 内按冻结 `plan_version` 施工与自测，产出冻结 commit SHA，追加 `builder_delivery` 区块（含 `dispatch_id`/`run_id`、`base_sha`、`head_sha`、`git diff --name-only`、测试实测命令与结果、文件物理行数统计）。
2. **阻塞分级（`stop-and-ask` vs `hard-stop`）**：
   - `stop-and-ask`：遇到轻微歧义、边界取舍或未明确细节，先停下向 Lead 询问并保持当前改动可复现，不凭猜测扩大写域。
   - `hard-stop`：遇到写域越界、硬红线冲突（800 行无法合规、要求削弱测试、缺少外部写授权、契约自相矛盾或安全泄露风险），立即停止施工并向 Lead 上报阻塞。
3. **Builder-2 并行切片条件**：只有同时满足以下三项，Lead 才可点名激活静默的 Builder-2：
   - 接口契约与数据格式已先行冻结；
   - Builder-1 与 Builder-2 的写域**零重叠**（显式白名单）；
   - 指定唯一一名 Builder 作为**集成 owner**，负责汇总集成并交统一冻结 SHA。
4. **连续 2 轮无净进展接管协议**：当原 Builder 连续 2 轮返工或排查无净进展（同一根因反复出现或测试无实质收敛），按以下四步接管：
   1. Lead 凭登记的 `dispatch_id` / `run_id` 先执行 `worker-stop` 停止原 writer；
   2. 在 Slice Packet 记录**接管审计说明**（停写时间、原 SHA、阻塞根因、移交范围）；
   3. 激活 Builder-2 在干净隔离 worktree 续做或重写；
   4. 接管后产出的**新 SHA 必须全量复审与全量复验**，不得复用原 SHA 的部分通过结论。

### Phase 3：并行双盲把关

1. **并行启动**：Builder 交付冻结 SHA 后，Lead 同时向 4 号 Reviewer 与 5 号 Verifier 派发同一冻结 SHA，两者并行工作。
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

### Phase 4：整仓门禁与规范合入

1. **低风险激活矩阵**：
   - **单模块低风险切片**（不触及架构、公共接口、依赖、schema、迁移、CI 门禁、800 行例外或安全边界）：可免除 Steward 逐片人工审批，但仍**必须经过至少 1 名独立 Reviewer + 1 名独立 Verifier 把关**，除非所有者给出书面豁免。
   - **高影响切片 / 发布 / 合入 `main`**：必须走独立特性分支 + PR + Steward 整仓门禁终检（`steward_gate`）+ 所有者显式授权合入。
2. **分支保护诚实声明**：若目标仓库的 `main` 分支未在托管平台开启服务端分支保护与必需检查，则“独立分支 + PR + 门禁终检 + 所有者授权”属于**团队强约定协议**，不得宣称由平台强制拦截。
3. **门禁验证硬要求**：每次 Phase 4 终检均基于最终冻结 SHA 执行，禁止在签发裁决后再静默追加未审查提交。

### Phase 5：3 条轻量反馈回路

切片收尾时，不要求各角色撰写长篇复盘，统一在 Slice Packet 末尾追加 1 行结构化登记（`slice_retro_feedback`），按三类归口，由 Lead 决定是否升级为后续任务或门禁规则：

1. **缺陷 -> 门禁**：逃逸或反复出现的缺陷，转化为自动化检查规则或回归单测需求，交 Repo Steward 立项验收。
2. **踩坑 -> 调研清单**：环境陷阱、宿主差异或 API 隐蔽行为，补入 Researcher 的预调研核对清单。
3. **旧债 -> Backlog**：本次按最小改动原则暂未重构的技术债或 grandfather 超行文件，登记至 Backlog 供后续排期。

---

## 3. 9 类跨角色防死锁协议

| 编号 | 冲突场景 | 触发条件 | 裁决人 | 硬规则与升级路径 |
| --- | --- | --- | --- | --- |
| **1** | **Phase 1 方案与证据双签僵局** | Lead 与 Researcher 对事实、风险或边界判断持续 2 轮无法收敛，导致 `plan_version` 无法冻结 | 所有者（Lead 整理双方证据呈报） | Lead 严禁单方绕过 Researcher 强行冻结 SSOT；Researcher 须用 `ctx_put` 落盘带反例的证据文档，Lead 汇总选项提交所有者拍板。 |
| **2** | **Reviewer 与 Builder 返工死循环** | 同一冻结切片触发 `changes_requested` 超过 2 轮仍未达成一致，或双方对“是否属范围外”争执 | Lead 裁定范围；硬缺陷归 Reviewer；仍不服升所有者 | Lead 先比对冻结 `plan_version` 判定是否越界；属正确性/安全/测试缺陷必须修，属风格偏好按冻结约定止争；不得更换 Reviewer 逃避阻断。 |
| **3** | **Reviewer 与 Verifier 裁决分歧** | 出现 `approve` + `FAIL` 或 `changes_requested` + `PASS`，或一方判 `blocked`/`BLOCKED` 而另一方通过 | 激活 8 号 Adversarial Verifier 定性；最终放行需双通过 | 任何一方不通过即默认不放行；Lead 激活 Adversarial Verifier 复核争议路径并落盘复现证据，分歧收敛后重新基于最新 SHA 双检。 |
| **4** | **Builder 施工卡死（连续 2 轮无净进展）** | 同一故障或失败测试跨 2 轮提交无净收敛，或 worker 失联超时 | Lead | Lead 必须先凭 `dispatch_id`/`run_id` 执行 `worker-stop` 停止原 writer，写接管审计说明后再激活 Builder-2；接管新 SHA 必须全量复审复验。 |
| **5** | **Builder-1 与 Builder-2 写域或契约冲突** | 并行切片触碰同一文件、共享接口漂移或集成合并出现语义冲突 | Lead（暂停并行并指定单一集成 owner） | 立即对越界分支触发 `hard-stop`；先重新冻结契约并恢复零重叠写域，再由指定集成 owner 统一合入后交 Phase 3 全量审验。 |
| **6** | **Steward 预审/整仓门禁阻断与进度冲突** | Steward 对硬不变量（800 行、依赖、schema、CI、脱敏、测试完整性）给出阻断，但交付时间紧迫 | 所有者（仅所有者可签发书面豁免） | Lead 与 Builder 无权越过 Steward 阻断；仅两条出路：修改代码并通过复检，或由 Lead 将风险与 Steward 证据呈报所有者申请书面豁免。 |
| **7** | **验证环境阻塞（`BLOCKED` / `NOT_TESTED`）** | 缺少依赖、权限受限、外部服务不可达导致 Verifier 或 Adversarial Verifier 无法实跑 | Lead 补齐条件；仍无法补齐升所有者 | 严禁将 `BLOCKED` 或 `NOT_TESTED` 视同 `PASS`；Lead 负责协调测试环境或改用离线隔离夹具；若确无法验证，必须由所有者显式批准风险接收。 |
| **8** | **外部写权限争议（push / merge / 发布）** | 任一角色试图未经所有者授权执行 push、合入 `main`、发 PR 评论或外部发布，或急于上线催促放行 | 所有者 | 外部写默认全员只读；无追溯到 Lead Item 的所有者显式授权一律硬阻断；发现越权尝试立即 `worker-stop` 并记录审计。 |
| **9** | **Lead 压制阻断或越权覆盖裁决** | Lead 试图忽略 `blocked`/`FAIL`/Steward 阻断、替独立角色改写裁决或拒绝向所有者呈报风险 | 所有者（经独立角色 `dissent item` 通道） | Reviewer、Verifier、Adversarial Verifier、Steward、Researcher 保留提交有证据 `dissent item` 的例外通道，直接附证据句柄与哈希报所有者裁决。 |

---

## 4. Lead 单点不可用规则

Lead 是 SSOT 唯一写入者与所有者常规唯一接口，一旦 Lead 离线、会话损坏或长时间无响应，必须遵循**安全挂起**原则：

1. **禁止自动接管**：严禁 Builder-1、Builder-2 或 Researcher 自动接管 Lead 职责，禁止其他角色代写 SSOT、代发常规 `needs-you` 或自行批准合并。
2. **安全挂起**：未获所有者指令前，进行中的施工若已拿到冻结 `plan_version` 可完成本地隔离自测并停在本地 commit，不得扩大范围、不得启动新一轮外部派工或外部写。
3. **临时代理任命**：仅由**所有者**显式指定临时代理并界定代理权限与有效期；交接前先只读核对当前 SSOT 版本与未结 worker 列表。
4. **异常止损**：若 Lead 离线期间出现失控 worker，独立角色可通过 `dissent item` 直接上报所有者处理，不私自越权改动其他成员状态。
