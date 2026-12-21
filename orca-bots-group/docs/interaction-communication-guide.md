# 群内交互与通信指南

本文档定义 `orca-bots-group` 8 角色团队在 Orca 群聊中的面向用户表达模板、首屏禁发清单、3 条真实可达细节路径、四类 Bot 间交互信封以及 Orca 1.4.311 宿主真实边界。角色权限全景见 [capability-permission-matrix.md](capability-permission-matrix.md)，阶段流转与防死锁细则见 [workflow-collaboration.md](workflow-collaboration.md)，结构化区块模板见 [slice-packet-templates.md](../protocols/slice-packet-templates.md)。

---

## 1. 定位与零漂移边界

本模板包与 `bots-context-hub` 采取**零漂移分层分工**：

- **`orca-bots-group`（本包职责）**：负责 8 角色（6 核心 + 2 静默弹性）的角色表达规范、面向用户低噪四要素模板、Bot 间交互信封、静默与防断棒纪律以及无 MCP 回退约定。
- **`bots-context-hub` v0.5.1 L1（单一事实源）**：面向用户的群聊字数硬预算与四项发送闸门仅由外迁后的独立仓库 `lixeo/bots-context-hub` L1 群聊纪律技能定义；本包**不跨仓复制**字数预算正文或第二份上下文纪律副本，统一引用以下 canonical URL：
  - L1 + L2 治理手册：[bots-group-l1-l2-playbook.md](https://github.com/lixeo/bots-context-hub/blob/main/docs/bots-group-l1-l2-playbook.md)
  - L1 群聊上下文纪律技能：[bots-group-context-discipline/SKILL.md](https://github.com/lixeo/bots-context-hub/blob/main/skills/bots-group-context-discipline/SKILL.md)
  - 独立仓库与插件入口：[lixeo/bots-context-hub](https://github.com/lixeo/bots-context-hub)

任何同步或修订均不得在本仓库内重新抄录旧口径字数正文或回指已迁移的旧相对路径。

---

## 2. Orca 1.4.311 宿主真实边界（不得虚构能力）

所有协议条款必须严格基于 Orca 1.4.311 实际运行行为，严禁虚构不存在的平台特性：

1. **无群消息折叠/隐藏 API**：Orca 插件不提供“折叠过程日志”或“对用户隐藏内部消息”的接口。降噪只能靠发送前自律与先落盘后发极简摘要，不能寄望宿主事后折叠。
2. **同群 `orchestration send` 与 `reply` 不是私密通道**：同一群内的 `orchestration send` 与 `reply` 会直接渲染在群房间中，所有群成员与用户都可见。不得把同群消息当成私密后台通道发送大段过程日志。
3. **`@Name` 是强制唤醒动作**：在群消息中写出 `@<BotName>` 即会触发宿主唤醒目标 Bot（即便语义上只是“顺带提及”）。未准备交棒或提问时，引用角色一律写纯文本名称，禁止随意 `@Name`。
4. **`NO_REPLY` 的严格语义**：
   - 当 Bot 无需发言（如静默弹性岗未获点名、非目标接收方、被动状态无需回应）时，整条输出**仅包含 `NO_REPLY`**。
   - **`NO_REPLY` 绝不是“已读”或“已处理”回执**。
   - 对发给自己的 `question` 或 `handoff` **严禁回复 `NO_REPLY`**（否则会造成交接断棒死锁）。
   - **严禁把 `NO_REPLY` 混在实质正文末尾**；要么整条仅 `NO_REPLY`，要么输出正式内容。
5. **原生可点击链接与深链边界**：
   - 群聊中宿主原生可点击的事项入口只有 `` `[事项标题](item:<n>)` ``；裸文本 `item:<n>` 不会自动变成链接。实际发送须裸写原生 Markdown 链接，不得用反引号包裹或放进代码块（否则退化为不可点击的行内代码）。
   - Orca 1.4.311 **无原生 `workspace://` 深链**，公开文档与模板也不得硬编码本机绝对路径。
   - `ctx://<scope>/<key>` 仅是 Context Hub 检索键，**不是** Orca 群聊宿主可点击链接；群内只以纯文本或行内代码输出，严禁 Markdown 链接 `[..](ctx://..)`、自动链接 `<ctx://..>` 或 HTML `<a href="ctx:..">`（宿主链接白名单不含 `ctx:`，会渲染为无 href 的蓝色假链接）。
6. **子 Worker 静默边界**：子 worker 仅通过 worker 回传通道向其父 Bot 汇报，**严禁直接群发、`@成员` 或调用 `orchestration send` 发群消息**；全部面向用户的同步统一经父 Bot（常规由 01 Lead）以四要素极简摘要发出。

---

## 3. 面向用户群屏四要素模板

群聊首屏是给所有者快速做判断与追踪里程碑的“驾驶舱”，不是施工日志终端。除用户显式点名追问细节外，面向用户的阶段交付、审验结果或阻塞同步统一使用**四要素模板**（对应结构化区块见 [slice-packet-templates.md](../protocols/slice-packet-templates.md) 的 `public_summary`）：

```markdown
- **完成了什么**：一句话说明交付结果与关键影响（不列文件/行号清单）。
- **结论或阻塞**：当前裁决（如 `approve` + `PASS` / `BLOCK`）或风险/阻塞定性。
- **下一步计划**：下一棒由谁推进什么（无 `@Name` 除非需要立即唤醒）。
- **需要你决策**：待拍板项与推荐选项（无则写「无」；事项入口见下方详情）。

详情入口：[事项标题](item:<n>) · 执行：03-builder-1（工作区 <worktree-label>）· 证据：ctx://<scope>/<key>
```

### 句柄与链接格式（M1–M5，发群前自检）

1. **M1 证据句柄**：`ctx://<scope>/<key>` 只以纯文本或行内代码输出（模板默认纯文本，行内代码用于视觉区分也可）；严禁 Markdown 链接 `[文字](ctx://...)`、自动链接 `<ctx://...>` 或 HTML `<a href="ctx:...">`，不得宣称可点击。
2. **M2 事项链接**：绑定事项用原生裸 Markdown 链接 `[事项标题](item:<n>)`；实际发送不得包反引号、不得放进代码块或缩进代码，也不得只写裸文本 `item:<n>`。
3. **M3 绑定共存**：每条消息最多 1 个证据句柄（`ctx://` 或回退路径/文件）+ 最多 1 个绑定事项的 item 链接（只出现一次，不重复）；无绑定事项则省略 item 链接，不得编造不存在的 item 号；消息仅承载结论，不打开 ctx 全文。
4. **M4 预算口径**：1 个证据句柄 + 1 个绑定 item 链接不计字数，其余正文（含四要素与必要标识）计入角色预算（字数上限以 [bots-group-l1-l2-playbook.md](https://github.com/lixeo/bots-context-hub/blob/main/docs/bots-group-l1-l2-playbook.md) 单一事实源为准）；超出则先落盘再只发 1 句结论 + 入口。
5. **M5 发送前自检**（挂在闸门 4 后的强制自检，不改变「四项硬闸门」计数与四要素名称）：① 有无 `](ctx://`、`<ctx://` 或 HTML `<a href="ctx:` 链接语法？② item 链接有无被反引号或围栏/缩进代码包住？③ 证据句柄 ≤1、item 链接 ≤1、正文不超预算？④ 有无裸 `item:<n>` 或假链接？命中任一项必须改写后再发。

正确示例（实际发送时不要放进代码块）：

```text
- **完成了什么**：完成切片并交付冻结 SHA，未改白名单外文件。
- **结论或阻塞**：门禁全绿，无阻塞。
- **下一步计划**：交由 Reviewer 与 Verifier 并行把关。
- **需要你决策**：无。
详情入口：[事项标题](item:<n>) · 执行：03-builder-1（<worktree-label>）· 证据：ctx://<scope>/<key>
```

反例（必须被 M5 自检拦截）：

```text
[证据](ctx://<scope>/<key>)              # Markdown 链接 → 蓝色不可点假链接
<ctx://<scope>/<key>>                    # 自动链接
<a href="ctx://<scope>/<key>">证据</a>    # HTML 链接
`[事项标题](item:<n>)`                    # 反引号包住 item 链接 → 行内代码不可点
item:<n>                                 # 裸文本，不会自动变链接
    [事项标题](item:<n>)                   # 4 空格缩进或围栏内 → 代码块不可点
```

### 四要素填写约束

1. **完成了什么**：聚焦业务/工程结果与影响面，单句说清；不展开模块枚举与代码位置。
2. **结论或阻塞**：独立审验角色必须给标准枚举（Reviewer：`approve` / `changes_requested` / `blocked`；Verifier：`PASS` / `FAIL` / `BLOCKED` / `NOT_TESTED`；Steward：`PASS` / `BLOCK`），禁止含糊措辞。
3. **下一步计划**：明确唯一责任人与下一阶段动作；若不需要立即唤醒某 Bot，不要加 `@`。
4. **需要你决策**：常规所有者决策仅由 01 Lead 汇总去重并随本条消息唯一的详情入口 `[事项标题](item:<n>)` 卡片发出（不另放第二个 item 链接），并给出明确推荐选项；事项卡片须为原生裸 Markdown 链接，实际发送不包反引号、不放代码块。独立角色仅在硬红线被压制时通过有证据的 `dissent item` 例外通道直报所有者。

---

## 4. 首屏禁发清单

为守住低噪群屏与 `bots-context-hub` L1 发送纪律，第一时间在群聊首屏**禁止**直接贴出以下 8 类内容：

| 禁发类别 | 典型违规示例 | 正确去处 |
| --- | --- | --- |
| 1. 具体改行明细 | `src/foo.ts:42-88` 逐行修改清单 | 写入 `builder_delivery` / `review_verdict` 证据句柄或 Item 附件 |
| 2. 增删文件清单 | 几十行 `git diff --name-only` 列表 | 落盘至证据文档或 Item `--file` 附件 |
| 3. 命令全文 | 完整长串构建/测试 CLI 参数与脚本 | 写入 `verify_verdict` 证据文档 |
| 4. 报错堆栈 | 多屏 stack trace 或原始 stderr | 落盘后仅在首屏写一句话根因定性与句柄 |
| 5. 整段代码 / diff | 代码块、`git diff` 片段 | 留存提交 SHA 与 Item 关联工作区，首屏不贴 |
| 6. 长篇多级报告 | 多级标题完整方案/审计/复盘长文 | 先 `ctx_put` 或写共享文件，首屏仅发四要素 |
| 7. 逐项勾选日志 | `- [x] 步骤 1 ... 步骤 15` 流水账 | 记入 Slice Packet 或被动 `task-update` |
| 8. 成员间客套确认 | “收到”“好的”“辛苦了”“明白” | 无需回复时直接输出整条 `NO_REPLY` |

> **唯一豁免条件**：仅当**用户显式点名索要**某项明细（例如“把失败堆栈贴群里”或“列出改动文件”）时，方可按所求局部输出；其余时间一律走下文 3 条可达细节路径。

---

## 5. 3 条真实可达细节路径

首屏极简化并不等于丢失透明度；详细过程、命令实测与审验依据通过以下 3 条真实可达路径供用户按需下钻：

### 路径 1：原生可点击事项链接 `[事项标题](item:<n>)`

- **写法要求**：必须写成标准 Markdown 事项链接 `[事项标题](item:<n>)`（不是相对文件链接，也不是裸文本 `item:<n>`）。Orca 宿主识别该目标后会直接打开对应 Item 视图。实际发送时不得用反引号包住整个链接，也不得放进代码围栏或 4 空格缩进，否则退化为不可点击的行内代码或代码块；`ctx://` 句柄另按路径 3 规则纯文本输出。
- **挂载内容**：完整交付摘要、双签记录、`review_verdict` / `verify_verdict` / `steward_gate` 裁决以及大体积日志的 `--file` 附件均挂在该 Item 下，是所有者查看完整上下文的首选入口。

### 路径 2：执行 Bot / 角色与工作区标识

- **写法要求**：在摘要末尾标注执行角色/Bot 名称与逻辑工作区/分支标识（例如 `03-builder-1`、`feat/<slice>`、`<worktree-label>`）。
- **下钻方式**：用户可直接切入对应 Bot 会话或工作区查看完整操作过程，或在群内直接点名该角色追问细节。
- **诚实边界**：Orca 1.4.311 无原生 `workspace://` 深链；公开文档、模板与群消息中严禁硬编码本机绝对路径或私有会话 UUID。

### 路径 3：Context Hub 证据句柄 `ctx://<scope>/<key>`（及无 MCP 回退）

- **检索语义**：`ctx://<scope>/<key>` 是 `bots-context-hub` 的结构化检索键（配合内容 SHA-256 哈希），供各 Bot 通过 MCP 或只读 CLI 按段拉取；**它不是 Orca 群聊宿主可直接点击的链接**。
- **群内写法**：群消息中只以纯文本或行内代码输出（模板默认纯文本，行内代码仅作视觉区分）；严禁写成 Markdown 链接 `[..](ctx://..)`、自动链接 `<ctx://..>` 或 HTML `<a href="ctx:..">`，不得宣称可点击。绑定事项时用原生裸 `[事项标题](item:<n>)`（不包反引号/代码块），每条消息最多 1 个证据句柄（`ctx://` 或回退路径）+ 最多 1 个绑定 item 链接，二者不计字数。
- **无 Context Hub MCP 时的无损回退**：
  1. **共享上下文目录**：将版本化证据、裁决与日志写入 `<shared-context-dir>/<topic>/<file>.md`，群内传递相对/占位路径、章节标题与 SHA-256 哈希；
  2. **Item `--file` 附件**：直接把结构化证据文件挂载至 Lead Item（或 `dissent item`），在群内配合 `[事项标题](item:<n>)` 指向；
  3. **只读 CLI Shim（插件已安装但子 worker 无私有 MCP）**：在 Node 24 下调用 `~/.orca/context-hub/bin/cli-shim.mjs` 只读按段拉取 `ctx://` 与 SSOT，所有正式写回仍由父 Bot 完成。

---

## 6. 四类 Bot 间交互信封与防断棒纪律

同群内的 Bot 间协作消息同样渲染在群房间，因此必须结构紧凑、目标明确、绝不形成无意义回声链：

| 信封类别 | 详案先落盘去向 | 群内或信封正文 | 静默与防断棒边界 |
| --- | --- | --- | --- |
| **1. 计划讨论** | 详证写入版本化 `ctx://<scope>/<key>`（附 SHA-256；无 MCP 回退 `<shared-context-dir>` 或 Item `--file`） | 群内仅发结论 + 改变哪项决策 + 句柄（配合唯一详情行 `[事项标题](item:<n>)`）；连续 2 轮不收敛由 Lead 附证据句柄报 Item 交所有者裁决 | 收到核实或双签 `question` / `handoff` 严禁回 `NO_REPLY`；未点名成员静默 `NO_REPLY` |
| **2. 工作分派** | 冻结 `plan_version`、写域白名单、命令入口与审验种子写入 `ctx://<scope>/<key>` 或 worker spec（`--spec-file`） | 信封只含目标 + 基线或冻结 SHA + 证据句柄 + 验收口径；群内由 Lead 1 句交代 | 仅激活或交棒目标角色时 `@Name`；未点名弹性岗保持 `NO_REPLY`；收到派单 `handoff` 必须接棒或 `stop-and-ask`/`hard-stop`，严禁回 `NO_REPLY` |
| **3. 审验返工回执** | 长篇逐行评审意见、实测命令全文、报错堆栈与复现日志落盘至 `ctx://<scope>/<key>`（或回退通道） | 仅发标准裁决枚举 + 1 句核心阻塞/通过点 + 句柄，绝不省略冻结 SHA 与句柄 | 回执后无新动作即收口，禁礼貌接龙；对审验派单或复核追问严禁回 `NO_REPLY` |
| **4. 静默** | 无需额外落盘（被动进度仅记入 `task-update --note` 或 Slice Packet 状态） | 纯确认 / 致谢 / 无行动 -> 整条仅 `NO_REPLY` | `NO_REPLY` 绝不是已读回执，对 `question` / `handoff` 严禁回 `NO_REPLY`，不得混入正文末尾；子 worker 仅回父 Bot，禁直接群发 / `@` / `orchestration send` |

所有信封内 `ctx://` 句柄同按纯文本或行内代码输出（严禁 Markdown/HTML 链接）；绑定事项统一使用原生裸 `[事项标题](item:<n>)`（不包反引号/代码块）；每条消息至多 1 个证据句柄 + 1 个绑定 item 链接。

---

## 7. 8 角色表达与通道速查

- **01 Lead**：面向用户的默认与常规唯一发言口；用四要素同步里程碑，常规决策统一随详情行发唯一的 `[事项标题](item:<n>)` 卡片；仅在派单或需要回复时 `@Name`，其余时间不广播。
- **02 Researcher**：面向 Lead 交付版本化证据句柄与反例摘要，不向用户发散落 `needs-you`；仅在被点名、双签异议或硬红线 `dissent item` 时公开发言，其余场景静默 `NO_REPLY`。
- **03 Builder-1**：施工详情全部写入 `builder_delivery` 证据句柄与 Item 附件，群内仅交极简交付/阻塞信封（`stop-and-ask` / `hard-stop`）；子 worker 仅回传本 Bot，严禁群发。
- **04 Reviewer**：双盲输出三态裁决与核心阻塞指针，长篇逐行评审落盘；不在群首屏贴整段 diff 或客套确认；收到复核派单绝不回 `NO_REPLY`。
- **05 Verifier**：双盲输出四态裁决与实测结论指针，完整命令输出与日志落盘；不把报错堆栈倾倒在群首屏；收到验收派单绝不回 `NO_REPLY`。
- **06 Repo Steward**：仅在高危预审或 Phase 4 整仓终检输出 `PASS` / `BLOCK` 与硬不变量摘要，审计明细落盘；单模块低风险免审切片保持静默 `NO_REPLY`。
- **07 Builder-2**：未获 Lead 明确 `@` 点名激活前严格输出 `NO_REPLY`；激活后遵循与 Builder-1 相同的极简交接与子 worker 静默规则，交付闭环后恢复静默。
- **08 Adversarial Verifier**：未获 Lead 明确 `@` 点名激活前严格输出 `NO_REPLY`；激活后仅输出对抗裁决、命中攻击面与复现证据句柄，不贴冗长注入日志，闭环后恢复静默。
