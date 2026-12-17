"""Build one standalone Mihomo profile and the matching Windows host settings."""
import argparse
import ipaddress
import json
import ntpath
import os
import re
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

HOST_SCHEMA_VERSION = 1

SETTINGS_KEYS = {
    "mixedPort", "protectedSocksPort", "accountPort", "accountProxyType",
    "wifiInterface", "tunInterface", "protectedDns", "wifiDns",
    "tailnetSuffix", "applications", "subscriptionDomains", "reservedNames",
}
REQUIRED_SETTINGS_KEYS = {
    "mixedPort", "protectedSocksPort", "accountPort",
    "wifiInterface", "tunInterface", "protectedDns", "wifiDns", "applications",
}
APPLICATION_KEYS = {"role", "kind", "path"}
APPLICATION_ROLES = ("browser", "primary", "account", "subscription")


def absolute_path(value, env):
    def expand(match):
        key = match.group(1).upper()
        if key not in env:
            raise ValueError(f"Undefined Windows environment variable: {key}")
        return env[key]

    path = re.sub(r"%([^%]+)%", expand, value).replace("/", "\\")
    parts = path.split("\\")
    if (not re.fullmatch(r"[A-Za-z]:\\.+", path)
            or any(c in path[2:] for c in '*?<>|",:\r\n')
            or any(part in (".", "..") for part in parts[1:])):
        raise ValueError(f"Expected a specific local Windows path: {value}")
    normalized = ntpath.normpath(path)
    if (not re.fullmatch(r"[A-Za-z]:\\.+", normalized)
            or ntpath.dirname(normalized) == normalized):
        raise ValueError(f"Expected a specific local Windows path: {value}")
    return normalized


def https_resolver(value, literal=False):
    try:
        u = urlsplit(value)
        port = u.port
    except ValueError as exc:
        raise ValueError("Use an HTTPS DNS endpoint with a valid port") from exc
    if (u.scheme != "https" or not u.hostname or not u.path.strip("/")
            or u.username or u.password or u.fragment or u.query):
        raise ValueError("Use an HTTPS DNS endpoint without credentials, query or fragment")
    if port is not None and not 1 <= port <= 65535:
        raise ValueError("Use an HTTPS DNS endpoint with a valid TCP port (1-65535)")
    if literal and ipaddress.ip_address(u.hostname).version != 4:
        raise ValueError("The reference protected tunnel requires an IPv4 DoH bootstrap address")
    return value


def suffix(value):
    if not isinstance(value, str) or len(value) > 253 or not all(
        re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
        for label in value.lower().split(".")
    ):
        raise ValueError(f"Invalid DNS suffix: {value}")
    return value.lower()


def _require_string(value, key_path):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{key_path}: expected a non-empty string")
    return value


def _require_string_list(value, key_path, allow_empty=False):
    if not isinstance(value, list):
        raise ValueError(f"{key_path}: expected a list")
    if not allow_empty and not value:
        raise ValueError(f"{key_path}: expected a non-empty list")
    for index, item in enumerate(value):
        _require_string(item, f"{key_path}[{index}]")
    return value


def _require_port(value, key_path, allow_none=False):
    if allow_none and value is None:
        return None
    if type(value) is not int or not 1 <= value <= 65535:
        raise ValueError(f"{key_path}: expected an integer TCP port between 1 and 65535")
    return value


def _reject_unknown(mapping, allowed, where):
    for key in mapping:
        if key not in allowed:
            prefix = f"{where}.{key}" if where else str(key)
            raise ValueError(f"{prefix}: unknown setting")


