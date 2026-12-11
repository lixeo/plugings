"""One saved Orca Agent connection to explicitly released GemLatch samples."""
import argparse
import asyncio
import hashlib
import json
import logging
import re
import secrets
import socket
import sys
import time
from contextlib import contextmanager, nullcontext
from pathlib import Path
from uuid import UUID, uuid4

from filelock import FileLock, Timeout

from gemlatch_identity import AskError, bot_owner, worker_scope
from gemlatch_queue import (INSTALL, LOOP, deliver, directory, lease_connection, lease_control,
                            lease_snapshot, manage, native, owner_for, read, request_lease_stop,
                            sample_safe, start_lease, write)


ACTIVE = {"claimed", "running"}
RECEIPTS = INSTALL / "agent-receipts"
CLAIM = "get_pending_task"
NEXT = "claim_next_task"
REPORT = "report_task_done"


def _agent_tools():
    from mcp import types
    from gemlatch_mcp import public_tools
    return [
        types.Tool(name=NEXT, description="Claim the next released sample. If the queue is empty or busy, stop. "
                   "For a claimed sample, follow its prompt and report the outcome to the returned task ID "
                   "before claiming again.", inputSchema={"type": "object", "properties": {},
                                                            "additionalProperties": False},
                   annotations=types.ToolAnnotations(readOnlyHint=False, destructiveHint=False,
                                                     idempotentHint=False, openWorldHint=False)),
        public_tools()[1],
    ]


class Rejected(ValueError):
    """A message safe to return through the public MCP endpoint."""


class Agent:
    def __init__(self, owner):
        self.owner = owner
        self.work = INSTALL / "agents" / owner.hex
        self.current = self.work / "active-claim.json"

    @contextmanager
    def locked(self):
        self.work.mkdir(parents=True, exist_ok=True)
        with FileLock(str(self.work / "queue.lock"), timeout=16):
            yield

    def identity(self, *, create=True):
        from gemlatch_funnel import load_identity, save_identity
        path = self.work / "agent-identity.dpapi"
        if create:
            with self.locked():
                if not path.is_file():
                    save_identity(path, {"owner": self.owner.hex, "id": uuid4().hex,
                                         "secret": secrets.token_urlsafe(32)}, "GemLatch Orca Agent")
        data = load_identity(path)
        if not isinstance(data, dict) or data.get("owner") != self.owner.hex:
            raise Rejected("Invalid Orca Agent identity")
        identifier, secret = data.get("id"), data.get("secret")
        if (not isinstance(identifier, str) or not re.fullmatch("[0-9a-f]{32}", identifier)
                or not isinstance(secret, str) or not re.fullmatch("[A-Za-z0-9_-]{43}", secret)):
            raise Rejected("Invalid Orca Agent identity")
        return data

    def dispatch(self, request_id, prompt):
        delivery = directory(self.owner, request_id, RECEIPTS) / "delivery.json"
        with self.locked():
            if prompt is None and delivery.is_file():
                issuer = UUID(hex=read(delivery)["issuer"])
            else:
                issuer = self.owner
                row = manage(self.owner, request_id, prompt, base=RECEIPTS)
        if issuer != self.owner:
            return Agent(issuer).dispatch(request_id, None)
        return {key: row[key] for key in ("request_id", "task_id", "status", "claimed_at", "report", "completed_at")
                if key in row}

    def sample(self, request_id):
        work = directory(self.owner, request_id, RECEIPTS)
        receipt = work / "receipt.json"
        sample = work / "sample"
        if not receipt.is_file() or (work / "delivery.json").exists():
            raise Rejected("An explicitly selected sample is unavailable to this connection.")
        row = read(receipt)
        if row["request_id"] != request_id or row["sample"] != str(sample) or not row["task_id"]:
            raise Rejected("The sample receipt does not match its queue.")
        task, = sample_safe(sample, row["task_id"])
        if hashlib.sha256(task["prompt"].encode()).hexdigest() != row["digest"]:
            raise Rejected("The sample prompt does not match its receipt.")
        return task

    def active(self, connection_id):
        if not self.current.is_file():
            return None
        claim = read(self.current)
        if claim["connection_id"] != connection_id:
            raise Rejected("The outstanding claim belongs to a different connection.")
        task = self.sample(claim["request_id"])
        if task["task_id"] != claim["task_id"]:
            raise Rejected("The active claim does not match its queue.")
        if task["status"] == "pending" or task.get("report"):
            # Reconcile an interrupted native claim or a report committed before the listener exited.
            self.current.unlink()
            return None
        if task["status"] not in ACTIVE:
            raise Rejected("The active sample has an unexpected terminal state.")
        return claim

    def release(self, requests, connection_id):
        with self.locked():
            chosen = {request: self.sample(request)["task_id"] for request in requests}
            if len(chosen) != len(requests) or len(set(chosen.values())) != len(chosen):
                raise Rejected("Select distinct sample requests.")
            active = self.active(connection_id)
            if active and chosen.get(active["request_id"]) != active["task_id"]:
                raise Rejected("Include the connection's outstanding sample in this lease.")
            return chosen

    @contextmanager
    def official(self, request_id):
        work = directory(self.owner, request_id, RECEIPTS)
        with native(work / "sample", work) as (port, key):
            yield f"http://{LOOP}:{port}/mcp/{key.read_text('utf-8').strip()}"

    def execute(self, released, name, arguments, app):
        with self.locked():
            if app.lease_ended():
                raise Rejected("This lease has ended.")
            if name == NEXT:
                if self.active(app.connection_id):
                    return {"state": "busy"}
                for request_id, task_id in released.items():
                    task = self.sample(request_id)
                    if task["task_id"] != task_id:
                        raise Rejected("The selected sample no longer matches this lease.")
                    if task["status"] == "pending" and not task.get("report"):
                        claim = {"request_id": request_id, "task_id": task_id}
                        write(self.current, {**claim, "connection_id": app.connection_id})
                        self.forward(app, request_id, NEXT, CLAIM, {"task_id": task_id})
                        claimed = self.sample(request_id)
                        if claimed["status"] not in ACTIVE or claimed.get("report"):
                            raise Rejected("GemLatch did not record the claim.")
                        return {"state": "claimed", **claim, "prompt": claimed["prompt"]}
                return {"state": "empty"}

            task_id = arguments["task_id"]
            request_id = next((request for request, assigned in released.items() if assigned == task_id), None)
            if request_id is None:
                raise Rejected("The report must match a sample claimed by this connection.")
            task = self.sample(request_id)
            if task["task_id"] != task_id:
                raise Rejected("The selected sample no longer matches this lease.")
            summary, status = arguments["summary"], arguments["status"]
            if len(summary.encode()) > 8192:
                raise Rejected("Keep the complete report within 8192 UTF-8 bytes.")
            report = task.get("report")
            if report:
                if report["summary"] == summary and report["status"] == status:
                    return {"state": "already_reported", "task_id": task_id}
                raise Rejected("This task already has a different report.")
            claim = self.active(app.connection_id)
            if not claim or claim["task_id"] != task_id or claim["request_id"] != request_id:
                raise Rejected("The report must match a sample claimed by this connection.")
            self.forward(app, request_id, REPORT, REPORT, arguments)
            saved = self.sample(request_id).get("report")
            if not saved or saved["summary"] != summary or saved["status"] != status:
                raise Rejected("GemLatch did not record the report.")
            self.current.unlink()
            return {"state": "reported", "task_id": task_id}

    def forward(self, app, request_id, tool, native_tool, arguments):
        from gemlatch_mcp import upstream
        with self.official(request_id) as url:
            if app.lease_ended():
                raise Rejected("This lease has ended.")
            result = asyncio.run(upstream(url, native_tool, arguments))
        app.log({"layer": "official_gemlatch", "tool": tool, "upstream_tool": native_tool,
                 "request_id": request_id, "task_id": arguments["task_id"], "sdk_result_error": result.isError})
        if result.isError:
            raise Rejected("The official GemLatch queue rejected this operation.")


