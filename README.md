# plugings

面向 **Orca**、**DeepSeek Harness Desktop（DSH）** 与 **Windows 网络分流** 的开源插件、工程技能包、宿主补丁与工具合集。

## 仓库总览

| 分类 | 目录 | 平台 / 宿主 | 核心能力 | 状态 | 文档入口 |
| --- | --- | --- | --- | --- | --- |
| **Orca 插件** | `bots-context-hub/` | Windows / macOS / Linux（Node 24 + Orca ≥ 1.4.246） | 多 Bot 协作 L1+L2+L3 上下文与三层 Skill 治理套件（`local.bots-context-hub` 0.4.0）：零依赖 `node:sqlite` + FTS5 8 工具 Stdio MCP Server、4 标签侧边栏面板（默认只读，干跑预览+人工确认写入）、L1 协作 Skill 模板与治理手册 | 已验证 | [README](bots-context-hub/README.md) · [L1+L2 手册](bots-context-hub/docs/bots-group-l1-l2-playbook.md) · [实测摘要](bots-context-hub/docs/validation-summary.md) |
| **Orca 插件 & 工具集** | `gemini-web-tool/` | Windows x64（Python 3.12 + Orca ≥ 1.4.276） | Orca 声明式插件 `local.gemlatch` 1.8.0 + Gemini 网页/桌面/Task MCP Server & CLI 工具集：GemLatch 队列派单、DPAPI 凭据保护、Tailscale Funnel 限时租期、防重投回执与百余项离线单元测试 | 部分可用 | [README](gemini-web-tool/README.md) · [插件手册](gemini-web-tool/orca-plugin/README.zh-CN.md) · [GemLatch 技能](gemini-web-tool/skills/gemlatch/SKILL.md) |
| **Orca 插件 & 补丁** | `orca-agent-egress/` | Windows / Linux x86-64（Orca） | Agent 出站代理套件：Windows 代理出口插件（`windows/`，`local.at-egress` 0.4.4）、Linux 命名空间隔离插件（`linux/`，`local.agent-egress-control` 0.2.2）与 Orca 1.4.288 Linux 宿主补丁（`host-patch/`） | 维护中 | [总览](orca-agent-egress/README.md) · [Windows](orca-agent-egress/windows/README.md) · [Linux](orca-agent-egress/linux/README.md) · [宿主补丁](orca-agent-egress/host-patch/README.md) |
| **Orca 协作模板** | `orca-bots-group/` | Windows / macOS / Linux（Node 24 + Orca） | 8 角色工程团队模板包（6 核 + 2 静默弹性）：5 阶段协作流、3 条轻量反馈回路、9 类防死锁协议、四层部署基线与零依赖 Node 24 门禁校验；复用 `bots-context-hub` L1/L2/L3 | 已验证 | [README](orca-bots-group/README.md) · [能力矩阵](orca-bots-group/docs/capability-permission-matrix.md) · [部署指南](orca-bots-group/docs/orca-deployment-guide.md) |
| **Orca & DSH Skills** | `pstack/` | Orca / Antigravity / DSH | 34 个工程工作流技能包（`poteto-mode`、`architect`、`tdd`、`interrogate` 等），含 Orca 原版与 DSH 迁移版 | 维护中 | [全部技能](pstack/skills) · [Orca 说明](pstack/skills/poteto-mode/references/orca-runtime.md) · [DSH 迁移说明](pstack/dsh/README.md) |
| **Windows 网络工具** | `windows-selective-tun/` | Windows | 按程序名走固定 TUN 出口、其余流量直连 Wi-Fi；含 Mihomo 配置、DNS/防火墙脚本、WireGuard 中转示例与验收步骤 | 维护中 | [部署与验收](windows-selective-tun/README.md) · [验收记录](windows-selective-tun/validation.md) |

> **状态说明**：`gemini-web-tool/` 标记为「部分可用」——其 Orca 插件必须在 `gemini-web-tool/` 下先用 `orca-plugin/build_release.py` 构建发布 ZIP（离线可显式传 `--wheelhouse <dir>` 只读复用本地 wheelhouse），解包后在发布目录运行 `prepare.py` 后方可安装；真实桌面、官网与 Tailscale Funnel 完整链路尚未通过验收。

---

## Orca 插件

### Bots Context Hub（`bots-context-hub/`）

面向多 Bot / 多运行时协作的完整 **L1 + L2 + L3 上下文与三层 Skill 治理套件（`local.bots-context-hub` v0.4.0）**，基于 **Node.js 24** 原生 `node:sqlite`（WAL + FTS5）与 `node:test`，零第三方依赖、无需构建步骤：

