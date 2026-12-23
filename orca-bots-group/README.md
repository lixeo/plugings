# Orca Bots Group v2.2

面向 Orca 多 Bot 协作的 8 角色工程团队模板包（6 个核心角色 + 2 个静默弹性角色），覆盖需求双签、隔离施工、双盲审验、整仓门禁、低噪群内交互协议与轻量反馈回路。

> **通用模板与只读声明**：本目录是公开仓库中的通用模板包，不含任何本机路径、私有 Bot 标识或运行态数据。阅读、校验本目录不会改动本机既有 Bot 名单；向本机 `~/.orca/bots/<bot-name>/` 落盘部署前，必须先经所有者确认。

---

## 8 角色团队总览（6 核 + 2 静默弹性）

8 人是**按切片按需激活的编制预算**，不是全员同时开工。常规单模块切片只激活所需核心岗位，其余岗位保持静默（非目标接收方整条仅回 `NO_REPLY`，且严禁对 `question`/`handoff` 回 `NO_REPLY`）。Orca 原生群聊人数上限为 **32 人**，本模板保留充足余量，同时将弹性 2 岗在建群时即纳入成员列表并保持静默，避免任务中途变更群成员引发 group revision 变动。完整面向用户四要素与 Bot 间交互协议见 [docs/interaction-communication-guide.md](docs/interaction-communication-guide.md)。

| 编号 | 角色目录 | 岗位类型 | 激活方式 | 核心职责 | SOUL 入口 |
| --- | --- | --- | --- | --- | --- |
| 01 | `01-lead` | 核心 | 常驻默认入口 | 统筹切片、唯一所有者常规接口、独占 SSOT 写入与任务编排 | [01-lead/SOUL.md](roles/01-lead/SOUL.md) |
| 02 | `02-researcher` | 核心 | 方案与证据阶段 | 查证代码与文档、产出不可覆盖证据文档、反例风险与审验种子 | [02-researcher/SOUL.md](roles/02-researcher/SOUL.md) |
| 03 | `03-builder-1` | 核心 | 主施工切片 | 在独占隔离 worktree 内实现与自测，交付冻结 commit SHA | [03-builder-1/SOUL.md](roles/03-builder-1/SOUL.md) |
| 04 | `04-reviewer` | 核心 | 双盲把关阶段 | 独立审查冻结 SHA 与 diff，给出三态评审裁决 | [04-reviewer/SOUL.md](roles/04-reviewer/SOUL.md) |
| 05 | `05-verifier` | 核心 | 双盲把关阶段 | 在隔离环境按真实入口执行验证，给出四态验证裁决 | [05-verifier/SOUL.md](roles/05-verifier/SOUL.md) |
| 06 | `06-repo-steward` | 核心 | 高危预审与整仓门禁 | 门禁规则需求方、验收方与整仓审计方，仅对硬不变量阻断 | [06-repo-steward/SOUL.md](roles/06-repo-steward/SOUL.md) |
| 07 | `07-builder-2` | 静默弹性 | Lead 点名激活 | 契约冻结后的零重叠并行施工，或主施工连续 2 轮无净进展后的停写接管 | [07-builder-2/SOUL.md](roles/07-builder-2/SOUL.md) |
| 08 | `08-adversarial-verifier` | 静默弹性 | Lead 点名激活 | 高危里程碑或审验分歧时专攻负面路径、并发、防作弊与失败注入 | [08-adversarial-verifier/SOUL.md](roles/08-adversarial-verifier/SOUL.md) |

---

## 5 阶段端到端协作流与 3 条反馈回路

全组围绕单一 **Slice Packet**（1 个 Lead Item + 1 个 plan scope + 1 个证据目录）顺序推进，各角色向同一主干追加结构化区块，不再另开散落文档或群线程。

