"""Linux x86-64 executor. The Orca worker owns the only proxy egress."""

import argparse
import asyncio
from contextlib import ExitStack
import ctypes
from dataclasses import dataclass
import os
from pathlib import Path
import platform
import pwd
import re
import selectors
import shutil
import signal
import socket
import stat
import subprocess
import sys
from typing import BinaryIO


PYTHON = "/usr/bin/python3"
BWRAP = "/usr/bin/bwrap"
PRIVATE = Path("/run/orca-agent-egress")
SOCKET = PRIVATE / "broker.sock"
GUARD = PRIVATE / "guard"
AGENT_ID = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}", re.ASCII)
ATTACH = b"GET /_orca_egress_attach HTTP/1.1\r\nHost: egress\r\n\r\n"
MAX_CONNECTIONS = 64
PR_SET_DUMPABLE = 4


class Unavailable(Exception):
    pass


def preflight():
    if platform.system() != "Linux" or platform.machine() != "x86_64" or os.geteuid() == 0:
        raise Unavailable("the runtime requires unprivileged Linux x86-64")
    guard = (Path(__file__).resolve().parent / "guard").resolve()
    if not os.access(guard, os.X_OK) or not os.access(BWRAP, os.X_OK):
        raise Unavailable("build the guard with make runtime and install Bubblewrap")
    return guard


def sandbox_args(guard):
    return [
        BWRAP, "--unshare-user", "--disable-userns", "--assert-userns-disabled",
        "--unshare-net", "--unshare-pid", "--unshare-ipc", "--cap-drop", "ALL",
        "--die-with-parent", "--ro-bind", "/", "/", "--proc", "/proc", "--dev", "/dev",
        "--tmpfs", "/run", "--tmpfs", "/tmp", "--tmpfs", "/sys", "--dir", str(PRIVATE),
        "--ro-bind", str(guard), str(GUARD),
        "--ro-bind", str(Path(__file__).resolve()), str(PRIVATE / "launch.py"),
    ]


def trusted_env():
    scrub = {"BASH_ENV", "ENV", "GCONV_PATH", "LOCPATH", "GLIBC_TUNABLES"}
    return {
        key: value for key, value in os.environ.items()
        if not key.startswith("LD_") and key not in scrub and not key.lower().endswith("_proxy")
    }


def inside_args(*args):
    return ["--", PYTHON, "-I", str(PRIVATE / "launch.py"), *args]


