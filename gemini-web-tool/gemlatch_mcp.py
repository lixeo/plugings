"""A two-tool MCP application backed by one official GemLatch queue."""
import asyncio
import hashlib
import hmac
import json
import secrets
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx
from mcp import ClientSession, types
from mcp.client.streamable_http import streamable_http_client
from mcp.server import Server
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.server.transport_security import TransportSecuritySettings
from starlette.responses import Response

from gemlatch_queue import lease_stop_file, read, sample_safe


CLAIM = "get_pending_task"
NEXT = "claim_next_task"
REPORT = "report_task_done"
METHODS = {"initialize", "notifications/initialized", "tools/list", "tools/call", "ping"}
ID_FIELD = {"type": "string", "description": "The assigned GemLatch task ID from the user's request."}


def public_tools():
    def tool(name, description, fields, readonly):
        return types.Tool(name=name, description=description,
                          inputSchema={"type": "object", "properties": fields, "required": list(fields),
                                       "additionalProperties": False},
                          annotations=types.ToolAnnotations(readOnlyHint=readonly, destructiveHint=False,
                                                            idempotentHint=True, openWorldHint=False))
    return [
        tool(CLAIM, "Retrieve the assigned sample task and its requirements by GemLatch ID.", {"task_id": ID_FIELD}, True),
        tool(REPORT, "Return the outcome and complete requested deliverable to the same GemLatch task.",
             {"task_id": ID_FIELD, "status": {"type": "string", "enum": ["completed", "failed", "needs_input"]},
              "summary": {"type": "string", "minLength": 1, "maxLength": 8192}}, False),
    ]


async def upstream(url, name=None, arguments=None):
    async with httpx.AsyncClient(trust_env=False, timeout=8) as http:
        async with streamable_http_client(url, http_client=http) as (reader, writer, _):
            async with ClientSession(reader, writer) as client:
                await client.initialize()
                return await (client.call_tool(name, arguments) if name else client.list_tools())


class Gateway:
    def __init__(self, work, server, *, secret, public_host=None, funnel=False, expires_at=None):
        self.work = work
        self.path = "/mcp/" + secret
        self.funnel = funnel
        self.last_public_probe = None
        self.expires_at = expires_at
        self.operator = secrets.token_urlsafe(24)
        self.lease_id = secrets.token_hex(6)
        self.public_host = public_host
        self.log_lock = threading.Lock()
        self.events = work / "transport.jsonl"
        self.server = server
        self.server.list_tools()(self.list_tools)
        self.server.call_tool()(self.call_tool)
        hosts = ["127.0.0.1:*", "localhost:*"] + ([public_host] if public_host else [])
        self.manager = StreamableHTTPSessionManager(self.server, stateless=True, json_response=True,
            max_request_body_size=98304, security_settings=TransportSecuritySettings(
                allowed_hosts=hosts, allowed_origins=["https://gemini.google.com"]))

    def lease_ended(self):
        return ((self.expires_at is not None and time.time() >= self.expires_at)
                or lease_stop_file(self.work, self.lease_id).exists())

    def log(self, row):
        row["lease_id"] = self.lease_id
        row["utc"] = datetime.now(timezone.utc).isoformat()
        with self.log_lock, self.events.open("a", encoding="utf8") as out:
            out.write(json.dumps(row, ensure_ascii=True) + "\n")

    async def alog(self, row):
        await asyncio.to_thread(self.log, row)

    async def __call__(self, scope, receive, send):
        header_lists = {}
        for k, v in scope["headers"]:
            header_lists.setdefault(k.lower(), []).append(v.decode("latin1"))

        def joined_header(name, sep=", "):
            values = header_lists.get(name)
            return sep.join(values) if values else ""

        def last_header(name):
            return joined_header(name).split(",")[-1].strip().lower()

        diag_values = header_lists.get(b"x-operator-diagnostic", [])
        operator = (len(diag_values) == 1
                    and hmac.compare_digest(diag_values[0].encode(), self.operator.encode()))
        proto = last_header(b"x-forwarded-proto")
        parts = [part.partition("=") for part in last_header(b"forwarded").split(";")]
        forwarded = [v.strip().strip('"') for k, sep, v in parts if sep and k.strip() == "proto"]
        host_values = header_lists.get(b"host", [])
        host_matches = (len(host_values) == 1 and self.public_host is not None
                        and host_values[0].strip().lower() == self.public_host)
        scheme_ok = not self.public_host or (proto == "https" and
                    (host_matches if self.funnel else forwarded == ["https"]))
        correct_path = hmac.compare_digest(scope.get("raw_path", b""), self.path.encode())
        if self.funnel and operator and scheme_ok and scope["method"] == "GET" and scope["path"] == "/mcp":
            self.last_public_probe = self.operator
        route = "mcp" if correct_path else "metadata" if scope["path"].startswith("/.well-known/") else "other"
        row = {"http": scope["method"], "route": route, "operator_probe": operator,
               "forwarded_https": forwarded == ["https"], "forwarded_proto_https": proto == "https",
               "public_host_matches": host_matches,
               "provider_proto": proto if proto in ("http","https") else "other" if proto else "absent",
               "provider_forwarded": forwarded if all(x in ("http","https") for x in forwarded) else ["other"],
               "google_user_agent_hint": "google" in joined_header(b"user-agent", " ").lower(),
               "rpc": None, "status": None, "asgi_body_complete": False, "response_bytes": 0}
        if scope["method"] == "HEAD":
            accepted = {part.split(";", 1)[0].strip().lower()
                        for part in joined_header(b"accept").split(",")}
            row["accept_known_types"] = sorted(accepted & {"*/*", "text/event-stream", "application/json", "text/html"})
            row["gateway_http_version"] = scope.get("http_version")
        body = bytearray()
        reply = bytearray()
        async def observed_receive():
            message = await receive()
            if message["type"] == "http.request" and len(body) < 98304:
                body.extend(message.get("body", b"")[:98304-len(body)])
                if not message.get("more_body"):
                    try:
                        data = json.loads(body)
                        method = data.get("method")
                        row["rpc"] = method if isinstance(method, str) and method in METHODS else "other"
                        if method == "tools/call":
                            name = (data.get("params") or {}).get("name")
                            row["tool"] = name if name in (CLAIM, NEXT, REPORT) else "other"
                        if "id" in data:
                            row["exchange"] = hmac.new(self.operator.encode(), json.dumps(data["id"]).encode(),
                                                       hashlib.sha256).hexdigest()[:12]
                    except (ValueError, AttributeError, TypeError):
                        pass
            return message
        async def observed_send(message):
            await send(message)
            if message["type"] == "http.response.start":
                row["status"] = message["status"]
            if message["type"] == "http.response.body":
                chunk = message.get("body", b"")
                row["response_bytes"] += len(chunk)
                reply.extend(chunk[:max(0, 16384-len(reply))])
                if not message.get("more_body"):
                    row["asgi_body_complete"] = True
        try:
            if not correct_path or not scheme_ok or scope.get("query_string") or self.lease_ended():
                await Response(status_code=404)(scope, observed_receive, observed_send)
            elif self.funnel and scope["method"] == "HEAD":
                await Response(status_code=200, headers={"Cache-Control": "no-store", "Allow": "HEAD, POST"})(
                    scope, observed_receive, observed_send)
            elif scope["method"] != "POST":
                allow = "HEAD, POST" if self.funnel else "POST"
                await Response(status_code=405, headers={"Allow": allow})(scope, observed_receive, observed_send)
            else:
                await self.manager.handle_request(scope, observed_receive, observed_send)
        finally:
            try:
                envelope = json.loads(reply)
                if "error" in envelope:
                    row["rpc_error"] = envelope["error"]["code"]
                if row["rpc"] == "initialize":
                    row["protocol"] = envelope["result"]["protocolVersion"]
                if row["rpc"] == "tools/list" and "result" in envelope:
                    row["tool_count"] = len(envelope["result"]["tools"])
            except (ValueError, TypeError, KeyError):
                pass
            await self.alog(row)