def validate_settings(cfg):
    if not isinstance(cfg, dict):
        raise ValueError("settings: expected a JSON object")
    _reject_unknown(cfg, SETTINGS_KEYS, "settings")
    for key in sorted(REQUIRED_SETTINGS_KEYS):
        if key not in cfg:
            raise ValueError(f"settings.{key}: missing required setting")
    _require_port(cfg["mixedPort"], "mixedPort")
    _require_port(cfg["protectedSocksPort"], "protectedSocksPort")
    _require_port(cfg["accountPort"], "accountPort", allow_none=True)
    if "accountProxyType" in cfg:
        proxy_type = _require_string(cfg["accountProxyType"], "accountProxyType")
        if proxy_type not in ("socks5", "http"):
            raise ValueError("accountProxyType: must be socks5 or http on loopback")
    for key in ("wifiInterface", "tunInterface"):
        _require_string(cfg[key], f"settings.{key}")
    _require_string_list(cfg["protectedDns"], "settings.protectedDns")
    for index, value in enumerate(cfg["protectedDns"]):
        try:
            https_resolver(value, literal=True)
        except ValueError as exc:
            raise ValueError(f"protectedDns[{index}]: {exc}") from exc
    wifi_dns = cfg["wifiDns"]
    if not isinstance(wifi_dns, dict):
        raise ValueError("settings.wifiDns: expected an object with servers and template")
    _reject_unknown(wifi_dns, {"servers", "template"}, "settings.wifiDns")
    for key in ("servers", "template"):
        if key not in wifi_dns:
            raise ValueError(f"settings.wifiDns.{key}: missing required setting")
    _require_string_list(wifi_dns["servers"], "settings.wifiDns.servers")
    for index, value in enumerate(wifi_dns["servers"]):
        try:
            ipaddress.IPv4Address(value)
        except (ipaddress.AddressValueError, ValueError) as exc:
            raise ValueError(f"settings.wifiDns.servers[{index}]: expected an IPv4 address") from exc
    _require_string(wifi_dns["template"], "settings.wifiDns.template")
    try:
        https_resolver(wifi_dns["template"])
    except ValueError as exc:
        raise ValueError(f"settings.wifiDns.template: {exc}") from exc
    applications = cfg["applications"]
    if not isinstance(applications, list):
        raise ValueError("settings.applications: expected a list")
    for index, item in enumerate(applications):
        where = f"applications[{index}]"
        if not isinstance(item, dict):
            raise ValueError(f"{where}: expected an object")
        _reject_unknown(item, APPLICATION_KEYS, where)
        for key in ("role", "kind", "path"):
            if key not in item:
                raise ValueError(f"{where}.{key}: missing required setting")
            _require_string(item[key], f"{where}.{key}")
        if item["role"] not in APPLICATION_ROLES:
            raise ValueError(f"{where}.role: unknown role {item['role']!r}")
        if item["kind"] not in ("file", "tree"):
            raise ValueError(f"{where}.kind: expected file or tree")
    if "tailnetSuffix" in cfg and cfg["tailnetSuffix"] is not None:
        _require_string(cfg["tailnetSuffix"], "settings.tailnetSuffix")
        try:
            suffix(cfg["tailnetSuffix"])
        except ValueError as exc:
            raise ValueError(f"settings.tailnetSuffix: {exc}") from exc
    if "subscriptionDomains" in cfg:
        _require_string_list(cfg["subscriptionDomains"], "settings.subscriptionDomains", allow_empty=True)
        for index, value in enumerate(cfg["subscriptionDomains"]):
            try:
                suffix(value)
            except ValueError as exc:
                raise ValueError(f"subscriptionDomains[{index}]: {exc}") from exc
    if "reservedNames" in cfg:
        _require_string_list(cfg["reservedNames"], "settings.reservedNames", allow_empty=True)
        for index, value in enumerate(cfg["reservedNames"]):
            if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_. -]+\.exe", value, re.I):
                raise ValueError(f"reservedNames[{index}]: expected executable basename")


