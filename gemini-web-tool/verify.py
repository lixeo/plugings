"""Run the official MCP SDK client against the installed stdio entry point."""
import argparse
import asyncio
import json
import os
import subprocess
import sys
import tempfile
import tomllib
from datetime import timedelta
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from uuid import uuid4
from gemini_web import GeminiWeb, Journal, OrcaBrowser


ROOT = Path(__file__).resolve().parent
QUESTION = '请计算 137 × 29。\n只输出整数，不要加 "引号"。'
LIVE_QUESTION = '请计算 208 + 517。\n只回答整数，不要加 "引号"。'
DESKTOP_TASK = "intervals-desktop-acceptance"
SAMPLE_PLAN = ("In intervals.py I have def merge_intervals(intervals): raise NotImplementedError. "
               "How would you implement it for unsorted closed integer intervals without changing the input? "
               "One or two sentences are enough.")
SAMPLE_CODE = ("Implement that plan in intervals.py. Merge intervals that share an endpoint; return [] for empty "
               "input and a sorted list of tuples otherwise. Do not mutate the input. Use the Python standard library.")


def registered_command(check_legacy_bot=True, bot_name=None, codex_home=None):
    bot = bot_name or os.environ.get("GEMINI_WEB_VERIFY_BOT")
    if check_legacy_bot and bot:
        exe = OrcaBrowser().exe
        process = subprocess.run([exe, "bot", "tools", "--environment", "local", "--bot", bot, "--json"],
                                 capture_output=True, timeout=25, check=True)
        found = json.loads(process.stdout)["result"]
        assert not any(t["name"] == "gemini-web" for t in found["own"])
        assert sum(t["name"] == "gemini-web" for t in found["inherited"]) == 1
    config_home = Path(codex_home or os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    config = tomllib.loads((config_home / "config.toml").read_text(encoding="utf-8-sig"))
    entry = config["mcp_servers"]["gemini-web"]
    assert Path(entry["command"]).resolve() == Path(sys.executable).resolve()
    assert entry["args"] == ["-u", (ROOT / "server.py").as_posix(), "--shared"]
    return [entry["command"], *entry["args"]]


def resolve_bot_home(bot_home=None):
    raw = bot_home or os.environ.get("GEMINI_WEB_VERIFY_BOT_HOME")
    if not raw:
        raise SystemExit("已登记模式需要通过 --bot-home 或环境变量 GEMINI_WEB_VERIFY_BOT_HOME 显式指定 bot 主目录。")
    path = Path(raw).expanduser().resolve()
    if not path.is_dir():
        raise SystemExit(f"指定的 bot 主目录不存在：{path}")
    return path


async def verify(mode, turn=None, send_sample=False, desktop_task_id=DESKTOP_TASK, worker_dispatch=None,
                 bot_name=None, bot_home=None, codex_home=None):
    if mode == "desktop-fixture":
        return await desktop_fixture()
    if mode == "native-fixture":
        return await native_fixture()
    resolved_bot_home = resolve_bot_home(bot_home) if mode in {"registered", "desktop-registered"} else None
    if mode in {"registered", "desktop-registered", "native-registered"}:
        command, *args = registered_command(check_legacy_bot=mode != "native-registered",
                                            bot_name=bot_name, codex_home=codex_home)
        print("Registered gemini-web command (local stdio)", flush=True)
    else:
        command = sys.executable
        args = [str(ROOT / ("tests/fixture_server.py" if mode == "fixture" else "server.py"))]
        if mode == "discovery":
            args.append("--shared")
    params = StdioServerParameters(command=command, args=args)
    async with stdio_client(params) as (read, write), ClientSession(read, write) as client:
        init = await client.initialize()
        assert init.serverInfo.name == "gemini-web", "Unexpected server"
        listed = await client.list_tools()
        assert [t.name for t in listed.tools] == ["gemini_web_ask", "gemini_desktop_task", "gemini_native_task", "gemlatch_task"], "Unexpected tool list"
        schema = listed.tools[0].inputSchema
        shared = "--shared" in args
        fields = {"question", "receipt_scope"} if shared else {"question"}
        assert set(schema["properties"]) == fields and schema["additionalProperties"] is False
        if shared:
            assert "codex/sandbox-state" in (init.capabilities.experimental or {})
        print(f"initialize {init.protocolVersion}, server {init.serverInfo.version}, tools/list "
              + ", ".join(t.name for t in listed.tools), flush=True)
        task = listed.tools[1]
        assert set(task.inputSchema["properties"]) == {"prompt", "turn", "task_id", "receipt_scope"}
        if mode == "native-registered":
            native = listed.tools[2]
            assert native.inputSchema["required"] == ["task_id"]
            for args, expected in (({"task_id": "local-discovery-query"}, "SCOPE_REQUIRED"),
                                   ({"task_id": "local-discovery-query", "shell": "invalid"}, "INVALID_INPUT")):
                outcome = await client.call_tool(native.name, args)
                assert outcome.isError and outcome.structuredContent["code"] == expected
                assert outcome.structuredContent["submission"] == "not_sent"
                print(f"Registered {native.name}: {expected}, not_sent")
            if worker_dispatch:
                scope = subprocess.check_output([sys.executable, str(ROOT / "server.py"),
                                                 "--native-worker-scope", worker_dispatch], text=True).strip()
                outcome = await client.call_tool(native.name, {"task_id": desktop_task_id, "turn": turn or 1,
                                                               "receipt_scope": scope})
                print(json.dumps(outcome.structuredContent, ensure_ascii=False), flush=True)
                return int(bool(outcome.isError))
            return 0
        if mode == "desktop-registered":
            arguments = {"task_id": desktop_task_id, "turn": turn}
            arguments["receipt_scope"] = subprocess.check_output(
                [sys.executable, str(ROOT / "server.py"), "--receipt-scope"],
                cwd=resolved_bot_home, text=True).strip()
            if send_sample:
                if turn == 2:
                    plan = await client.call_tool(task.name, arguments | {"turn": 1})
                    if plan.isError or not (plan.structuredContent.get("output") or {}).get("plan"):
                        print("Desktop plan is unavailable; no code turn submitted.", flush=True)
                        return 1
                arguments["prompt"] = SAMPLE_PLAN if turn == 1 else SAMPLE_CODE
            result = await client.call_tool(task.name, arguments, read_timeout_seconds=timedelta(seconds=215))
            print(json.dumps(result.structuredContent, ensure_ascii=False), flush=True)
            return int(bool(result.isError))
        tool = listed.tools[0].name
        invalid = await client.call_tool(tool, {"question": "  "})
        assert invalid.isError and invalid.structuredContent["code"] == "INVALID_INPUT"
        print("tools/call invalid input: INVALID_INPUT, not_sent", flush=True)
        if mode == "discovery":
            unscoped = await client.call_tool(tool, {"question": "检查回执范围"})
            assert unscoped.isError and unscoped.structuredContent["code"] == "SCOPE_REQUIRED"
            assert unscoped.structuredContent["submission"] == "not_sent" and "page_id" not in unscoped.structuredContent
            for field in ("url", "script", "shell", "file"):
                rejected = await client.call_tool(tool, {"question": "校验参数", field: "invalid"})
                assert rejected.isError and rejected.structuredContent["submission"] == "not_sent"
            print("tools/call rejected extra url/script/shell/file fields", flush=True)
            for arguments in ({"task_id": "x", "turn": 0}, {"task_id": "x", "turn": 1, "shell": "echo"},
                              {"task_id": "x", "turn": True}, {"task_id": "x", "turn": 1, "prompt": None}):
                result = await client.call_tool(task.name, arguments)
                assert result.isError and result.structuredContent["code"] == "INVALID_INPUT"
            unscoped = await client.call_tool(task.name, {"task_id": "x", "turn": 1})
            assert unscoped.isError and unscoped.structuredContent["code"] == "SCOPE_REQUIRED"
            return 0
        question, expected = (QUESTION, str(137 * 29)) if mode == "fixture" else (LIVE_QUESTION, str(208 + 517))
        arguments = {"question": question}
        if mode == "registered":
            arguments["receipt_scope"] = subprocess.check_output(
                [sys.executable, str(ROOT / "server.py"), "--receipt-scope"],
                cwd=resolved_bot_home, text=True).strip()
        result = await client.call_tool(tool, arguments, read_timeout_seconds=timedelta(seconds=215))
        if result.isError:
            print(json.dumps(result.structuredContent, ensure_ascii=False), flush=True)
            return 1
        assert len(result.content) == 1 and result.content[0].type == "text", "Expected one text block"
        answer = result.content[0].text
        print(f"tools/call ({mode}): {answer}", flush=True)
        assert answer.strip() == expected, "Answer differs from independent arithmetic"
        return 0


async def desktop_fixture():
    sys.path.insert(0, str(ROOT / "tests"))
    from test_desktop import check_sample
    with tempfile.TemporaryDirectory() as temp:
        directory = Path(temp)
        with GeminiWeb(directory=directory).database() as db:
            journal = Journal(db)
            owner, other = (journal.scope_token(uuid4()) for _ in range(2))
        params = StdioServerParameters(command=sys.executable,
                                      args=[str(ROOT / "tests/fixture_server.py"), "--desktop", temp])
        name = "gemini_desktop_task"
        common = {"task_id": "synthetic-demo", "receipt_scope": owner}
        async with stdio_client(params) as (read, write), ClientSession(read, write) as client:
            await client.initialize()
            assert name in [t.name for t in (await client.list_tools()).tools]
            plan = await client.call_tool(name, common | {"turn": 1, "prompt": SAMPLE_PLAN})
            code = await client.call_tool(name, common | {"turn": 2, "prompt": SAMPLE_CODE})
            for result in (plan, code):
                assert not result.isError and result.structuredContent["source"] == "offline desktop fixture"
                assert all(result.structuredContent[k]["checked"] for k in ("model_before", "model_after"))
            assert plan.structuredContent["conversation"] == code.structuredContent["conversation"]
            assert plan.structuredContent["output"]["plan"]
            check_sample(directory, code.structuredContent["output"])
        async with stdio_client(params) as (read, write), ClientSession(read, write) as client:
            await client.initialize()
            replay = await client.call_tool(name, common | {"turn": 2})
            assert replay.structuredContent == code.structuredContent
            excluded = await client.call_tool(name, common | {"turn": 2, "receipt_scope": other})
            assert excluded.isError and excluded.structuredContent["code"] == "TURN_NOT_FOUND"
        print("offline desktop fixture: two MCP turns, same conversation, checked model before/after both")
        print("reviewed intervals.py: empty, unsorted, touching, nested/point, and unchanged input passed")
        print("after stdio restart: identical code receipt, different bot excluded")
    return 0


async def native_fixture():
    with tempfile.TemporaryDirectory() as temp:
        directory = Path(temp)
        with GeminiWeb(directory=directory).database() as db:
            journal = Journal(db)
            owner, other = (journal.scope_token(uuid4()) for _ in range(2))
        params = StdioServerParameters(command=sys.executable, args=[str(ROOT / "tests/fixture_server.py"), "--native", temp])
        tool = "gemini_native_task"
        request = {"task_id": "native-fixture", "receipt_scope": owner}
        async with stdio_client(params) as (read, write), ClientSession(read, write) as client:
            await client.initialize()
            a = (await client.call_tool(tool, request | {"prompt": "Plan a synthetic page"})).structuredContent
            b = (await client.call_tool(tool, request | {"prompt": "Write the synthetic file", "turn": 2})).structuredContent
            assert a["source"] == b["source"] == "offline Cua fixture"
            assert a["status"] == b["status"] == "completed"
            assert a["native_task_id"] == b["native_task_id"] and a["native_view_url"] == b["native_view_url"]
            assert a["reference"] != b["reference"] and a["mode_before"]["selected"] and b["model_after"]["checked"]
            assert b["output"]["files"] == [{"filename": "intervals.html", "content": "<!doctype html>\n  <p>fixture</p>  \n"}]
        async with stdio_client(params) as (read, write), ClientSession(read, write) as client:
            await client.initialize()
            replay = await client.call_tool(tool, request | {"turn": 2})
            excluded = await client.call_tool(tool, request | {"turn": 2, "receipt_scope": other})
            assert replay.structuredContent == b and excluded.structuredContent["code"] == "TURN_NOT_FOUND"
        print("Offline native Task stdio fixture: two turns in one task, byte-exact file, restart and bot isolation passed")
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["discovery", "fixture", "live", "registered", "desktop-registered", "desktop-fixture",
                                        "native-registered", "native-fixture"])
    parser.add_argument("--turn", type=int, choices=[1, 2])
    parser.add_argument("--task-id", help="读取这个自造桌面验收任务的已登记回执")
    parser.add_argument("--send-sample", action="store_true", help="向桌面应用提交对应的自造样例轮次")
    parser.add_argument("--worker-dispatch", help="native-registered 使用当前工作终端的已分派身份，只读原回执")
    parser.add_argument("--bot-name", help="registered 模式核对的 Orca bot 名称（也可设 GEMINI_WEB_VERIFY_BOT）")
    parser.add_argument("--bot-home", type=Path, help="registered 模式领取回执范围的 bot 主目录（也可设 GEMINI_WEB_VERIFY_BOT_HOME）")
    parser.add_argument("--codex-home", type=Path, help="覆盖 CODEX_HOME 配置目录")
    options = parser.parse_args()
    if options.mode == "native-registered":
        if (bool(options.task_id) != bool(options.worker_dispatch) or options.turn and not options.task_id or
                options.send_sample):
            parser.error("原生回执只读核对需要 --task-id 和 --worker-dispatch")
    else:
        if (options.mode == "desktop-registered") != (options.turn is not None) or options.send_sample and options.turn is None:
            parser.error("desktop-registered 使用 --turn 和可选的 --send-sample")
        if options.worker_dispatch or options.task_id and (options.mode != "desktop-registered" or options.send_sample):
            parser.error("--task-id 用于已登记任务的只读核对")
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(asyncio.run(verify(options.mode, options.turn, options.send_sample, options.task_id or DESKTOP_TASK,
                               options.worker_dispatch, options.bot_name, options.bot_home, options.codex_home)))
