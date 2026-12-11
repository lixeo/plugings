"""The Orca plugin's local stdio tool and Windows operator entry point."""
import asyncio
import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

from gemlatch_identity import (AskError, ScopeStore, VERSION, bot_owner,
                               codex_root_owner, powershell_string, worker_scope)


INSTALL = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "Orca" / "GemLatch"
SCOPE_COMMAND = (f"& {powershell_string(sys.executable)} -E -B -s -X utf8 "
                 f"{powershell_string(Path(__file__).resolve())} --receipt-scope")


def _build_tools():
    from mcp import types

    tool = types.Tool(
        name="gemlatch_task",
        description=("在本机 GemLatch 隔离队列登记或查回 Gemini 官网 Task 派单。仅传 request_id 即查原单。"
                     "prompt 由取单工具读取。官网操作使用已核对的应用标签及 web_instruction。"
                     "只有 should_wait=true 才继续等待。completed_unreported 意味官网结束且队列未收回报，原页见 google_url。"
                     "缺少身份时，请在当前 bot 主目录运行 " + SCOPE_COMMAND + " 并将输出仅作本机 receipt_scope。"),
        inputSchema={"type": "object", "properties": {
            "request_id": {"type": "string", "pattern": "^[A-Za-z0-9][A-Za-z0-9_.-]{0,99}$"},
            "prompt": {"type": "string", "minLength": 1, "maxLength": 20000},
            "receipt_scope": {"type": "string", "description": "当前 bot 或已核验的 Orca worker 的本机回执标识"},
        }, "required": ["request_id"], "additionalProperties": False},
        annotations=types.ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=False),
    )
    agent_tool = tool.model_copy(update={
        "name": "gemlatch_agent_task",
        "description": ("在当前 Orca Agent 登记明确授权的合成样例。仅传 request_id 查回原回执。"
                        "Gemini 从已保存的 Agent 连接领取任务。短租期由本机操作员独立开启。"
                        "缺少身份时，请在当前 bot 主目录运行 " + SCOPE_COMMAND + " 并将输出仅作本机 receipt_scope。"),
    })
    return tool, agent_tool


def tool_result(data, *, error=False):
    from mcp import types
    return types.CallToolResult(isError=error, structuredContent=data,
                                content=[types.TextContent(type="text", text=json.dumps(data, ensure_ascii=False))])


async def serve():
    from filelock import Timeout
    from mcp.server import Server
    from mcp.server.stdio import stdio_server
    from gemlatch_agent import Agent
    from gemlatch_queue import manage, owner_for

    tool, agent_tool = _build_tools()
    server = Server("gemlatch-orca", version=VERSION)
    scopes = ScopeStore(INSTALL)

    @server.list_tools()
    async def list_tools():
        return [tool, agent_tool]

    @server.call_tool(validate_input=False)
    async def call_tool(name, arguments):
        try:
            if (name not in (tool.name, agent_tool.name) or not isinstance(arguments, dict) or "request_id" not in arguments
                    or not arguments.keys() <= tool.inputSchema["properties"].keys()
                    or not all(isinstance(v, str) for v in arguments.values())):
                raise AskError("INVALID_INPUT", "请提供 request_id 和可选的任务目标。")
            context_owner = await codex_root_owner(server.request_context)
            owner = await asyncio.to_thread(owner_for, scopes, context_owner, arguments.get("receipt_scope"))
            request, prompt = arguments["request_id"], arguments.get("prompt")
            result = await (asyncio.to_thread(Agent(owner).dispatch, request, prompt) if name == agent_tool.name
                            else asyncio.to_thread(manage, owner, request, prompt))
            return tool_result(result)
        except AskError as error:
            return tool_result(error.details(), error=True)
        except (OSError, ValueError, RuntimeError, Timeout, sqlite3.Error, subprocess.SubprocessError):
            return tool_result({"code": "GEMLATCH_LOCAL_ERROR", "message": "本机队列操作未完成，请按原号查回。"}, error=True)

    async with stdio_server() as (reader, writer):
        await server.run(reader, writer, server.create_initialization_options(
            experimental_capabilities={"codex/sandbox-state": {}}))


def main(argv):
    if argv == ["stdio"]:
        asyncio.run(serve())
        return 0
    if argv and argv[0] in ("--gemlatch-task", "--gemlatch-admin"):
        from gemlatch_cli import main as operator
        return operator(argv)
    if argv and argv[0] == "--gemlatch-agent":
        from gemlatch_agent import main as operator
        return operator(argv[1:], ScopeStore(INSTALL))
    if argv == ["--receipt-scope"] or len(argv) == 2 and argv[0] == "--worker-scope":
        scopes = ScopeStore(INSTALL)
        try:
            if len(argv) == 2:
                stamp = worker_scope(scopes, argv[1])
            else:
                owner = bot_owner(Path.cwd())
                if owner is None:
                    raise AskError("SCOPE_REQUIRED", "请从自己的 Orca bot 主目录运行此命令。")
                stamp = scopes.token(owner)
        except (AskError, OSError, sqlite3.Error) as error:
            print(str(error) if isinstance(error, AskError) else "无法读写本机回执标识。", file=sys.stderr)
            return 1
        print(stamp)
        return 0
    print("Usage: gemlatch_orca.py stdio | --gemlatch-agent ACTION | --gemlatch-task REQUEST [PROMPT] | --gemlatch-admin ACTION REQUEST | "
          "--receipt-scope | --worker-scope DISPATCH")
    return 0 if argv == ["--help"] else 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
