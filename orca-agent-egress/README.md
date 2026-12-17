# Orca Agent Egress 系列

围绕 **Orca** Agent 网络出口管理的插件与宿主补丁合集，按平台与职责拆分为三个独立子包，各自保留独立的插件清单、最小权限集与验证门禁。

## 子包总览

| 子包 | 平台 / 宿主 | 标识（`pluginKey`） | 核心能力 | 文档入口 |
| --- | --- | --- | --- | --- |
| [`windows/`](windows/) | Windows（Orca ≥ 1.4.284） | `local.at-egress`（0.4.4） | 在侧边栏按终端 Agent、原生 Chat 或 Bot 选择代理出口、检测连通性与公网 IP；注入进程代理环境或继承系统分流 | [Windows 插件说明](windows/README.md) |
| [`linux/`](linux/) | Linux x86-64（Orca ≥ 1.4.288） | `local.agent-egress-control`（0.2.2） | 通过 Bubblewrap + seccomp 将受管 Agent 及其子进程隔离到独立网络命名空间，支持全局代理、按 Agent 覆盖、阻断与健康探测恢复 | [Linux 插件说明](linux/README.md) · [宿主集成与验收](linux/HOST-INTEGRATION.md) |

## Windows vs Linux 选型对照

| 维度 | `windows/`（`local.at-egress`） | `linux/`（`local.agent-egress-control`） |
| --- | --- | --- |
| **隔离机制** | 进程环境变量注入（`HTTP_PROXY` / `HTTPS_PROXY` / `ALL_PROXY`）+ 本地 HMAC 原生启动器，或继承系统 TUN 分流 | Bubblewrap 独立网络命名空间（仅 loopback）+ C `seccomp` guard + Unix socket HTTP CONNECT 代理 broker |
| **最小权限** | `storage:own` | `settings:own`、`workspace:read` |
| **原生 Chat / Bot 覆盖** | 通过 Orca「设置 → Agents」自定义启动命令接入内置 `native-launcher` | 标准 Orca 1.4.288 覆盖新建本机 Agent 终端；原生 Chat、Bot、Worker、恢复与配对需配套 [`host-patch/`](host-patch/README.md) |
| **主机级断流** | 需配合 Windows 网络策略（参见 [`windows-selective-tun/`](../windows-selective-tun/README.md)） | 内置隔离与健康探测断流恢复，不依赖 `sudo` 或系统防火墙 |

## 安装与验证入口

在仓库根目录按需安装对应子包（Linux 桌面下 Orca CLI 通常为 `orca-ide`）：

```sh
# Windows 代理出口插件
orca plugin validate orca-agent-egress/windows --json
orca plugin test orca-agent-egress/windows --json
orca plugin check orca-agent-egress/windows --json
orca plugin install orca-agent-egress/windows --json

# Linux 命名空间隔离插件（默认安装到 ~/.local/libexec/orca-agent-egress，可在面板编辑并校验配置）
make -C orca-agent-egress/linux install
orca-ide plugin validate orca-agent-egress/linux --json
orca-ide plugin test orca-agent-egress/linux --json
orca-ide plugin check orca-agent-egress/linux --json
orca-ide plugin install "$PWD/orca-agent-egress/linux" --json
```

Linux 宿主补丁的应用、构建与回归步骤见 [host-patch/README.md](host-patch/README.md)。

## 目录结构与路径迁移说明

```text
orca-agent-egress/
├── README.md      # 本总览文档
├── windows/       # 原仓库根目录 orca-agent-egress/
├── linux/         # 原仓库根目录 orca-agent-egress-linux/
└── host-patch/    # 原仓库根目录 orca-agent-egress-host/
```

本目录由原仓库根目录平铺的 `orca-agent-egress/`、`orca-agent-egress-linux/` 与 `orca-agent-egress-host/` 归并整理而来。两个插件的 `pluginKey`（`local.at-egress` 与 `local.agent-egress-control`）、`egress-policy-v1` 存储键、Linux 出站绑定协议 1 与 `host-patch/` 补丁内容均未变更，已安装的插件、既有配置及宿主补丁保持兼容。当前插件版本分别为 Windows `0.4.4` 与 Linux `0.2.2`。`linux/` 的默认运行时路径为 `~/.local/libexec/orca-agent-egress/launch.py`（安装后可自动发现），仍可在设置或面板中显式覆盖。`host-patch/` 补丁以原始 LF 文本保存（见 `.gitattributes` 的 `*.patch -text`），应用与核对 SHA-256 时请保持补丁字节不变。
