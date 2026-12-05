"""Fixture CLI, driven through files in a disposable writable workspace."""

import ipaddress
import json
import os
from pathlib import Path
import socket
import stat
import subprocess
import sys
import time


def record(path, data):
    scratch = path.with_suffix(".tmp")
    scratch.write_text(json.dumps(data))
    scratch.replace(path)


def request(action, holds):
    kind = action["kind"]
    if kind == "hold-status":
        return {"exit": holds[action["name"]].poll()}
    if kind in ("http", "direct", "tunnel", "hold"):
        curl = ["/usr/bin/curl", "--silent", "--fail", "--max-time", "30" if kind == "hold" else "6"]
        if kind == "direct":
            curl += ["--noproxy", "*"]
        if kind in ("tunnel", "hold"):
            curl += ["--proxytunnel"]
        if action.get("fixture_header"):
            curl += ["--proxy-header", "Proxy-Authorization: fixture-marker"]
        curl.append(action["url"])
        if kind == "hold":
            child = subprocess.Popen(curl, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            holds[action["name"]] = child
            return {"pid": child.pid}
        result = subprocess.run(curl, capture_output=True, check=False)
        return {"exit": result.returncode, "body": result.stdout.decode()}

    if kind == "udp":
        address = ipaddress.ip_address(action["host"])
        family = socket.AF_INET if address.version == 4 else socket.AF_INET6
        query = bytes.fromhex("123401000001000000000000076669787475726504746573740000010001")
        with socket.socket(family, socket.SOCK_DGRAM) as conn:
            conn.sendto(query, (str(address), action["port"]))
        return {"sent": True}

    if kind == "unix":
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
            conn.connect(action["path"])
            conn.sendall(b"fixture")
        return {"sent": True}
    raise ValueError(kind)


def serve(name):
    if not os.isatty(0):
        raise SystemExit("The fixture CLI requires an interactive terminal")
    with open("/dev/tty", "rb", buffering=0) as terminal:
        tty = terminal.isatty()
    record(Path(f"{name}.ready"), {
        "pid": os.getpid(),
        "tty": tty,
        "namespace": os.readlink("/proc/self/ns/net"),
        "interfaces": Path("/proc/net/dev").read_text().splitlines()[2:],
        "seccomp": next(line for line in Path("/proc/self/status").read_text().splitlines()
                        if line.startswith("Seccomp:")).split()[1],
    })
    holds = {}
    source = Path(f"{name}.request")
    while True:
        if not source.exists():
            time.sleep(0.01)
            continue
        action = json.loads(source.read_text())
        source.unlink()
        if action["kind"] == "exit":
            return
        try:
            result = request(action, holds)
        except OSError as error:
            result = {"errno": error.errno}
        record(Path(f"{name}.response"), result)


def serve_provider(argv):
    try:
        os.fstat(3)
        extra_fd = True
    except OSError:
        extra_fd = False
    print(json.dumps({
        "argv": argv,
        "executableArgv0": Path("/proc/self/cmdline").read_bytes().split(b"\0")[0].decode(),
        "cwd": str(Path.cwd()),
        "pipes": [stat.S_ISFIFO(os.fstat(fd).st_mode) for fd in range(3)],
        "extraFd": extra_fd,
        "namespace": os.readlink("/proc/self/ns/net"),
    }), flush=True)
    for line in sys.stdin.buffer:
        action = json.loads(line)
        if action["kind"] == "exchange":
            payload = sys.stdin.buffer.read(action["size"])
            sys.stdout.buffer.write(payload)
            sys.stdout.buffer.flush()
            sys.stderr.buffer.write(payload[::-1])
            sys.stderr.buffer.flush()
        elif action["kind"] == "descendant":
            child = subprocess.Popen([sys.executable, "-I", "-c", "import time; time.sleep(60)"],
                                     start_new_session=True)
            print(json.dumps({"pid": child.pid}), flush=True)
        else:
            print(json.dumps(request(action, {})), flush=True)
    print("stdin EOF", flush=True)
    print("provider stderr EOF", file=sys.stderr, flush=True)
    return 37


if __name__ == "__main__":
    if sys.argv[1] == "structured":
        sys.exit(serve_provider(sys.argv[2:]))
    elif len(sys.argv) == 2:
        serve(sys.argv[1])
    else:
        print(json.dumps(request(json.loads(sys.argv[2]), {})))
