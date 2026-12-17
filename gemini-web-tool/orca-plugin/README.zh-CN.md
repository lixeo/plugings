# GemLatch Orca 插件 1.8.0

通过 Orca 本机 MCP 的 `gemlatch_agent_task` 为固定 Orca Agent 连接登记合成样例，并按原派单号查回。Gemini 官网 Task 在已保存的自定义连接上领取样例和回报。每笔样例有各自的官方 GemLatch **v0.5.1** 队列。`gemlatch_task` 继续读取 1.7.1 的原派单。

本插件支持显式授权的单笔纯文本合成样例，不访问本地文件、代码仓库或命令；仅支持 Windows x64 与 64 位 CPython 3.12。真实桌面双轮开发验收未通过，离线脚本不能替代真机验收。

## 从源码检出构建

在 `gemini-web-tool/` 源码目录执行：

```powershell
py -3.12 orca-plugin\build_release.py
# 显式复用已就绪的 wheelhouse（不联网、不修改目录内容）
py -3.12 orca-plugin\build_release.py --wheelhouse "<wheelhouse-dir>"
```

默认目录 `orca-plugin/wheelhouse/` 缺失或不完整时，脚本会执行 `python -m pip --isolated download --only-binary=:all: --require-hashes -r orca-plugin\requirements-win-x64-py312.lock -d <wheelhouse-dir>` 下载并校验全部锁定依赖（需要联网访问 PyPI），且仅清理与锁定包名对应的过期 wheel，不会删除目录内其他文件。显式传入 `--wheelhouse <dir>` 时只读复用，绝不联网下载，也不删除目录内任何文件；目录必须已含全部锁定 wheel 且版本与 SHA-256 一致（无关 `.whl` 会被忽略，不打包也不删除）。空的 `--wheelhouse ""` 会被直接拒绝，不会解析为当前目录。产物位于 `dist\GemLatch-Orca-1.8.0.zip`。

## 安装或从 1.7.1 升级

需要 Windows 10 或 11 x64、64 位 CPython 3.12（含 `venv`）和 Orca 1.4.276 或更新版本。完整离线链路在 Orca 1.4.300、Python 3.12.10 上验证。Tailscale 和 Chrome 用于后续官网步骤。准备和本地登记、查询可在它们关闭时运行。请用安装 Orca 的同一个 Windows 用户执行。

升级前结束正在使用的租期。使用 Tailscale 的设备可运行 `tailscale funnel status --json`，核对 GemLatch 活动映射已撤下。保留原来的 1.7.1 固定目录以便回退。将正式 ZIP 与同名 `.sha256` 文件放入 `Downloads` 后执行。解包目录以后还要用于启动 MCP 和本地 CLI，可换成自己的固定本机目录。

```powershell
$zip = Join-Path $env:USERPROFILE 'Downloads\GemLatch-Orca-1.8.0.zip'
$expected = ((Get-Content -LiteralPath "$zip.sha256" -Raw).Trim() -split '\s+')[0]
if ((Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash -ne $expected) { throw 'ZIP SHA-256 不匹配' }
$bundles = Join-Path $env:LOCALAPPDATA 'Orca\plugin-bundles'
Expand-Archive -LiteralPath $zip -DestinationPath $bundles
$install = Join-Path $bundles 'GemLatch-Orca-1.8.0'
py -3.12 -X utf8 "$install\prepare.py"
```