- **子 Worker 只读 CLI**（`mcp/cli.mjs`）：提供 **6 项只读子命令**，供无私有 MCP 的子任务按段读取 `ctx://`、SSOT 和 Vault。严禁无 MCP 的 Bot 或子 Worker 直接 `import ContextHubStore` 或直接打开 `hub.sqlite` 文件；父 Bot 负责写入并提供 Tab 3 的命令模板。
- **L3 Stdio MCP Server（`mcp/server.mjs`）**：提供 **8 个固定顺序工具**——原有 6 个共享上下文工具（`ctx_put`、`ctx_index`、`ctx_get`、`ctx_search`、`ctx_ssot_get`、`ctx_ssot_patch`）与 2 个 Skill 懒加载工具（`skill_search`、`skill_get`，固定列于工具表末尾，支持英文/CJK 混合检索与受路径及 `realpathSync` 边界保护的按需分段读取）；全程执行 64 KiB 整帧预算、`ctx_get` 单次 16 KiB UTF-8 字节上限、UTF-16 代理对安全分页、FTS5 + CJK/符号混合检索、检索偏移分页与 SSOT 最新优先尾窗和乐观锁。
- **4 标签侧边栏面板（`src/panel.tsx`）**：保持 `trusted-worker` 架构且 `capabilities: []`（零新增权限），打开与刷新**默认只读**，包含 4 个独立容错标签页：
  - **Tab 1 · 上下文与 SSOT**：Scope 切换、全库回退、缺失 `goal` / `author_bot` 提示、条目分批翻页与章节预览；
  - **Tab 2 · Token 体检**显示 Claude / Codex 快照覆盖、陈旧告警与有界只读源会话活动探测（源会话新于快照时提示从 Orca 原生入口重新采集），并展示 Provider 覆盖与盲区横幅，独立列出 L3 的 UTC 新增、最近变更、指针净省、作者及 SSOT。
  - **Tab 3 · 规范与接入**按受管技能包指纹核验 L1 投影，汇总活跃 Bot 数、MCP 当前版挂载数与 L1 匹配数，仅为选中且确认缺 MCP 的活跃 Bot 生成增量命令；识别旧版插件挂载（`attached_stale_version`），允许按需勾选并生成逐 Bot 的 `rm + add` 升级重挂命令。
  - **Tab 4 · Skill 治理**支持分组筛选、批量勾选、实时预算与对受引用保护技能的标注，提供三层 Skill 盘点（Tier 0 全局核心 / Tier 1 Bot 角色受管实目录副本投影 / Tier 2 `~/.orca/skill-vault` 归档与整树指纹校验无损回滚），所有归档、还原、角色投影与事务恢复写操作均强制 **Dry-Run 预览 + 人工确认** 后执行，绝不修改 `bot.json` 或未托管手工技能目录。
- **跨平台文件系统边界**：Skill 治理写操作要求同卷内支持硬链接与独占目录移动的文件系统（Windows 使用系统 PowerShell，Linux 使用 `/usr/bin/python3` 调用 `renameat2`，macOS 使用 `/usr/bin/ruby` 调用 `renamex_np`；原语不可用时失败关闭并保留可核验副本，只读盘点与 MCP 按需加载不受影响）。
- **L1 + L2 配套模板与文档**：内含受管投影通用协作 Skill [bots-group-context-discipline/SKILL.md](bots-context-hub/skills/bots-group-context-discipline/SKILL.md)、[L1+L2 治理手册](bots-context-hub/docs/bots-group-l1-l2-playbook.md) 与 [实测验证摘要](bots-context-hub/docs/validation-summary.md)（v0.1 阶段 6 工具基线固定 Schema 开销实测 1,082 tokens，跨 Antigravity / Codex / Claude 三运行时 69K 行 Rust 工作区实战群发压缩 97.1%）。

详见 [bots-context-hub/README.md](bots-context-hub/README.md)。

### GemLatch & Gemini 本机工具集（`gemini-web-tool/`）

面向 Orca 与本机 Windows 环境的 **GemLatch 声明式插件（`local.gemlatch` 1.8.0）** 与 **Gemini 网页 / 桌面 / Task MCP Server & CLI 工具集**：

- **Orca 声明式插件（`orca-plugin/plugin/`）**：提供命令型 Stdio MCP 服务 `gemlatch_orca`，暴露 `gemlatch_agent_task`（固定 Agent 连接隔离样例派单）与 `gemlatch_task`（1.7.1 兼容入口）；插件必须先使用 `orca-plugin/build_release.py` 构建发布 ZIP（离线可显式传 `--wheelhouse <dir>` 只读复用本地 wheelhouse），解包后在发布目录运行 `prepare.py` 锁定依赖与 SHA-256 校验，方可安装。
- **共享 MCP Server 与 CLI（`server.py`、`gemini_cli.py`）**：支持 `gemlatch_task`、`gemini_native_task`、`gemini_desktop_task`、`gemini_web_ask` 四类能力，具备跨进程锁、防重投回执、Windows DPAPI 凭据加密与 Tailscale Funnel 1–20 分钟限时租期。
- **配套技能与离线验收**：内含 [gemlatch/SKILL.md](gemini-web-tool/skills/gemlatch/SKILL.md)、[ask-gemini-web/SKILL.md](gemini-web-tool/skills/ask-gemini-web/SKILL.md) 与 [gemlatch-orca/SKILL.md](gemini-web-tool/orca-plugin/skills/gemlatch-orca/SKILL.md)，提供百余项离线单元测试与 `verify.py` 发现/夹具校验；真实桌面、官网与 Tailscale Funnel 完整链路尚未通过验收。

