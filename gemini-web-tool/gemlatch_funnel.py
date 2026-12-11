"""A foreground Tailscale Funnel for one Windows user's isolated GemLatch sample."""
import asyncio
import ipaddress
import json
import os
import re
import secrets
import shutil
import subprocess
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx
from filelock import FileLock

from gemlatch_queue import INSTALL, LOOP, atomic_replace, is_port, owned_child, terminate_process


PORTS = (443, 8443, 10000)
FUNNEL_HOST = re.compile(r"[a-z0-9-]+(?:\.[a-z0-9-]+)+\.ts\.net")
DNS = ("https://dns.google/resolve", "https://cloudflare-dns.com/dns-query", "https://dns.alidns.com/resolve")
HIDDEN = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def require_tailscale():
    command = shutil.which("tailscale")
    if not command:
        raise RuntimeError("未找到必需的外部命令：tailscale，请确认 Tailscale CLI 已安装并加入 PATH。")
    return command


def ts_json(*args):
    command = require_tailscale()
    result = subprocess.run([command, *args, "--json"], capture_output=True, creationflags=HIDDEN, timeout=8)
    if result.returncode:
        raise RuntimeError("Tailscale status unavailable")
    return json.loads(result.stdout)


def device():
    status = ts_json("status")
    node = status.get("Self") or {}
    host = node.get("DNSName", "").rstrip(".").lower()
    certs = {d.rstrip(".").lower() for d in status.get("CertDomains", [])}
    caps = node.get("CapMap") or {}
    if (status.get("BackendState") != "Running" or not node.get("Online") or host not in certs
            or not FUNNEL_HOST.fullmatch(host)
            or not {"https", "funnel"}.issubset(caps)):
        raise RuntimeError("The current device is not ready for HTTPS Funnel")
    ports = set()
    for key in caps:
        url = urlsplit(key)
        if (url.scheme, url.netloc, url.path) == ("https", "tailscale.com", "/cap/funnel-ports"):
            for field in parse_qs(url.query).get("ports", []):
                for low_high in field.split(","):
                    match = re.fullmatch(r"(\d+)(?:-(\d+))?", low_high)
                    if match:
                        lo, hi = int(match[1]), int(match[2] or match[1])
                        ports.update(p for p in PORTS if lo <= p <= hi)
    return host, ports


def configs(tree):
    yield tree
    for field in ("Foreground", "Services"):
        for child in (tree.get(field) or {}).values():
            yield from configs(child)


def occupied(tree, port):
    return any(str(port) in (conf.get("TCP") or {}) or
               any(key.endswith(":" + str(port)) for name in ("Web", "AllowFunnel")
                   for key in (conf.get(name) or {})) for conf in configs(tree))


def mapped(tree, host, port, target):
    address = f"{host}:{port}"
    for conf in configs(tree):
        handlers = (conf.get("Web") or {}).get(address, {}).get("Handlers", {})
        if (handlers == {"/": {"Proxy": target}} and (conf.get("TCP") or {}).get(str(port), {}).get("HTTPS")
                and (conf.get("AllowFunnel") or {}).get(address) is True):
            return True
    return False


def load_identity(path):
    import win32crypt
    from pywintypes import error as dpapi_error
    try:
        _, plain = win32crypt.CryptUnprotectData(path.read_bytes(), None, None, None, 1)
        return json.loads(plain)
    except (OSError, ValueError, RecursionError, dpapi_error):
        raise ValueError("The saved connection identity could not be read.") from None


def valid_funnel_identity(data):
    if not isinstance(data, dict):
        return False
    host, port, secret = data.get("host"), data.get("port"), data.get("secret")
    return (isinstance(host, str) and FUNNEL_HOST.fullmatch(host) is not None
            and is_port(port) and port in PORTS
            and isinstance(secret, str) and re.fullmatch(r"[A-Za-z0-9_-]{43}", secret) is not None)


def save_identity(path, data, description):
    import win32crypt
    protected = win32crypt.CryptProtectData(json.dumps(data).encode(), description, None, None, None, 1)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
            temporary = Path(tmp.name)
            tmp.write(protected)
            tmp.flush()
            os.fsync(tmp.fileno())
        atomic_replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def stable_config(work, subject_id, host, allowed, tree, *, agent_secret=None):
    path = work / "funnel-identity.dpapi"
    field = "connection_id" if agent_secret is not None else "task_id"
    if path.exists():
        data = load_identity(path)
        if (not valid_funnel_identity(data) or data["host"] != host or data.get(field) != subject_id
                or data["port"] not in allowed
                or (agent_secret is not None and data["secret"] != agent_secret)):
            raise RuntimeError("Saved sample address no longer matches this device, grant or queue")
        if occupied(tree, data["port"]):
            raise RuntimeError("Saved Funnel port is currently in use")
        return data
    port = next((p for p in PORTS if p in allowed and not occupied(tree, p)), None)
    if port is None:
        raise RuntimeError("There is no unused authorized Funnel port")
    data = {"host": host, "port": port, field: subject_id, "secret": agent_secret or secrets.token_urlsafe(32)}
    save_identity(path, data, "GemLatch Agent HTTPS" if agent_secret is not None else "GemLatch sample")
    return data


