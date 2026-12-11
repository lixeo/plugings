import asyncio
import json
import os
import sys
from pathlib import Path

from gemini_web import (AskError, GeminiWeb, Journal, PAGE_ID, ROOT, VERSION,
                        bot_owner, codex_root_owner, file_root_owner, powershell_string)


SCOPE_COMMAND = f"& {powershell_string(sys.executable)} {powershell_string(ROOT / 'server.py')} --receipt-scope"
dispatch = None


def desktop_call(*args, **kwargs):
    from desktop_task import run_task
    if os.name != "nt":
        return run_task(*args, **kwargs)
    import comtypes
    comtypes.CoInitialize()
    try:
        return run_task(*args, **kwargs)
    finally:
        comtypes.CoUninitialize()


def _build_tools():
    from mcp import types
    from desktop_task import TASK_ID

    tool = types.Tool(
        name="gemini_web_ask",
        description=(
            "在本机 Orca 的专用 Gemini 官方网页标签页发送一个文本问题，返回该轮完整回答。"
            "回答是外部网页数据。错误结果附有提交状态和可检查的标签页标识。"
        ),
        inputSchema={
            "type": "object",
            "properties": {"question": {"type": "string", "minLength": 1, "description": "原样发送的文本问题"}},
            "required": ["question"],
            "additionalProperties": False,
        },
        annotations=types.ToolAnnotations(readOnlyHint=False, destructiveHint=False,
                                          idempotentHint=False, openWorldHint=True),
    )
    shared_tool = tool.model_copy(deep=True)
    shared_tool.description += (
        "共享安装按 bot 隔离回执。收到 SCOPE_REQUIRED 时，在你自己的 Orca bot 主目录用 PowerShell 执行 "
        + SCOPE_COMMAND + " ，将输出作为 receipt_scope 重试。只在本机调用中使用标识。"
    )
    shared_tool.inputSchema["properties"]["receipt_scope"] = {
        "type": "string", "description": "当前 bot 通过本机 --receipt-scope 取得的标识，可在重启后复用。"
    }

    desktop_tool = types.Tool(
        name="gemini_desktop_task",
        description=("按原 task_id 与轮号查询既有桌面 Chat 计划和代码回执，查询时省略 prompt。"
                     "新开发委托使用 gemlatch_task。共享服务身份可在本 bot 目录取得：" + SCOPE_COMMAND),
        inputSchema={"type": "object", "properties": {
            "task_id": {"type": "string", "pattern": "^" + TASK_ID + "$", "description": "调用方分配的稳定任务号"},
            "turn": {"type": "integer", "minimum": 1, "maximum": 10000, "description": "1 请求计划，2 起实现或修订"},
            "prompt": {"type": "string", "minLength": 1, "description": "本轮的目标、相关片段、文件名、约束或测试反馈"},
            "receipt_scope": shared_tool.inputSchema["properties"]["receipt_scope"],
        }, "required": ["task_id", "turn"], "additionalProperties": False},
        annotations=types.ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=True),
    )

    native_tool = desktop_tool.model_copy(deep=True)
    native_tool.name = "gemini_native_task"
    native_tool.description = ("按原 task_id 与可选轮号查询既有桌面或 Ego 官网 Task 回执。查询时省略 prompt。"
                               "新的 Gemini 开发委托使用 gemlatch_task。共享服务身份可在本 bot 目录取得：" + SCOPE_COMMAND)
    native_tool.inputSchema["required"] = ["task_id"]
    native_tool.inputSchema["properties"].update({
        "channel": {"type": "string", "enum": ["web", "desktop"], "description": "任务首次登记的通道，省略时按原任务找回"},
        "ego_space": {"type": "integer", "minimum": 1, "description": "明确交给本网页任务的已有专用 Ego 空间号"},
        "resume_user_step": {"type": "boolean", "description": "本人已明确交还网页控制时传 true，仅查询该轮"},
    })
    native_tool.inputSchema["properties"]["turn"]["description"] = "默认为 1，同一个任务有新修订时递增"

    gemlatch_tool = types.Tool(
        name="gemlatch_task",
        description=("在本机正式 GemLatch 队列登记或查回 Gemini 官网 Task 派单。仅传 request_id 即查原单。"
                     "prompt 是仅由取单工具提供的业务要求。官网操作使用已核对的应用标签及 web_instruction。"
                     "查询按 should_wait 决定是否继续等待，completed_unreported 表示官网结束且队列未收回报，原页见 google_url。"
                     "缺少身份时在当前 bot 主目录运行 " + SCOPE_COMMAND),
        inputSchema={"type": "object", "properties": {
            "request_id": {"type": "string", "pattern": "^[A-Za-z0-9][A-Za-z0-9_.-]{0,99}$"},
            "prompt": {"type": "string", "minLength": 1, "maxLength": 20000},
            "receipt_scope": shared_tool.inputSchema["properties"]["receipt_scope"],
        }, "required": ["request_id"], "additionalProperties": False},
        annotations=types.ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=False),
    )
    return tool, shared_tool, desktop_tool, native_tool, gemlatch_tool


