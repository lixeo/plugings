# Orca 本机 Gemini 工具

本目录提供两类入口：

- **新开发委托：GemLatch v0.5.1**（本机隔离队列、显式授权的合成纯文本样例，以及 `local.gemlatch` Orca 插件）。
- **旧网页问答与既有回执**：`gemini-web` / `gemini_web_ask`，`--task` / `--native-task`，以及用户级技能。

## 支持范围

GemLatch 仅支持 **Windows 10/11 x64** 与 **64 位 CPython 3.12**。每个派单号对应单笔合成样例，内容为纯文本，不提供本地文件、代码仓库或命令访问。真实双轮开发验收**未通过**；`desktop-fixture` / `native-fixture` 只是离线脚本夹具，不能作为真机双轮验收证据。大量 2026-12-06/2026-12-08 的历史验收流水已移至 [docs/acceptance-history.md](docs/acceptance-history.md)。

## 全新检出快速开始

前置条件：Windows x64、64 位 CPython 3.12（`py -3.12` 或完整路径，包含 `venv` 和 `pip`）；安装插件还需要 Orca 1.4.276 或更新版本。在 `gemini-web-tool/` 目录执行：

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

### 1. 构建发布 ZIP

```powershell
py -3.12 orca-plugin\build_release.py
# 显式复用已就绪的本地 wheelhouse（不联网、不修改目录内容）
py -3.12 orca-plugin\build_release.py --wheelhouse <wheelhouse-dir>
```

`build_release.py` 会核对 `orca-plugin/requirements-win-x64-py312.lock` 中的固定版本和 SHA-256。默认目录 `orca-plugin/wheelhouse/` 缺失或不完整时会调用下面这条命令下载并校验全部锁定依赖（需要联网访问 PyPI），且仅清理与锁定包名对应的过期 wheel，不会删除其他文件：

```powershell
python -m pip --isolated download --only-binary=:all: --require-hashes -r orca-plugin\requirements-win-x64-py312.lock -d <wheelhouse-dir>
```

显式传入 `--wheelhouse <dir>` 时只读复用，绝不联网下载，也不删除目录内任何文件：目录必须已含全部锁定 wheel 且版本与 SHA-256 一致；无关的 `.whl` 会被忽略（不打包、不删除）；目录未就绪时直接报错并给出手动 `pip download` 提示。空的 `--wheelhouse ""` 会被直接拒绝，不会解析为当前目录。产物为 `dist/GemLatch-Orca-1.8.0.zip` 及同名 `.sha256`。

### 2. 解包并准备插件

在解包后的发布目录执行（不要在源码检出直接运行 `prepare.py`）：

```powershell
py -3.12 -X utf8 "<install-root>\prepare.py"
# 离线提供官方 GemLatch v0.5.1 归档
py -3.12 -X utf8 "<install-root>\prepare.py" --gemlatch-zip "<path>\gemlatch-v0.5.1-windows-x86_64.zip"
# 指定其他 wheel 目录
py -3.12 -X utf8 "<install-root>\prepare.py" --wheelhouse "<wheelhouse-dir>"
```

`prepare.py` 会创建隔离 `.venv`，从随包 `wheelhouse/` 离线安装锁定依赖，并校验官方 GemLatch ZIP 与 `gemlatch.exe` 的固定 SHA-256。缺少 wheelhouse 时会停止并给出可执行提示。

### 3. 校验、安装与核对

```powershell
orca plugin validate "<install-root>\plugin" --json
orca plugin inspect "<install-root>\plugin" --json
orca plugin install "<install-root>\plugin" --environment local --json
```

若返回 `approval_required`，请核对本地 `local.gemlatch` 1.8.0、`declarative` 执行档与唯一的 `gemlatch_orca` 命令贡献，再按本次返回的批准信息安装。安装审批需要本人确认，无法由工具代办。

## 使用入口

新开发委托优先调用共享 MCP 的 `gemlatch_task`（`request_id`，可选 `prompt`）或已安装插件的 `gemlatch_agent_task`：

```powershell
gemini-web --gemlatch-task runs-demo '请为相邻整数游程统计写出简短思路和完整的 Python 函数。在回报中保留缩进。'
gemini-web --gemlatch-task runs-demo

# 临时公开合成样例入口（需要本人授权、Tailscale Funnel 和 Chrome）
gemini-web --gemlatch-admin open runs-demo --tunnel funnel --minutes 12
gemini-web --gemlatch-admin connection runs-demo
gemini-web --gemlatch-admin close runs-demo
```

