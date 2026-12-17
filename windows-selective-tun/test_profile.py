"""Portable policy tests. Set MIHOMO_BIN on Windows to run the three-exit traffic test."""
import contextlib
import http.server
import json
import os
import re
import shutil
import socket
import socketserver
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path

from build import HOST_SCHEMA_VERSION, compile_settings

ROOT = Path(__file__).resolve().parent
EXAMPLE_ENV = {"LOCALAPPDATA": r"C:\Users\Example\AppData\Local",
               "ProgramFiles(x86)": r"C:\Program Files (x86)", "USERPROFILE": r"C:\Users\Example"}


def settings():
    return json.loads((ROOT / "settings.example.json").read_text(encoding="utf-8"))


class PolicyTest(unittest.TestCase):
    def test_checked_in_example_matches_generator(self):
        profile, _ = compile_settings(settings(), EXAMPLE_ENV)
        text = (ROOT / "mihomo.example.yaml").read_text(encoding="utf-8")
        self.assertEqual(json.loads(text.split("\n", 1)[1]), profile)
        self.assertEqual(profile["rules"][-1], "MATCH,DIRECT")
        self.assertNotIn("direct-nameserver", profile["dns"])
        self.assertTrue(all(x.endswith("#Protected") for x in profile["dns"]["nameserver"]))
        self.assertFalse(profile["tun"]["enable"])
        independent = next(p for p in profile["proxies"] if p["name"] == "Account")
        self.assertEqual(independent["type"], "http")

    def test_optional_second_exit_and_tailnet(self):
        cfg = settings()
        cfg["accountPort"] = None
        cfg["applications"] = [x for x in cfg["applications"] if x["role"] in ("browser", "primary")]
        cfg["tailnetSuffix"] = "example.ts.net"
        profile, host = compile_settings(cfg, EXAMPLE_ENV)
        self.assertEqual([p["name"] for p in profile["proxies"]], ["Protected"])
        self.assertFalse(any(",Account" in x for x in profile["rules"]))
        self.assertEqual(profile["dns"]["nameserver-policy"]["+.example.ts.net"], "udp://100.100.100.100:53#DIRECT")
        self.assertEqual(len(host["programs"]), len(cfg["applications"]))

    def test_bad_configuration(self):
        cases = [{"mixedPort": 18080}, {"accountProxyType": "direct"}, {"accountPort": None},
                 {"protectedDns": ["http://192.0.2.1/dns-query"]}, {"protectedDns": ["https://1.1.1.1:70000/dns-query"]},
                 {"protectedDns": ["https://1.1.1.1:0/dns-query"]},
                 {"wifiDns": {"servers": ["9.9.9.9"], "template": "https://dns.quad9.net:abc/dns-query"}},
                 {"tunInterface": "Wi-Fi"}, {"tailnetSuffix": "x,REJECT"}, {"subscriptionDomains": []}]
        for patch in cases:
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                compile_settings({**settings(), **patch}, EXAMPLE_ENV)
        for path in (r"C:\*", r"C:\Tools\..\Windows", "%MISSING%\\app.exe", "%USERPROFILE%",
                     r"C:\.", r"C:\Apps\.", r"C:\.\Windows"):
            cfg = settings()
            cfg["applications"] = [{"role": "browser", "kind": "tree", "path": path}]
            with self.subTest(path=path), self.assertRaises(ValueError):
                compile_settings(cfg, EXAMPLE_ENV)

    def test_host_schema_version_and_validation(self):
        _, host = compile_settings(settings(), EXAMPLE_ENV)
        self.assertEqual(host["schemaVersion"], HOST_SCHEMA_VERSION)
        self.assertEqual(host["wifiDns"], ["9.9.9.9", "149.112.112.112"])
        with self.assertRaisesRegex(ValueError, "unexpected"):
            compile_settings({**settings(), "unexpected": 1}, EXAMPLE_ENV)
        patches = [
            ({"mixedPort": "7890"}, "mixedPort"),
            ({"mixedPort": True}, "mixedPort"),
            ({"mixedPort": 70000}, "mixedPort"),
            ({"protectedDns": "https://1.1.1.1/dns-query"}, "protectedDns"),
            ({"wifiDns": {"servers": ["9.9.9.9"], "template": "https://dns.quad9.net/dns-query", "extra": 1}}, "wifiDns.extra"),
            ({"applications": [{"role": "browser", "kind": "tree", "path": r"C:\Tools", "extra": 1}]}, "applications[0].extra"),
            ({"tailnetSuffix": [1]}, "tailnetSuffix"),
        ]
        for patch, key in patches:
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, re.escape(key)):
                compile_settings({**settings(), **patch}, EXAMPLE_ENV)


class LocalServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


