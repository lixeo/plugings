# plugings

面向 **Orca**、**DeepSeek Harness Desktop（DSH）** 与 **Windows 网络分流** 的开源插件、工程技能包、宿主补丁与工具合集。

## 仓库总览

| 分类 | 目录 | 平台 / 宿主 | 核心能力 | 状态 | 文档入口 |
| --- | --- | --- | --- | --- | --- |
| **Orca 插件** | `bots-context-hub/` | Windows / macOS / Linux（Node 24 + Orca ≥ 1.4.246） | 多 Bot 协作 L1+L2+L3 上下文与 Token 治理套件：零依赖 `node:sqlite` + FTS5 Stdio MCP Server、只读侧边栏面板、L1 技能模板与治理手册 | 已验证 | [README](bots-context-hub/README.md) · [L1+L2 手册](bots-context-hub/docs/bots-group-l1-l2-playbook.md) · [实测摘要](bots-context-hub/docs/validation-summary.md) |
| **Orca 插件 & 工具集** | `gemini-web-tool/` | Windows x64（Python 3.12 + Orca ≥ 1.4.276） | Orca 声明式插件 `local.gemlatch` 1.8.0 + Gemini 网页/桌面/Task MCP Server & CLI 工具集：GemLatch 队列派单、DPAPI 凭据保护、Tailscale Funnel 限时租期、防重投回执与 百余项离线单元测试 | 已验证 | [README](gemini-web-tool/README.md) · [插件手册](gemini-web-tool/orca-plugin/README.zh-CN.md) · [GemLatch 技能](gemini-web-tool/skills/gemlatch/SKILL.md) |
| **Orca 插件 & 补丁** | `orca-agent-egress/` | Windows / Linux x86-64（Orca） | Agent 出站代理套件：Windows 代理出口插件（`windows/`）、Linux 命名空间隔离插件（`linux/`）与 Orca 1.4.288 Linux 宿主补丁（`host-patch/`） | 维护中 | [总览](orca-agent-egress/README.md) · [Windows](orca-agent-egress/windows/README.md) · [Linux](orca-agent-egress/linux/README.md) · [宿主补丁](orca-agent-egress/host-patch/README.md) |
| **Orca & DSH Skills** | `pstack/` | Orca / Antigravity / DSH | 34 个工程工作流技能包（`poteto-mode`、`architect`、`tdd`、`interrogate` 等），含 Orca 原版与 DSH 迁移版 | 维护中 | [全部技能](pstack/skills) · [Orca 说明](pstack/skills/poteto-mode/references/orca-runtime.md) · [DSH 迁移说明](pstack/dsh/README.md) |
| **Windows 网络工具** | `windows-selective-tun/` | Windows | 按程序名走固定 TUN 出口、其余流量直连 Wi-Fi；含 Mihomo 配置、DNS/防火墙脚本、WireGuard 中转示例与验收步骤 | 维护中 | [部署与验收](windows-selective-tun/README.md) · [验收记录](windows-selective-tun/validation.md) |

---

## Orca 插件

### Bots Context Hub（`bots-context-hub/`）

面向多 Bot / 多运行时协作的完整 **L1 + L2 + L3 上下文与 Token 治理套件**，基于 **Node.js 24** 原生 `node:sqlite`（WAL + FTS5）与 `node:test`，零第三方依赖、无需构建步骤：

- **L3 Stdio MCP Server（`mcp/server.mjs`）**：提供 `ctx_put`、`ctx_index`、`ctx_get`、`ctx_search`、`ctx_ssot_get`、`ctx_ssot_patch` 六个工具，实现 64 KiB 整帧预算、UTF-16 代理对安全分页、FTS5 + CJK/符号混合检索与 SSOT 乐观锁。
- **只读侧边栏面板（`src/panel.tsx`）**：`trusted-worker` 架构且 `capabilities: []`，包含 **上下文与 SSOT**、**Token 体检（近 7 天本地日历缓存指标 + 全局 Skills 阈值告警）** 与 **规范与接入（SOUL.md / SKILL.md 合规检查）** 三个标签页。
- **L1 + L2 配套模板与文档**：内含通用协作 Skill [bots-group-context-discipline/SKILL.md](bots-context-hub/skills/bots-group-context-discipline/SKILL.md)、[L1+L2 治理手册](bots-context-hub/docs/bots-group-l1-l2-playbook.md) 与 [实测验证摘要](bots-context-hub/docs/validation-summary.md)（跨 Antigravity / Codex / Claude 三运行时 69K 行 Rust 工作区实战群发压缩 97.1%，MCP 固定开销 1,082 tokens）。