def public_unicast(value):
    address = ipaddress.ip_address(value)
    return address.is_global and not address.is_multicast and not address.is_reserved


class RelayTransport(httpx.AsyncBaseTransport):
    """Keep Host, certificate validation and SNI, connecting only to the public DNS answer."""
    def __init__(self, host, port, ip):
        if not public_unicast(ip):
            raise ValueError("Expected a public relay address")
        self.host, self.port, self.ip = host, port, ip
        self.inner = httpx.AsyncHTTPTransport(trust_env=False)

    async def handle_async_request(self, request):
        if (request.url.scheme != "https" or request.url.host != self.host
                or (request.url.port or 443) != self.port):
            raise RuntimeError("Request outside the selected sample origin")
        request = httpx.Request(request.method, request.url.copy_with(host=self.ip), headers=request.headers,
                                stream=request.stream, extensions={**request.extensions, "sni_hostname": self.host})
        return await self.inner.handle_async_request(request)

    async def aclose(self):
        await self.inner.aclose()


async def public_ips(host):
    async def resolve(client, resolver):
        try:
            result = await client.get(resolver, params={"name": host, "type": "A"},
                                      headers={"Accept": "application/dns-json"})
            result.raise_for_status()
            return [r["data"] for r in result.json().get("Answer", []) if r.get("type") == 1
                    and public_unicast(r["data"])]
        except (httpx.HTTPError, ValueError, KeyError):
            return []
    async with httpx.AsyncClient(timeout=5, trust_env=False, follow_redirects=False) as client:
        replies = await asyncio.gather(*(resolve(client, resolver) for resolver in DNS))
    return list(dict.fromkeys(ip for group in replies for ip in group))


class Funnel:
    def __init__(self, work, subject_id, *, agent_secret=None):
        self.work, self.subject_id = work, subject_id
        self.agent_secret = agent_secret
        self.host, self.allowed = device()
        self.port = self.secret = self.peer = None
        self.mapping_removed = None

    @property
    def authority(self):
        return self.host if self.port == 443 else f"{self.host}:{self.port}"

    @contextmanager
    def open(self, front):
        target = f"http://{LOOP}:{front}"
        # Other local leases must never race to claim the same HTTPS port.
        with FileLock(str(INSTALL / "foreground-funnel.lock"), timeout=0):
            identity = stable_config(self.work, self.subject_id, self.host, self.allowed, ts_json("funnel", "status"),
                                     agent_secret=self.agent_secret)
            self.port, self.secret = identity["port"], identity["secret"]
            proc = subprocess.Popen([require_tailscale(), "funnel", f"--https={self.port}", target],
                                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                    creationflags=HIDDEN)
            try:
                with owned_child(proc):
                    until = time.monotonic() + 15
                    while proc.poll() is None and time.monotonic() < until:
                        if mapped(ts_json("funnel", "status"), self.host, self.port, target):
                            yield self.authority, proc
                            return
                        time.sleep(.2)
                    raise RuntimeError("The foreground Funnel did not install this sample mapping")
            finally:
                terminate_process(proc, timeout=5)
                until = time.monotonic() + 6
                while time.monotonic() < until:
                    self.mapping_removed = not mapped(ts_json("funnel", "status"), self.host, self.port, target)
                    if self.mapping_removed:
                        break
                    time.sleep(.15)

    def transport(self):
        return RelayTransport(self.host, self.port, self.peer)

    async def find_relay(self, app, deadline, stop):
        # Use an uncredentialed 404 and local nonce observation before sending a private URL to any address.
        while time.time() < deadline and not stop.exists():
            peers = await public_ips(self.host)
            for ip in peers:
                if time.time() >= deadline or stop.exists():
                    break
                challenge = secrets.token_urlsafe(24)
                app.operator = challenge
                try:
                    async with httpx.AsyncClient(transport=RelayTransport(self.host, self.port, ip),
                                                 timeout=8, follow_redirects=False) as client:
                        result = await client.get("https://" + self.authority + "/mcp",
                                                  headers={"X-Operator-Diagnostic": challenge})
                    if result.status_code == 404 and app.last_public_probe == challenge:
                        self.peer = ip
                        return
                except httpx.HTTPError:
                    pass
            await asyncio.sleep(1)
        raise RuntimeError("Public Funnel discovery expired before the HTTPS probe reached this sample")