`prepare.py` 在解包目录创建专用 `.venv`，从随包的锁定 wheel 安装依赖，并校验官方 GemLatch ZIP 和 `gemlatch.exe` 的两个 SHA-256。它填入 `plugin\orca-plugin.json` 的本机绝对路径。需要离线准备时，从官方发布页提前下载 `gemlatch-v0.5.1-windows-x86_64.zip` 到 `Downloads`，改用下面这条命令。无 `py` 启动器时，以 Python 3.12 的完整路径执行同一个脚本。 [GemLatch v0.5.1 及 SHA256SUMS](https://github.com/DicSeek/gemlatch/releases/tag/v0.5.1)

```powershell
$vendorZip = Join-Path $env:USERPROFILE 'Downloads\gemlatch-v0.5.1-windows-x86_64.zip'
py -3.12 -X utf8 "$install\prepare.py" --gemlatch-zip $vendorZip
```

若发布目录缺少 `wheelhouse/`（或其中没有 wheel 文件），`prepare.py` 会直接报错并提示改用源码检出的 `build_release.py` 或手动 `python -m pip --isolated download --only-binary=:all: --require-hashes -r ... -d ...`；也可用 `--wheelhouse <dir>` 显式指定本地 wheel 目录。

准备完成后校验并预检。同名安装直接升级 `local.gemlatch`，保留当前 Windows 用户的签名库、DPAPI 连接和任务回执。

```powershell
$plugin = Join-Path $install 'plugin'
orca plugin validate $plugin --json
orca plugin inspect $plugin --json
orca plugin install $plugin --environment local --json
```

若收到 `approval_required`，确认插件为本地 `local.gemlatch` 1.8.0，执行档为 `declarative`，唯一贡献是命令型 `gemlatch_orca`，`capabilities` 为空。核对 Python 和启动脚本均指向刚准备的目录。确认安装后，使用 Orca **本次**返回的 `error.data.command` 和指纹。本机 stdio 进程以当前 Windows 用户权限运行。若收到 `plugin_system_disabled`，可在 **Settings → Plugins** 开启插件功能再预检。 [Orca CLI 本机参考](#本机参考)

### 回退到 1.7.1

结束当前租期，从保留的 1.7.1 固定目录重新安装同名插件。按 1.7.1 的本次审批提示确认同一 `gemlatch_orca` 命令和权限。开新会话后，用 `gemlatch_task` 按原号查回一笔旧回执。1.8.0 的 Agent 回执和已保存连接仍保留，可在再次安装 1.8.0 后读取。

```powershell
$previous = Join-Path $env:LOCALAPPDATA 'Orca\plugin-bundles\GemLatch-Orca-1.7.1\plugin'
orca plugin validate $previous --json
orca plugin install $previous --environment local --json
orca plugin list --environment local --json
orca mcp list --environment local --json
```

## 在 Orca 里找到工具

运行 `orca mcp list --environment local --json`，确认 `gemlatch_orca` 的 `transport` 为 `command`，`pluginKey` 为 `local.gemlatch`。`command` 表示在本机用命令启动 stdio 进程。可在 **Settings → MCP servers → From plugins** 核对插件和工作区、agent 的适用范围。

- 在 Orca 启动新的本机 Windows Codex agent。Codex 终端的 `/mcp verbose` 应显示 `gemlatch_orca` 的 `gemlatch_agent_task` 和 `gemlatch_task`。已有 Codex 终端在隔离验收中保留了原工具列表，重开 agent 后再核对。
- 对已启用 **Settings → Tools → Your MCP servers** 的 Orca Codex bot，开一个新聊天核对两项工具。此设置允许该 bot 使用 Orca 已为它启用的本机 MCP 服务及登录身份。可通过 **Manage** 核对适用范围。
- 普通 PowerShell 终端使用下面的显式 CLI 入口。工具暂未列出的会话也可用 CLI 继续查询同一派单。

在 `gemlatch_orca` 下，新 Agent 样例使用 `gemlatch_agent_task`，1.7.1 原单使用 `gemlatch_task`。只查询时传原 `request_id`。同一 Windows 用户和 bot ID 继续使用本机的 `agent-receipts` 或 `receipts`。若工具返回 `SCOPE_REQUIRED`，在所属 bot 的主目录执行当前工具描述提供的 `--receipt-scope` 命令，把输出仅作为本机工具参数。已由 Orca 派发的结构化 worker 可在派单工作区运行 `--worker-scope <实际调度号>`，其 CLI 管理命令使用 `--worker-dispatch <实际调度号>`。

## Orca Agent 固定连接

1. 调用 `gemlatch_agent_task`，传入不同的 `request_id` 和已明确同意投递的合成 `prompt`。记录返回的两个 `task_id`。同号同文重复登记会找回原单。仅传 `request_id` 查询。发生 `queue_unknown` 时按原号核对回执和本机队列。
2. 在同一 bot 主目录开启短租期。结构化 worker 使用 `--worker-dispatch <实际调度号>`。每次明确选定一至两笔 Agent 样例。两个终端均使用实际解包目录的 Python 和启动脚本。

```powershell
$python = Join-Path $install '.venv\Scripts\python.exe'
$gemlatch = Join-Path $install 'plugin\gemlatch_orca.py'

# 终端 A
& $python -E -B -s -X utf8 $gemlatch --gemlatch-agent open --minutes 12 --request-id sample-one --request-id sample-two

# 终端 B
$lease = & $python -E -B -s -X utf8 $gemlatch --gemlatch-agent connection | ConvertFrom-Json
$lease | Select-Object state, lease_id, connection_hint, deadline
$lease.boundary | Select-Object public_relay_verified, tls_hostname_verified, tools
```

3. 在公网 TLS 和两项工具清单均核实后，首次才在 Gemini 官网 **Customize → Connectors → Create custom app** 注册。用 `--gemlatch-agent registration-url` 把地址直接交给本机的 Gemini 表单。地址含访问凭证，留在本机表单内，避免进入终端记录、聊天和截图。Google 的安全与隐私确认由本人处理。记录该已保存应用的显示名和真实标签。以后由同一 Windows 用户和连接在原 HTTPS 设备与端口上开启租期时，使用同一已保存应用。
4. 在账户支持时用 **Scheduled → Create a scheduled task → Once** 配置一次触发。计划只引用已保存连接，指示 Gemini 领取、执行返回的样例、以同一 `task_id` 回报，再重复至 `empty`。工具不可用或要求批准时保留实际状态。Google 的帮助说明自定义 MCP 写动作目前需要手动确认。以本次连接的官方权限控件和实测为准。 [Gemini 任务日程](https://support.google.com/gemini/answer/17094710?hl=en) · [自定义应用](https://support.google.com/gemini/answer/17209137?hl=en) · [任务权限](https://support.google.com/gemini/answer/18766567?hl=en)
5. 关闭本次专用 Chrome 窗口，等待日程，按两个原号读回。完成、失败或到期后，关闭本次租期并核对回环监听和 Funnel 映射已撤下。一次性日程应显示完成，其余本次专用日程应停用。

```powershell
& $python -E -B -s -X utf8 $gemlatch --gemlatch-agent close
# 等终端 A 退出，再读取关闭回执
& $python -E -B -s -X utf8 $gemlatch --gemlatch-agent connection
```

关闭回执的 `local_listener_closed` 和 `funnel_mapping_removed` 应为 `true`。通过原公网中继复核的 `former_public_tools_available` 应为 `false`。工具调用记录在 `%LOCALAPPDATA%\Orca\GemLatch\agents\<本机身份>\transport.jsonl`。样例回执在 `agent-receipts`，内容和结果来自各自官方队列。用 `--gemlatch-agent deliver --request-id <原号> --to-bot-home <本机收件方 bot 主目录>` 交付一笔只读查回权。

`close` 撤销获取控制锁时的当前租期。跨租期重试同一次关闭时，追加 `--lease-id $lease.lease_id` 以锁定原租期。Agent 的 `stop_requested=false` 表示当前无可撤销的匹配租期。只有就绪状态及当前连接身份均有效时，`registration-url` 才返回地址。

| 官网工具 | 输入与回执 |
| --- | --- |
| `claim_next_task` | 空参数。领取后返回 `state=claimed`、`request_id`、`task_id` 和合成 `prompt`。当前领取尚未回报时返回 `busy`，可领队列为空时返回 `empty`。 |
| `report_task_done` | 使用刚领取的 `task_id`、`status` 和 `summary`，摘要限 8192 个 UTF-8 字节。相同报告会收到 `already_reported`，冲突报告被拒绝。 |

领取与回报按连接串行。网关停止后，已经领取的原任务和写回在本机保留。若网络在官方领取落盘后、客户端收到结果前中断，操作者需要核对原领取状态。另一个客户端领取时会收到 `busy`。凭证与固定地址由 Windows DPAPI 保护。旧样例目录、任意 bot、文件与命令均在公开入口之外。

## 1.7.1 兼容入口示例

### 1. 登记并记下两个编号

在自己的 Orca bot 主目录运行下列变量和命令，第二个本地终端也使用同一 bot 主目录。`$install` 对应实际安装位置。

```powershell
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
$install = Join-Path $env:LOCALAPPDATA 'Orca\plugin-bundles\GemLatch-Orca-1.8.0'
$python = Join-Path $install '.venv\Scripts\python.exe'
$gemlatch = Join-Path $install 'plugin\gemlatch_orca.py'
$demo = 'runs-demo'
$prompt = '请给出简短思路和完整的 Python 函数 run_lengths(values)。输入是整数列表或元组，把相邻相同值合并为 (值, 次数)，空输入返回空列表，保持输入不变。把思路和代码放入同一份回报，保留缩进。'
& $python -E -B -s -X utf8 $gemlatch --gemlatch-task $demo $prompt
```

同样可通过 `gemlatch_task` 传入 `request_id="runs-demo"` 和上述 `prompt`。`request_id` 是以后用于查回的本机派单号，`task_id` 是官方队列生成并用于官网取单的编号。重复同一派单号和原文得到原单。为另一个目标创建自己的新派单号。样例队列自动建立，只含该笔合成文字。

### 2. 经允许后临时公开样例 MCP

在 Windows 安装 Tailscale、登录自己的 tailnet，让 `tailscale` CLI 在本地 PowerShell 可用。插件用 Tailscale 1.52 后的 Funnel 命令格式，测试环境的 CLI 版本为 1.104.6。设备必须在线。由 tailnet 的 Owner、Admin 或 Network admin 按授权启用 MagicDNS、HTTPS 证书，以及对这台设备或用户生效的 `funnel` 节点属性。端口 443、8443、10000 中至少有一个在设备授权范围内且空闲。若 Funnel 尚未启用，可在管理台完成设置，或按 Tailscale 官方 CLI 的网页确认完成首次授权。插件转发自己的 `127.0.0.1` 临时端口，使用普通当前用户终端。Tailscale 在 Windows 上直接共享文件或目录需要管理员控制台，本样例只转发端口。 [Tailscale Windows 安装](https://tailscale.com/docs/install/windows) · [Funnel 前置条件](https://tailscale.com/docs/features/tailscale-funnel) · [Funnel CLI](https://tailscale.com/docs/reference/tailscale-cli/funnel)

```powershell
tailscale version
tailscale status --json
tailscale funnel status --json
```

两条状态命令的设备信息留在本机。获得本次样例开放授权后，在终端 A 前台运行 `open`。它使用前台 Funnel 租期，允许 1 至 20 分钟。终端 B 查询连接。

```powershell
# 终端 A
& $python -E -B -s -X utf8 $gemlatch --gemlatch-admin open $demo --tunnel funnel --minutes 12

# 终端 B
$lease = & $python -E -B -s -X utf8 $gemlatch --gemlatch-admin connection $demo | ConvertFrom-Json
$lease | Select-Object state, provider, private_form_file
$lease.boundary | Select-Object public_relay_verified, tls_hostname_verified, tools
```

等待 `state=ready` 和 `boundary.public_relay_verified=true`。`boundary.tools` 必须只有 `get_pending_task` 和 `report_task_done`。只使用该队列及合成样例。实际工作目录、代码库、文件和机密内容都留在本机。完整网址含访问凭证，只在本机打开 `private_form_file` 并直接填入 Google 网站表单。地址、文件内容和回执标识应避开聊天、截图、日志和邮件。成功关闭后，同一用户、派单和设备上重新开放可使用原地址。地址绑定的 HTTPS 端口需继续可用，持久身份由 Windows DPAPI 加密。 [Tailscale Funnel 工作原理](https://tailscale.com/docs/features/tailscale-funnel)

### 3. 在 Gemini 官网绑定应用并核对 Task 和 4 Neon

在登录后的 Chrome 专用窗口打开 Gemini 官网的 **Connected Apps / Connectors → Add a custom app**。部分界面将按钮显示为 **Create custom app**。填入本机 `private_form_file` 的 `url`，按页面完成确认并保存。已保存同一连接时可直接打开应用详情。核对应用显示名、完整 `@handle`、当前连接，以及 **Available actions** 恰好为取单、回报两项。Google 目前要求符合地区、年龄、账号和历史记录设置，具体入口也取决于账号资格。 [Gemini 自定义应用官方帮助](https://support.google.com/gemini/answer/17209137?hl=en)

保留应用详情窗口。在第二个专用 Chrome 窗口打开空白编辑器，选择 **Task** 和 **4 Neon**，让模型菜单保持展开。下列命令列出本机 Chrome 窗口。用实际标题找 Task 窗口和应用详情窗口，并把十进制窗口 ID 填入 `$taskWindow`、`$appWindow` 两个变量。

```powershell
orca computer list-windows --app Chrome --environment local --json
$taskWindow = [int](Read-Host 'Task 窗口的十进制 ID')
$appWindow = [int](Read-Host '应用详情窗口的十进制 ID')
& $python -E -B -s -X utf8 $gemlatch --gemlatch-admin model $demo --task-window $taskWindow
```

看到 `model=4 Neon` 且选项启用后，收起模型菜单。在原空白输入框键入 `@` 或应用详情所列的完整 `@handle`，保留选择菜单。启动绑定并读取尾部正文。

```powershell
$binding = & $python -E -B -s -X utf8 $gemlatch --gemlatch-admin bind $demo --app-window $appWindow | ConvertFrom-Json
$binding.append_after_chip
```

`bind` 会在 Apps 或 Connectors 类别中激活核对过的唯一候选并读回新标签。只在标签末尾追加 `append_after_chip` 的整段文本，保留开头的空格。官网正文只需应用标签、原 `task_id` 以及固定取单和回报指令。`run_lengths` 需求由工具取单时读取。若模型、候选或标签无法核实，保留页面和原派单号，停止发送。

### 4. 发送一次并取回回报

有本笔官网提交授权后，在同一 Task 窗口调用一次 `send-once`。它先记录 `google_submission=unknown`，再激活 Send。遇到不确定状态，留在原号查询。页面出现同号的用户回显和专属任务链接后，执行 `confirm`。页面确实显示 Complete 时，可对同一链接再运行 `confirm` 并带 `--view-complete`。

```powershell
& $python -E -B -s -X utf8 $gemlatch --gemlatch-admin send-once $demo
$googleTask = Read-Host '经核对的 Gemini 官网任务链接'
& $python -E -B -s -X utf8 $gemlatch --gemlatch-admin confirm $demo --google-url $googleTask
& $python -E -B -s -X utf8 $gemlatch --gemlatch-task $demo
```

若原任务要求确认具体工具动作，先确认它是本笔样例的回报，再由本人在网页点击 **Allow once**。使用同一 `request_id` 且省略 `prompt` 查询。`should_wait=true` 时可继续等待。收到同号 `report.summary` 后检查方案和代码，并在临时目录验证空列表、相邻重复、分隔重复、负数、元组和输入不变。若状态为 `completed_unreported`，按 `google_url` 查看原页并记录队列未收到回报，结束等待。关闭入口、退出 Orca 或重开终端后仍可按原编号查本机回报。

### 5. 关闭入口并复核

```powershell
& $python -E -B -s -X utf8 $gemlatch --gemlatch-admin close $demo
# 终端 A 的 open 退出后再查
& $python -E -B -s -X utf8 $gemlatch --gemlatch-admin connection $demo
tailscale funnel status --json
```

对已就绪的 Funnel，检查 `state=closed`、`local_listeners_closed` 两项均为 `true`、`funnel_mapping_removed=true`、`former_public_tools_available=false`。最后一项来自原公网中继的探测；无连接或探测结果缺失时，用实际字段描述情况。租期到期、通道进程退出或入口初始化失败也会清理，前台终端会输出关闭结果或错误代码。核对同一条映射即可，避免重置设备上其他人的 Funnel 配置。

兼容入口的 `close` 在已关闭时仍回报 `stop_requested=true`，表示关闭请求已受理。已结束租期的重复关闭不会留下停止信号。要重试同一代关闭，可传 `--lease-id` 并指定先前 `connection` 返回的租期号。

## 诊断、更新与卸载

- `connection` 的 `failure_type` / `failure` 和 `lease-status.json` 记录本次等待与清理结果。`unavailable` 表示运行锁仍被持有，但当前展示状态或私有表单不可读，此时仍可用 `close` 撤销。`closed` 表示已确认无运行方持锁。`unknown` 表示本次未能检查运行锁，可重试查询。回执目录在 `%LOCALAPPDATA%\Orca\GemLatch\receipts\<bot UUID 的无连字符形式>\<request_id 的 SHA-256>`。`transport.jsonl` 记录样例网关的状态码和已核实的动作，回报正文保存在该单原队列中。仅在本机查看这些文件。
- 若见 `gemlatch-prepare-required`、进程无法启动，或启动路径已经移动，请从实际解包目录运行 `prepare.py`，复核 `plugin inspect` 并重新安装。路径应保留，供 Orca 和 CLI 调用。CLI `--gemlatch-admin --help` 可查看 `adopt`、`deliver` 等管理参数。一次性 SSH 与旧派单兼容，由 `--tunnel ssh` 显式选择；本说明演示 Funnel。
- 卸载时先关闭本次租期，执行 `orca plugin uninstall local.gemlatch --environment local --json`。关闭使用插件工具的会话后可删除本次解包目录。回执与加密 Funnel 身份在当前用户的数据目录中，可供以后重新安装使用。旧 MCP、旧 CLI 和旧技能继续由原安装管理。
- 可选的中文技能与 ZIP 一起提供。Orca 1.4.300 的 `contributes.skills` 是预留字段，按下列命令单独安装。完成后在新会话查找 `@skill:gemlatch-orca`，也可用 `orca skills installed --json` 查询。卸载该技能时移除该副本即可。

```powershell
$skill = Join-Path $env:USERPROFILE '.agents\skills\gemlatch-orca'
New-Item -ItemType Directory -Path $skill -Force | Out-Null
Copy-Item -LiteralPath "$install\skills\gemlatch-orca\SKILL.md" -Destination $skill
```

### 本机参考

```powershell
orca skills get orca-plugin-authoring --reference references/manifest.md
orca skills get orca-cli --reference references/plugins.md
orca plugin check $plugin --json
orca plugin test $plugin --json
& $python -E -B -s -X utf8 "$install\verify_offline.py"
& $python -E -B -s -X utf8 "$install\verify_agent.py"
```

`verify_offline.py` 复测兼容入口，并验证私有表单缺失后的环回关闭；`verify_agent.py` 在隔离的用户数据目录用准备后的实际 stdio 入口、官方 GemLatch 和两个官方 MCP SDK 客户端验证 Agent，覆盖回执隔离、领取与回报、重启地址、状态文件缺失或损坏后的关闭及跨代重试。两个脚本均核对监听下线和已关闭时的回执；未准备的清单会给出清晰错误，已准备清单的 `command` 须为非空字符串且 `args` 末尾为 `stdio`。许可证与锁定依赖见包内 `THIRD-PARTY-NOTICES.md` 和 `requirements-win-x64-py312.lock`。

从源码运行 `orca plugin test .\orca-plugin\plugin --json` 时，使用本项目或 `orca-plugin` 下的 `.venv`，也可用 `GEMLATCH_TEST_PYTHON` 指定已具备测试依赖的解释器绝对路径。解包后的测试使用当前包中 `prepare.py` 生成的解释器路径和 stdio 参数。