详见 [bots-context-hub/README.md](bots-context-hub/README.md)。

### GemLatch & Gemini 本机工具集（`gemini-web-tool/`）

面向 Orca 与本机 Windows 环境的 **GemLatch 声明式插件（`local.gemlatch` 1.8.0）** 与 **Gemini 网页 / 桌面 / Task MCP Server & CLI 工具集**：

- **Orca 声明式插件（`orca-plugin/plugin/`）**：提供命令型 Stdio MCP 服务 `gemlatch_orca`，暴露 `gemlatch_agent_task`（固定 Agent 连接隔离样例派单）与 `gemlatch_task`（1.7.1 兼容入口），配合 `prepare.py` 锁定依赖与 SHA-256 校验。
- **共享 MCP Server 与 CLI（`server.py`、`gemini_cli.py`）**：支持 `gemlatch_task`、`gemini_native_task`、`gemini_desktop_task`、`gemini_web_ask` 四类能力，具备跨进程锁、防重投回执、Windows DPAPI 凭据加密与 Tailscale Funnel 1–20 分钟限时租期。
- **配套技能与离线验收**：内含 [gemlatch/SKILL.md](gemini-web-tool/skills/gemlatch/SKILL.md)、[ask-gemini-web/SKILL.md](gemini-web-tool/skills/ask-gemini-web/SKILL.md) 与 [gemlatch-orca/SKILL.md](gemini-web-tool/orca-plugin/skills/gemlatch-orca/SKILL.md)，提供 百余项离线单元测试与 `verify.py` 离线夹具校验。

详见 [gemini-web-tool/README.md](gemini-web-tool/README.md) 与 [gemini-web-tool/orca-plugin/README.zh-CN.md](gemini-web-tool/orca-plugin/README.zh-CN.md)。

### Agent 代理管理（`orca-agent-egress/`）

详见 [orca-agent-egress/README.md](orca-agent-egress/README.md)。

| 实现 | 适用场景 |
| --- | --- |
| [Windows 代理出口](orca-agent-egress/windows/README.md) | 在面板按 Agent 或 Bot 选择出口、检查代理和公网 IP。终端与原生启动器设置进程环境，也可继承系统分流。主机级断流需另配 Windows 网络策略。 |
| [Linux Agent Egress Control](orca-agent-egress/linux/README.md) | 在 Linux x86-64 上将受管 Agent 放入独立网络命名空间。支持全局代理、按 Agent 覆盖、阻断与健康探测恢复。原生 Chat、Bot、Worker、会话恢复和配对执行可使用 [Orca 1.4.288 宿主补丁](orca-agent-egress/host-patch/README.md)。 |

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
├── bots-context-hub/          # Orca 插件 + Stdio MCP Server + L1/L2 协作文档与 Skill
├── gemini-web-tool/           # GemLatch 1.8.0 Orca 插件 + Gemini 网页/桌面/Task MCP Server & CLI
├── orca-agent-egress/         # Orca Agent 代理出口系列（windows/、linux/、host-patch/）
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
node --test --test-timeout=15000 bots-context-hub/mcp/server.test.mjs
```

对于 `gemini-web-tool`，需同时在 `gemini-web-tool/` 目录下运行 Python 离线单元测试与夹具校验：

```sh
python -m unittest discover -s tests -p "test_*.py"
python verify.py desktop-fixture
python verify.py native-fixture
```
