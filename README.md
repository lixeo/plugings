# plugings

面向 **Orca**、**DeepSeek Harness Desktop（DSH）** 与 **Windows 网络分流** 的开源插件、工程技能包、宿主补丁与工具合集。

## 仓库总览

| 分类 | 目录 | 平台 / 宿主 | 核心能力 | 状态 | 文档入口 |
| --- | --- | --- | --- | --- | --- |
| **Orca 插件** | `bots-context-hub/` | Windows / macOS / Linux（Node 24 + Orca ≥ 1.4.248） | 多 Bot 协作 L1+L2+L3 上下文与三层 Skill 治理套件（已迁移至独立仓库 `lixeo/bots-context-hub`，原生支持 `orca plugin install lixeo/bots-context-hub`） | 已迁移至独立仓库 | [跳转说明](bots-context-hub/README.md) · [独立仓库](https://github.com/lixeo/bots-context-hub) |
| **Orca 插件 & 工具集** | `gemini-web-tool/` | Windows x64（Python 3.12 + Orca ≥ 1.4.276） | Orca 声明式插件 `local.gemlatch` 1.8.0 + Gemini 网页/桌面/Task MCP Server & CLI 工具集：GemLatch 队列派单、DPAPI 凭据保护、Tailscale Funnel 限时租期、防重投回执与百余项离线单元测试 | 部分可用 | [README](gemini-web-tool/README.md) · [插件手册](gemini-web-tool/orca-plugin/README.zh-CN.md) · [GemLatch 技能](gemini-web-tool/skills/gemlatch/SKILL.md) |
| **Orca 插件 & 补丁** | `orca-agent-egress/` | Windows / Linux x86-64（Orca） | Agent 出站代理套件：Windows 代理出口插件（`windows/`，`local.at-egress` 0.4.4）、Linux 命名空间隔离插件（`linux/`，`local.agent-egress-control` 0.2.2）与 Orca 1.4.288 Linux 宿主补丁（`host-patch/`） | 维护中 | [总览](orca-agent-egress/README.md) · [Windows](orca-agent-egress/windows/README.md) · [Linux](orca-agent-egress/linux/README.md) · [宿主补丁](orca-agent-egress/host-patch/README.md) |
| **Orca 协作模板** | `orca-bots-group/` | Windows / macOS / Linux（Node 24 + Orca） | 8 角色工程团队模板包（6 核 + 2 静默弹性）：5 阶段协作流、3 条轻量反馈回路、9 类防死锁协议、低噪群内交互通信指南、四层部署基线与零依赖 Node 24 门禁校验；零漂移复用 `lixeo/bots-context-hub` L1/L2/L3 | 维护中 | [README](orca-bots-group/README.md) · [能力矩阵](orca-bots-group/docs/capability-permission-matrix.md) · [交互指南](orca-bots-group/docs/interaction-communication-guide.md) · [部署指南](orca-bots-group/docs/orca-deployment-guide.md) |
| **Orca & DSH Skills** | `pstack/` | Orca / Antigravity / DSH | 34 个工程工作流技能包（`poteto-mode`、`architect`、`tdd`、`interrogate` 等），含 Orca 原版与 DSH 迁移版 | 维护中 | [全部技能](pstack/skills) · [Orca 说明](pstack/skills/poteto-mode/references/orca-runtime.md) · [DSH 迁移说明](pstack/dsh/README.md) |
| **Windows 网络工具** | `windows-selective-tun/` | Windows | 按程序名走固定 TUN 出口、其余流量直连 Wi-Fi；含 Mihomo 配置、DNS/防火墙脚本、WireGuard 中转示例与验收步骤 | 维护中 | [部署与验收](windows-selective-tun/README.md) · [验收记录](windows-selective-tun/validation.md) |

> **状态说明**：`gemini-web-tool/` 标记为「部分可用」——其 Orca 插件必须在 `gemini-web-tool/` 下先用 `orca-plugin/build_release.py` 构建发布 ZIP（离线可显式传 `--wheelhouse <dir>` 只读复用本地 wheelhouse），解包后在发布目录运行 `prepare.py` 后方可安装；真实桌面、官网与 Tailscale Funnel 完整链路尚未通过验收。

---

## Orca 插件

### Bots Context Hub（`bots-context-hub/` · 已迁移至独立仓库）

Bots Context Hub 已迁移至独立公开仓库 **[lixeo/bots-context-hub](https://github.com/lixeo/bots-context-hub)**（v0.5.0+），原生支持 `orca plugin install lixeo/bots-context-hub`（插件身份 `lixeo.bots-context-hub`）、稳定自动升级 Shim、跨平台无 Python SQLite 只读快照与一键原子迁移/回滚。

本目录仅保留跳转说明，旧版 v0.4.0 代码归档见提交 [`1764fe0`](https://github.com/lixeo/plugings/tree/1764fe09af1269d116cc4c5f611fea2d8a4871c9/bots-context-hub)。详见 [bots-context-hub/README.md](bots-context-hub/README.md)。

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

### Orca Bots Group v2.1（`orca-bots-group/`）

面向 Orca 多 Bot 协作的 **8 角色工程团队模板包（6 核 + 2 静默弹性）**，覆盖 **5 阶段端到端协作流 + 3 条轻量反馈回路**、R1–R5 权限边界、9 类防死锁协议、低噪群屏四要素与 Bot 间交互通信指南（[interaction-communication-guide.md](orca-bots-group/docs/interaction-communication-guide.md)）及四层部署指引；面向用户的字数硬预算与 L1/L2/L3 上下文治理零漂移复用独立仓库 `lixeo/bots-context-hub` 单一事实源（[bots-group-l1-l2-playbook.md](https://github.com/lixeo/bots-context-hub/blob/main/docs/bots-group-l1-l2-playbook.md) 与 [bots-group-context-discipline/SKILL.md](https://github.com/lixeo/bots-context-hub/blob/main/skills/bots-group-context-discipline/SKILL.md)），不跨仓复制正文，并提供无 MCP 时的 `<shared-context-dir>`、Item `--file` 与 `~/.orca/context-hub/bin/cli-shim.mjs` 只读回退。详见 [orca-bots-group/README.md](orca-bots-group/README.md)。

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
├── bots-context-hub/          # 重定向占位 README（已迁移至独立仓库 github.com/lixeo/bots-context-hub）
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

修改任意 Orca 插件目录（以 `<plugin-dir>` 表示，如 `gemini-web-tool/orca-plugin/plugin`、`orca-agent-egress/windows`、`orca-agent-egress/linux`）后，建议在仓库根目录执行完整门禁：

```sh
orca plugin validate <plugin-dir> --json
orca plugin test <plugin-dir> --json
orca plugin check <plugin-dir> --json
```

对于已迁移的 `bots-context-hub`，请前往独立仓库 `https://github.com/lixeo/bots-context-hub` 运行门禁与测试。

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
