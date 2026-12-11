"""Offline regression tests for P0/P1/P2 security, stability, isolation, and performance hardening."""
import asyncio
import errno
import importlib.util
import io
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import asynccontextmanager, redirect_stdout
from pathlib import Path
from unittest.mock import MagicMock, patch
from uuid import uuid4

from filelock import FileLock

from gemini_web import AskError, GeminiWeb, VERSION, powershell_string
import gemlatch_cli
from gemlatch_funnel import require_tailscale
from gemlatch_lease import lifetime, require_command
from gemlatch_mcp import SampleApp
from gemlatch_queue import (LOOP, active_lease, atomic_replace, lease_stop_file, native, read, read_json_safe,
                            request_lease_stop, start_lease, terminate_process, write)
import verify as verify_mod


ROOT = Path(__file__).resolve().parents[1]


def _load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _load_agent():
    plugin = ROOT / "orca-plugin" / "plugin"
    sys.path.insert(0, str(plugin))
    try:
        return _load_module("gemlatch_agent_hardening", plugin / "gemlatch_agent.py")
    finally:
        sys.path.remove(str(plugin))


class HardeningTests(unittest.TestCase):
    def test_powershell_single_quote_escaping_ascii_and_unicode(self):
        identity = _load_module("gemlatch_identity_test", ROOT / "orca-plugin" / "plugin" / "gemlatch_identity.py")
        sample = "C:\\Users\\O'Brien\\\u2018dir\u2019\\\u201atest\u201b"
        expected = "'C:\\Users\\O''Brien\\\u2018\u2018dir\u2019\u2019\\\u201a\u201atest\u201b\u201b'"
        self.assertEqual(powershell_string(sample), expected)
        self.assertEqual(identity.powershell_string(sample), expected)

    def test_version_unified_across_server_and_plugin(self):
        manifest = json.loads((ROOT / "orca-plugin" / "plugin" / "orca-plugin.json").read_text(encoding="utf-8"))
        identity = _load_module("gemlatch_identity_ver", ROOT / "orca-plugin" / "plugin" / "gemlatch_identity.py")
        self.assertEqual(VERSION, manifest["version"])
        self.assertEqual(identity.VERSION, manifest["version"])

    def test_duplicate_host_and_multivalue_forwarded_headers(self):
        with tempfile.TemporaryDirectory() as raw:
            work = Path(raw)
            (work / "receipt.json").write_text(json.dumps({"task_id": "sample"}), encoding="utf-8")
            host = "synthetic.example.ts.net"
            app = SampleApp(work, "http://unused", public_host=host, funnel_secret="synthetic-cap")

            async def call_asgi(raw_headers):
                status_box = {}
                scope = {
                    "type": "http",
                    "asgi": {"version": "3.0"},
                    "http_version": "1.1",
                    "method": "HEAD",
                    "scheme": "http",
                    "path": app.path,
                    "raw_path": app.path.encode(),
                    "query_string": b"",
                    "headers": raw_headers,
                }

                async def receive():
                    return {"type": "http.request", "body": b"", "more_body": False}

                async def send(msg):
                    if msg["type"] == "http.response.start":
                        status_box["status"] = msg["status"]

                await app(scope, receive, send)
                return status_box["status"]

            # Valid single Host + multi-header X-Forwarded-Proto ending in https -> 200
            ok_status = asyncio.run(call_asgi([
                (b"host", host.encode()),
                (b"x-forwarded-proto", b"http"),
                (b"x-forwarded-proto", b"https"),
            ]))
            self.assertEqual(ok_status, 200)

            # Duplicate Host headers must be rejected (404)
            dup_host_status = asyncio.run(call_asgi([
                (b"host", b"evil.example"),
                (b"host", host.encode()),
                (b"x-forwarded-proto", b"https"),
            ]))
            self.assertEqual(dup_host_status, 404)

            # Multi-header X-Forwarded-Proto ending in http must be rejected (404)
            downgrade_status = asyncio.run(call_asgi([
                (b"host", host.encode()),
                (b"x-forwarded-proto", b"https"),
                (b"x-forwarded-proto", b"http"),
            ]))
            self.assertEqual(downgrade_status, 404)

            lines = app.events.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(lines), 3)

    def test_missing_external_commands_raise_clear_chinese_error(self):
        with patch("gemlatch_lease.shutil.which", return_value=None):
            with self.assertRaisesRegex(RuntimeError, "未找到必需的外部命令：ssh-keyscan"):
                require_command("ssh-keyscan")
        with patch("gemlatch_funnel.shutil.which", return_value=None):
            with self.assertRaisesRegex(RuntimeError, "未找到必需的外部命令：tailscale"):
                require_tailscale()

    def test_read_json_safe_handles_missing_corrupt_and_non_dict(self):
        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw)
            self.assertEqual(read_json_safe(base / "missing.json", {"state": "closed"}), {"state": "closed"})
            corrupt = base / "corrupt.json"
            corrupt.write_text("{not valid json", encoding="utf-8")
            self.assertEqual(read_json_safe(corrupt, {"state": "closed"}), {"state": "closed"})
            array_file = base / "array.json"
            array_file.write_text("[1, 2, 3]", encoding="utf-8")
            self.assertEqual(read_json_safe(array_file, {"state": "closed"}), {"state": "closed"})
            valid = base / "ok.json"
            valid.write_text('{"state": "ready"}', encoding="utf-8")
            self.assertEqual(read_json_safe(valid, {"state": "closed"}), {"state": "ready"})

    def test_terminate_process_falls_back_to_kill_on_timeout(self):
        proc = MagicMock()
        proc.poll.return_value = None
        proc.wait.side_effect = [subprocess.TimeoutExpired("fake", 1), 0]
        terminate_process(proc, timeout=1)
        proc.terminate.assert_called_once()
        proc.kill.assert_called_once()
        self.assertEqual(proc.wait.call_count, 2)

    def test_atomic_write_retries_permission_error_and_cleans_temp(self):
        with tempfile.TemporaryDirectory() as raw:
            target = Path(raw) / "state.json"
            real_replace = os.replace
            attempts = {"n": 0}

            def flaky_replace(src, dst):
                attempts["n"] += 1
                if attempts["n"] < 3:
                    raise PermissionError("transient lock")
                return real_replace(src, dst)

            with patch("gemlatch_queue.os.replace", side_effect=flaky_replace):
                write(target, {"ok": True})
            self.assertEqual(attempts["n"], 3)
            self.assertEqual(json.loads(target.read_text(encoding="utf-8")), {"ok": True})
            # Ensure no leftover temp files remain
            self.assertEqual(list(Path(raw).iterdir()), [target])

            with patch("gemlatch_queue.os.replace", side_effect=PermissionError("permanent")):
                with self.assertRaises(PermissionError):
                    write(target, {"ok": False})
            self.assertEqual(list(Path(raw).iterdir()), [target])

    def test_atomic_write_retries_ebusy_and_fails_fast_on_permanent_oserror(self):
        with tempfile.TemporaryDirectory() as raw:
            target = Path(raw) / "ebusy.json"
            real_replace = os.replace
            attempts = {"n": 0}

            def ebusy_twice(src, dst):
                attempts["n"] += 1
                if attempts["n"] <= 2:
                    raise OSError(errno.EBUSY, "busy")
                return real_replace(src, dst)

            with patch("gemlatch_queue.os.replace", side_effect=ebusy_twice), patch("gemlatch_queue.time.sleep"):
                write(target, {"ebusy_recovered": True})
            self.assertEqual(attempts["n"], 3)
            self.assertEqual(json.loads(target.read_text(encoding="utf-8")), {"ebusy_recovered": True})
            self.assertEqual(list(Path(raw).iterdir()), [target])

            perm_attempts = {"n": 0}

            def permanent_enoent(src, dst):
                perm_attempts["n"] += 1
                raise OSError(errno.ENOENT, "no such file")

            with patch("gemlatch_queue.os.replace", side_effect=permanent_enoent), patch("gemlatch_queue.time.sleep"):
                with self.assertRaises(OSError):
                    write(target, {"ebusy_recovered": False})
            self.assertEqual(perm_attempts["n"], 1)
            self.assertEqual(list(Path(raw).iterdir()), [target])

    def test_malformed_native_state_never_raises_type_error(self):
        with tempfile.TemporaryDirectory() as raw:
            work = Path(raw)
            sample = work / "sample"
            sample.mkdir()

            for payload in ({}, {"port": True, "keyfile": 123}, {"port": "8080", "keyfile": ""}):
                (work / "native.json").write_text(json.dumps(payload), encoding="utf-8")
                with FileLock(str(work / "native.lock"), timeout=0):
                    with patch("gemlatch_queue.validate_binary"), patch("gemlatch_queue.time.sleep"):
                        with self.assertRaises(AskError) as ctx:
                            with native(sample, work):
                                pass
                        self.assertEqual(ctx.exception.code, "GEMLATCH_BUSY")

    def test_legacy_lease_requires_matching_finite_snapshots(self):
        with tempfile.TemporaryDirectory() as raw:
            work = Path(raw)
            status, private = work / "lease-status.json", work / "lease.ready"
            deadline = time.time() + 120
            valid = {"state": "ready", "provider": "ssh", "deadline": deadline, "lease_id": "123456abcdef"}
            old_private = {"deadline": deadline, "url": "https://fixture.invalid/mcp/" + "a" * 43}
            write(status, {**valid, "url": old_private["url"], "private_form_file": "stale"})
            write(private, old_private)
            self.assertEqual(gemlatch_cli.connection_state(work)["state"], "closed")
            with FileLock(str(work / "public.lock"), timeout=0):
                self.assertEqual(active_lease(work), (valid["lease_id"], old_private["url"]))
                ready = gemlatch_cli.connection_state(work)
                self.assertEqual(ready["private_form_file"], str(private))
                self.assertNotIn("url", ready)
                for damaged in ([], {}, {"state": []}, {**valid, "state": "unknown"},
                                {key: value for key, value in valid.items() if key != "deadline"},
                                {**valid, "deadline": 10 ** 500}, {**valid, "deadline": True}):
                    write(status, damaged)
                    self.assertEqual(gemlatch_cli.connection_state(work), {"state": "unavailable"})
                    with self.assertRaises(ValueError):
                        active_lease(work)
                status.write_text(json.dumps(valid).replace(str(deadline), "1e999"), encoding="utf8")
                self.assertEqual(gemlatch_cli.connection_state(work), {"state": "unavailable"})
                write(status, valid)
                for damaged in ([], {}, {**old_private, "url": {}}, {**old_private, "url": "https:///mcp/"},
                                {**old_private, "deadline": deadline + 1}, {**old_private, "deadline": float("nan")},
                                {**old_private, "lease_id": "ffffffffffff"}):
                    write(private, damaged)
                    self.assertEqual(gemlatch_cli.connection_state(work), {"state": "unavailable"})
                    with self.assertRaises(ValueError):
                        active_lease(work)
                private.unlink()
                self.assertEqual(request_lease_stop(work), {"stop_requested": True})
                self.assertEqual(gemlatch_cli.connection_state(work)["state"], "closing")
                (work / "stop").unlink()
                write(status, {**valid, "deadline": time.time() - 1})
                self.assertEqual(gemlatch_cli.connection_state(work)["state"], "expired")
            self.assertEqual(request_lease_stop(work), {"stop_requested": False})
            self.assertFalse((work / "stop").exists())

    def test_agent_registration_validates_status_and_protected_address(self):
        agent_mod = _load_agent()
        owner = uuid4()
        identity = {"owner": owner.hex, "id": "a" * 32, "secret": "b" * 43}
        with tempfile.TemporaryDirectory() as raw, patch.object(agent_mod, "INSTALL", Path(raw)):
            agent = agent_mod.Agent(owner)
            agent.work.mkdir(parents=True)
            status = agent.work / "lease-status.json"
            valid = {"state": "ready", "provider": "loopback", "deadline": time.time() + 120,
                     "local_port": 32768, "lease_id": "123456abcdef", "connection_hint": identity["id"][:12], "samples": 1}
            with FileLock(str(agent.work / "public.lock"), timeout=0):
                with patch("gemlatch_funnel.load_identity", return_value=identity):
                    write(status, valid)
                    self.assertEqual(agent_mod.registration_url(agent), f"http://{LOOP}:32768/mcp/{identity['secret']}")
                for damaged in ([], {}, {"state": {"ready": True}}, {**valid, "state": "unknown"},
                                {key: value for key, value in valid.items() if key != "deadline"},
                                {**valid, "deadline": "later"}, {**valid, "deadline": float("inf")},
                                {**valid, "provider": []}, {**valid, "provider": {}}, {**valid, "provider": 1},
                                {**valid, "local_port": False}, {**valid, "local_port": 65536},
                                {**valid, "samples": 0}):
                    write(status, damaged)
                    self.assertEqual(agent_mod.connection(agent.work), {"state": "unavailable"})
                    with self.assertRaises(agent_mod.Rejected):
                        agent_mod.registration_url(agent)

                funnel = {"host": "fixture.example.ts.net", "port": 8443, "connection_id": identity["id"],
                          "secret": identity["secret"]}
                public = {key: value for key, value in valid.items() if key != "local_port"}
                public.update(provider="tailscale-funnel", public_port=8443)
                write(status, public)
                for damaged in ([], {}, {**funnel, "host": []}, {**funnel, "port": {}},
                                {**funnel, "port": 443}, {**funnel, "connection_id": None}):
                    with patch("gemlatch_funnel.load_identity", side_effect=[identity, damaged]):
                        with self.assertRaises(agent_mod.Rejected):
                            agent_mod.registration_url(agent)
                with patch("gemlatch_funnel.load_identity", side_effect=[identity, funnel]):
                    self.assertEqual(agent_mod.registration_url(agent),
                                     f"https://{funnel['host']}:8443/mcp/{identity['secret']}")
                del public["public_port"]
                write(status, public)
                with patch("gemlatch_funnel.load_identity", side_effect=[identity, funnel]):
                    self.assertIn(":8443/mcp/", agent_mod.registration_url(agent))
                with patch("gemlatch_funnel.load_identity", return_value={**identity, "secret": []}):
                    with self.assertRaises(agent_mod.Rejected):
                        agent_mod.registration_url(agent)

    def test_ready_publication_uses_the_running_lease_after_snapshot_damage(self):
        agent_mod = _load_agent()
        owner = uuid4()
        with tempfile.TemporaryDirectory() as raw, patch.object(agent_mod, "INSTALL", Path(raw)):
            agent = agent_mod.Agent(owner)
            agent.work.mkdir(parents=True)
            status = agent.work / "lease-status.json"
            app = MagicMock(lease_id="123456abcdef", path="/mcp/" + "a" * 43)
            for damaged in ([], {"deadline": "later", "local_port": 65536, "provider": []}):
                deadline = time.time() + 120
                record = {"state": "starting", "deadline": deadline, "provider": "loopback",
                          "connection_hint": "a" * 12, "samples": 1}

                @asynccontextmanager
                async def serving(*_):
                    write(status, damaged)
                    yield

                async def stop_after_ready(_):
                    ready = agent_mod.connection(agent.work)
                    self.assertEqual(ready["state"], "ready")
                    self.assertEqual(ready["deadline"], deadline)
                    self.assertEqual(ready["provider"], "loopback")
                    self.assertEqual(ready["local_port"], sock.getsockname()[1])
                    self.assertEqual(ready["lease_id"], record["lease_id"])
                    with patch.object(agent_mod, "owner_for", return_value=owner), redirect_stdout(io.StringIO()) as out:
                        self.assertEqual(agent_mod.main(["close"], MagicMock()), 0)
                    self.assertEqual(json.loads(out.getvalue()), {"stop_requested": True})
                    self.assertTrue(lease_stop_file(agent.work, record["lease_id"]).is_file())
                    self.assertEqual(agent_mod.connection(agent.work)["state"], "closing")

                with start_lease(agent.work, record), socket.socket() as sock:
                    sock.bind((LOOP, 0))
                    with patch("gemlatch_lease.serving", serving), patch("gemlatch_lease.discover_tools", return_value={}), \
                            patch("gemlatch_lease.asyncio.sleep", side_effect=stop_after_ready):
                        asyncio.run(lifetime(agent.work, record, sock, None, None, app, agent=True))
                    self.assertEqual(read(status)["state"], "closing")
                self.assertEqual(agent_mod.connection(agent.work)["state"], "closed")

    def test_lease_stop_and_display_are_scoped_to_the_current_generation(self):
        with tempfile.TemporaryDirectory() as raw:
            work = Path(raw)
            deadline = time.time() + 60
            starting = {"state": "starting", "deadline": deadline, "provider": "ssh"}
            first = dict(starting)
            with start_lease(work, first):
                previous = first["lease_id"]
                old_stop = lease_stop_file(work, previous)
                self.assertEqual(request_lease_stop(work), {"stop_requested": True})
                original_timestamp = old_stop.stat().st_mtime_ns
                self.assertEqual(request_lease_stop(work, expected_lease_id=previous), {"stop_requested": True})
                self.assertEqual(old_stop.stat().st_mtime_ns, original_timestamp)
            self.assertEqual(request_lease_stop(work, expected_lease_id=previous), {"stop_requested": False})
            self.assertFalse(old_stop.exists())
            self.assertFalse((work / "lease-owner.json").exists())

            second = dict(starting)
            with start_lease(work, second):
                current = second["lease_id"]
                self.assertNotEqual(current, previous)
                old_stop.touch()
                (work / "stop").touch()
                self.assertEqual(gemlatch_cli.connection_state(work)["state"], "starting")
                self.assertEqual(request_lease_stop(work, expected_lease_id=previous), {"stop_requested": False})
                self.assertFalse(lease_stop_file(work, current).exists())
                write(work / "lease.ready", {"deadline": deadline, "lease_id": previous,
                                             "url": "https://fixture.invalid/mcp/" + "a" * 43})
                write(work / "lease-status.json", {**first, "state": "ready"})
                self.assertEqual(gemlatch_cli.connection_state(work),
                                 {"state": "unavailable", "lease_id": current, "deadline": deadline})
                (work / "lease-status.json").unlink()
                self.assertEqual(request_lease_stop(work, expected_lease_id=current), {"stop_requested": True})
                self.assertTrue(lease_stop_file(work, current).exists())
                self.assertEqual(gemlatch_cli.connection_state(work)["state"], "closing")
            self.assertEqual(gemlatch_cli.connection_state(work), {"state": "closed"})
            self.assertFalse(lease_stop_file(work, current).exists())

            with start_lease(work, {**starting, "deadline": time.time() - 1}):
                self.assertEqual(gemlatch_cli.connection_state(work)["state"], "expired")
                self.assertEqual(request_lease_stop(work), {"stop_requested": False})

    def test_sqlite_enables_wal_and_busy_timeout(self):
        with tempfile.TemporaryDirectory() as raw:
            svc = GeminiWeb(directory=Path(raw))
            with svc.database() as db:
                mode = db.execute("PRAGMA journal_mode").fetchone()[0]
                timeout = db.execute("PRAGMA busy_timeout").fetchone()[0]
            self.assertEqual(mode.lower(), "wal")
            self.assertEqual(timeout, 5000)

    def test_verify_resolve_bot_home_requires_explicit_path(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(SystemExit):
                verify_mod.resolve_bot_home(None)

    def test_verify_validates_bot_home_before_reading_config_or_spawning_stdio(self):
        with patch.dict(os.environ, {}, clear=True), \
                patch.object(verify_mod, "registered_command", side_effect=AssertionError("must not read config")) as rc, \
                patch.object(verify_mod, "stdio_client", side_effect=AssertionError("must not open stdio")) as sc:
            for mode, turn in (("registered", None), ("desktop-registered", 2)):
                with self.assertRaises(SystemExit):
                    asyncio.run(verify_mod.verify(mode, turn=turn))
            rc.assert_not_called()
            sc.assert_not_called()

    def test_build_release_adapted_modules_validate_without_string_patching(self):
        builder = _load_module("build_release_test", ROOT / "orca-plugin" / "build_release.py")
        for filename in builder.MODULES:
            data = builder.adapted_module(filename)
            self.assertGreater(len(data), 0)

    def test_cli_modules_lazy_import_heavy_dependencies(self):
        check_code = (
            "import sys, gemini_cli, server; "
            "assert 'mcp' not in sys.modules, 'mcp imported eagerly'; "
            "assert 'uvicorn' not in sys.modules, 'uvicorn imported eagerly'; "
            "assert 'httpx' not in sys.modules, 'httpx imported eagerly'; "
            "assert 'starlette' not in sys.modules, 'starlette imported eagerly'; "
            "assert 'native_task' not in sys.modules, 'native_task imported eagerly'"
        )
        subprocess.run([sys.executable, "-c", check_code], cwd=ROOT, check=True, timeout=15)

    def test_cli_help_paths_lazy_import_heavy_dependencies(self):
        heavy = ("mcp", "httpx", "uvicorn", "starlette", "native_task")
        for argv in (["--help"], ["--gemlatch-task", "--help"], ["--gemlatch-admin", "--help"]):
            probe = (
                "import sys, gemini_cli\n"
                f"sys.argv = ['gemini-web', *{argv!r}]\n"
                "try:\n"
                "    gemini_cli.main()\n"
                "except SystemExit as e:\n"
                "    assert e.code == 0, f'unexpected exit {e.code}'\n"
                f"loaded = [m for m in {heavy!r} if m in sys.modules]\n"
                "assert not loaded, f'heavy modules loaded on --help: {loaded}'\n"
            )
            subprocess.run(
                [sys.executable, "-c", probe],
                cwd=ROOT, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15,
            )


if __name__ == "__main__":
    unittest.main()
