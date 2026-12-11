"""Explicit, time-limited public access to one text-only GemLatch queue."""
import asyncio
import base64
import hashlib
import json
import logging
import re
import shutil
import socket
import subprocess
import tempfile
import time
from contextlib import ExitStack, asynccontextmanager, contextmanager
from pathlib import Path

import httpx
import uvicorn
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from gemlatch_mcp import SampleApp
from gemlatch_queue import (LOOP, lease_control, lease_stop_file, native, owned_child, read, sample_safe,
                            start_lease, terminate_process, write)


SSH_FP = "pG6qrBxubYfWa1Zadu/V0NUgjEDiBds/7e2xzte/QNM"
HIDDEN = getattr(subprocess, "CREATE_NO_WINDOW", 0)
ACCEPT = "application/json, text/event-stream"


def require_command(name):
    resolved = shutil.which(name)
    if not resolved:
        raise RuntimeError(f"未找到必需的外部命令：{name}，请确认已安装并加入 PATH。")
    return resolved


@contextmanager
def tunnel(run, port):
    keyscan = require_command("ssh-keyscan")
    keygen = require_command("ssh-keygen")
    ssh_exe = require_command("ssh")
    scan = subprocess.run([keyscan, "-T", "6", "-t", "ed25519", "localhost.run"],
                          capture_output=True, timeout=12, creationflags=HIDDEN)
    for line in scan.stdout.splitlines():
        parts = line.split()
        if len(parts) == 3 and parts[:2] == [b"localhost.run", b"ssh-ed25519"]:
            fingerprint = base64.b64encode(hashlib.sha256(base64.b64decode(parts[2])).digest()).decode().rstrip("=")
            if fingerprint == SSH_FP:
                break
    else:
        raise RuntimeError("SSH host key did not match the published localhost.run ED25519 fingerprint")
    hosts, identity = run / "known_hosts", run / "identity"
    hosts.write_bytes(line + b"\n")
    subprocess.run([keygen, "-q", "-t", "ed25519", "-N", "", "-f", str(identity)],
                   check=True, capture_output=True, timeout=8, creationflags=HIDDEN)
    args = [ssh_exe, "-T", "-F", "none", "-i", str(identity), "-o", "IdentitiesOnly=yes",
            "-o", "IdentityAgent=none", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes",
            "-o", "HostKeyAlgorithms=ssh-ed25519", "-o", f"UserKnownHostsFile={hosts}",
            "-o", "GlobalKnownHostsFile=none", "-o", "ExitOnForwardFailure=yes", "-o", "ConnectTimeout=8",
            "-o", "ServerAliveInterval=12", "-o", "ServerAliveCountMax=2",
            "-R", f"80:{LOOP}:{port}", "nokey@localhost.run", "--", "--inject-http-proxy-headers"]
    # Only the allocation message is used. Welcome/admin URLs must never be treated as the public endpoint.
    output = run / "provider.txt"
    with output.open("wb") as out, ExitStack() as children:
        proc = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT, creationflags=HIDDEN)
        children.enter_context(owned_child(proc))
        try:
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline and proc.poll() is None:
                lines = re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", output.read_text("utf-8", errors="replace"))
                host = re.search(r"(?im)^\s*([a-z0-9.-]+) tunneled with tls termination,?\s+https://\1(?:[/\s]|$)", lines)
                if host:
                    yield host[1].lower(), proc
                    return
                time.sleep(.2)
            lines = output.read_text("utf-8", errors="replace").lower()
            hints = [word for word in ("permission denied", "host key verification failed", "timed out",
                     "remote port forwarding failed", "tunneled", "no more sessions", "connection refused",
                     "bad configuration option", "could not resolve hostname") if word in lines]
            raise RuntimeError("No verified HTTPS allocation; ssh=" + str(proc.poll()) + " hints=" + ",".join(hints))
        finally:
            terminate_process(proc, timeout=5)