详见 [gemini-web-tool/README.md](gemini-web-tool/README.md) 与 [gemini-web-tool/orca-plugin/README.zh-CN.md](gemini-web-tool/orca-plugin/README.zh-CN.md)。

### Agent 代理管理（`orca-agent-egress/`）

详见 [orca-agent-egress/README.md](orca-agent-egress/README.md)。

| 实现 | 适用场景 |
| --- | --- |
| [Windows 代理出口](orca-agent-egress/windows/README.md)（`local.at-egress` 0.4.4） | 在面板按 Agent 或 Bot 选择出口、检查代理和公网 IP。终端与原生启动器设置进程环境，也可继承系统分流。主机级断流需另配 Windows 网络策略。 |
| [Linux Agent Egress Control](orca-agent-egress/linux/README.md)（`local.agent-egress-control` 0.2.2） | 在 Linux x86-64 上将受管 Agent 放入独立网络命名空间。支持全局代理、按 Agent 覆盖、阻断与健康探测恢复。原生 Chat、Bot、Worker、会话恢复和配对执行可使用 [Orca 1.4.288 宿主补丁](orca-agent-egress/host-patch/README.md)。 |

### Orca Bots Group v2（`orca-bots-group/`）

面向 Orca 多 Bot 协作的 **8 角色工程团队模板包（6 核 + 2 静默弹性）**，覆盖 **5 阶段端到端协作流 + 3 条轻量反馈回路**、R1–R5 权限边界、9 类防死锁协议与四层部署指引；群内 400 字微格式与 L1/L2/L3 上下文治理直接复用 [bots-group-l1-l2-playbook.md](bots-context-hub/docs/bots-group-l1-l2-playbook.md) 与 [bots-group-context-discipline/SKILL.md](bots-context-hub/skills/bots-group-context-discipline/SKILL.md)，不复制漂移副本，并提供无 MCP 时的共享文件、Item `--file` 与只读 CLI 回退。详见 [orca-bots-group/README.md](orca-bots-group/README.md)。

---

## Orca & DSH Skills

### pstack（Orca 版）

`pstack` 是一个包含 34 个技能的工程工作流包。主入口 `poteto-mode` 按任务选择工作流程，也可以单独调用 `architect` 讨论接口设计，用 `tdd` 编写回归测试，或用 `interrogate` 审查代码改动。[查看全部技能](pstack/skills)

将 `pstack/skills/` 下的 34 个技能目录复制到 `~/.agents/skills/`，保留各目录的名称和同级关系。安装后，主入口位于 `~/.agents/skills/poteto-mode/SKILL.md`。使用 Antigravity 时，可在 `~/.gemini/config/skills/` 下为这些技能目录建立同名链接。

在 Orca 的 Codex 对话里输入 `用 $poteto-mode 审查当前改动` 即可调用主入口。模型默认继承当前代理的设置，也可以用 `$setup-pstack` 调整。[Orca 运行说明](pstack/skills/poteto-mode/references/orca-runtime.md)