def compile_settings(cfg, environ=None):
    validate_settings(cfg)
    env = {k.upper(): v for k, v in (os.environ if environ is None else environ).items()}
    mixed, primary, account = (cfg[k] for k in ("mixedPort", "protectedSocksPort", "accountPort"))
    account_type = cfg.get("accountProxyType", "socks5")
    if account_type not in ("socks5", "http"):
        raise ValueError("accountProxyType must be socks5 or http on loopback")
    ports = [mixed, primary] + ([] if account is None else [account])
    if len(ports) != len(set(ports)) or any(type(p) is not int or not 1 <= p <= 65535 for p in ports):
        raise ValueError("Listeners require distinct TCP port numbers")
    wifi, tun = cfg["wifiInterface"], cfg["tunInterface"]
    if any(not isinstance(x, str) or not x.strip() or any(c in x for c in '*?[]\r\n') for x in (wifi, tun)) or wifi.casefold() == tun.casefold():
        raise ValueError("Specify distinct, literal physical and TUN interface aliases")

    uplink = [https_resolver(x, literal=True) + "#Protected" for x in cfg["protectedDns"]]
    offline = [str(ipaddress.IPv4Address(a)) for a in cfg["wifiDns"]["servers"]]
    if not uplink or not offline or len(set(offline)) != len(offline):
        raise ValueError("Set protected DNS and distinct Wi-Fi DoH server addresses")
    doh = https_resolver(cfg["wifiDns"]["template"])
    roles = {name: [] for name in ("browser", "primary", "account", "subscription")}
    host_paths, seen = [], set()
    broad = {env[k].rstrip("\\").casefold() for k in
             ("USERPROFILE", "LOCALAPPDATA", "APPDATA", "PROGRAMFILES", "PROGRAMFILES(X86)", "SYSTEMROOT", "PROGRAMDATA") if k in env}
    for item in cfg["applications"]:
        role, kind = item["role"], item["kind"]
        if role not in roles or kind not in ("file", "tree"):
            raise ValueError("Unknown application role or path kind")
        path = absolute_path(item["path"], env)
        if path.casefold() in seen or (kind == "file" and not path.lower().endswith(".exe")):
            raise ValueError(f"Duplicate path or invalid executable: {path}")
        if kind == "tree" and path.casefold() in broad:
            raise ValueError("Register a product directory, not an entire Windows or user location")
        seen.add(path.casefold())
        pattern = "PROCESS-PATH," + path if kind == "file" else "PROCESS-PATH-REGEX,(?i)^" + re.escape(path) + r"\\.+\.exe$"
        roles[role].append(pattern)
        host_paths.append({"kind": kind, "path": path})
    if not (roles["browser"] or roles["primary"]):
        raise ValueError("Register at least one application for the protected exit")
    if (roles["account"] or roles["subscription"]) and account is None:
        raise ValueError("An independent account rule requires accountPort")
    domains = [suffix(x) for x in cfg.get("subscriptionDomains", [])]
    if roles["subscription"] and not domains:
        raise ValueError("Restricted account programs require subscriptionDomains")
    reserved = cfg.get("reservedNames", [])
    if any(not re.fullmatch(r"[A-Za-z0-9_. -]+\.exe", x, re.I) for x in reserved):
        raise ValueError("reservedNames must contain executable basenames")

    tun_config = {"enable": False, "device": tun, "stack": "gvisor", "auto-route": True,
                  "auto-detect-interface": True, "strict-route": True,
                  "dns-hijack": ["any:53", "tcp://any:53"]}
    dns = {"enable": True, "ipv6": True, "enhanced-mode": "fake-ip", "fake-ip-range": "198.18.0.1/16",
           "respect-rules": True, "default-nameserver": [uplink[0]], "nameserver": uplink,
           "proxy-server-nameserver": [uplink[0]]}
    rules = []
    if cfg.get("tailnetSuffix"):
        local_domain = "+." + suffix(cfg["tailnetSuffix"])
        dns["nameserver-policy"] = {local_domain: "udp://100.100.100.100:53#DIRECT"}
        dns["fake-ip-filter"] = [local_domain]
        tun_config["route-exclude-address"] = ["100.64.0.0/10", "fd7a:115c:a1e0::/48"]
        rules.extend(["IP-CIDR,100.64.0.0/10,DIRECT,no-resolve", "IP-CIDR6,fd7a:115c:a1e0::/48,DIRECT,no-resolve"])
    providers = {key: {"type": "inline", "behavior": "classical", "payload": values}
                 for key, values in roles.items() if values}
    if roles["account"]:
        rules.append("RULE-SET,account,Account")
    if roles["subscription"]:
        providers["account-domains"] = {"type": "inline", "behavior": "classical",
                                        "payload": ["DOMAIN-SUFFIX," + d for d in domains]}
        rules.extend(["AND,((RULE-SET,subscription),(RULE-SET,account-domains)),Account", "RULE-SET,subscription,REJECT"])
    if roles["browser"]:
        rules.extend(["AND,((RULE-SET,browser),(NETWORK,udp)),REJECT", "SUB-RULE,(RULE-SET,browser),protected-traffic"])
    if roles["primary"]:
        rules.append("SUB-RULE,(RULE-SET,primary),protected-traffic")
    dns_targets = [urlsplit(x).hostname for x in cfg["protectedDns"]] + offline
    if reserved:
        rules.append("PROCESS-NAME-REGEX,(?i)^(?:" + "|".join(re.escape(x) for x in reserved) + ")$,REJECT")
    for address in dict.fromkeys(dns_targets):
        ip = ipaddress.ip_address(address)
        rules.append(f"IP-CIDR,{ip}/32,Protected,no-resolve" if ip.version == 4
                     else f"IP-CIDR6,{ip}/128,REJECT,no-resolve")
    rules.append("MATCH,DIRECT")
    proxies = [{"name": "Protected", "type": "socks5", "server": "127.0.0.1", "port": primary, "udp": True}]
    if account is not None:
        proxies.append({"name": "Account", "type": account_type, "server": "127.0.0.1", "port": account})
    profile = {"mode": "rule", "mixed-port": mixed, "allow-lan": False, "bind-address": "127.0.0.1",
               "ipv6": True, "find-process-mode": "always", "tun": tun_config, "dns": dns,
               "proxies": proxies, "rule-providers": providers, "rules": rules,
               "sub-rules": {"protected-traffic": ["IP-CIDR6,::/0,REJECT,no-resolve",
                                                   "NETWORK,tcp,Protected", "NETWORK,udp,Protected", "MATCH,REJECT"]}}
    host = {"schemaVersion": HOST_SCHEMA_VERSION, "wifiInterface": wifi, "tunInterface": tun, "tunDns": "198.18.0.2",
            "wifiDns": offline, "wifiDoh": doh, "programs": host_paths}
    return profile, host


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("settings", type=Path)
    parser.add_argument("--out", required=True, type=Path, help="A new output directory")
    args = parser.parse_args()
    profile, host = compile_settings(json.loads(args.settings.read_text(encoding="utf-8-sig")))
    dest = args.out.resolve()
    if dest.exists():
        parser.error("Use a new output directory to preserve previously generated settings")
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        ready = Path(tmp) / "output"
        ready.mkdir()
        for name, data in (("mihomo.yaml", profile), ("host.json", host)):
            (ready / name).write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        ready.rename(dest)
    print(dest)


if __name__ == "__main__":
    main()