@asynccontextmanager
async def serving(app, sock):
    await app.check_upstream()
    config = uvicorn.Config(app, interface="asgi3", lifespan="off", access_log=False, log_config=None,
                            proxy_headers=False, timeout_graceful_shutdown=2, ws="none", server_header=False)
    server = uvicorn.Server(config)
    async with app.manager.run():
        task = asyncio.create_task(server.serve(sockets=[sock]))
        try:
            for _ in range(100):
                if server.started:
                    break
                if task.done():
                    await task
                    raise RuntimeError("Local MCP listener exited")
                await asyncio.sleep(.04)
            else:
                raise RuntimeError("Local MCP listener did not start")
            yield
        finally:
            server.should_exit = True
            await task


async def public_boundary(base, app, funnel=None):
    result = {}
    headers = {"X-Operator-Diagnostic": app.operator, "Accept": ACCEPT}
    options = {"transport": funnel.transport(), "trust_env": False} if funnel else {}
    async with httpx.AsyncClient(timeout=12, headers=headers, follow_redirects=False, **options) as client:
        for label, path in (("no_key", "/mcp"), ("management", "/local/tasks"), ("workspace", "/local/workspace"),
                            ("health", "/health"), ("debug", "/json/version")):
            res = await client.get(base + path)
            result[label] = res.status_code
            if res.status_code != 404:
                raise RuntimeError("Public scope preflight failed")
        # Refuse to send the capability until this no-secret HTTPS probe is observed at our own listener.
        active = [json.loads(s) for s in app.events.read_text().splitlines()[-8:]] if app.events.is_file() else []
        if not any(e.get("lease_id") == app.lease_id and e.get("operator_probe")
                   and e.get("forwarded_proto_https")
                   and (e.get("public_host_matches") if funnel else e.get("forwarded_https")) for e in active):
            raise RuntimeError("Public HTTPS proof missing at the sample listener")
        if funnel:
            url = base + app.path
            head = await client.head(url)
            stream = await client.get(url, headers={"Accept": "text/event-stream"})
            if (head.status_code != 200 or head.content or head.headers.get("Content-Length") != "0"
                    or head.headers.get("Cache-Control") != "no-store" or stream.status_code != 405):
                raise RuntimeError("Public sample availability or optional stream check failed")
            result.update(head_status=head.status_code, head_bytes=len(head.content), stream_get_status=stream.status_code)
        result.update(await discover_tools(client, base, app))
        if funnel:
            result.update(public_relay_verified=True, tls_hostname_verified=True)
    return result


async def discover_tools(client, base, app):
    async with streamable_http_client(base + app.path, http_client=client) as (r, w, _):
        async with ClientSession(r, w) as session:
            init = await session.initialize()
            names = sorted(t.name for t in (await session.list_tools()).tools)
            if init.protocolVersion != "2025-11-25" or names != sorted(t.name for t in await app.list_tools()):
                raise RuntimeError("MCP tool discovery failed")
            return {"protocol": init.protocolVersion, "tools": names}


async def lifetime(work, record, sock, host, proc, app, funnel=None, *, agent=False):
    deadline = record["deadline"]
    app.lease_id = record["lease_id"]
    stop = lease_stop_file(work, app.lease_id)
    port = sock.getsockname()[1]
    base = "https://" + host if host else f"http://{LOOP}:{port}"
    private, status = work / "lease.ready", work / "lease-status.json"
    async with serving(app, sock):
        if funnel:
            await asyncio.wait_for(funnel.find_relay(app, deadline, stop), max(0, deadline-time.time()))
        async with asyncio.timeout(max(0, min(65, deadline-time.time()))):
            if host:
                checks = await public_boundary(base, app, funnel)
            else:
                async with httpx.AsyncClient(timeout=8, trust_env=False) as client:
                    checks = await discover_tools(client, base, app)
        with lease_control(work):
            if stop.exists():
                return
            if deadline <= time.time() or (proc and proc.poll() is not None):
                raise RuntimeError("The temporary lease ended during discovery")
            record.update(state="ready", boundary=checks,
                          provider="tailscale-funnel" if funnel else "ssh" if host else "loopback")
            if agent:
                if funnel:
                    record["public_port"] = funnel.port
                else:
                    record["local_port"] = port
            else:
                write(private, {"url": base + app.path, "deadline": deadline, "lease_id": app.lease_id})
            write(status, record)
        try:
            while time.time() < deadline and (not proc or proc.poll() is None) and not stop.exists():
                await asyncio.sleep(.5)
        finally:
            with lease_control(work):
                record["state"] = "closing"
                write(status, record)
                private.unlink(missing_ok=True)


