---
name: ask-gemini-web
description: 向 Gemini 官方网页明确提问，或按原编号查询既有桌面、Ego 和网页回执。新的开发任务由 gemlatch 技能连接官方 Gemini Task。
---

# 网页问答与已有回执

明确的新开发委托使用本机 `gemlatch` 技能和共享 MCP 的 `gemlatch_task`。它负责本机排队、官网 Task 与 4 Neon 核对，以及同一任务的回报。

| 用户请求 | 当前 bot 的入口 |
| --- | --- |
| 明确要求普通网页问答 | `gemini_web_ask({"question":"用户原文"})` 或 `gemini-web '用户原文'` |
| 查已有桌面 Chat 第 N 轮 | `gemini_desktop_task({"task_id":"原编号","turn":N})` 或 `gemini-web --task 原编号 --turn N` |
| 查已有原生桌面或 Ego 网页 Task | `gemini_native_task({"task_id":"原编号","turn":N})` 或 `gemini-web --native-task 原编号 --turn N` |

查询原任务时省略 `prompt`。在 bot 自己的主目录运行 CLI。共享 MCP 返回 `SCOPE_REQUIRED` 时，执行其描述中的本机身份命令，并把结果只作为本机 `receipt_scope`。`unknown` 和 `confirmed` 通过原回执继续查询。原页回答与代码由调用方审阅。
