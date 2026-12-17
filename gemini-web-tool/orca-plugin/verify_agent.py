"""Exercise the prepared Orca Agent over the two real MCP transports on loopback."""
import asyncio
import hashlib
import json
import os
import secrets
import subprocess
import sys
import tempfile
import time
import traceback
from contextlib import asynccontextmanager
from pathlib import Path
from uuid import uuid4

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from verify_offline import PluginNotPrepared, ROOT, call, connect, listener_closed, prepared_server


TOOL = "gemlatch_agent_task"
NEXT = "claim_next_task"
REPORT = "report_task_done"
REQUESTS = ("agent-fixture-one", "agent-fixture-two")
MARKERS = tuple(secrets.token_hex(12) for _ in REQUESTS)
RESULTS = ("15", "28")


@asynccontextmanager
async def endpoint(url):
    async with httpx.AsyncClient(trust_env=False, timeout=15) as http:
        async with streamable_http_client(url, http_client=http) as (reader, writer, _):
            async with ClientSession(reader, writer) as client:
                assert (await client.initialize()).protocolVersion == "2025-11-25"
                yield client


async def verify(base):
    home, local, roaming, cwd = (base / name for name in ("用户", "本机", "漫游", "工作区"))
    env = {**os.environ, "USERPROFILE": str(home), "LOCALAPPDATA": str(local), "APPDATA": str(roaming)}
    owner, other = uuid4(), uuid4()
    bot_home, other_home = (home / ".orca" / "bots" / name for name in ("来源", "收回"))
    for folder in (bot_home, other_home, cwd, local, roaming):
        folder.mkdir(parents=True)
    for folder, identity in ((bot_home, owner), (other_home, other)):
        (folder / "bot.json").write_text(json.dumps({"id": str(identity)}), encoding="utf-8")

    server = prepared_server()
    command = [server["command"], *server["args"][:-1]]
    agent = [*command, "--gemlatch-agent"]
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    private = local / "Orca" / "GemLatch" / "agents" / owner.hex

    def operator(*args, scope=bot_home, ok=True):
        result = subprocess.run([*agent, *args], capture_output=True, encoding="utf-8", cwd=scope,
                                env=env, timeout=20, creationflags=flags)
        assert (result.returncode == 0) == ok
        return result.stdout.strip()

    async def damage_display(state, *, missing):
        status = private / "lease-status.json"
        if missing:
            status.unlink()
        else:
            status.write_text("{", encoding="utf-8")
        unavailable = json.loads(await asyncio.to_thread(operator, "connection"))
        assert unavailable == {"state": "unavailable", "lease_id": state["lease_id"], "deadline": state["deadline"]}
        assert not await asyncio.to_thread(operator, "registration-url", ok=False)
        assert not listener_closed(state["local_port"])

    @asynccontextmanager
    async def lease(port, requests=REQUESTS):
        selection = [arg for request in requests for arg in ("--request-id", request)]
        proc = subprocess.Popen([*agent, "open", *selection, "--minutes", "2", "--loopback-port", str(port)],
                                cwd=bot_home, env=env, creationflags=flags,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            until = time.monotonic() + 12
            while True:
                assert proc.poll() is None and time.monotonic() < until
                state = json.loads(await asyncio.to_thread(operator, "connection"))
                if state["state"] == "ready":
                    break
                await asyncio.sleep(.15)
            assert state["boundary"]["tools"] == [NEXT, REPORT]
            url = await asyncio.to_thread(operator, "registration-url")
            yield url, state
        finally:
            if proc.poll() is None:
                assert json.loads(await asyncio.to_thread(operator, "close"))["stop_requested"]
                try:
                    await asyncio.to_thread(proc.wait, 8)
                except subprocess.TimeoutExpired:
                    proc.terminate()
                    proc.wait(5)
                    raise
            assert proc.returncode == 0
        state = json.loads(await asyncio.to_thread(operator, "connection"))
        assert state["state"] == "closed" and state["local_listener_closed"] and listener_closed(state["local_port"])
        await asyncio.to_thread(operator, "registration-url", ok=False)
        assert json.loads(await asyncio.to_thread(operator, "close")) == {"stop_requested": False}
        assert not (private / "stop").exists() and not list(private.glob("stop-*"))

    async with connect(server, cwd, env, root=bot_home) as client:
        created = []
        for request, marker, math in zip(REQUESTS, MARKERS, ("7 + 8", "4 × 7"), strict=True):
            payload = dict(request_id=request, prompt=f"Return this marker and the value of {math}: {marker}")
            first = await call(client, payload, tool=TOOL)
            assert first["status"] == "pending" and marker not in json.dumps(first)
            assert await call(client, payload, tool=TOOL) == first
            await call(client, dict(payload, prompt="Different sample"), "GEMLATCH_CONFLICT", tool=TOOL)
            created.append(first["task_id"])
            await call(client, {"request_id": request}, "GEMLATCH_NOT_FOUND")
        assert len(set(created)) == 2
    async with connect(server, cwd, env, root=other_home) as client:
        await call(client, {"request_id": REQUESTS[0]}, "GEMLATCH_NOT_FOUND", tool=TOOL)
    operator("open", "--request-id", REQUESTS[0], "--loopback-port", "0", scope=other_home, ok=False)
    operator("open", "--request-id", REQUESTS[0], "--request-id", REQUESTS[0], "--loopback-port", "0", ok=False)

    summaries = [f"{marker}\n{result}" for marker, result in zip(MARKERS, RESULTS, strict=True)]
    reports = [dict(task_id=task_id, status="completed", summary=summary)
               for task_id, summary in zip(created, summaries, strict=True)]
    async with lease(0) as (url, original):
        async with httpx.AsyncClient(trust_env=False, timeout=5) as http:
            base_url = f"http://127.0.0.1:{original['local_port']}"
            for path in ("/mcp", "/mcp/synthetic", "/local/tasks", "/local/workspace", "/health", "/json/version"):
                assert (await http.get(base_url + path)).status_code == 404
            assert (await http.post(url + "?other=1")).status_code == 404
        async with endpoint(url) as first, endpoint(url) as second:
            tools = (await first.list_tools()).tools
            assert [tool.name for tool in tools] == [NEXT, REPORT]
            assert all(tool.annotations.readOnlyHint is False for tool in tools)
            assert (await first.call_tool(NEXT, {"task_id": created[1]})).isError
            assert (await second.call_tool(REPORT, reports[0])).isError
            claimed, busy = sorted(
                (r.structuredContent for r in await asyncio.gather(first.call_tool(NEXT, {}), second.call_tool(NEXT, {}))),
                key=lambda item: item["state"], reverse=True)
            assert claimed["state"] == "claimed" and busy == {"state": "busy"}
            assert claimed["task_id"] == created[0] and claimed["request_id"] == REQUESTS[0]
            assert MARKERS[0] in claimed["prompt"] and MARKERS[1] not in claimed["prompt"]
            assert (await second.call_tool(REPORT, reports[1])).isError
        await damage_display(original, missing=True)

    operator("open", "--request-id", REQUESTS[1], "--loopback-port", "0", ok=False)
    async with lease(original["local_port"]) as (after, restarted):
        assert after == url and restarted["connection_hint"] == original["connection_hint"]
        assert restarted["lease_id"] != original["lease_id"]
        stale_close = await asyncio.to_thread(operator, "close", "--lease-id", original["lease_id"])
        assert json.loads(stale_close) == {"stop_requested": False}
        async with endpoint(after) as first, endpoint(after) as second:
            assert (await second.call_tool(NEXT, {})).structuredContent == {"state": "busy"}
            writes = await asyncio.gather(first.call_tool(REPORT, reports[0]), second.call_tool(REPORT, reports[0]))
            assert sorted(reply.structuredContent["state"] for reply in writes) == ["already_reported", "reported"]
            claim = (await first.call_tool(NEXT, {})).structuredContent
            assert claim["state"] == "claimed" and claim["task_id"] == created[1] and claim["request_id"] == REQUESTS[1]
            assert MARKERS[1] in claim["prompt"] and MARKERS[0] not in claim["prompt"]
            assert (await first.call_tool(REPORT, dict(reports[0], summary="benign conflict"))).isError
            assert (await first.call_tool(REPORT, dict(reports[1], task_id="task_20000101_000000_abcdef"))).isError
            assert (await first.call_tool(REPORT, dict(reports[1], summary="样" * 3000))).isError
            assert (await second.call_tool(REPORT, reports[1])).structuredContent["state"] == "reported"
            assert (await first.call_tool(REPORT, reports[1])).structuredContent["state"] == "already_reported"
            assert (await first.call_tool(NEXT, {})).structuredContent == {"state": "empty"}
        await damage_display(restarted, missing=False)

    for request in REQUESTS:
        operator("deliver", "--request-id", request, "--to-bot-home", str(other_home))
    async with connect(server, cwd, env, root=other_home) as client:
        for request, task_id, summary in zip(REQUESTS, created, summaries, strict=True):
            found = await call(client, {"request_id": request}, tool=TOOL)
            assert found["task_id"] == task_id and found["status"] == "completed"
            assert found["report"]["summary"] == summary and found["claimed_at"] and found["completed_at"]
            assert found == await call(client, {"request_id": request}, tool=TOOL)
            await call(client, {"request_id": request, "prompt": "Forbidden update"}, "GEMLATCH_READ_ONLY", tool=TOOL)
    operator("open", "--request-id", REQUESTS[0], "--loopback-port", "0", scope=other_home, ok=False)
    events = (private / "transport.jsonl").read_text(encoding="utf-8")
    native = [entry for line in events.splitlines() if (entry := json.loads(line)).get("layer") == "official_gemlatch"]
    assert [(e["tool"], e["task_id"]) for e in native] == [(NEXT, created[0]), (REPORT, created[0]),
                                                          (NEXT, created[1]), (REPORT, created[1])]
    secret = url.rsplit("/", 1)[1]
    assert all(mark not in events for mark in (*MARKERS, secret))
    assert secret.encode() not in (private / "agent-identity.dpapi").read_bytes()
    assert not (private / "lease.ready").exists() and not (private / "active-claim.json").exists()
    assert not list(base.rglob("native.json")) and not list(base.rglob("gemlatch-native-*"))
    print(json.dumps({"connection_hint": original["connection_hint"], "same_address_after_restart": True,
                      "sdk_tools": [NEXT, REPORT], "transport": "isolated loopback",
                      "request_receipts": [{"request_id": request,
                                            "task_hint": hashlib.sha256(task_id.encode()).hexdigest()[:12],
                                            "marker_and_result_match": True}
                                           for request, task_id in zip(REQUESTS, created, strict=True)],
                      "official_call_order": [e["tool"] for e in native],
                      "damaged_display_stops": 2, "prior_generation_stop_ignored": True,
                      "closed": True}, ensure_ascii=False))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    try:
        with tempfile.TemporaryDirectory(prefix="GemLatch Agent 离线 ") as scratch:
            asyncio.run(verify(Path(scratch)))
    except PluginNotPrepared as error:
        print(error, file=sys.stderr)
        sys.exit(1)
    except BaseException as error:
        def describe(exc):
            frames = traceback.extract_tb(exc.__traceback__)
            checks = [f"{Path(frame.filename).name}:{frame.lineno}" for frame in frames
                      if Path(frame.filename).name in {"verify_agent.py", "verify_offline.py"}]
            print(type(exc).__name__, *checks, file=sys.stderr)
            if isinstance(exc, BaseExceptionGroup):
                for child in exc.exceptions:
                    describe(child)
        describe(error)
        sys.exit(1)
