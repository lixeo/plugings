"""Run a synthetic MCP round trip without Gemini, Orca settings or a public tunnel."""
import asyncio
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import httpx
from mcp import ClientSession, StdioServerParameters, types
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import streamable_http_client


ROOT = Path(__file__).resolve().parent
TOOL = "gemlatch_task"
ALIAS = "runs-demo-offline"
MARKER = "合成取单标记"
PROMPT = f"请设计 run_lengths(values)。仅用合成整数验证相邻游程。{MARKER}"
SUMMARY = "本地测试回报\n    保留回报缩进"


@asynccontextmanager
async def connect(server, cwd, env, root=None):
    async def list_roots(_):
        return types.ListRootsResult(roots=[types.Root(uri=root.as_uri())])

    params = StdioServerParameters(command=server["command"], args=server["args"], cwd=cwd, env=env)
    async with stdio_client(params) as (reader, writer):
        async with ClientSession(reader, writer, list_roots_callback=list_roots if root else None,
                                 client_info=types.Implementation(name="Codex offline fixture", version="1")) as client:
            initialized = await client.initialize()
            assert initialized.serverInfo.name == "gemlatch-orca"
            assert initialized.serverInfo.version == "1.8.0"
            assert [tool.name for tool in (await client.list_tools()).tools] == [TOOL, "gemlatch_agent_task"]
            yield client


async def call(client, arguments, expected_error=None, *, tool=TOOL):
    reply = await client.call_tool(tool, arguments)
    assert reply.isError == (expected_error is not None), reply.content
    data = reply.structuredContent
    if expected_error:
        assert data["code"] == expected_error, data
    return data


def listener_closed(port):
    with socket.socket() as probe:
        probe.settimeout(1)
        return probe.connect_ex(("127.0.0.1", port)) != 0


async def check_gateway(work, task_id):
    from gemlatch_lease import serving
    from gemlatch_mcp import CLAIM, REPORT, SampleApp
    from gemlatch_queue import LOOP, native, read, write

    receipt = work / "receipt.json"
    row = read(receipt)
    with native(Path(row["sample"]), work) as (upstream_port, key), socket.socket() as sock:
        sock.bind((LOOP, 0))
        gateway_port = sock.getsockname()[1]
        app = SampleApp(work, f"http://{LOOP}:{upstream_port}/mcp/{key.read_text('utf-8').strip()}")
        base = f"http://{LOOP}:{gateway_port}"
        async with serving(app, sock), httpx.AsyncClient(trust_env=False, timeout=5) as http:
            for path in ("/mcp", "/health", "/local/workspace", "/local/tasks", "/json/version"):
                assert (await http.get(base + path)).status_code == 404
            async with streamable_http_client(base + app.path, http_client=http) as (reader, writer, _):
                async with ClientSession(reader, writer) as client:
                    handshake = await client.initialize()
                    assert handshake.protocolVersion == "2025-11-25"
                    assert [tool.name for tool in (await client.list_tools()).tools] == [CLAIM, REPORT]
                    assert (await client.call_tool(CLAIM, {"task_id": task_id})).isError
                    # Model the owner's reservation locally. The fixture never contacts Gemini.
                    write(receipt, dict(row, google_submission="unknown"))
                    report = {"task_id": task_id, "status": "completed", "summary": SUMMARY}
                    assert (await client.call_tool(CLAIM, {"task_id": "foreign"})).isError
                    assert (await client.call_tool(REPORT, report)).isError
                    claimed = await client.call_tool(CLAIM, {"task_id": task_id})
                    assert not claimed.isError and MARKER in claimed.content[0].text
                    assert not (await client.call_tool(REPORT, report)).isError
                    assert not (await client.call_tool(REPORT, report)).isError
                    assert (await client.call_tool(REPORT, dict(report, summary="conflicting"))).isError
        events = app.events.read_text(encoding="utf-8")
        official = [entry["tool"] for line in events.splitlines() if (entry := json.loads(line)).get("layer") == "official_gemlatch"]
        assert official == [CLAIM, REPORT]
        assert app.path not in events and app.operator not in events and MARKER not in events
    assert listener_closed(gateway_port) and listener_closed(upstream_port)
    assert not (work / "native.json").exists() and not list(work.glob("gemlatch-native-*"))
    print("HTTP MCP: two tools, one official claim/report, no listeners or native run files after exit")