def create_agent_app(agent, released, identity, host, deadline):
    from mcp import types
    from mcp.server import Server
    from gemlatch_mcp import Gateway, check_upstream

    class AgentApp(Gateway):
        def __init__(self):
            self.agent = agent
            self.released = released
            self.connection_id = identity["id"]
            server = Server("Orca Agent", version="1", instructions=
                            "This connection handles explicitly released Orca samples. "
                            "Claim a sample, report it to the returned task ID, then repeat until the queue is empty.")
            super().__init__(agent.work, server, secret=identity["secret"],
                             public_host=host, funnel=host is not None, expires_at=deadline)

        async def check_upstream(self):
            def check():
                with self.agent.locked(), self.agent.official(next(iter(self.released))) as url:
                    asyncio.run(check_upstream(url))

            await asyncio.to_thread(check)

        async def list_tools(self):
            return _agent_tools()

        async def call_tool(self, name, arguments):
            try:
                if name not in (NEXT, REPORT):
                    raise Rejected("This tool is unavailable.")
                data = await asyncio.to_thread(self.agent.execute, self.released, name, arguments, self)
            except Rejected:
                raise
            except Exception:
                raise Rejected("Orca could not complete the queue operation.") from None
            return types.CallToolResult(structuredContent=data, content=[
                types.TextContent(type="text", text=json.dumps(data, ensure_ascii=False))])

    return AgentApp()


def connection(work):
    return lease_connection(work, agent=True)