async def check_upstream(url):
    listed = {t.name: t for t in (await upstream(url)).tools}
    for tool in public_tools():
        actual = listed[tool.name].inputSchema["properties"]
        if not tool.inputSchema["properties"].keys() <= actual.keys():
            raise RuntimeError("Official GemLatch schema does not match this release")


class SampleApp(Gateway):
    def __init__(self, work, real_url, *, public_host=None, funnel_secret=None, expires_at=None):
        self.receipt = read(work / "receipt.json")
        self.real_url = real_url
        self.lock = asyncio.Lock()
        server = Server("GemLatch", version="0.5.1", instructions=
            "Read the single assigned GemLatch sample task by ID. Return the requested deliverable in its report summary.")
        super().__init__(work, server, secret=funnel_secret or secrets.token_urlsafe(32),
                         public_host=public_host, funnel=funnel_secret is not None, expires_at=expires_at)

    async def check_upstream(self):
        await check_upstream(self.real_url)

    async def list_tools(self):
        return public_tools()

    async def call_tool(self, name, arguments):
        task_id = self.receipt["task_id"]
        if name not in (CLAIM, REPORT) or arguments.get("task_id") != task_id:
            raise ValueError("The requested operation is outside this task")
        async with self.lock:
            if self.lease_ended():
                raise ValueError("This lease has ended.")
            row = read(self.work / "receipt.json")
            if row["google_submission"] not in ("unknown", "confirmed"):
                raise ValueError("The owner has not released this task for execution")
            task = sample_safe(Path(row["sample"]), task_id)[0]
            if name == REPORT:
                if not (self.work / "claimed").exists():
                    raise ValueError("Retrieve the assigned task before reporting")
                if len(arguments["summary"].encode("utf-8")) > 8192:
                    raise ValueError("Keep the complete report within 8192 UTF-8 bytes")
                if task.get("report"):
                    previous = task["report"]
                    if previous.get("summary") == arguments["summary"] and previous.get("status") == arguments["status"]:
                        return [types.TextContent(type="text", text="This exact report is already recorded.")]
                    raise ValueError("This task already has a different report")
            result = await upstream(self.real_url, name, arguments)
            await self.alog({"layer": "official_gemlatch", "tool": name, "task_id": task_id, "sdk_result_error": result.isError})
            if name == CLAIM and not result.isError:
                (self.work / "claimed").touch()
            return result