```mermaid
flowchart TD
  P1["Phase 1: 需求收敛与门禁前置\nLead + Researcher 双签冻结 plan_version\n高危变更触发 Steward 预审门禁条件"]
  P2["Phase 2: 切片实现与契约联动\nBuilder-1 独占 worktree 施工自测\n按需点名 Builder-2 并行或停写接管"]
  P3["Phase 3: 并行双盲把关\nReviewer 与 Verifier 并行独立裁决\n高危或分歧时激活 Adversarial Verifier"]
  P4["Phase 4: 整仓门禁与规范合入\nSteward 整仓审计与门禁终检\n所有者显式授权后合入或发布"]
  P5["Phase 5: 3 条轻量反馈回路\n切片收尾单行登记，Lead 统一分流"]

  F1["回路 1: 缺陷 -> 门禁规则与回归检查"]
  F2["回路 2: 踩坑 -> Researcher 调研清单"]
  F3["回路 3: 旧债 -> Backlog 候选条目"]

  P1 --> P2
  P2 --> P3
  P3 -->|"changes_requested / FAIL"| P2
  P3 -->|"approve + PASS"| P4
  P4 -->|"门禁阻断"| P2
  P4 --> P5

  P5 --> F1
  P5 --> F2
  P5 --> F3
  F1 -.-> P4
  F2 -.-> P1
  F3 -.-> P1
```

完整阶段细节、9 类跨角色防死锁协议与 Lead 单点不可用规则见 [docs/workflow-collaboration.md](docs/workflow-collaboration.md)。

---

## 与 `bots-context-hub` 的零漂移边界与无 MCP 回退