async def closed_boundary(url, funnel):
    """Probe through the same public relay and TLS origin used for successful discovery."""
    options = {"transport": funnel.transport(), "trust_env": False} if funnel else {}
    try:
        async with httpx.AsyncClient(timeout=10, follow_redirects=False, **options) as client:
            reply = await client.post(url, json={"jsonrpc": "2.0", "method": "tools/list", "id": 1},
                                      headers={"Accept": ACCEPT})
            facts = {"former_public_status": reply.status_code}
            if reply.is_success:
                try:
                    facts["former_public_tools_available"] = "tools" in reply.json().get("result", {})
                except (ValueError, TypeError, AttributeError):
                    facts["former_public_tools_available"] = None
            else:
                facts["former_public_tools_available"] = False
            return facts
    except httpx.TransportError:
        return {"former_public_response": "connection_unavailable", "former_public_tools_available": False}


def run(work, minutes, provider=None):
    # Network libraries may include capability URLs in diagnostics. Only the typed receipts go to disk.
    logging.disable(logging.CRITICAL)
    row = read(work / "receipt.json")
    sample = Path(row["sample"])
    sample_safe(sample, row["task_id"])
    if provider is None:
        provider = "funnel" if (work / "funnel-identity.dpapi").is_file() else "ssh"
    if provider not in ("funnel", "ssh"):
        raise ValueError("Unknown public tunnel provider")
    deadline = time.time() + minutes * 60
    record = {"state": "starting", "provider": provider, "deadline": deadline}
    with start_lease(work, record):
        former_url = funnel = None
        ports = []
        try:
            with tempfile.TemporaryDirectory(prefix="gemlatch-lease-", dir=work) as raw:
                with native(sample, work) as (native_port, key), socket.socket() as sock:
                    sock.bind((LOOP, 0))
                    front = sock.getsockname()[1]
                    ports = [front, native_port]
                    if provider == "funnel":
                        from gemlatch_funnel import Funnel
                        funnel = Funnel(work, row["task_id"])
                    endpoint = funnel.open(front) if funnel else tunnel(Path(raw), front)
                    with endpoint as (host, proc):
                        native_url = f"http://{LOOP}:{native_port}/mcp/" + key.read_text("utf8").strip()
                        app = SampleApp(work, native_url, public_host=host,
                                        funnel_secret=funnel.secret if funnel else None, expires_at=deadline)
                        former_url = "https://" + host + app.path
                        asyncio.run(lifetime(work, record, sock, host, proc, app, funnel))
        except Exception as error:
            record["failure_type"] = type(error).__name__
            if type(error) is RuntimeError and "://" not in str(error):
                record["failure"] = str(error)
            raise
        finally:
            try:
                closed = []
                for port in ports:
                    with socket.socket() as probe:
                        probe.settimeout(1)
                        closed.append(probe.connect_ex((LOOP, port)) != 0)
                record["local_listeners_closed"] = closed
                if funnel:
                    record["funnel_mapping_removed"] = funnel.mapping_removed
                if former_url and (not funnel or funnel.peer):
                    record.update(asyncio.run(closed_boundary(former_url, funnel)))
            finally:
                with lease_control(work):
                    record["state"] = "closed"
                    (work / "lease.ready").unlink(missing_ok=True)
                    write(work / "lease-status.json", record)
    return record
