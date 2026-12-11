---
name: gemlatch
description: 在 Orca 明确委托 Gemini 官网 Task 和 4 Neon 时，用本机 GemLatch 登记任务、连接限时样例 MCP、取回同一任务的方案和代码。也可按原号查询进度和回报。
---

# 通过 GemLatch 派单

用户说「交给 Gemini，写一个合并相邻重复数的 Python 函数，给出思路并测试」时，给这笔委托起一个可复用的本机派单号，例如 `runs-demo`。只提供任务必需的文字。

1. 在当前 bot 调用共享 MCP 的 `gemlatch_task`，传入 `{"request_id":"runs-demo","prompt":"给出简短思路和完整 Python 函数 run_lengths(values)。输入为整数列表或元组，把相邻相同值合并为 (值, 次数)，空输入返回空列表，保持输入不变。把思路和代码放进同一份任务回报。"}`。CLI 等价于 `gemini-web --gemlatch-task runs-demo '任务原文'`。记下返回的 `task_id`。同一 `request_id` 重复调用得到原单。遇到 `SCOPE_REQUIRED` 时，在自己 bot 的主目录执行工具描述里的身份命令，把结果仅作为本机 `receipt_scope`。
2. 用户允许该样例临时对外开放后，运行 `gemini-web --gemlatch-admin open runs-demo --tunnel funnel --minutes 12`，保持命令运行。在另一终端用 `gemini-web --gemlatch-admin connection runs-demo` 查看状态。等待 `state=ready`、`public_relay_verified=true` 且工具清单只有取单和回报两项。将 `private_form_file` 里的 `url` 私下填入 Gemini 的 **Connectors → Create custom app → MCP Server URL**。这个完整地址含访问凭证，同一设备和同一派单下可以重复启用。若官网已有对应连接，可直接核对应用详情。登录和风险确认由本人完成。官网报错时记录当页提示，关闭本次入口，保留派单。
3. 在 Chrome 的一个专用窗口打开已保存的 GemLatch 应用详情，查看完整 handle、本次连接地址，以及 **Available actions** 中的 `get_pending_task` 和 `report_task_done`。另一个专用窗口打开官网空白任务，选择 **Task** 和 **4 Neon**，展开模型菜单以便读取已选项。运行 `Get-Process chrome | Where-Object MainWindowTitle | Select-Object MainWindowHandle,MainWindowTitle` 可找主窗口。同进程有多个窗口时用 `orca computer list-windows --app Chrome --environment local --json`，按窗口标题取各自的十进制窗口 ID。把两个 ID 分别存入 PowerShell 的 `$taskWindow` 和 `$appWindow`。运行 `gemini-web --gemlatch-admin model runs-demo --task-window $taskWindow`。核对返回值 `model=4 Neon` 后收起模型菜单。
4. 在空白编辑器输入 `@` 或已保存的完整 handle，保留候选菜单。运行 `gemini-web --gemlatch-admin bind runs-demo --app-window $appWindow`。该命令在 **Apps** 或 **Connectors** 类别中激活唯一匹配的可用候选，读回输入框里的新标签。在原标签末尾只追加返回的 `append_after_chip`，其中包括一个起始空格。保持标签原样，正文只包含任务号、取单和回报指令。业务要求、文件名和测试标记留在队列。若无法核对候选、连接或标签，保留现场并停止。
5. 确有本笔官网提交授权时运行一次 `gemini-web --gemlatch-admin send-once runs-demo`。它复核同一标签和完整正文，在激活 Send 前持久记录 `unknown`。此后只查原号。见到带相同编号的用户回显和专属任务链接后，运行 `gemini-web --gemlatch-admin confirm runs-demo --google-url '实际官网任务链接'`。同一原页显示 Complete 时追加 `--view-complete`。
6. `gemini-web --gemlatch-task runs-demo` 或 `gemlatch_task({"request_id":"runs-demo"})` 返回原队列的 `status`、`claimed_at`、`report` 及调用方的 `should_wait`。只有 `should_wait=true` 才继续自动等待。遇到 `workflow_status=completed_unreported` 即结束等待，交付 `google_url`、队列状态和缺少回报的事实。收到同号 `report.summary` 后才审阅其中的方案和代码，再在临时目录独立验证空输入、相邻及分隔重复、负数、元组和输入不变。网页正文可按出处单独查看。
7. 运行 `gemini-web --gemlatch-admin close runs-demo`，再查 `connection`。核对 `state=closed`、两项 `local_listeners_closed` 都为真、`funnel_mapping_removed=true`、`former_public_tools_available=false`。用同一个 `open` 命令可在新租期恢复原地址。该配置由 Windows 当前用户加密保存，Funnel 会话仅运行 1 至 20 分钟。关闭后仍可查询本地任务。此前使用一次性 SSH 的派单仍可用原命令；显式选项是 `--tunnel ssh`。

首次建单或尚待派发的查询同时返回固定的 `web_instruction`。应用在该 Task 中看不到工具时，指令要求它停止并写明缺少哪项工具。旧回执仍可按原号查。已确认或提交不明的同号任务都不会再次激活 Send。

若保存页提示同名应用已经连接，可给本次样例另取名称，例如 `GemLatch Sample`。保存前核实 Available actions 只有取单、回报两项。在已保存应用详情读出实际 Handle，空格也属于名称。若官网候选只显示去掉 `@` 的名称，先在编辑器输入完整 Handle；仅当 Connectors 或 Apps 中筛选出的唯一候选与已保存名称及 Handle 全部一致时才能绑定。官网 Task 显示 “Waiting for your input” 时查看所请求的具体操作。对明确要求本人许可的单次回报，在原任务选择 **Allow once** 即可保留原有权限设置。

工作终端可在这些 CLI 命令末尾加 `--worker-dispatch` 和 Orca 实际派发的调度号。已存在的独立合成队列可由本地操作者用 `--gemlatch-admin adopt 原始task_id --sample 原样例目录` 绑定。新派单自动分配自己的空样例目录。GemLatch 的 `task_id` 与 Gemini 官网链接分别记录。

工作终端向原发起 bot 交回结果时，用 `--gemlatch-admin deliver 派单号 --to-bot-home 原发起bot主目录 --worker-dispatch 本次调度号`。收件 bot 在自己的目录按原号查询即可；它能读取该任务的最新回报。