def verify_inside(host_net, host_pid):
    if os.readlink("/proc/self/ns/net") == host_net:
        raise Unavailable("network namespace was not isolated")
    if os.readlink("/proc/self/ns/pid") == host_pid:
        raise Unavailable("process namespace was not isolated")
    if {name for _, name in socket.if_nameindex()} != {"lo"}:
        raise Unavailable("an unexpected network interface is present")
    if subprocess.run([GUARD, "--check"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                      stderr=subprocess.DEVNULL, check=False).returncode:
        raise Unavailable("process restrictions are unavailable")


def private_dir(path):
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
        raise Unavailable("the agent state directory must be private and owned by this user")
    return path


def isolated_home(agent, state_root, workspace, guard):
    if not AGENT_ID.fullmatch(agent):
        raise Unavailable("invalid Orca agent identifier")
    state = state_root or Path(pwd.getpwuid(os.getuid()).pw_dir) / ".local/state/orca-agent-egress"
    state = state.absolute()
    canonical = state.resolve()
    reserved = [Path(path) for path in ("/usr", "/etc", "/bin", "/sbin", "/lib", "/lib64",
                                        "/proc", "/sys", "/run", "/dev")]
    if workspace == Path("/") or any(workspace.is_relative_to(path) for path in reserved):
        raise Unavailable("the workspace cannot be mounted writable")
    if (guard.is_relative_to(workspace) or Path(__file__).resolve().is_relative_to(workspace)
            or canonical.is_relative_to(workspace) or workspace.is_relative_to(canonical)):
        raise Unavailable("keep the runtime and agent state outside the writable workspace")
    return private_dir(private_dir(state) / agent)


async def stream(source, target):
    while data := await source.read(65536):
        target.write(data)
        await target.drain()
    target.write_eof()


@dataclass
class RelayDirection:
    source: BinaryIO
    target: BinaryIO
    pending: bytes = b""

    def close(self, selector):
        if self.source.closed:
            return
        selector.unregister(self.target if self.pending else self.source)
        self.source.close()
        if stat.S_ISSOCK(os.fstat(self.target.fileno()).st_mode):
            # Bubblewrap also holds stdio. A half-close sends EOF to the
            # caller even when Bubblewrap is still waiting for the process.
            with socket.socket(fileno=os.dup(self.target.fileno())) as endpoint:
                try:
                    endpoint.shutdown(socket.SHUT_WR)
                except OSError:
                    pass
        self.target.close()

    def forward(self, selector, fd):
        if fd == self.source.fileno():
            data = os.read(fd, 65536)
            if not data:
                self.close(selector)
                return
            selector.unregister(self.source)
            self.pending = data
            selector.register(self.target, selectors.EVENT_WRITE, self)
        else:
            self.pending = self.pending[os.write(fd, self.pending):]
            if not self.pending:
                selector.unregister(self.target)
                selector.register(self.source, selectors.EVENT_READ, self)


def duplicate_host_pipe(fd, mode):
    file_type = os.fstat(fd).st_mode
    if stat.S_ISSOCK(file_type):
        with socket.socket(fileno=os.dup(fd)) as stream_socket:
            if stream_socket.family != socket.AF_UNIX or stream_socket.type != socket.SOCK_STREAM:
                raise Unavailable("structured stdio requires local stream sockets or pipes")
            stream_socket.getpeername()
    elif not stat.S_ISFIFO(file_type):
        raise Unavailable("structured stdio requires local stream sockets or pipes")
    return os.fdopen(os.dup(fd), mode, buffering=0)


def relay_stdio(command, env):
    with ExitStack() as resources:
        host_input, host_output, host_error = [
            resources.enter_context(duplicate_host_pipe(fd, mode))
            for fd, mode in enumerate(("rb", "wb", "wb"))
        ]
        selector = resources.enter_context(selectors.DefaultSelector())
        child = resources.enter_context(subprocess.Popen(
            [GUARD, *command], env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, bufsize=0, close_fds=True, start_new_session=True,
        ))
        try:
            pidfd = os.pidfd_open(child.pid)
            resources.callback(os.close, pidfd)
            selector.register(pidfd, selectors.EVENT_READ)

            with open(os.devnull, "r+b", buffering=0) as null:
                for fd in range(3):
                    os.dup2(null.fileno(), fd)

            stdin = RelayDirection(host_input, child.stdin)
            stdout = RelayDirection(child.stdout, host_output)
            stderr = RelayDirection(child.stderr, host_error)
            for direction in (stdin, stdout, stderr):
                os.set_blocking(direction.source.fileno(), False)
                os.set_blocking(direction.target.fileno(), False)
                selector.register(direction.source, selectors.EVENT_READ, direction)

            while child.returncode is None or not stdout.source.closed or not stderr.source.closed:
                for key, _ in selector.select():
                    if key.fd == pidfd:
                        selector.unregister(pidfd)
                        child.wait()
                        # This PID namespace belongs to one provider. Its
                        # descendants can otherwise keep the output pipes open.
                        try:
                            os.kill(-1, signal.SIGKILL)
                        except ProcessLookupError:
                            pass
                        stdin.close(selector)
                        continue
                    direction = key.data
                    if not direction.source.closed:
                        try:
                            direction.forward(selector, key.fd)
                        except BlockingIOError:
                            continue
                        except BrokenPipeError:
                            if direction is not stdin:
                                raise
                            stdin.close(selector)
            return child.returncode if child.returncode >= 0 else 128 - child.returncode
        except OSError:
            if not host_error.closed:
                try:
                    os.write(host_error.fileno(), b"Agent egress: structured stdio relay failed\n")
                except OSError:
                    pass
            return 125
        finally:
            if child.poll() is None:
                child.kill()
            child.wait()


async def run_inside(host_net, host_pid, command, *, pipe_stdio=False):
    verify_inside(host_net, host_pid)
    libc = ctypes.CDLL(None, use_errno=True)
    libc.prctl.argtypes = [
        ctypes.c_int,
        ctypes.c_ulong,
        ctypes.c_ulong,
        ctypes.c_ulong,
        ctypes.c_ulong,
    ]
    libc.prctl.restype = ctypes.c_int
    if libc.prctl(PR_SET_DUMPABLE, 0, 0, 0, 0) != 0:
        # The relay owns a connection across the namespace boundary.
        raise Unavailable("could not make the relay non-dumpable")
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    active = 0

    async def forward(client, local):
        nonlocal active
        if active >= MAX_CONNECTIONS:
            local.close()
            return
        active += 1
        upstream = None
        flows = []
        try:
            peer, upstream = await asyncio.wait_for(asyncio.open_unix_connection(SOCKET), 2)
            flows = [asyncio.create_task(stream(client, upstream)),
                     asyncio.create_task(stream(peer, local))]
            await asyncio.gather(*flows)
        except (OSError, TimeoutError):
            pass
        finally:
            for flow in flows:
                flow.cancel()
            if upstream is not None:
                upstream.close()
            local.close()
            active -= 1

    async with await asyncio.start_server(forward, "127.0.0.1", 0) as relay:
        attached, control = await asyncio.wait_for(asyncio.open_unix_connection(SOCKET), 2)
        try:
            control.write(ATTACH)
            await control.drain()
            response = await asyncio.wait_for(attached.readuntil(b"\r\n\r\n"), 2)
            if not response.startswith(b"HTTP/1.1 200 "):
                raise Unavailable("the broker did not accept the isolated process")
            proxy = f"http://127.0.0.1:{relay.sockets[0].getsockname()[1]}"
            env = {**os.environ, **dict.fromkeys(
                ("http_proxy", "HTTP_PROXY", "https_proxy", "HTTPS_PROXY", "all_proxy", "ALL_PROXY"),
                proxy,
            )}
            if pipe_stdio:
                return await asyncio.to_thread(relay_stdio, command, env)
            child = await asyncio.create_subprocess_exec(
                GUARD, *command, env=env,
            )
            result = await child.wait()
            return result if result >= 0 else 128 - result
        finally:
            control.close()


def main():
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="operation", required=True)
    commands.add_parser("check")
    verify = commands.add_parser("verify")
    verify.add_argument("host_net")
    verify.add_argument("host_pid")
    inside = commands.add_parser("inside")
    inside.add_argument("host_net")
    inside.add_argument("host_pid")
    inside.add_argument("stdio", choices=("pty", "pipe", "shell"))
    inside.add_argument("argv", nargs=argparse.REMAINDER)
    for operation in ("run", "run-argv"):
        run = commands.add_parser(operation)
        run.add_argument("--agent", required=True)
        run.add_argument("--socket", type=Path, required=True)
        run.add_argument("--workspace", type=Path, required=True)
        run.add_argument("--state-root", type=Path)
        if operation == "run":
            run.add_argument("command")
        else:
            run.add_argument("--cwd", type=Path, required=True)
            run.add_argument("--stdio", choices=("pipe", "pty"), required=True)
            run.add_argument("argv", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    if args.operation == "verify":
        verify_inside(args.host_net, args.host_pid)
        return 0
    if args.operation == "inside":
        argv = args.argv[1:] if args.argv[:1] == ["--"] else args.argv
        if not argv:
            raise Unavailable("the launch command is missing")
        if args.stdio == "shell":
            argv = ["/bin/bash", "--noprofile", "--norc", "-c", argv[0]]
        else:
            executable = argv[0] if os.sep in argv[0] else shutil.which(argv[0])
            if executable is None:
                raise Unavailable("the requested executable could not be found")
            argv = ["--argv", executable, *argv]
        return asyncio.run(run_inside(args.host_net, args.host_pid, argv, pipe_stdio=args.stdio == "pipe"))

    os.umask(0o077)
    guard = preflight()
    namespace = os.readlink("/proc/self/ns/net")
    pid_namespace = os.readlink("/proc/self/ns/pid")
    sandbox = sandbox_args(guard)
    env = trusted_env()
    if args.operation == "check":
        result = subprocess.run(
            [*sandbox, "--chdir", "/", *inside_args("verify", namespace, pid_namespace)], env=env, timeout=1,
        )
        if result.returncode:
            raise Unavailable("Bubblewrap could not start the restricted runtime")
        try:
            os.close(os.pidfd_open(os.getpid()))
        except (AttributeError, OSError):
            print('{"protocol":1,"structuredArgv":false}')
        else:
            print('{"protocol":1,"structuredArgv":true}')
        return 0

    stdio = "shell"
    argv = [args.command] if args.operation == "run" else args.argv
    if args.operation == "run-argv":
        stdio = args.stdio
        if argv[:1] == ["--"]:
            argv = argv[1:]
        if not argv or not argv[0] or not args.cwd.is_absolute():
            raise Unavailable("structured launches require an executable and an absolute launch directory")

    workspace = args.workspace.resolve(strict=True)
    if not workspace.is_dir() or not stat.S_ISSOCK(args.socket.lstat().st_mode):
        raise Unavailable("the workspace or session broker is unavailable")
    directory = (args.cwd if args.operation == "run-argv" else Path.cwd()).resolve(strict=True)
    if not directory.is_relative_to(workspace):
        raise Unavailable("the launch directory is outside its workspace")
    home = isolated_home(args.agent, args.state_root, workspace, guard)
    sandbox += [
        "--bind", str(workspace), str(workspace),
        "--bind", str(home), str(PRIVATE / "home"),
        "--ro-bind", str(args.socket), str(SOCKET),
        "--perms", "0700", "--dir", str(PRIVATE / "session"),
        "--chdir", str(directory),
    ]
    home_inside = PRIVATE / "home"
    for key in ("SSH_AUTH_SOCK", "DBUS_SESSION_BUS_ADDRESS", "DISPLAY", "WAYLAND_DISPLAY",
                "CODEX_HOME", "CLAUDE_CONFIG_DIR"):
        env.pop(key, None)
    env.update(HOME=str(home_inside), XDG_CONFIG_HOME=str(home_inside / ".config"),
               XDG_CACHE_HOME=str(home_inside / ".cache"), XDG_DATA_HOME=str(home_inside / ".local/share"),
               XDG_STATE_HOME=str(home_inside / ".local/state"), XDG_RUNTIME_DIR=str(PRIVATE / "session"),
               TMPDIR="/tmp")
    sandbox += inside_args("inside", namespace, pid_namespace, stdio, "--", *argv)
    os.execve(BWRAP, sandbox, env)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Unavailable as error:
        sys.exit(f"Agent egress: {error}")
    except (OSError, EOFError, subprocess.TimeoutExpired):
        sys.exit("Agent egress: restricted runtime or broker unavailable")