async def check_legacy_close(work, operator):
    from gemlatch_lease import discover_tools, lifetime
    from gemlatch_mcp import SampleApp
    from gemlatch_queue import LOOP, lease_stop_file, native, read, start_lease

    def admin(action, *args):
        return json.loads(operator("--gemlatch-admin", action, ALIAS, *args))

    record = {"state": "starting", "provider": "ssh", "deadline": time.time() + 40}
    row = read(work / "receipt.json")
    with start_lease(work, record), native(Path(row["sample"]), work) as (upstream_port, key), socket.socket() as sock:
        sock.bind((LOOP, 0))
        port = sock.getsockname()[1]
        app = SampleApp(work, f"http://{LOOP}:{upstream_port}/mcp/{key.read_text('utf-8').strip()}",
                        expires_at=record["deadline"])

        async def discover_on_loopback(_base, gateway, _funnel):
            async with httpx.AsyncClient(trust_env=False, timeout=5) as client:
                return await discover_tools(client, f"http://{LOOP}:{port}", gateway)

        with patch("gemlatch_lease.public_boundary", discover_on_loopback):
            task = asyncio.create_task(lifetime(work, record, sock, "fixture.invalid", None, app))
            try:
                async with asyncio.timeout(12):
                    while record["state"] != "ready":
                        if task.done():
                            await task
                            raise AssertionError("Legacy fixture exited before readiness")
                        await asyncio.sleep(.05)
                before = await asyncio.to_thread(admin, "connection")
                assert before["state"] == "ready" and before["private_form_file"]
                stale_id = "a" * 12 if record["lease_id"] != "a" * 12 else "b" * 12
                assert await asyncio.to_thread(admin, "close", "--lease-id", stale_id) == {"stop_requested": True}
                assert not lease_stop_file(work, record["lease_id"]).exists()
                (work / "lease.ready").unlink()
                unavailable = await asyncio.to_thread(admin, "connection")
                assert unavailable == {"state": "unavailable", "lease_id": record["lease_id"],
                                       "deadline": record["deadline"]}
                assert not listener_closed(port)
                assert await asyncio.to_thread(admin, "close") == {"stop_requested": True}
                await asyncio.wait_for(task, 8)
                assert listener_closed(port)
            finally:
                if not task.done():
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
    assert listener_closed(upstream_port)
    assert (await asyncio.to_thread(admin, "connection"))["state"] == "closed"
    assert await asyncio.to_thread(admin, "close") == {"stop_requested": True}
    assert not (work / "stop").exists() and not list(work.glob("stop-*"))
    print("legacy close: missing private form revoked the active loopback lease and repeated close left no signal")


class PluginNotPrepared(RuntimeError):
    """The plugin manifest is still the unresolved template."""


def prepared_server(manifest_path=None):
    """Read the prepared Orca plugin manifest and return its MCP server entry."""
    path = Path(manifest_path) if manifest_path is not None else ROOT / "plugin" / "orca-plugin.json"
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise PluginNotPrepared(
            f"无法读取插件清单 {path}：{error}。请先在该目录运行 prepare.py 准备插件"
            "（源码检出可先运行 orca-plugin/build_release.py 生成完整发布 ZIP）。"
        ) from None
    try:
        [server] = manifest["contributes"]["mcpServers"]
        command, args = server["command"], server["args"]
        prepared = (isinstance(command, str) and bool(command.strip())
                    and command != "gemlatch-prepare-required"
                    and isinstance(args, list) and bool(args)
                    and all(isinstance(arg, str) for arg in args) and args[-1] == "stdio")
    except (KeyError, TypeError, ValueError):
        prepared = False
    if not prepared:
        raise PluginNotPrepared(
            f"插件尚未准备：{path} 中的 mcpServers 仍指向 gemlatch-prepare-required 或缺少有效的 "
            "command/args（command 须为非空字符串，args 须为非空字符串列表且末尾为 stdio）。"
            "请先运行 prepare.py；若无法联网下载官方 GemLatch 归档，可用 --gemlatch-zip 指定本机归档。"
        )
    return server