def registration_url(agent):
    from gemlatch_funnel import load_identity, valid_funnel_identity
    if not agent.work.is_dir():
        raise Rejected("The connection is not ready.")
    try:
        with lease_control(agent.work):
            state, _ = lease_snapshot(agent.work, agent=True)
            if state["state"] != "ready":
                raise Rejected("The connection is not ready.")
            identity = agent.identity(create=False)
            if identity["id"][:12] != state["connection_hint"]:
                raise Rejected("The saved address does not match this connection.")
            if state["provider"] == "loopback":
                base = f"http://{LOOP}:{state['local_port']}"
            else:
                funnel = load_identity(agent.work / "funnel-identity.dpapi")
                if (not valid_funnel_identity(funnel) or funnel.get("connection_id") != identity["id"]
                        or funnel["secret"] != identity["secret"]
                        or state.get("public_port", funnel["port"]) != funnel["port"]):
                    raise Rejected("The saved address does not match this connection.")
                host, port = funnel["host"], funnel["port"]
                base = "https://" + (host if port == 443 else f"{host}:{port}")
            if state["deadline"] <= time.time():
                raise Rejected("The connection is not ready.")
            return base + "/mcp/" + identity["secret"]
    except Rejected:
        raise
    except (OSError, ValueError, Timeout):
        raise Rejected("The local connection status or saved identity is invalid or incomplete.") from None


def run(agent, requests, minutes, local_port):
    from gemlatch_funnel import Funnel
    from gemlatch_lease import closed_boundary, lifetime
    logging.disable(logging.CRITICAL)  # Transport diagnostics can contain the private URL.
    identity = agent.identity()
    work = agent.work
    deadline = time.time() + minutes * 60
    record = {"state": "starting", "connection_hint": identity["id"][:12], "deadline": deadline,
              "provider": "loopback" if local_port is not None else "tailscale-funnel", "samples": len(requests)}
    with start_lease(work, record):
        funnel = former_url = port = None
        try:
            released = agent.release(requests, identity["id"])
            with socket.socket() as sock:
                sock.bind((LOOP, local_port or 0))
                port = sock.getsockname()[1]
                if local_port is None:
                    funnel = Funnel(work, identity["id"], agent_secret=identity["secret"])
                with funnel.open(port) if funnel else nullcontext((None, None)) as (host, proc):
                    app = create_agent_app(agent, released, identity, host, deadline)
                    if host:
                        former_url = "https://" + host + app.path
                    asyncio.run(lifetime(work, record, sock, host, proc, app, funnel, agent=True))
        except Rejected:
            raise
        except Exception as error:
            record["failure_type"] = type(error).__name__
            raise Rejected("The Orca Agent lease could not be completed. Check its local status.") from None
        finally:
            try:
                if port:
                    with socket.socket() as probe:
                        probe.settimeout(1)
                        record["local_listener_closed"] = probe.connect_ex((LOOP, port)) != 0
                if funnel:
                    record["funnel_mapping_removed"] = funnel.mapping_removed
                    if former_url and funnel.peer:
                        record.update(asyncio.run(closed_boundary(former_url, funnel)))
            finally:
                with lease_control(work):
                    record["state"] = "closed"
                    write(work / "lease-status.json", record)
    return record


def main(argv, scopes):
    parser = argparse.ArgumentParser(prog="gemlatch_orca.py --gemlatch-agent")
    parser.add_argument("action", choices=("open", "connection", "registration-url", "close", "deliver"))
    parser.add_argument("--request-id", action="append", default=[])
    parser.add_argument("--minutes", type=int, default=12, choices=range(1, 21), metavar="1..20")
    parser.add_argument("--loopback-port", type=int, choices=range(65536), metavar="0..65535",
                        help="Use only a loopback HTTP listener. Never open a Funnel in this mode.")
    parser.add_argument("--worker-dispatch", metavar="CTX")
    parser.add_argument("--to-bot-home", type=Path)
    parser.add_argument("--lease-id", help="Close only the lease with this ID.")
    args = parser.parse_args(argv)
    if args.lease_id is not None and args.action != "close":
        parser.error("--lease-id is only for close")
    try:
        scope = worker_scope(scopes, args.worker_dispatch) if args.worker_dispatch else None
        owner = owner_for(scopes, bot_owner(Path.cwd()), scope)
        agent = Agent(owner)
        if args.action == "open":
            if not 1 <= len(args.request_id) <= 2:
                parser.error("open requires one or two explicitly selected sample request IDs")
            result = run(agent, args.request_id, args.minutes, args.loopback_port)
        elif args.action == "connection":
            result = connection(agent.work)
        elif args.action == "registration-url":
            # This opt-in local command is the only plaintext URL output. Pass it privately to the browser.
            print(registration_url(agent))
            return 0
        elif args.action == "deliver":
            recipient = bot_owner(args.to_bot_home.resolve()) if args.to_bot_home else None
            if not recipient or len(args.request_id) != 1:
                parser.error("deliver requires one request ID and an existing --to-bot-home")
            with agent.locked():
                result = deliver(owner, args.request_id[0], recipient, base=RECEIPTS)
        else:
            agent.work.mkdir(parents=True, exist_ok=True)
            try:
                result = request_lease_stop(agent.work, expected_lease_id=args.lease_id)
            except ValueError as error:
                raise Rejected(str(error)) from None
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except (AskError, Rejected) as error:
        print(str(error), file=sys.stderr)
        return 1
    except Exception:
        print("The local Orca Agent command could not complete.", file=sys.stderr)
        return 1