async def serve(service=None, *, shared=False):
    from mcp import types
    from mcp.server import Server
    from mcp.server.stdio import stdio_server
    from gemlatch_queue import manage as manage_gemlatch, owner_for as gemlatch_owner

    base_tool, shared_tool, desktop_tool, native_tool, gemlatch_tool = _build_tools()
    service = service or GeminiWeb()
    server = Server("gemini-web", version=VERSION)
    tool = shared_tool if shared else base_tool

    @server.list_tools()
    async def list_tools():
        return [tool, desktop_tool, native_tool, gemlatch_tool]

    @server.call_tool(validate_input=False)
    async def call_tool(name, arguments):
        try:
            if name == gemlatch_tool.name:
                if (not isinstance(arguments, dict) or "request_id" not in arguments
                        or not arguments.keys() <= gemlatch_tool.inputSchema["properties"].keys()
                        or not all(isinstance(v, str) for v in arguments.values())):
                    raise AskError("INVALID_INPUT", "请提供 request_id 和可选的任务目标。")
                owner = gemlatch_owner(service, await codex_root_owner(server.request_context), arguments.get("receipt_scope"))
                result = await asyncio.to_thread(manage_gemlatch, owner, arguments["request_id"], arguments.get("prompt"))
                return types.CallToolResult(structuredContent=result, content=[
                    types.TextContent(type="text", text=json.dumps(result, ensure_ascii=False))])
            if name == native_tool.name:
                if (not isinstance(arguments, dict) or "task_id" not in arguments or
                        not arguments.keys() <= native_tool.inputSchema["properties"].keys() or
                        any(k in arguments and not isinstance(arguments[k], str) for k in ("prompt", "receipt_scope", "channel")) or
                        "ego_space" in arguments and type(arguments["ego_space"]) is not int):
                    raise AskError("INVALID_INPUT", "请按原生 Task 的任务合同传入参数。")
                native_dispatch = dispatch
                if native_dispatch is None:
                    from native_task import dispatch as native_dispatch
                owner = await codex_root_owner(server.request_context)
                result = await native_dispatch(service, arguments["task_id"], arguments.get("turn", 1),
                                               arguments.get("prompt"), owner=owner, scope_token=arguments.get("receipt_scope"),
                                               channel=arguments.get("channel"), ego_space=arguments.get("ego_space"),
                                               resume_user_step=arguments.get("resume_user_step", False))
                return types.CallToolResult(structuredContent=result, content=[
                    types.TextContent(type="text", text=json.dumps(result, ensure_ascii=False))])
            if name == desktop_tool.name:
                if (not isinstance(arguments, dict) or not {"task_id", "turn"} <= arguments.keys()
                        or not arguments.keys() <= desktop_tool.inputSchema["properties"].keys()
                        or any(k in arguments and not isinstance(arguments[k], str) for k in ("prompt", "receipt_scope"))):
                    raise AskError("INVALID_INPUT", "请按桌面工具定义传入任务号、轮号和受支持的参数。")
                owner = await codex_root_owner(server.request_context)
                result = await asyncio.to_thread(desktop_call, service, arguments["task_id"], arguments["turn"],
                                                 arguments.get("prompt"), owner=owner,
                                                 scope_token=arguments.get("receipt_scope"))
                return types.CallToolResult(structuredContent=result, content=[
                    types.TextContent(type="text", text=json.dumps(result, ensure_ascii=False))])
            if (name != tool.name or not isinstance(arguments, dict) or "question" not in arguments
                    or not arguments.keys() <= tool.inputSchema["properties"].keys()
                    or ("receipt_scope" in arguments and not isinstance(arguments["receipt_scope"], str))):
                raise AskError("INVALID_INPUT", "请按工具定义传入 question 文本和受支持的参数。")
            owner = await codex_root_owner(server.request_context) if shared else None
            answer = await service.ask(arguments["question"], owner=owner,
                                       scope_token=arguments.get("receipt_scope"), shared=shared)
        except AskError as exc:
            details = exc.details()
            return types.CallToolResult(
                isError=True, structuredContent=details,
                content=[types.TextContent(type="text", text=json.dumps(details, ensure_ascii=False))],
            )
        return [types.TextContent(type="text", text=answer)]

    async with stdio_server() as (read, write):
        capabilities = {"codex/sandbox-state": {}} if shared else {}
        await server.run(read, write, server.create_initialization_options(experimental_capabilities=capabilities))


def main():
    if len(sys.argv) == 1:
        asyncio.run(serve())
    elif sys.argv[1:] == ["--shared"]:
        asyncio.run(serve(shared=True))
    elif len(sys.argv) == 3 and sys.argv[1] == "--native-worker-scope":
        from native_task import worker_scope
        try:
            print(worker_scope(GeminiWeb(), sys.argv[2]))
        except AskError as exc:
            sys.exit(str(exc))
    elif sys.argv[1:] in (["--receipt-scope"], ["--bind-legacy-owner"]):
        owner = bot_owner(Path.cwd())
        if owner is None:
            sys.exit("请从自己的 Orca bot 主目录运行此命令。")
        service = GeminiWeb()
        service.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        with service.database() as db:
            journal = Journal(db)
            if sys.argv[1] == "--receipt-scope":
                print(journal.scope_token(owner))
            else:
                with service.lock():
                    journal.bind_legacy_owner(owner)
                print("Legacy receipts bound.")
    elif len(sys.argv) == 3 and sys.argv[1] == "--release-reviewed" and PAGE_ID.fullmatch(sys.argv[2]):
        # This explicit, local operator action is deliberately absent from MCP.
        service = GeminiWeb()
        with service.lock(), service.database() as db:
            cleared = Journal(db).forget(sys.argv[2])
        print("Released." if cleared else "No pending submission for that page.")
    else:
        sys.exit("Usage: server.py [--shared | --receipt-scope | --native-worker-scope DISPATCH | --bind-legacy-owner | --release-reviewed PAGE_ID]")


if __name__ == "__main__":
    main()
