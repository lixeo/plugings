# Orca 本机 Gemini 工具

新开发委托使用 **GemLatch v0.5.1**。在自己的 Orca bot 目录执行以下命令，用同一个派单号登记或查询。已有本机任务可反复读取。每个新派单只向自己的合成队列登记一次。

```powershell
gemini-web --gemlatch-task runs-demo '请为相邻整数游程统计写出简短思路和完整的 Python 函数。在回报中保留缩进。'
gemini-web --gemlatch-task runs-demo
```

共享 MCP 的 `gemlatch_task` 接收派单号 `request_id` 和可选的队列要求 `prompt`。官网正文只带应用标签、本地任务号和固定取单指令。操作端通过 `model` 和 `bind` 核对 4 Neon 及已保存的应用候选，再用 `send-once` 激活一次 Send。调用方按 `should_wait` 决定是否继续等待。官网已结束而队列缺少回报时会得到 `completed_unreported` 及原页链接。只有同号队列的 `report.summary` 作为工具回报。[中文派单步骤](skills/gemlatch/SKILL.md) · [旧问答及回执](skills/ask-gemini-web/SKILL.md)

本机正式二进制在 `%LOCALAPPDATA%\Orca\GemLatch\v0.5.1\gemlatch.exe`。每次启动核对 SHA-256，为 `f471c868d4378651f46be3c13578bd8681a60acaf3b6ca7f73b2c7289a284778`。重新部署时从官方发布的 Windows x86_64 ZIP 提取，先核对 ZIP 摘要 `a52bac8d6f47532805205fd43f192fd3003e94c7337172f7c2c2ae41ddef4164`。[GemLatch 正式发布](https://github.com/DicSeek/gemlatch/releases/tag/v0.5.1)

已获临时开放授权的样例可用本机 Tailscale Funnel 复用同一完整地址。第一个命令在前台运行，状态与关闭命令在同一 bot 的另一终端执行。每次开放 1 至 20 分钟。关停会撤下本次映射并通过原公网中继复查。同号再次开启沿用当前 Windows 用户加密保存的地址；已有一次性 SSH 入口沿用原命令。[Funnel 官方用法](https://tailscale.com/docs/reference/tailscale-cli/funnel)

```powershell
gemini-web --gemlatch-admin open runs-demo --tunnel funnel --minutes 12
gemini-web --gemlatch-admin connection runs-demo
gemini-web --gemlatch-admin close runs-demo
```

`connection` 的 `unavailable` 表示运行锁仍被持有，展示状态或私有表单不可读。`close` 仍可撤销当前租期。重试同一次关闭时可传 `--lease-id` 并指定先前查到的租期号。旧管理入口保留 `stop_requested=true` 的确认回执，用 `connection` 的 `closed` 核对退出。

<details>
<summary>历史版本、原问答与桌面或 Ego 回执</summary>

明确把开发任务派给 Gemini Desktop 时，使用已登记的共享 MCP `gemini-web` 中的 **`gemini_native_task`**，或用户级 **`gemini-web --native-task`**。收件 bot 负责回执，业务方案和代码来自官方 Windows 应用选中的 **Task / 4 Neon**。完整例子从用户的一句派单开始，覆盖同任务修订、文件审阅和 Ego Lite 网页验收。[中文操作例子](skills/ask-gemini-web/SKILL.md)

## 原生 Task 派单

只有明确指派的目标、限定材料和交付要求进入 Gemini。空闲时没有扫描或定时调用。按需的 Cua Driver stdio 客户端用公开签名启动器和主窗口所有者定位应用，分别核对 Task 切换按钮和模型菜单单选项。Ego Lite 用于独立验收已审阅的本地页面。共享注册仍使用项目中的 `.venv/Scripts/python.exe -u server.py --shared`。

| 使用场景 | 操作 |
| --- | --- |
| 直接指派 | `gemini-web --native-task merge-demo '请为一个无依赖的区间合并网页制定计划。'` |
| 指定 Gemini 官网 Task | `gemini-web --native-task runs-demo --channel web '请给出简短思路，并写出统计相邻重复值的 Python 函数。'`。Ego Lite 为新任务打开独立空间，核实 Task 和 4 Neon。 |
| 查询原任务 | `gemini-web --native-task merge-demo`，或 MCP 传 `{"task_id":"merge-demo"}` |
| 同任务实现或修订 | 上一轮取得原生终态及所需产物后，传 `{"task_id":"merge-demo","turn":2,"prompt":"按照此任务里的计划实现 intervals.html，共享端点要合并。"}` |
| 独立验收网页 | 在 bot 主目录运行 `gemini-web --native-task merge-demo --turn 2 --verify-page $reviewedHtml --sha256 $digest`。三者须相符，即回执所带文件原文、已审阅的本机 UTF-8 文件和摘要。 |
| 复读既有桌面 Chat 或网页 | 分别使用原已登记的 `gemini_desktop_task` / `--task` 与 `gemini_web_ask` / 普通 `gemini-web` |

网页派单后，用 `gemini-web --native-task runs-demo` 读取原回执。共享 MCP 的等价查询是给 `gemini_native_task` 传 `{"task_id":"runs-demo"}` 和自己的调用身份。回执中的 `browser` 指明 Ego 空间，`native_view_url` 是匹配本轮回显之后才登记的官网链接。新任务未指定通道时仍使用桌面。

网页回执的 `activation.action_returned` 表示 Ego 点击调用是否正常返回，`activation.button.trusted_clicks` 统计指定按钮实际收到的可信点击。`input.events` 和 `button.events` 只保存事件类型、可信标志和距开始观察的毫秒数。值缺失或为 null 时，该环节未取得记录。即使有点击记录，仍须按 `submission` 判断官网是否受理。`web_wait` 记录首次发送后读页次数、耗时和结束原因。在截止时间前即使草稿仍在，工具也会继续等待。截止仍为 `unknown` 时，保留原编号查询。

专用收件 bot 由用户接受 Orca 创建卡后出现。接受后，可在其聊天中明确派单，或从发起方调用 Orca 的公开收件入口。下例的收件地址取实际创建卡中的 bot 名称。后续修订发往原聊天，带同一个业务任务号。收件方从 Orca 信封取实际发件方，与业务任务号一起计算稳定收件号，回给原发起方。

```powershell
& $env:ORCA_CLI_COMMAND orchestration send --to $desktopBotAddress --chat new --type handoff --subject '区间网页' --body '任务号 merge-demo。请在 Gemini Desktop 原生 Task 用 4 Neon 给一个无依赖区间网页制定计划。'
```

例如收件地址为 `bot:Gemini Desktop` 时，`$desktopBotAddress` 应为这个完整字符串。收件 bot 用 `native_task.py --inbox-id $orcaSender $callerTaskId` 在本机计算收件号。两个发件方可使用相同的业务号。直接 MCP/CLI 调用按本 bot 的签名范围、任务和轮号查找。正式分派的 Orca 项目 worker 可在自己的工作区使用 `--worker-dispatch` 和当前派单号，范围由 Orca 的实际工作终端、派单、会话和目录核实。运行中的 Codex 聊天若尚未发现新工具，可从本机 CLI 处理同一标识，或在新聊天中发现共享 MCP。

回执中的 `submission` 为 `not_sent`、`unknown` 或 `confirmed`。在按发送之前，先持久记录未知提交。从此重试只核对同一轮。在原任务视图读到本轮回显，会记录 `native_view_url` 和确认状态。原生任务地址公开带有任务 ID 时另存 `native_task_id`。模型答复本身不能证明任务完成。Task 进度区明确报告完成且模型复核通过后，回执才交付可复读的 `output`。应用仅给出零散文字时，文件验收仍待完整产物。

首次使用、账号确认、缺少模型或同轮结果待定时，查看 `status`、`code`、`message` 和 `observation`。需要本人决定的授权保留在官方窗口。若有一笔未知提交占用了输入窗口，请先查询原回执。**只有本人已经核对该派单并决定让其他派单使用窗口**，才可对该任务执行 `gemini-web --native-task ID --turn N --release-reviewed-window`，原回执和原轮的防重投记录会继续保留。

2026-12-08 实机上 Task 和 4 Neon 均已单独证实。首次发送打开 `Tasks tailored to you`，原生任务号和产物尚未出现。开始菜单恢复应用后，Task 里保留原文草稿，首次确认按钮已不在当前页面。已安装 CLI 与共享 MCP 都读回同一笔 `needs_user / unknown`，另有 `DRAFT_RESTORED` 实时观察。Ego Lite 实际点击了本地测试按钮（本地实机验收产物未提交至公开仓库）。

## 既有桌面 Chat 开发任务

在本机的 Orca bot 中，先从当前授权的工作区选取本轮所需的文件名、代码片段、约束或失败断言。桌面工具只接收显式提供的上下文。它在官方应用找到新对话，在模型菜单选择 **4 Neon**，并在发送前和取回答复时复核列表中的单选状态。应用显示模型周期表时，工具通过 `List view` 打开模型列表。Windows 辅助功能从应用控件读回输入、当前会话标识、提问回显和完整答复。需要打开应用时通过 Orca 启动本机 Google 签名的安装程序入口。Google 的 Windows 指南说明了启动和登录过程，模型帮助列出了个人 Pro、Ultra 的 Neon 权限与用量限制。[Gemini Windows 使用说明](https://support.google.com/gemini/answer/18263854?hl=en) · [Google 模型与权限](https://support.google.com/gemini/answer/18648722?co=GENIE.Platform%3DDesktop&hl=en)

| 操作 | `gemini_desktop_task` 参数 | 全局 CLI |
| --- | --- | --- |
| 索取实施计划 | `task_id`、`turn: 1`、`prompt` | `gemini-web --task ID --turn 1 '目标与必要片段'` |
| 依计划写代码或按反馈修订 | 原 `task_id`、下一轮 `turn`、`prompt` | `gemini-web --task ID --turn 2 --stdin-json` |
| 找回已有回执 | 原 `task_id`、原 `turn` | `gemini-web --task ID --turn 2` |

`task_id` 使用 1–80 个 ASCII 字母、数字、点、下划线或连字符，以字母或数字开头。同一 bot 的一个任务对应一个桌面对话，`turn` 从 1 连续增加。可以直接写自然语言的规划、实现或修订问题。请求只含片段、没有说明交付目标时，工具会补一句本轮要计划还是代码。任务号和回执标识留在本机。

`output.plan` 给出计划，`output.files` 保存回复明确标出的文件名和源码，`output.patch` 保存统一格式补丁。没有明确文件名的代码块保存在 `output.code_blocks`，原答复保存在 `output.raw_answer`。工具按桌面应用公开的代码文本片段恢复换行、缩进和尾部空格。Orca 结合当前授权核对具体文件和差异，再在本机采用代码、独立运行测试。

桌面和网页共用跨进程锁。新任务先等待空白对话稳定，在填写和按回车前分别检查会话、输入框、历史、草稿和模型。键盘输入要求 Gemini 位于前台。表明发送意图的回执先落盘，匹配的提问出现在新会话后，工具把会话标识和 `confirmed` 一起保存。后续轮次只进入已登记的会话并核对先前答复的正文和代码。桌面结果按 bot、任务和轮号保存在本机 `.gemini-state/pending.sqlite3`，已完成的结果在应用关闭后也可找回。

若程序在首次按回车后、观察到新会话标识前退出，原轮可能停留在 `unknown`。相同提问可能出现在多个任务，应保留原窗口和回执供核对。

| 状态 | 调用方处理 |
| --- | --- |
| `SCOPE_REQUIRED / not_sent` | 在自己的 bot 主目录执行工具说明中的 `--receipt-scope`，把输出作为本机 MCP 参数。CLI 直接由工作目录识别 bot。 |
| `USER_ACTION_REQUIRED`、`MODEL_UNAVAILABLE`、`MODEL_UNVERIFIED`、`QUOTA_EXCEEDED`、`MODEL_FALLBACK` | 报告桌面界面实际状态和提交状态。只有菜单中已启用、选中且和模型按钮一致的 Neon 才通过核验。 |
| `DESKTOP_CHANGED`、`DESKTOP_FOCUS_REQUIRED`、`BUSY` | 保留当前草稿。按提示核对原线程、将 Gemini 置于前台或等当前调用结束，再用原编号查询。 |
| `TIMEOUT / unknown` 或 `confirmed` | 使用同一 bot、任务号、轮号，省略 `prompt` 查原回执。重复请求不再次触发发送。 |
| `PROVIDER_ERROR / confirmed` | 已得到 Gemini 显示的终态错误。`message` 包含原文，`answer_status` 为 `provider_error`。原轮回放仍返回这份回执。 |

### 本机验收

2026-12-06，Gemini Windows 1.24.1 在一次普通窗口输入后，给出了先排序、再扫描合并区间的计划。新对话在填写前连续 17.78 秒保持空白。先前四条输入均含 JSON 封装或附加指令和随机标记。这次也核对了其他两个已安装 CLI 的首轮请求，较长的区间题和一句普通的列表去重题都得到服务错误。

在计划的原线程，Orca 实际登记的 MCP 工具提交一次实现请求。两轮的发送前、回复后都核对了菜单中已启用并选中的 `Selected Deeper analysis 4 Neon`。第二轮回显正确，最终回复是 `Sorry, something went wrong. Please try your request again.`，回执为 `PROVIDER_ERROR / confirmed`。界面没有给出配额、登录、更新或恢复时间提示。**真实双轮代码验收仍未通过。** 首轮附带的示例在临时项目通过空输入、乱序、相接和包含区间四项测试，返回元组、元组输入和保留原输入三项失败。

本地验收截图与 JSON 证据未提交至公开仓库。

离线桌面夹具通过同一 MCP 工具返回计划和 `intervals.py`，在临时项目通过五项断言，重启 stdio 服务后取回相同回执。37 项回归测试覆盖旧线程回跳、同文草稿、响应正文、代码缩进、同轮重试和 bot 隔离。

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe verify.py desktop-fixture
```

在 `<codex-bot-1>` 的 Orca 聊天中，用原生 `mcp__gemini_web__gemini_desktop_task` 传 `{"task_id":"<desktop-receipt-id>","turn":1}` 可只读取回真实计划。将轮号改为 `2` 可取回同线程的终态错误。若需要 `receipt_scope`，在该 bot 主目录领取。已实际从原生聊天工具复读这两份回执。也可在项目目录用独立客户端复核第二轮。

```powershell
.\.venv\Scripts\python.exe verify.py desktop-registered --bot-home '<bot-home-dir>' --task-id '<desktop-receipt-id>' --turn 2
```

最早的四条回执使用当时的任务号，仍可按原编号读取。

## 原有网页问答

`gemini-web` 已安装给当前 Windows 用户。Codex 和 Antigravity 有原生 MCP，Copilot 和 DSH 可从用户级技能调用共用命令。两种入口使用本目录的同一份网页程序、虚拟环境和回执。`gemini_web_ask` 在 Orca 内置浏览器中新建 Gemini 官方标签页，提交问题并返回这一轮的完整回答。

**新聊天直接说「用 Gemini 网页工具问『215 加 78 是多少？只回答整数。』」**。保留原来的聊天即可。工具的 `question` 是原样发送的文本，例如

```json
{"question":"请计算 208 + 517。\n只回答整数，不要加 \"引号\"。"}
```

本机匿名官网实测返回 `725`。工具会核对输入框、提问回显、回复所属轮次和完成控件，并等待最终文本稳定。登录、验证或同意提示由本人在对应的官方标签页上处理。

## 安装与接入

本机项目位于 `%USERPROFILE%\.orca\projects\gemini-web-tool`（下文简记为 `<project-root>`）。保持 Orca 桌面运行，并在 Orca 中打开这个项目。浏览器命令始终指向本机的项目目录。复建环境时，在项目目录执行

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

两个用户级配置都用本地 stdio 启动同一个 `.venv/Scripts/python.exe -u server.py --shared`，实际命令使用绝对路径。调用超时均为 215 秒。

| Orca bot | 用户级配置 | 2026-12-06 核对结果 |
| --- | --- | --- |
| `<codex-bot-1>` | `%USERPROFILE%\.codex\config.toml` | Orca 列为 `inherited`，已移除旧的同名 `own` 登记 |
| `<codex-bot-2>` | 同上 | Orca 列为 `inherited`，新聊天原生调用成功 |
| `<antigravity-bot-1>` | `%USERPROFILE%\.gemini\config\mcp_config.json` | 已核对其 Orca 会话所用的 `GEMINI_HOME`，后端配置覆盖，未实测 |
| `<antigravity-bot-2>` | 同上 | 已核对同一配置范围，未实测 |
| `<antigravity-bot-3>` | 同上 | 已核对同一配置范围，未实测 |

Orca 1.4.291 的 `bot tools` 查询 Claude Code 和 Codex 的继承项。三只 Antigravity bot 的该列表为空，它们的既有会话都使用 `%USERPROFILE%\.gemini`。当前五只 bot 的 `hostMcpServers` 均为 `false`。`orca mcp list` 单独列出 Orca 面板登记的主机服务，在这台机器上仍为空。

同一 Windows 用户日后新建的 Codex 或 Antigravity bot，只要继续使用上述配置目录，就会按后端的用户级规则读取此项。此次核对使用了配置作用域和现有会话的实际配置目录，未创建永久测试 bot。切换用户、WSL 或独立账号目录时，适用的配置目录也会改变。[Codex 用户级 MCP 配置](https://developers.openai.com/codex/mcp/) · [Antigravity 全局 MCP 配置](https://antigravity.google/docs/mcp/?hl=en)

可在本机查询两只 Codex bot 的登记

```powershell
orca bot tools --bot '<codex-bot-1>' --environment local --json
orca bot tools --bot '<codex-bot-2>' --environment local --json
```

旧聊天可能继续使用上次启动的进程或工具清单。新建 bot 聊天可加载新配置。原先单客户端的 `python -u server.py` 启动方式仍可用。

### 跨后端共用命令

Windows 命令是 `gemini-web.exe`，位于现有用户 PATH 下的 `%LOCALAPPDATA%\Programs\Python\Python312\Scripts`。启动器直接加载项目的 [gemini_cli.py](gemini_cli.py)，保留调用方工作目录。bot 在自己的 Orca 主目录或子目录运行即可，程序用该 bot 的 UUID 查找回执。其他目录返回 `SCOPE_REQUIRED / not_sent`。

```powershell
gemini-web --check
```

这条命令仅显示识别出的 bot ID。实际提问可用 `gemini-web '问题文本'`。带引号或换行的文本可用 `--stdin-json` 从标准输入传入一个 UTF-8 JSON 字符串。成功时标准输出是网页回答，失败时标准错误包含提交状态。

用户级技能为 [ask-gemini-web](skills/ask-gemini-web/SKILL.md)。Codex、Copilot 和 DSH 使用 `%USERPROFILE%\.agents\skills\ask-gemini-web\SKILL.md`。Antigravity 的全局技能目录通过目录联接指向同一份技能。`orca skills installed` 只列出一个同名条目。已有原生 MCP 时，技能优先使用它。[GitHub Copilot 个人技能](https://docs.github.com/en/copilot/how-tos/copilot-cli/customize-copilot/add-skills) · [Antigravity 技能目录](https://antigravity.google/docs/skills/)

| 新建 bot 使用的后端 | 发现和调用依据 |
| --- | --- |
| GitHub Copilot | 本机附带的 Copilot CLI 1.0.73 将 `~/.agents/skills/` 列为跨项目个人技能目录。新聊天可加载技能并调用本地命令。 |
| DeepSeek Harness（DSH） | 本机 0.2.2-rc.5 的 Orca 聊天使用 `acp` 配置，它继承基础配置中的技能扫描器和技能工具。`user-agents` 默认扫描 `~/.agents/skills/`，本机未设置 `DSH_AGENTS_HOME` 覆盖。 |

这两项核对使用本地安装文件和发现规则，均未启动后端或创建 bot。以后选择其他后端时，只要能在本机 bot 目录执行用户命令，就可调用这个绝对路径。自然语言自动发现还取决于该后端是否加载上述技能目录。远端执行环境、独立用户目录及禁止本地命令的配置不在此次安装范围内。[DSH 技能发现规则](https://github.com/deepseek-ai/deepseek-harness/blob/master/docs/subsystems/skills.md)

## 提交状态与恢复

每个新问题使用新建的标签页，服务只在保存的页面 ID 上操作。发现草稿、附件或已有对话会在填写前停止。跨进程锁使同一安装一次只运行一项请求。专用标签页保留供核对。

- `USER_ACTION_REQUIRED` 表示页面需要本人处理。根据结果中的 `page_id` 执行 `orca tab switch --environment local --page <page_id> --focus` 可显示对应标签页。
- `PAGE_CHANGED` 表示无法确认输入、轮次或控件。`TIMEOUT` 表示等待超时，`SITE_ERROR` 表示网页显示服务错误，`BUSY` 表示已有其他调用。
- `submission=not_sent` 表示尚未触发发送。`unknown` 表示已尝试激活发送按钮，结果未证实。`confirmed` 表示页面已回显本次问题。错误结果在后两种情况下同时标明 `answer_status=unknown`。

服务在激活发送按钮前写入本地回执。同一 bot 再次传入完全相同的问题时只读原页，服务或客户端重启后也一样。其他 bot 提交相同文本会使用各自的页面。旧回执已绑定原默认 bot。换行统一为 LF，其他空格和引号保留。`.gemini-state` 保存带密钥的摘要、页面与轮次标识、确认状态。保留此目录可以防止重复提交。

共享服务可从 Codex 随调用传来的工作目录或单一 bot 工作区识别调用方。若客户端未提供可确认的工作区，返回 `SCOPE_REQUIRED / not_sent`。bot 可在**自己的 Orca 主目录**运行以下命令，将输出作为 `receipt_scope` 与原问题一起传给原生 MCP。这一步只领取本机回执标识，网页仅收到 `question`。一个 bot 的新聊天和重启后的服务均可沿用该标识。

```powershell
& '<project-root>/.venv/Scripts/python.exe' '<project-root>/server.py' --receipt-scope
```

若已人工核对原页，并且确实要另起一轮重问相同文本，可在项目目录执行 `.\.venv\Scripts\python.exe server.py --release-reviewed <page_id>` 解除该页的提交记录，再发起新调用。

## 验证

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe verify.py discovery
.\.venv\Scripts\python.exe verify.py fixture
.\.venv\Scripts\python.exe verify.py registered --bot-home '<bot-home-dir>'
```

前两条验证状态机、跨 bot 同文隔离、旧回执恢复，以及共享 MCP 的握手、工具发现和参数检查。第三条由独立 MCP 客户端驱动本地 HTML 夹具。最后一条需显式传入 `--bot-home <bot-home-dir>`（或设置环境变量 `GEMINI_WEB_VERIFY_BOT_HOME`），读取 `<codex-bot-1>` 的实际继承登记，通过独立客户端验证旧官网题，有回执时只读原页。

本次共享安装的真实验收来自 `<codex-bot-2>` 的新 Orca 聊天。原生 `mcp__gemini_web__gemini_web_ask` 收到「请计算 83 × 47 − 26，只回答整数。」，官网返回 `3875`。首次检查调用方时未发送，领取本 bot 标识后网页提交一次。聊天工具记录为完成，专用页 `<example-page-id>` 的本地回执为 `confirmed`。按要求，Antigravity 只核对配置和继承范围。

新增命令只做本地验收。`gemini-web --check` 在 `<codex-bot-1>` 和 `<codex-bot-2>` 的目录返回各自的 ID。持有共享浏览器锁时返回 `BUSY / not_sent`，在 bot 主目录树以外返回 `SCOPE_REQUIRED / not_sent`。已安装的可执行文件向离线夹具传入含中文、引号和换行的原文，从同一 bot 的子目录重试后再次读到原答，夹具共收到一次提交。16 项回归测试通过，原有 5 条官网回执未变。

此前，独立 MCP 客户端取得 `208 + 517 = 725`，`<codex-bot-1>` 的原生聊天取得 `34 × 76 − 11 = 2573`。早期点击测试和旧 Home 的未知回执仍可在原页人工核对。

</details>