旧网页问答 CLI：

```powershell
gemini-web '请计算 215 + 78 是多少？只回答整数。'
```

在本机真实官网提问曾返回 `293`（exit 0）；该路径依赖运行中的 Orca 内置浏览器、网络与登录会话，不在离线测试范围内。

带引号或换行的文本可通过 `--stdin-json` 从标准输入传入一个 UTF-8 JSON 字符串；非法 JSON、非法 UTF-8 或非字符串输入返回 `INVALID_INPUT`（exit 1，stderr 为 JSON 错误对象）。

用户级 MCP 配置使用本地 stdio 启动 `<project-root>/server.py --shared`（解释器为 `<project-root>/.venv/Scripts/python.exe`，超时 215 秒）；技能位于 [skills/ask-gemini-web/SKILL.md](skills/ask-gemini-web/SKILL.md) 与 [skills/gemlatch/SKILL.md](skills/gemlatch/SKILL.md)，插件版本与安装步骤见 [orca-plugin/README.zh-CN.md](orca-plugin/README.zh-CN.md)。

## 验证范围与测试矩阵

| 命令或检查 | 无 Orca / 无 Gemini 账号可运行 | 实际依赖 |
| --- | --- | --- |
| `python -m unittest discover -s tests -v` | 是（纯离线、仅临时目录与 loopback） | CPython 3.12 与 `requirements.txt`；缺少固定 GemLatch 二进制的用例会自动跳过 |
| `python verify.py discovery` | 是 | Python 依赖；在本地 `.gemini-state` 初始化回执记录，不启动浏览器原生操作 |
| `python verify.py desktop-fixture` | 是 | 脚本化桌面夹具，无 Orca、无账号、无网络 |
| `python verify.py native-fixture` | 是 | 脚本化原生 Task 夹具，无 Orca、无账号、无网络 |
| `python verify.py fixture` | 否（**不是纯离线夹具**） | 需要本机运行的 Orca 桌面且本项目目录已注册/打开，由 Orca 内置浏览器打开本地 `tests/fixture.html`；不需要 Gemini 账号，但需要 Orca 浏览器宿主 |
| `python verify.py registered --bot-home <bot-home-dir>` | 否 | 读取显式传入的 Orca bot/Codex 用户级配置，实际提问还会访问真实官网，需要登录会话与网络 |
| `python verify.py desktop-registered --bot-home <bot-home-dir> --turn N` | 否 | 需要 Orca 桌面与 Gemini 桌面应用/账号，`--send-sample` 会真实提交 |
| `python verify.py native-registered --task-id ID --worker-dispatch CTX` | 否 | 需要已注册的 Orca worker 身份；属于只读回执核对 |
| `python verify.py live` | 否 | 需要真实 Gemini 网页、登录会话与网络 |
| `GEMLATCH_TEST_PYTHON=<abs-python> orca plugin test <plugin-dir> --json` | 是 | 离线校验插件清单、stdio 握手与工具发现 |
| `python orca-plugin\build_release.py`（省略 `--wheelhouse`） | 是（无需 Orca/账号；默认目录缺 wheel 时需联网，显式 `--wheelhouse` 就绪时可完全离线） | 默认目录缺失或不完整时自动下载并校验锁定依赖，自愈仅清理锁定包名对应的过期 wheel；显式 `--wheelhouse <dir>` 为只读复用，未就绪直接报错并给出手动 `pip download` 提示 |
| `<install-root>\.venv\Scripts\python.exe -E -B -s -X utf8 <install-root>\verify_offline.py`（及同理的 `verify_agent.py`） | 是（prepare 完成后仅 loopback；`verify_agent.py` 使用 Windows DPAPI） | 已准备的发布目录、官方 GemLatch v0.5.1 可执行文件与锁定 wheel 依赖；不需要 Orca 运行、账号或 Tailscale；清单须有非空 `command` 且 `args` 末尾为 `stdio` |
| `tailscale funnel` / `--gemlatch-admin open` / 官网绑定与 `send-once` | 否 | 需要真实 Tailscale Funnel、Chrome、Gemini 账号与本人确认 |

当前仓库的离线验证只覆盖 Python 单元测试、`discovery` / `desktop-fixture` / `native-fixture` 夹具、插件 Node 测试和本地打包流程；`verify.py fixture` 依赖已注册的 Orca 项目，真实桌面双轮开发验收仍未通过。完整历史记录见 [docs/acceptance-history.md](docs/acceptance-history.md)。
