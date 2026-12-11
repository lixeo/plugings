import asyncio
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

from gemlatch_funnel import RelayTransport, mapped, occupied, stable_config
from gemlatch_mcp import SampleApp


class FunnelTests(unittest.TestCase):
    def test_funnel_capability_head_is_readonly_and_preserves_streamable_get(self):
        with tempfile.TemporaryDirectory() as raw:
            work = Path(raw)
            receipt = work / "receipt.json"
            receipt.write_text('{"task_id": "synthetic", "google_submission": "not_sent"}')
            before = receipt.read_bytes()
            host = "synthetic.example.ts.net"
            app = SampleApp(work, "http://unused", public_host=host, funnel_secret="synthetic-capability")
            async def check():
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                             base_url="https://" + host) as client:
                    secure = {"X-Forwarded-Proto": "https"}
                    for agent in ("ordinary-client", "independent-client"):
                        valid = await client.head(app.path, headers={**secure, "User-Agent": agent})
                        self.assertEqual((valid.status_code, valid.content), (200, b""))
                        self.assertEqual(valid.headers["Content-Length"], "0")
                        self.assertEqual(valid.headers["Cache-Control"], "no-store")
                        self.assertEqual(set(valid.headers["Allow"].split(", ")), {"HEAD", "POST"})
                    for path in ("/mcp", "/mcp/wrong", app.path + "?key=other", app.path + "/",
                                 "/local/tasks", "/local/workspace", "/health", "/json/version"):
                        self.assertEqual((await client.head(path, headers=secure)).status_code, 404)
                    for headers in ({}, {**secure, "Host": "another.example"}):
                        self.assertEqual((await client.head(app.path, headers=headers)).status_code, 404)
                    for accept in ("text/event-stream", "*/*"):
                        stream = await client.get(app.path, headers={**secure, "Accept": accept})
                        self.assertEqual((stream.status_code, stream.content), (405, b""))
                    app.expires_at = time.time() - 1
                    self.assertEqual((await client.head(app.path, headers=secure)).status_code, 404)
            asyncio.run(check())
            self.assertEqual(receipt.read_bytes(), before)
            self.assertFalse((work / "claimed").exists())
            events = [json.loads(line) for line in app.events.read_text().splitlines()]
            self.assertTrue(all(row.get("rpc") is None and row.get("layer") is None for row in events))

    def test_foreground_mapping_has_exact_origin_port_and_single_sample_target(self):
        host, target = "fixture.example.ts.net", "http://127.0.0.1:12345"
        conf = {"TCP": {"443": {"HTTPS": True}}, "AllowFunnel": {host + ":443": True},
                "Web": {host + ":443": {"Handlers": {"/": {"Proxy": target}}}}}
        tree = {"Foreground": {"local-session": conf}}
        self.assertTrue(occupied(tree, 443))
        self.assertFalse(occupied(tree, 8443))
        self.assertTrue(mapped(tree, host, 443, target))
        self.assertFalse(mapped(tree, host, 443, "http://127.0.0.1:56789"))
        conf["Web"][host + ":443"]["Handlers"]["/another"] = {"Proxy": target}
        self.assertFalse(mapped(tree, host, 443, target))

    @unittest.skipUnless(os.name == "nt", "Windows DPAPI")
    def test_saved_address_is_private_and_bound_to_the_sample_device_and_port(self):
        with tempfile.TemporaryDirectory() as raw:
            work = Path(raw)
            host, grant = "fixture.example.ts.net", {443, 8443}
            original = stable_config(work, "task-a", host, grant, {"TCP": {"443": {}}})
            self.assertEqual(original["port"], 8443)
            private = (work / "funnel-identity.dpapi").read_bytes()
            self.assertNotIn(original["secret"].encode(), private)
            self.assertNotIn(host.encode(), private)
            self.assertEqual(stable_config(work, "task-a", host, grant, {}), original)
            for task, device, ports, existing in [
                ("task-b", host, grant, {}), ("task-a", "changed.example.ts.net", grant, {}),
                ("task-a", host, {443}, {}), ("task-a", host, grant, {"TCP": {"8443": {}}}),
            ]:
                with self.assertRaises(RuntimeError):
                    stable_config(work, task, device, ports, existing)
            self.assertEqual((work / "funnel-identity.dpapi").read_bytes(), private)

    @unittest.skipUnless(os.name == "nt", "Windows DPAPI")
    def test_agent_address_survives_leases_and_rejects_a_different_connection(self):
        with tempfile.TemporaryDirectory() as raw:
            work = Path(raw)
            host, grant = "fixture.example.ts.net", {443, 8443}
            secret = "a" * 43
            original = stable_config(work, "agent-one", host, grant, {"TCP": {"443": {}}}, agent_secret=secret)
            self.assertEqual(original["port"], 8443)
            self.assertEqual(original["secret"], secret)
            self.assertEqual(stable_config(work, "agent-one", host, grant, {}, agent_secret=secret), original)
            for identity, credential in (("agent-two", secret), ("agent-one", "b" * 43)):
                with self.assertRaises(RuntimeError):
                    stable_config(work, identity, host, grant, {}, agent_secret=credential)
            sealed = (work / "funnel-identity.dpapi").read_bytes()
            self.assertNotIn(secret.encode(), sealed)
            self.assertNotIn(host.encode(), sealed)

    def test_public_pin_preserves_host_sni_and_rejects_private_peer_or_wrong_origin(self):
        host = "fixture.example.ts.net"
        for peer in ["127.0.0.1", "100.64.1.2", "::1", "224.0.0.1"]:
            with self.assertRaises(ValueError):
                RelayTransport(host, 8443, peer)
        seen = []
        def receive(req):
            seen.append((req.url.host, req.url.port, req.headers["Host"], req.extensions["sni_hostname"]))
            return httpx.Response(200)
        async def check():
            with patch("gemlatch_funnel.httpx.AsyncHTTPTransport", return_value=httpx.MockTransport(receive)):
                async with httpx.AsyncClient(transport=RelayTransport(host, 8443, "1.1.1.1")) as client:
                    await client.get("https://" + host + ":8443/sample")
                    for bad in ["http://" + host + ":8443/sample", "https://" + host, "https://another.example:8443"]:
                        with self.assertRaises(RuntimeError):
                            await client.get(bad)
        asyncio.run(check())
        self.assertEqual(seen, [("1.1.1.1", 8443, host + ":8443", host)])

    def test_funnel_requires_expected_host_and_https_then_expires(self):
        with tempfile.TemporaryDirectory() as raw:
            work = Path(raw)
            (work / "receipt.json").write_text(json.dumps({"task_id": "sample"}))
            host = "fixture.example.ts.net"
            app = SampleApp(work, "http://unused", public_host=host, funnel_secret="synthetic",
                            expires_at=time.time()+60)
            async def check():
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                             base_url="https://" + host) as client:
                    valid = {"X-Forwarded-Proto": "https"}
                    self.assertEqual((await client.get(app.path)).status_code, 404)
                    self.assertEqual((await client.get(app.path, headers={**valid, "Host": "wrong.example"})).status_code, 404)
                    self.assertEqual((await client.get(app.path, headers=valid)).status_code, 405)
                    await client.get("/mcp", headers={**valid, "X-Operator-Diagnostic": "wrong"})
                    self.assertIsNone(app.last_public_probe)
                    await client.get("/mcp", headers={**valid, "X-Operator-Diagnostic": app.operator})
                    self.assertEqual(app.last_public_probe, app.operator)
                    app.expires_at = time.time() - 1
                    self.assertEqual((await client.get(app.path, headers=valid)).status_code, 404)
            asyncio.run(check())