def echo_handler(label):
    class Echo(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Length", str(len(label)))
            self.end_headers()
            self.wfile.write(label)
        def log_message(self, *args):
            pass
    return Echo


def socks_handler(label):
    class Socks(socketserver.StreamRequestHandler):
        def handle(self):
            self.connection.settimeout(3)
            try:
                ver, count = self.rfile.read(2)
                if ver != 5 or 0 not in self.rfile.read(count):
                    return
                self.wfile.write(b"\x05\x00")
                version, cmd, _, typ = self.rfile.read(4)
                if version != 5 or cmd != 1:
                    return
                size = {1: 4, 4: 16}.get(typ)
                if typ == 3:
                    size = self.rfile.read(1)[0]
                if size is None:
                    return
                self.rfile.read(size + 2)
                self.wfile.write(b"\x05\x00\x00\x01\x7f\x00\x00\x01\x00\x01")
                request = self.rfile.readline(2048)
                if not request.startswith(b"GET "):
                    return
                while self.rfile.readline(4096) not in (b"", b"\r\n"):
                    pass
                self.wfile.write(b"HTTP/1.1 200 OK\r\nConnection: close\r\nContent-Length: "
                                 + str(len(label)).encode() + b"\r\n\r\n" + label)
            except (OSError, ValueError, IndexError):
                pass
    return Socks


@contextlib.contextmanager
def server(handler):
    with LocalServer(("127.0.0.1", 0), handler) as listener:
        thread = threading.Thread(target=listener.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        thread.start()
        try:
            yield listener.server_address[1]
        finally:
            listener.shutdown()
            thread.join(2)


@unittest.skipUnless(os.name == "nt" and os.environ.get("MIHOMO_BIN"), "Windows and MIHOMO_BIN required")
class CoreTrafficTest(unittest.TestCase):
    def test_process_routing_and_protected_outage(self):
        core = Path(os.environ["MIHOMO_BIN"]).resolve(strict=True)
        curl = Path(os.environ["SystemRoot"]) / "System32/curl.exe"
        with tempfile.TemporaryDirectory() as temp, contextlib.ExitStack() as contexts:
            root = Path(temp)
            primary = contextlib.ExitStack()
            contexts.callback(primary.close)
            upstream = primary.enter_context(server(socks_handler(b"protected")))
            account = contexts.enter_context(server(socks_handler(b"account")))
            target = contexts.enter_context(server(echo_handler(b"direct")))
            with socket.socket() as tmp:
                tmp.bind(("127.0.0.1", 0))
                mixed = tmp.getsockname()[1]
            apps = []
            bins = {}
            for role in ("browser", "primary", "account", "subscription", "ordinary", "unregistered"):
                directory = root / role
                directory.mkdir()
                exe = directory / ("reserved.exe" if role == "unregistered" else f"{role}.exe")
                shutil.copyfile(curl, exe)
                bins[role] = exe
                if role in ("browser", "primary", "account", "subscription"):
                    apps.append({"role": role, "kind": "tree" if role == "browser" else "file",
                                 "path": str(directory if role == "browser" else exe)})
            cfg = {**settings(), "mixedPort": mixed, "protectedSocksPort": upstream, "accountPort": account, "accountProxyType": "socks5",
                   "applications": apps, "subscriptionDomains": ["approved.invalid"], "reservedNames": ["reserved.exe"]}
            profile, _ = compile_settings(cfg)
            # All test destinations and both fake upstreams stay on loopback.
            profile["hosts"] = {"approved.invalid": "127.0.0.1", "other.invalid": "127.0.0.1"}
            file = root / "profile.yaml"
            file.write_text(json.dumps(profile), encoding="utf-8")
            args = [str(core), "-d", str(root), "-f", str(file)]
            subprocess.run([*args, "-t"], capture_output=True, check=True, timeout=12)
            child = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                end = time.monotonic() + 8
                while True:
                    try:
                        with socket.create_connection(("127.0.0.1", mixed), 0.3):
                            break
                    except OSError:
                        if child.poll() is not None or time.monotonic() >= end:
                            self.fail("The isolated Mihomo core did not start")
                        time.sleep(0.05)

                def fetch(role, host="127.0.0.1"):
                    response = subprocess.run([str(bins[role]), "--disable", "--silent", "--fail", "--max-time", "4",
                                               "--noproxy", "unused.invalid", "--proxy", f"http://127.0.0.1:{mixed}",
                                               f"http://{host}:{target}/route"], capture_output=True, timeout=6)
                    return response.stdout if response.returncode == 0 else b"blocked"

                for role, expected in (("ordinary", b"direct"), ("browser", b"protected"), ("primary", b"protected"),
                                       ("account", b"account"), ("unregistered", b"blocked")):
                    with self.subTest(role=role):
                        self.assertEqual(fetch(role), expected)
                self.assertEqual(fetch("subscription", "approved.invalid"), b"account")
                self.assertEqual(fetch("subscription", "other.invalid"), b"blocked")
                primary.close()
                self.assertEqual(fetch("browser"), b"blocked")
                self.assertEqual(fetch("primary"), b"blocked")
                self.assertEqual(fetch("ordinary"), b"direct")
                self.assertEqual(fetch("account"), b"account")
            finally:
                if child.poll() is None:
                    child.terminate()
                try:
                    child.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait(timeout=5)


if __name__ == "__main__":
    unittest.main()
