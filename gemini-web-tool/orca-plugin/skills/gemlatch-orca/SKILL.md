---
name: gemlatch-orca
description: 通过 Orca GemLatch 插件为已保存的 Orca Agent 连接登记 Gemini 合成样例，按同一派单号查回。
---

# GemLatch Orca

对明确授权的新 Agent 派单调用 `gemlatch_orca` 的 `gemlatch_agent_task`。传入稳定的 `request_id` 和合成 `prompt`，查询时只传原 `request_id`。遇到身份缺失，使用工具描述中的本机签名入口。

已有授权时使用 README 的 Orca Agent 固定连接步骤开启短租期。每次显式选定本次样例。Funnel 就绪时只公布 `claim_next_task` 和 `report_task_done`，只向 Gemini 官方表单提供凭证地址。首次注册后复用同一应用。官网日程的实际权限或本人确认以页面为准，模型保持账户已有偏好。对原号查回，并在完成、失败或到期后关闭本次映射和监听。

## 1.7.1 兼容入口

用户明确委托 Gemini 官网 Task 时，从 `gemlatch_orca` 调用 `gemlatch_task`。提供本机稳定的 `request_id` 和本笔必要的 `prompt`。只传 `request_id` 查询原任务。用 `task_id` 核对官网取单和回报。遇到 `SCOPE_REQUIRED` 时，在当前 bot 主目录运行工具描述中的 `--receipt-scope` 命令，只在本机工具调用中使用输出。

如需公开样例，先取得本次开放授权。按插件中文 README 中的本地 CLI 段落执行 `open` 和 `connection`。Funnel 就绪后，其 `boundary.tools` 应为 `get_pending_task` 和 `report_task_done`。让操作者把 `private_form_file` 里的完整 URL 直接填入 Gemini 的自定义应用表单。保持真实文件和访问凭证留在本机。

用 `model` 核对空白官网 Task 的 4 Neon，用 `bind` 核对已保存应用及真实标签。只在标签后追加 `append_after_chip`。获得本笔提交授权后使用一次 `send-once`。检查原号和原网页链接后用 `confirm`。网页要求回报许可时，由本人核对同一操作并按需选择 Allow once。

按同号调用工具，仅在 `should_wait=true` 时等待。出现 `completed_unreported` 时交回 `google_url` 与未收到队列回报的状态并停止等待。收到回报后审阅 `report.summary`，独立验证其中的方案和代码。运行 `close` 后通过 `connection` 复核两个本机监听、Funnel 映射和公网不可用。保留原号用于以后查回。
