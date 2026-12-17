# 历史验收记录

本文档收录 2026-12-06 与 2026-12-08 的早期本机实测记录，仅作为历史流水保留，不代表当前版本在任何环境下的验证结果。当前入口、支持范围与离线验证矩阵见 [README.md](../README.md)。

## 原生 Task 派单（2026-12-08）

只有明确指派的目标、限定材料和交付要求进入 Gemini。空闲时没有扫描或定时调用。按需的 Cua Driver stdio 客户端用公开签名启动器和主窗口所有者定位应用，分别核对 Task 切换按钮和模型菜单单选项。

| 使用场景 | 操作 |
| --- | --- |
| 直接指派 | `gemini-web --native-task merge-demo '请为一个无依赖的区间合并网页制定计划。'` |
| 指定 Gemini 官网 Task | `gemini-web --native-task runs-demo --channel web '请给出简短思路，并写出统计相邻重复值的 Python 函数。'`。Ego Lite 为新任务打开独立空间，核实 Task 和 4 Neon。 |
| 查询原任务 | `gemini-web --native-task merge-demo`，或 MCP 传 `{"task_id":"merge-demo"}` |
| 同任务实现或修订 | 上一轮取得原生终态及所需产物后，传 `{"task_id":"merge-demo","turn":2,"prompt":"按照此任务里的计划实现 intervals.html，共享端点要合并。"}` |
| 独立验收网页 | 在 bot 主目录运行 `gemini-web --native-task merge-demo --turn 2 --verify-page $reviewedHtml --sha256 $digest`。三者须相符，即回执所带文件原文、已审阅的本机 UTF-8 文件和摘要。 |
| 复读既有桌面 Chat 或网页 | 分别使用原已登记的 `gemini_desktop_task` / `--task` 与 `gemini_web_ask` / 普通 `gemini-web` |

网页派单后，用 `gemini-web --native-task runs-demo` 读取原回执。共享 MCP 的等价查询是给 `gemini_native_task` 传 `{"task_id":"runs-demo"}` 和自己的调用身份。回执中的 `browser` 指明 Ego 空间，`native_view_url` 是匹配本轮回显之后才登记的官网链接。

网页回执的 `activation.action_returned` 表示 Ego 点击调用是否正常返回，`activation.button.trusted_clicks` 统计指定按钮实际收到的可信点击。`input.events` 和 `button.events` 只保存事件类型、可信标志和距开始观察的毫秒数。值缺失或为 null 时，该环节未取得记录。即使有点击记录，仍须按 `submission` 判断官网是否受理。`web_wait` 记录首次发送后读页次数、耗时和结束原因。在截止时间前即使草稿仍在，工具也会继续等待。截止仍为 `unknown` 时，保留原编号查询。

专用收件 bot 由用户接受 Orca 创建卡后出现。接受后，可在其聊天中明确派单，或从发起方调用 Orca 的公开收件入口。后续修订发往原聊天，带同一个业务任务号。收件方从 Orca 信封取实际发件方，与业务任务号一起计算稳定收件号，回给原发起方。

例如收件地址为 `bot:Gemini Desktop` 时，`$desktopBotAddress` 应为这个完整字符串。收件 bot 用 `native_task.py --inbox-id $orcaSender $callerTaskId` 在本机计算收件号。两个发件方可使用相同的业务号。直接 MCP/CLI 调用按本 bot 的签名范围、任务和轮号查找。正式分派的 Orca 项目 worker 可在自己的工作区使用 `--worker-dispatch` 和当前派单号，范围由 Orca 的实际工作终端、派单、会话和目录核实。运行中的 Codex 聊天若尚未发现新工具，可从本机 CLI 处理同一标识，或在新聊天中发现共享 MCP。

回执中的 `submission` 为 `not_sent`、`unknown` 或 `confirmed`。在按发送之前，先持久记录未知提交。从此重试只核对同一轮。在原任务视图读到本轮回显，会记录 `native_view_url` 和确认状态。原生任务地址公开带有任务 ID 时另存 `native_task_id`。模型答复本身不能证明任务完成。Task 进度区明确报告完成且模型复核通过后，回执才交付可复读的 `output`。应用仅给出零散文字时，文件验收仍待完整产物。

首次使用、账号确认、缺少模型或同轮结果待定时，查看 `status`、`code`、`message` 和 `observation`。需要本人决定的授权保留在官方窗口。若有一笔未知提交占用了输入窗口，请先查询原回执。只有本人已经核对该派单并决定让其他派单使用窗口后，才可对该任务执行 `gemini-web --native-task ID --turn N --release-reviewed-window`，原回执和原轮的防重投记录会继续保留。

## 2026-12-06 桌面 Chat 实测

Gemini Windows 1.24.1 在一次普通窗口输入后，给出了先排序、再扫描合并区间的计划。新对话在填写前连续 17.78 秒保持空白。先前四条输入均含 JSON 封装或附加指令和随机标记。这次也核对了其他两个已安装 CLI 的首轮请求，较长的区间题和一句普通的列表去重题都得到服务错误。

在计划的原线程，Orca 实际登记的 MCP 工具提交一次实现请求。两轮的发送前、回复后都核对了菜单中已启用并选中的 `Selected Deeper analysis 4 Neon`。第二轮回显正确，最终回复是 `Sorry, something went wrong. Please try your request again.`，回执为 `PROVIDER_ERROR / confirmed`。界面没有给出配额、登录、更新或恢复时间提示。**真实双轮代码验收仍未通过。**

首轮附带的示例在临时项目通过空输入、乱序、相接和包含区间四项测试，返回元组、元组输入和保留原输入三项失败。

本地验收截图与 JSON 证据未提交至公开仓库。

离线桌面夹具通过同一 MCP 工具返回计划和 `intervals.py`，在临时项目通过五项断言，重启 stdio 服务后取回相同回执。原有回归测试覆盖旧线程回跳、同文草稿、响应正文、代码缩进、同轮重试和 bot 隔离。

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe verify.py desktop-fixture
```

## 2026-12-08 原生 Task 与 4 Neon 观察

2026-12-08 实机上 Task 和 4 Neon 均已单独证实。首次发送打开 `Tasks tailored to you`，原生任务号和产物尚未出现。开始菜单恢复应用后，Task 里保留原文草稿，首次确认按钮已不在当前页面。已安装 CLI 与共享 MCP 都读回同一笔 `needs_user / unknown`，另有 `DRAFT_RESTORED` 实时观察。Ego Lite 实际点击了本地测试按钮（本地实机验收产物未提交至公开仓库）。

## 旧网页问答实测

`gemini-web` 已安装给当前 Windows 用户。Codex 和 Antigravity 有原生 MCP，Copilot 和 DSH 可从用户级技能调用共用命令。两种入口使用本目录的同一份网页程序、虚拟环境和回执。`gemini_web_ask` 在 Orca 内置浏览器中新建 Gemini 官方标签页，提交问题并返回这一轮的完整回答；`question` 是原样发送的文本。本机匿名官网实测曾返回 `208 + 517 = 725`，另有 `137 × 29 = 3973`、`83 × 47 − 26 = 3875` 等回执及早期点击记录。需要真实 Orca、登录会话与网络；本目录的 Python 离线测试不覆盖这些真实桌面/浏览器/Funnel 流程。
