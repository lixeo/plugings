import asyncio
import json
import re
import socket
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import httpx
from filelock import FileLock
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from gemini_web import AskError
from gemlatch_lease import ACCEPT, public_boundary, serving
from gemlatch_mcp import CLAIM, REPORT, SampleApp
from gemlatch_binding import operate
from gemlatch_queue import BINARY, LOOP, deliver, directory, manage, native, read, sample_safe, write
from test_gemlatch_binding import Fixture, prepare, ready


@unittest.skipUnless(BINARY.is_file(), "requires pinned official GemLatch v0.5.1")
class GemLatchTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.owner = uuid4()
        self.name = "synthetic-sample"
        self.prompt = "Return a synthetic receipt without editing any files."

    def queue(self, prompt=None):
        return manage(self.owner, self.name, prompt, base=self.base)

    def test_queue_repeat_recovery_bot_scope(self):
        with ThreadPoolExecutor(2) as callers:
            results = list(callers.map(self.queue, [self.prompt, self.prompt]))
        self.assertEqual(results[0], results[1])
        self.assertEqual(self.queue(), results[0])
        work = directory(self.owner, self.name, self.base)
        row = read(work / "receipt.json")
        self.assertEqual(len(sample_safe(Path(row["sample"]))), 1)
        with self.assertRaises(AskError):
            manage(uuid4(), self.name, base=self.base)
        second_owner = uuid4()
        independent = manage(second_owner, self.name, self.prompt, base=self.base)
        self.assertNotEqual(independent["task_id"], results[0]["task_id"])
        self.assertEqual(manage(second_owner, self.name, base=self.base), independent)
        with self.assertRaises(AskError):
            self.queue("changed content")
        row["task_id"] = None
        write(work / "receipt.json", row)
        self.assertEqual(self.queue(), results[0])
        (Path(row["sample"]) / ".mcp-trash" / "tasks.json").unlink()
        row["task_id"] = None
        write(work / "receipt.json", row)
        self.assertEqual(self.queue(self.prompt)["status"], "queue_unknown")
        self.assertFalse(sample_safe(Path(row["sample"])))

    def test_another_owner_cannot_adopt_a_managed_sample(self):
        result = self.queue(self.prompt)
        sample = directory(self.owner, self.name, self.base) / "sample"
        with self.assertRaises(AskError):
            manage(uuid4(), result["task_id"], adopt=sample, base=self.base)
        self.assertEqual(self.queue(), result)

    def test_delivered_lookup_is_readonly_and_does_not_create_a_queue(self):
        original = self.queue(self.prompt)
        recipient = uuid4()
        self.assertEqual(deliver(self.owner, self.name, recipient, base=self.base)["task_id"], original["task_id"])
        self.assertEqual(manage(recipient, self.name, base=self.base), original)
        with self.assertRaises(AskError):
            manage(recipient, self.name, self.prompt, base=self.base)
        self.assertFalse((directory(recipient, self.name, self.base) / "sample").exists())

    def test_scoped_mcp_real_official_queue(self):
        marker = "QUEUE_ONLY_" + uuid4().hex
        receipt = self.queue("Copy this synthetic queue marker into the task report. " + marker)
        self.assertNotIn(marker, json.dumps(receipt))
        work = directory(self.owner, self.name, self.base)
        sample = Path(read(work / "receipt.json")["sample"])
        (sample / "outside.txt").touch()
        with self.assertRaises(ValueError):
            sample_safe(sample, receipt["task_id"])
        (sample / "outside.txt").unlink()
        with native(sample, work) as (port, key), socket.socket() as sock:
            upstream = f"http://{LOOP}:{port}/mcp/" + key.read_text("utf8").strip()
            app = SampleApp(work, upstream)
            sock.bind((LOOP, 0))
            asyncio.run(self.roundtrip(app, sock, receipt["task_id"], work))
        final = self.queue()
        self.assertEqual(final["report"]["summary"], "offline client only\n    " + marker)
        self.assertEqual(final["status"], "completed")
        self.assertFalse(final["should_wait"])
        self.assertEqual(self.queue(), final)
        logs = [json.loads(line) for line in app.events.read_text().splitlines()]
        self.assertTrue(any(row.get("rpc") == "tools/list" and row["asgi_body_complete"] for row in logs))
        self.assertFalse(any(app.path in json.dumps(row) or app.operator in json.dumps(row) for row in logs))
        self.assertEqual([r["tool"] for r in logs if r.get("layer") == "official_gemlatch"], [CLAIM, REPORT])

    def test_web_complete_without_official_calls_keeps_queue_unclaimed(self):
        marker = "QUEUE_ONLY_" + uuid4().hex
        created = self.queue("Only the queue knows this marker " + marker)
        work = directory(self.owner, self.name, self.base)
        fixture = Fixture()
        ready(work, fixture.source)
        with FileLock(str(work / "public.lock")):
            prepare(work, fixture)
            self.assertNotIn(marker, fixture.caption)
            operate(work, "send-once", read_window=fixture.window)
        row = read(work/"receipt.json")
        row.update(google_submission="confirmed", google_url="https://gemini.google.com/app/fixture",
                   google_page_status="complete")
        write(work/"receipt.json", row)
        snapshot = self.queue()
        self.assertEqual(self.queue(), snapshot)
        self.assertEqual((snapshot["task_id"], snapshot["status"], snapshot["claimed_at"], snapshot["report"]),
                         (created["task_id"], "pending", None, None))
        self.assertEqual((snapshot["workflow_status"], snapshot["should_wait"], fixture.sent),
                         ("completed_unreported", False, 1))
        self.assertFalse((work/"claimed").exists())

    async def roundtrip(self, app, sock, tid, work):
        base = f"http://{LOOP}:{sock.getsockname()[1]}"
        async with serving(app, sock), httpx.AsyncClient(trust_env=False, timeout=5) as http:
            for path in ("/mcp", "/local/workspace", "/health", "/json/version"):
                self.assertEqual((await http.get(base + path)).status_code, 404)
            url = base + app.path
            app.public_host = "synthetic.example"
            self.assertEqual((await http.head(url)).status_code, 404)
            self.assertEqual((await http.head(url, headers={"X-Forwarded-Proto": "https",
                             "Forwarded": 'for=127.0.0.1;proto="https"'})).status_code, 405)
            real_client = httpx.AsyncClient
            def loopback_proxy(**kwargs):
                kwargs["headers"].update({"X-Forwarded-Proto": "https", "Forwarded": 'proto="https"'})
                return real_client(trust_env=False, **kwargs)
            with patch("gemlatch_lease.httpx.AsyncClient", side_effect=loopback_proxy):
                boundary = await public_boundary(base, app)
            self.assertEqual(boundary["tools"], [CLAIM, REPORT])
            app.public_host = None
            self.assertEqual((await http.head(url)).status_code, 405)
            self.assertEqual((await http.get(url)).status_code, 405)
            headers = {"Accept": ACCEPT}
            for rid in ("07", 7):
                msg = {"jsonrpc": "2.0", "method": "initialize", "id": rid, "params": {
                    "protocolVersion": "2025-11-25", "clientInfo": {"name": "fixture", "version": "1"}, "capabilities": {}}}
                resp = await http.post(url, json=msg, headers=headers)
                self.assertEqual(resp.json()["id"], rid)
                self.assertEqual(resp.json()["result"]["protocolVersion"], "2025-11-25")
            msg = {"jsonrpc": "2.0", "method": "notifications/initialized"}
            notice = await http.post(url, json=msg, headers=headers)
            self.assertEqual((notice.status_code, notice.content), (202, b""))
            async with streamable_http_client(url, http_client=http) as (r, w, _):
                async with ClientSession(r, w) as client:
                    await client.initialize()
                    self.assertEqual([t.name for t in (await client.list_tools()).tools], [CLAIM, REPORT])
                    self.assertTrue((await client.call_tool(CLAIM, {"task_id": tid})).isError)
                    fixture = Fixture()
                    ready(work, fixture.source)
                    write(work / "lease.ready", {"deadline": time.time()-1, "url": fixture.source})
                    with self.assertRaises(ValueError):
                        operate(work, "reserve", 11, read_window=fixture.window)
                    ready(work, fixture.source)
                    with self.assertRaises(ValueError):
                        operate(work, "reserve", 11, read_window=fixture.window)
                    with FileLock(str(work / "public.lock")):
                        prepare(work, fixture)
                        operate(work, "send-once", read_window=fixture.window)
                        with self.assertRaises(ValueError):
                            operate(work, "send-once", read_window=fixture.window)
                    self.assertTrue((await client.call_tool(CLAIM, {"task_id": "another"})).isError)
                    self.assertTrue((await client.call_tool("read_file", {"path": "unused"})).isError)
                    self.assertTrue((await client.call_tool(REPORT, {"task_id": tid, "status": "completed",
                                                                     "summary": "unclaimed"})).isError)
                    taken = await client.call_tool(CLAIM, {"task_id": tid})
                    self.assertFalse(taken.isError)
                    marker = re.search(r"QUEUE_ONLY_[0-9a-f]{32}", taken.content[0].text).group()
                    self.assertNotIn(marker, fixture.caption)
                    report = {"task_id": tid, "status": "completed", "summary": "offline client only\n    " + marker}
                    self.assertFalse((await client.call_tool(REPORT, report)).isError)
                    self.assertFalse((await client.call_tool(REPORT, report)).isError)
                    self.assertTrue((await client.call_tool(REPORT, {**report, "summary": "conflicting"})).isError)