本模板包与已外迁至独立仓库的 [lixeo/bots-context-hub](https://github.com/lixeo/bots-context-hub) 采取**零漂移分层**：本包负责 **8 角色分工、权限边界、协作流程、面向用户四要素表达、Bot 间交互协议与门禁脚本**；面向用户的字数硬预算与 L1 四项发送闸门及 L1 / L2 / L3 上下文治理规范只由 `bots-context-hub` 单一事实源定义：

- L1 + L2 治理手册：[bots-group-l1-l2-playbook.md](https://github.com/lixeo/bots-context-hub/blob/main/docs/bots-group-l1-l2-playbook.md)
- L1 群聊上下文纪律技能：[bots-group-context-discipline/SKILL.md](https://github.com/lixeo/bots-context-hub/blob/main/skills/bots-group-context-discipline/SKILL.md)
- 独立仓库与插件安装入口：[lixeo/bots-context-hub](https://github.com/lixeo/bots-context-hub)

为了防止跨仓规范漂移，本目录**不复制** `bots-context-hub` 中的字数预算正文或第二份上下文纪律文本；群内句柄/链接格式遵循 canonical 规则（M1–M5）：`ctx://` 句柄只作纯文本或行内代码（严禁 Markdown/HTML 链接），绑定事项用原生裸 item 链接（不包反引号/代码块），每条消息至多 1 个证据句柄 + 1 个绑定 item 链接（二者不计字数）；群内交互细则与 Orca 1.4.311 宿主边界见 [docs/interaction-communication-guide.md](docs/interaction-communication-guide.md)，团队公共技能 [skills/orca-bots-group-protocol/SKILL.md](skills/orca-bots-group-protocol/SKILL.md) 仅声明衔接关系与 canonical 链接。

### 无 Context Hub MCP 时的回退通道

当目标环境未挂载 `bots-context-hub` MCP 时，按以下方式无损回退：

1. **共享文件目录**：将长篇证据、评审报告与验证日志落盘至共享上下文目录（`<shared-context-dir>/<topic>/<file>.md`），群内仅发四要素结论摘要、路径占位与章节标题。
2. **Item 附件**：通过 Orca Item 的 `--file` 附件挂载结构化证据文件，并在 Slice Packet 中引用对应 `[事项标题](item:<n>)` 与 SHA-256 哈希。
3. **只读 CLI Shim 按段读取（可选）**：若本机已安装 `lixeo.bots-context-hub` 插件但子 worker 无私有 MCP，可使用稳定 Shim `~/.orca/context-hub/bin/cli-shim.mjs` 在 Node 24 下按段只读拉取 `ctx://` 与 SSOT，父 Bot 统一负责写回。

---

## 目录结构

```text
orca-bots-group/
├── README.md                                  # 本总览文档
├── docs/
│   ├── capability-permission-matrix.md        # 8 角色 x 7 维能力权限矩阵、RACI 与 R1-R5 硬规则
│   ├── interaction-communication-guide.md     # 群内四要素、首屏禁发、3 条可达路径与 Orca 1.4.311 边界
│   ├── n9-adaptation.md                       # N9 v0.4.0 机制映射、Skill 安装与适配边界
│   ├── workflow-collaboration.md              # Slice Packet、5 阶段协作流、9 类防死锁与 Lead 离线规则
│   └── orca-deployment-guide.md               # Orca 四层落点、群配置、受管副本哈希校验与部署清单
├── protocols/
│   ├── repo-agents-baseline.md                # 可复制到目标仓库根 AGENTS.md 的工程与反迎合基线
│   ├── worker-spec-header.md                  # 嵌入所有 worker --spec-file 的标准协议头
│   └── slice-packet-templates.md              # 8 个 Slice Packet 结构化区块模板（含 public_summary）
├── skills/
│   └── orca-bots-group-protocol/
│       └── SKILL.md                           # 全组 8 Bot 同步副本技能（version 2.2.0）
├── roles/
│   ├── 01-lead/SOUL.md
│   ├── 02-researcher/SOUL.md
│   ├── 03-builder-1/SOUL.md
│   ├── 04-reviewer/SOUL.md
│   ├── 05-verifier/SOUL.md
│   ├── 06-repo-steward/SOUL.md
│   ├── 07-builder-2/SOUL.md
│   └── 08-adversarial-verifier/SOUL.md
└── scripts/
    ├── check-group-config.mjs                 # 零依赖 Node 24 结构、行数、链接、脱敏与旧口径回流门禁
    └── check-group-config.test.mjs            # Node 24 原生单元测试（覆盖正反夹具与整仓集成用例）
```

N9 harness 适配映射与 Skill 安装说明见 [docs/n9-adaptation.md](docs/n9-adaptation.md)。

---

## 快速部署指引

完整四层部署步骤、群聊参数与防漂移校验命令见 [docs/orca-deployment-guide.md](docs/orca-deployment-guide.md)。概要顺序如下：

1. **先跑仓库门禁**：在仓库根目录执行下方校验命令，确认模板完整且无泄露。
2. **所有者确认名单**：确认目标本机 Bot 名单与映射关系，不擅自创建、删除或覆盖既有 Bot。
3. **落盘 Bot Home**：仅写入各 Bot 的 `~/.orca/bots/<bot-name>/SOUL.md` 与受管技能副本 `~/.orca/bots/<bot-name>/skills/orca-bots-group-protocol/SKILL.md`（严禁手改 Orca 自动覆盖的 `AGENTS.md`、`CLAUDE.md`、`bot.json`）。
4. **配置目标仓库与派工头**：将 [protocols/repo-agents-baseline.md](protocols/repo-agents-baseline.md) 合并入目标仓库根 `AGENTS.md`，每次 `worker-start` 通过 `--spec-file` 嵌入 [protocols/worker-spec-header.md](protocols/worker-spec-header.md)。
5. **配置群组运行参数**：群 `replyMode` 设为 Lead 默认（禁 `all`），弹性 2 岗建群即入并静默待命。

---

## 门禁校验命令

在仓库根目录使用 Node.js 24 执行（零第三方依赖）：

```sh
node orca-bots-group/scripts/check-group-config.mjs
node --test orca-bots-group/scripts/check-group-config.test.mjs
```

如需叠加本地私有禁用词表做二次脱敏检查，可附加 `--deny-file <local-deny-list-path>`（该词表仅留在本机，切勿提交到公开仓库）。