本包移植自 Lauren Tan 的 pstack 0.9.0，保留上游 MIT 许可证。[上游源码](https://github.com/poteto/plugins/tree/74dd2291e8e37b12fd6dc49b2acbd655c6bdaf12/pstack) · [许可证](pstack/LICENSE)

### pstack（DeepSeek Harness Desktop 迁移版）

保留上述 Orca 版本，另提供 34 个技能的 DSH 适配版。它将子代理、模型选择、任务续跑和文件工具映射到 DSH，并保留原有显式调用策略与 MIT 许可证。安装目录为 `${DSH_HOME}/skills/`（而非 Desktop 应用安装目录或 profile 目录）：

```bash
python3 pstack/dsh/build.py
python3 pstack/dsh/install.py
python3 pstack/dsh/install.py --check
```

请在 Desktop 提供的终端环境中执行，或明确设置当前 Desktop 使用的 `DSH_HOME`（未设置时默认 `~/.dsh`）。使用方式、验证与宿主差异见 [DSH 迁移说明](pstack/dsh/README.md)。

---

## Windows 网络工具

### 按需 TUN 分流（`windows-selective-tun/`）

登记的浏览器和 AI 客户端走固定出口，游戏和其他未登记程序默认走 Wi-Fi，有独立账号的客户端可使用第二出口。目录含 Mihomo 配置、Windows DNS 与防火墙工具、WireGuard 中转示例及断链验收步骤。[部署与验收](windows-selective-tun/README.md) · [WireGuard 中转说明](windows-selective-tun/wireguard.md)

---

## 仓库目录结构

```text
plugings/
├── bots-context-hub/          # Bots Context Hub v0.4.0 Orca 插件（4 标签面板 + 8 工具 Stdio MCP Server + L1/L2 文档与 Skill）
├── gemini-web-tool/           # GemLatch 1.8.0 Orca 插件 + Gemini 网页/桌面/Task MCP Server & CLI
├── orca-agent-egress/         # Orca Agent 代理出口系列（windows/ 0.4.4、linux/ 0.2.2、host-patch/）
├── orca-bots-group/           # 8 角色 Orca 多 Bot 工程协作模板包（6 核 + 2 静默弹性 + 协议与 Node 24 门禁校验）
├── pstack/                    # 34 个工程工作流技能包（Orca 版 + DSH 迁移版）
├── windows-selective-tun/     # Windows 按需 TUN 分流配置与验收工具
├── .gitignore
└── README.md
```

---

## 仓库规范与门禁校验

### 公开仓库脱敏原则

本仓库为公开仓库，提交任何代码、文档、示例配置或测试数据时必须遵守：

1. **禁止硬编码本机用户路径**：统一使用 `~/.orca/...`、`~/.agents/...` 或 `<repo-path>` 等占位符，不出现个人用户名或绝对盘符路径。
2. **禁止提交私密凭证与运行态产物**：严禁包含 API Key、Token、私钥、私人账号/Bot 标识，以及 `.orca/`、`node_modules/`、`*.sqlite*`、`*.log` 等本地生成物。

### Orca 插件通用门禁命令

修改任意 Orca 插件目录（以 `<plugin-dir>` 表示，如 `bots-context-hub`、`gemini-web-tool/orca-plugin/plugin`、`orca-agent-egress/windows`、`orca-agent-egress/linux`）后，建议在仓库根目录执行完整门禁：

```sh
orca plugin validate <plugin-dir> --json
orca plugin test <plugin-dir> --json
orca plugin check <plugin-dir> --json
```

对于 `bots-context-hub`，需同时运行 Node 24 原生 MCP 测试套件：

```sh
node --test --test-timeout=15000 bots-context-hub/mcp/server.test.mjs bots-context-hub/mcp/cli.test.mjs
```

对于 `gemini-web-tool`，需同时在 `gemini-web-tool/` 目录下运行 Python 离线单元测试与夹具校验：

```sh
python -m unittest discover -s tests -p "test_*.py"
python verify.py discovery
python verify.py desktop-fixture
python verify.py native-fixture
```

其中 `python verify.py discovery` 在本地 `.gemini-state` 初始化回执记录，不启动浏览器原生操作；其余 `desktop-fixture` 与 `native-fixture` 为脚本化离线夹具。`python verify.py fixture` 需要本机运行中的 Orca 桌面且当前项目目录已注册/打开，**不是纯离线夹具**，不能作为纯离线验证替代。真实桌面、官网与 Tailscale Funnel 完整链路未通过验收。

注意：`gemini-web-tool/` 源码检出没有 `.venv` 时，运行 `orca plugin test gemini-web-tool/orca-plugin/plugin --json` 会 exit 1；需要将 `GEMLATCH_TEST_PYTHON` 设为含依赖的 Python 解释器绝对路径，或按 README 构建发布 ZIP 并运行 `prepare.py` 后使用包内解释器。`orca plugin validate` 与 `orca plugin check` 可通过。

对于 `orca-bots-group`，需在仓库根目录运行 Node 24 原生门禁校验与单元测试：

```sh
node orca-bots-group/scripts/check-group-config.mjs
node --test orca-bots-group/scripts/check-group-config.test.mjs
```

对于 `windows-selective-tun`，需在 `windows-selective-tun/` 目录下运行 Python 策略测试与 PowerShell 宿主测试：

```powershell
python -B -m unittest -v test_profile
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\Test-Host.ps1
```

`test_profile` 的静态生成用例无需额外依赖；可选设置 `MIHOMO_BIN`（如 `$env:MIHOMO_BIN = (Get-Command mihomo.exe).Source` 或指向其绝对路径）以运行核心流量测试 `test_process_routing_and_protected_outage`，未设置时该用例会跳过。`Test-Host.ps1` 在普通 PowerShell 会话中模拟系统设置写入。