async def verify(base):
    home, local, roaming = (base / part for part in ("模拟用户", "本地数据", "漫游数据"))
    child_env = {"USERPROFILE": str(home), "LOCALAPPDATA": str(local), "APPDATA": str(roaming)}
    owner, other = uuid4(), uuid4()
    bot_home = home / ".orca" / "bots" / "样例 bot"
    other_home = home / ".orca" / "bots" / "另一 bot"
    cwd = base / "无关工作区"
    for folder in (bot_home, other_home, cwd, local, roaming):
        folder.mkdir(parents=True)
    for folder, identity in ((bot_home, owner), (other_home, other)):
        (folder / "bot.json").write_text(json.dumps({"id": str(identity)}), encoding="utf-8")

    server = prepared_server()
    command = [server["command"], *server["args"][:-1]]
    with patch.dict(os.environ, child_env):
        from gemlatch_queue import directory, read, write

        def operator(*args):
            result = subprocess.run([*command, *args], check=True, capture_output=True, encoding="utf-8",
                                    cwd=bot_home, timeout=20)
            return result.stdout.strip()

        stamp = operator("--receipt-scope")
        assert stamp == operator("--receipt-scope")
        async with connect(server, cwd, child_env) as client:
            await call(client, {"request_id": ALIAS}, "SCOPE_REQUIRED")
            await call(client, {"request_id": ALIAS, "receipt_scope": "invalid"}, "INVALID_SCOPE")
        async with connect(server, cwd, child_env, root=other_home) as client:
            await call(client, {"request_id": ALIAS, "receipt_scope": stamp}, "INVALID_SCOPE")
        async with connect(server, cwd, child_env, root=bot_home) as client:
            created = await call(client, {"request_id": ALIAS, "prompt": PROMPT})
            assert created["status"] == "pending" and created["google_submission"] == "not_sent"
            assert MARKER not in json.dumps(created, ensure_ascii=False)
            assert created == await call(client, {"request_id": ALIAS, "prompt": PROMPT})
            await call(client, {"request_id": ALIAS, "prompt": "different"}, "GEMLATCH_CONFLICT")
        print("stdio MCP: isolated scopes, one receipt for repeat submit, no queue prompt in web_instruction")

        work = directory(owner, ALIAS)
        task_id = created["task_id"]
        await check_gateway(work, task_id)
        async with connect(server, cwd, child_env) as client:
            arguments = {"request_id": ALIAS, "receipt_scope": stamp}
            final = await call(client, arguments)
            assert final["task_id"] == task_id and final["status"] == "completed" and not final["should_wait"]
            assert final["report"]["summary"] == SUMMARY
            assert await call(client, arguments) == final
            fixture_id = "runs-demo-missing-report"
            unanswered = await call(client, dict(arguments, request_id=fixture_id, prompt="Offline sample"))
            receipt = directory(owner, fixture_id) / "receipt.json"
            write(receipt, dict(read(receipt), google_submission="confirmed", google_page_status="complete",
                                google_url="https://gemini.google.com/app/offline_fixture"))
            terminal = await call(client, dict(arguments, request_id=fixture_id))
            assert terminal["task_id"] == unanswered["task_id"] and terminal["report"] is None
            assert terminal["workflow_status"] == "completed_unreported" and not terminal["should_wait"]

        result = json.loads(operator("--gemlatch-task", ALIAS))
        assert result == final
        assert json.loads(operator("--gemlatch-admin", "connection", ALIAS)) == {"state": "closed"}
        assert json.loads(operator("--gemlatch-admin", "close", ALIAS)) == {"stop_requested": True}
        assert not (work / "stop").exists()
        await check_legacy_close(work, operator)
        print("restart + CLI: same task ID and exact report; completed_unreported stops waiting")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    sys.path.insert(0, str(ROOT / "plugin"))
    try:
        with tempfile.TemporaryDirectory(prefix="GemLatch 离线 验收 ") as scratch:
            asyncio.run(verify(Path(scratch)))
    except PluginNotPrepared as error:
        print(error, file=sys.stderr)
        sys.exit(1)
