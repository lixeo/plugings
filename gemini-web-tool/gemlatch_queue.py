"""Local Orca receipts and on-demand official GemLatch task queues."""
import errno
import hashlib
import http.client
import json
import math
import os
import re
import secrets
import socket
import subprocess
import sys
import tempfile
import time
from contextlib import ExitStack, closing, contextmanager
from pathlib import Path
from uuid import UUID

from filelock import FileLock, Timeout

try:
    from gemlatch_identity import AskError, Journal, resolve_native_owner
    _STANDALONE_PLUGIN = True
except ImportError:
    from gemini_web import AskError, Journal
    _STANDALONE_PLUGIN = False


INSTALL = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "Orca" / "GemLatch"
BINARY = (Path(sys.executable).parent / "gemlatch.exe"
          if _STANDALONE_PLUGIN else INSTALL / "v0.5.1" / "gemlatch.exe")
BINARY_HASH = "f471c868d4378651f46be3c13578bd8681a60acaf3b6ca7f73b2c7289a284778"
ID = re.compile(r"task_\d{8}_\d{6}_[0-9a-f]{6}\Z")
ALIAS = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,99}\Z")
LOOP = "127.0.0.1"


def web_instruction(task_id):
    if not ID.fullmatch(task_id):
        raise ValueError("Expected the original GemLatch task ID")
    return (f"Use get_pending_task for {task_id}. Follow only the requirements returned by that tool. "
            "Use report_task_done for the same ID to return the requested deliverable. "
            "If either tool is unavailable, stop and say which tool is unavailable.")


def caller_state(task, row):
    status = task["status"]
    active = status in {"pending", "claimed", "running"}
    submission = row["google_submission"]
    if ((active or status == "completed") and task.get("report") is None and submission == "confirmed"
            and row.get("google_page_status") == "complete" and re.fullmatch(
                r"https://gemini\.google\.com/app/[A-Za-z0-9_-]{1,160}", row.get("google_url") or "")):
        return {"workflow_status": "completed_unreported", "should_wait": False}
    return {"workflow_status": status, "should_wait": active and submission in {"unknown", "confirmed"}}


def read(path):
    return json.loads(path.read_text("utf-8"))


def read_json_safe(path, default=None):
    try:
        data = read(path)
    except (OSError, ValueError, TypeError, RecursionError):
        return dict(default) if isinstance(default, dict) else default
    if isinstance(default, dict) and not isinstance(data, dict):
        return dict(default)
    return data


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _is_deadline(value):
    if type(value) not in (int, float) or value <= 0:
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def is_port(value):
    return _is_int(value) and 1 <= value <= 65535


def _is_nonempty_str(value):
    return isinstance(value, str) and bool(value.strip())


def atomic_replace(src, dst, *, retries=6, delay=0.02):
    for attempt in range(retries):
        try:
            os.replace(src, dst)
            return
        except OSError as exc:
            transient = (
                isinstance(exc, PermissionError)
                or getattr(exc, "winerror", None) in (5, 32, 33)
                or getattr(exc, "errno", None) in (errno.EBUSY, errno.EACCES)
            )
            if not transient or attempt + 1 >= retries:
                raise
            time.sleep(delay * (attempt + 1))


def write(path, data):
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, mode="w", encoding="utf-8") as out:
            temporary = Path(out.name)
            json.dump(data, out, ensure_ascii=False)
            out.flush()
            os.fsync(out.fileno())
        atomic_replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def terminate_process(proc, timeout=5):
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)
    else:
        proc.wait(timeout=timeout)


def local_get(port, path):
    with closing(http.client.HTTPConnection(LOOP, port, timeout=3)) as con:
        con.request("GET", path)
        response = con.getresponse()
        if response.status != 200:
            raise OSError("GemLatch local management is unavailable")
        return json.loads(response.read())


def validate_binary(binary):
    if not binary.is_file() or hashlib.sha256(binary.read_bytes()).hexdigest() != BINARY_HASH:
        raise AskError("GEMLATCH_INSTALL", "本机需要校验过的官方 GemLatch v0.5.1。")


@contextmanager
def owned_child(proc):
    """Windows closes the job and its child even if the bounded operator process exits abruptly."""
    if os.name != "nt":
        yield
        return
    import ctypes as ct
    from ctypes import wintypes as wt
    class Basic(ct.Structure):
        _fields_ = [("times", ct.c_int64 * 2), ("flags", wt.DWORD), ("working", ct.c_size_t * 2),
                    ("active", wt.DWORD), ("affinity", ct.c_size_t), ("priority", wt.DWORD), ("scheduling", wt.DWORD)]
    class Limits(ct.Structure):
        _fields_ = [("basic", Basic), ("io", ct.c_uint64 * 6), ("memory", ct.c_size_t * 4)]
    api = ct.WinDLL("kernel32", use_last_error=True)
    api.CreateJobObjectW.argtypes = [ct.c_void_p, wt.LPCWSTR]
    api.CreateJobObjectW.restype = wt.HANDLE
    api.SetInformationJobObject.argtypes = [wt.HANDLE, ct.c_int32, ct.c_void_p, wt.DWORD]
    api.AssignProcessToJobObject.argtypes = [wt.HANDLE, wt.HANDLE]
    api.CloseHandle.argtypes = [wt.HANDLE]
    job = api.CreateJobObjectW(None, None)
    limits = Limits()
    limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    try:
        if (not job or not api.SetInformationJobObject(job, 9, ct.byref(limits), ct.sizeof(limits))
                or not api.AssignProcessToJobObject(job, int(proc._handle))):
            terminate_process(proc, timeout=5)
            raise OSError("Could not bind the temporary child to operator lifetime")
        yield
    finally:
        if job:
            api.CloseHandle(job)


def sample_safe(sample, task_id=None):
    """A public lease can only reference one text-only queue in a dedicated root."""
    if sample.is_symlink() or (hasattr(sample, "is_junction") and sample.is_junction()):
        raise ValueError("The sample root must be a real directory")
    if {p.name for p in sample.iterdir()} - {".mcp-trash"}:
        raise ValueError("The sample contains files outside its official queue")
    trash = sample / ".mcp-trash"
    if trash.is_symlink() or (hasattr(trash, "is_junction") and trash.is_junction()):
        raise ValueError("The queue must be inside the sample")
    file = trash / "tasks.json"
    if file.is_symlink() or (file.exists() and file.resolve().parent != trash.resolve()):
        raise ValueError("The queue file resolves outside the sample")
    tasks = read(file)["tasks"] if file.is_file() else []
    if len(tasks) > 1 or any(t.get(k) for t in tasks for k in
                             ("context_files", "acceptance_commands", "acceptance_cwd", "review_feedback")):
        raise ValueError("Expected one isolated text-only GemLatch task")
    if task_id is not None and (len(tasks) != 1 or tasks[0]["task_id"] != task_id):
        raise ValueError("The configured task does not match the official sample queue")
    return tasks


@contextmanager
def native(sample, work, binary=None):
    """Start one bounded loopback process, or use the process holding this sample's lock."""
    binary = binary or BINARY
    validate_binary(binary)
    sample = sample.resolve(strict=True)
    work.mkdir(parents=True, exist_ok=True)
    registry = work / "native.json"
    lock = FileLock(str(work / "native.lock"))
    try:
        lock.acquire(timeout=0)
    except Timeout:
        reused = None
        for _ in range(50):
            try:
                record = read_json_safe(registry, None)
                if not isinstance(record, dict):
                    raise ValueError("Invalid native registry state")
                port = record.get("port")
                keyfile = record.get("keyfile")
                pid = record.get("pid")
                if (not is_port(port) or not _is_nonempty_str(keyfile)
                        or (pid is not None and not _is_int(pid))):
                    raise ValueError("Incomplete or mistyped native registry state")
                actual = local_get(port, "/local/workspace")
                if not isinstance(actual, dict):
                    raise ValueError("Invalid workspace response")
                root = actual.get("root")
                if (_is_nonempty_str(root) and Path(root).resolve() == sample
                        and actual.get("fs_mode") == "sandbox"):
                    reused = (port, Path(keyfile))
                    break
            except (OSError, ValueError, KeyError, TypeError, http.client.HTTPException):
                pass
            time.sleep(.08)
        else:
            raise AskError("GEMLATCH_BUSY", "样例队列正切换，请只查同一回执。")
        yield reused
        return
    try:
        with tempfile.TemporaryDirectory(prefix="gemlatch-native-", dir=work) as raw, ExitStack() as children:
            run = Path(raw)
            with socket.socket() as sock:
                sock.bind((LOOP, 0))
                port = sock.getsockname()[1]
            key = run / "local.key"
            allow = run / "allow.toml"
            allow.write_text('allow_shell_exec=false\nallow_unrestricted_fs=false\n[presets.version]\nprogram='
                             + json.dumps(binary.as_posix()) + '\nfixed_args=["--version"]\nallow_extra_args=false\nread_only=true\n', encoding="utf-8")
            env = {k: os.environ[k] for k in ("SystemRoot", "WINDIR", "SystemDrive", "ProgramData", "PATHEXT") if k in os.environ}
            env.update(HOME=raw, USERPROFILE=raw, LOCALAPPDATA=raw, APPDATA=raw, TEMP=raw, TMP=raw,
                       GEMLATCH_NO_NOTIFY="1", PATH=str(Path(env.get("SystemRoot", "")) / "System32"))
            proc = subprocess.Popen([str(binary), "--root", str(sample), "--host", LOOP, "--port", str(port),
                                     "--key-file", str(key), "--allowlist", str(allow), "--enable-delegate"],
                                    cwd=sample, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            children.enter_context(owned_child(proc))
            try:
                for _ in range(65):
                    try:
                        health = local_get(port, "/health")
                        if (health["version"] == "0.5.1" and health["delegate"] and health["fs_mode"] == "sandbox"
                                and not health["shell_exec"] and not health["unrestricted_fs"] and key.is_file()
                                and Path(local_get(port, "/local/workspace")["root"]).resolve() == sample):
                            break
                    except (OSError, KeyError, ValueError, http.client.HTTPException):
                        pass
                    if proc.poll() is not None:
                        break
                    time.sleep(.07)
                else:
                    raise OSError("GemLatch startup timed out")
                if proc.poll() is not None:
                    raise OSError("GemLatch startup failed")
                write(registry, {"port": port, "keyfile": str(key)})
                yield port, key
            finally:
                registry.unlink(missing_ok=True)
                terminate_process(proc, timeout=6)
    finally:
        lock.release()


def cli(binary, port, *args):
    p = subprocess.run([str(binary), "task", *args, "--port", str(port)],
                       stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=12,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if p.returncode:
        raise OSError("GemLatch task command failed. Read the same receipt for recovery.")
    return json.loads(p.stdout)


def owner_for(service, owner, scope):
    service.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    if _STANDALONE_PLUGIN:
        resolver = resolve_native_owner
    else:
        from native_task import resolve_native_owner as resolver
    with service.database() as db:
        return resolver(Journal(db), owner, scope)


def directory(owner, request, base=None):
    if not isinstance(request, str) or not ALIAS.fullmatch(request):
        raise AskError("INVALID_INPUT", "请提供 1 至 100 位字母、数字或 ._- 组成的派单号。")
    return (base or INSTALL / "receipts") / owner.hex / hashlib.sha256(request.encode()).hexdigest()


def manage(owner, request, prompt=None, *, adopt=None, base=None, binary=None):
    work = directory(owner, request, base)
    binary = binary or BINARY
    receipt = work / "receipt.json"
    delivery = work / "delivery.json"
    if delivery.is_file():
        if prompt is not None or adopt is not None:
            raise AskError("GEMLATCH_READ_ONLY", "这是原执行者交回的只读回执。")
        issuer = UUID(read(delivery)["issuer"])
        if not (directory(issuer, request, base) / "receipt.json").is_file():
            raise AskError("GEMLATCH_NOT_FOUND", "原执行者的本机回执不可用。")
        return manage(issuer, request, base=base, binary=binary)
    if prompt is not None and (not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 20000):
        raise AskError("INVALID_INPUT", "请提供不超过 20000 字符的限定任务目标。")
    if not receipt.exists() and prompt is None and adopt is None:
        raise AskError("GEMLATCH_NOT_FOUND", "当前 bot 没有这个 GemLatch 派单号。")
    work.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256(prompt.encode()).hexdigest() if prompt is not None else None
    with FileLock(str(work / "receipt.lock"), timeout=15):
        if delivery.exists():
            raise AskError("GEMLATCH_READ_ONLY", "此号刚收到交回的只读回执，请只按原号查询。")
        if adopt:
            root = Path(adopt).resolve(strict=True)
            if root.is_relative_to((base or INSTALL / "receipts").resolve()):
                raise AskError("GEMLATCH_CONFLICT", "本工具已管理该样例，请在原 bot 下按原派单号查询。")
            if receipt.is_file() and Path(read(receipt)['sample']) != root:
                raise ValueError('The receipt already has a different sample')
            sample_safe(root, request)
            bindings = (base or INSTALL / "receipts") / "adoptions"
            bindings.mkdir(parents=True, exist_ok=True)
            binding = bindings / (hashlib.sha256(os.path.normcase(str(root)).encode()).hexdigest() + ".json")
            with FileLock(str(binding) + ".lock", timeout=5):
                assigned = {"owner": owner.hex, "request_id": request}
                if binding.exists() and read(binding) != assigned:
                    raise AskError("GEMLATCH_CONFLICT", "原队列已绑定另一笔本机回执。")
                write(binding, assigned)
        fresh = not receipt.is_file()
        if fresh:
            validate_binary(binary)
            sample = Path(adopt).resolve(strict=True) if adopt else work / "sample"
            if adopt:
                if not ID.fullmatch(request):
                    raise ValueError("Adopting requires the exact original GemLatch task ID")
                digest = hashlib.sha256(sample_safe(sample, request)[0]["prompt"].encode()).hexdigest()
            else:
                sample.mkdir(exist_ok=True)
                sample_safe(sample)
            row = {"request_id": request, "sample": str(sample), "digest": digest,
                   "task_id": request if adopt else None, "google_submission": "not_sent", "google_url": None}
            write(receipt, row)
        else:
            row = read(receipt)
            if row["digest"] is None and row["task_id"]:
                stored = sample_safe(Path(row["sample"]), row["task_id"])[0]
                row["digest"] = hashlib.sha256(stored["prompt"].encode()).hexdigest()
                write(receipt, row)
            if digest and row["digest"] != digest:
                raise AskError("GEMLATCH_CONFLICT", "同一派单号已绑定另一份目标。")
        sample = Path(row["sample"])
        tasks = sample_safe(sample, row["task_id"])
        with native(sample, work, binary) as (port, _):
            if not row["task_id"]:
                if tasks:
                    saved = tasks[0]
                    if hashlib.sha256(saved["prompt"].encode()).hexdigest() != row["digest"]:
                        raise ValueError("Saved queue does not match this request")
                    row["task_id"] = saved["task_id"]
                elif fresh:
                    # Persist the intent before the single official submit. A crash can leave it uncertain.
                    row["task_id"] = cli(binary, port, "submit", "--prompt", prompt)["task_id"]
                else:
                    return {"request_id": request, "task_id": None, "status": "queue_unknown",
                            "workflow_status": "queue_unknown", "should_wait": False,
                            "google_submission": row["google_submission"]}
                write(receipt, row)
            snapshot = cli(binary, port, "status", row["task_id"])
        task = snapshot["task"]
        result = {"request_id": request, "task_id": task["task_id"], "status": task["status"],
                "seq": task["seq"], "claimed_at": task.get("claimed_at"), "report": task.get("report"),
                "completed_at": task.get("completed_at"), "google_submission": row["google_submission"],
                "google_url": row["google_url"], "google_page_status": row.get("google_page_status"),
                **caller_state(task, row)}
        if row["google_submission"] == "not_sent":
            result["web_instruction"] = web_instruction(task["task_id"])
        if "web_binding" in row:
            result["web_binding"] = row["web_binding"]
        return result


def deliver(owner, request, recipient, *, base=None):
    """Give one named bot a read-only lookup to this original queue, without copying the task."""
    original = directory(owner, request, base) / "receipt.json"
    if not original.is_file() or not read(original)["task_id"]:
        raise AskError("GEMLATCH_NOT_FOUND", "没有可交回的原派单回执。")
    target = directory(recipient, request, base)
    target.mkdir(parents=True, exist_ok=True)
    with FileLock(str(target / "receipt.lock"), timeout=5):
        ref = target / "delivery.json"
        data = {"issuer": owner.hex}
        if (target / "receipt.json").exists() or ref.exists() and read(ref) != data:
            raise AskError("GEMLATCH_CONFLICT", "收件方已有自己的同号回执。")
        write(ref, data)
    return {"request_id": request, "task_id": read(original)["task_id"], "access": "read_only"}


def lease_control(work):
    return FileLock(str(work / "lease-control.lock"), timeout=5)


def lease_stop_file(work, lease_id):
    return work / (f"stop-{lease_id}" if lease_id is not None else "stop")


def _lease_id(value):
    return isinstance(value, str) and re.fullmatch(r"[a-f0-9]{12}", value) is not None


def _lease_owner(work):
    try:
        owner = read(work / "lease-owner.json")
    except FileNotFoundError:
        # Runners predating generation-scoped signals watch the unqualified stop file.
        return None
    except (OSError, ValueError, RecursionError):
        raise ValueError("The active lease control record is unreadable.") from None
    if (not isinstance(owner, dict) or not _lease_id(owner.get("lease_id"))
            or not _is_deadline(owner.get("deadline"))):
        raise ValueError("The active lease control record is invalid.")
    return {"lease_id": owner["lease_id"], "deadline": owner["deadline"]}


def _lease_running(work):
    try:
        with FileLock(str(work / "public.lock"), timeout=0):
            return False
    except Timeout:
        return True


@contextmanager
def start_lease(work, record):
    control = lease_control(work)
    running = FileLock(str(work / "public.lock"), timeout=0)
    with control, running:
        lease_id = secrets.token_hex(6)
        owner_file = work / "lease-owner.json"
        try:
            previous = read_json_safe(owner_file, {}).get("lease_id")
            if _lease_id(previous):
                lease_stop_file(work, previous).unlink(missing_ok=True)
            lease_stop_file(work, None).unlink(missing_ok=True)
            (work / "lease.ready").unlink(missing_ok=True)
            record["lease_id"] = lease_id
            write(owner_file, {"lease_id": lease_id, "deadline": record["deadline"]})
            write(work / "lease-status.json", record)
            control.release()
            yield
        finally:
            with control:
                try:
                    lease_stop_file(work, lease_id).unlink(missing_ok=True)
                    owner_file.unlink(missing_ok=True)
                finally:
                    running.release()


def _lease_record(status, *, agent):
    state = read_json_safe(status, None)
    if state is None and not status.exists():
        return {"state": "closed"}
    error = "The local lease status is invalid or incomplete."
    if not isinstance(state, dict):
        raise ValueError(error)
    fields = ("state", "provider", "deadline", "lease_id", "connection_hint", "samples", "local_port",
              "public_port", "boundary", "failure", "failure_type", "local_listener_closed",
              "local_listeners_closed", "funnel_mapping_removed", "former_public_status",
              "former_public_response", "former_public_tools_available")
    state = {field: state[field] for field in fields if field in state}
    phase = state.get("state")
    if phase == "closed":
        if "deadline" in state and not _is_deadline(state["deadline"]):
            raise ValueError(error)
        return state
    if phase not in ("starting", "ready", "closing") or not _is_deadline(state.get("deadline")):
        raise ValueError(error)
    provider = state.get("provider")
    if not isinstance(provider, str):
        raise ValueError(error)
    if agent:
        hint, samples = state.get("connection_hint"), state.get("samples")
        if (provider not in ("loopback", "tailscale-funnel") or not _lease_id(hint)
                or not _is_int(samples) or not 1 <= samples <= 2):
            raise ValueError(error)
        if provider == "loopback":
            if ((phase != "starting" or "local_port" in state) and not is_port(state.get("local_port"))
                    or "public_port" in state):
                raise ValueError(error)
        elif "local_port" in state or ("public_port" in state and not is_port(state["public_port"])):
            raise ValueError(error)
    elif provider not in ("ssh", "tailscale-funnel") and not (phase == "starting" and provider == "funnel"):
        raise ValueError(error)
    if (phase != "starting" or "lease_id" in state) and not _lease_id(state.get("lease_id")):
        raise ValueError(error)
    return state


def _private_lease_url(work, state):
    private = read_json_safe(work / "lease.ready", {})
    url, deadline = private.get("url"), private.get("deadline")
    if not isinstance(url, str):
        raise ValueError("The private form address is invalid.")
    label = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
    match = re.fullmatch(rf"https://{label}(?:\.{label})+(?::([0-9]{{1,5}}))?/mcp/[A-Za-z0-9_-]{{43}}", url)
    if (match is None or (match[1] is not None and not is_port(int(match[1])))
            or not _is_deadline(deadline) or deadline != state["deadline"]
            or ("lease_id" in private and private["lease_id"] != state["lease_id"])):
        raise ValueError("The private form address does not match the current lease.")
    return url


def lease_snapshot(work, *, agent=False):
    """Read public and private fields together while holding lease_control."""
    running = _lease_running(work)
    try:
        state = _lease_record(work / "lease-status.json", agent=agent)
    except (OSError, ValueError):
        state = {"state": "closed"}
    if not running:
        return {**state, "state": "closed"}, None
    try:
        owner = _lease_owner(work) or {}
    except ValueError:
        return {"state": "unavailable"}, None
    unavailable = {**owner, "state": "unavailable"}
    if state["state"] == "closed" or any(state.get(key) != value for key, value in owner.items()):
        state = unavailable
    if lease_stop_file(work, owner.get("lease_id")).exists():
        return {**state, "state": "closing"}, None
    deadline = state.get("deadline")
    if deadline is not None and deadline <= time.time():
        return {**state, "state": "expired"}, None
    if not agent and state["state"] == "ready":
        try:
            url = _private_lease_url(work, state)
        except ValueError:
            return unavailable, None
        return {**state, "private_form_file": str(work / "lease.ready")}, url
    return state, None


def lease_connection(work, *, agent=False):
    if work.is_dir():
        try:
            with lease_control(work):
                state, _ = lease_snapshot(work, agent=agent)
                return state
        except (OSError, Timeout):
            return {"state": "unknown"}
    return {"state": "closed"}


def request_lease_stop(work, *, expected_lease_id=None):
    if expected_lease_id is not None and not _lease_id(expected_lease_id):
        raise ValueError("The lease ID is invalid.")
    with lease_control(work):
        if not _lease_running(work):
            return {"stop_requested": False}
        owner = _lease_owner(work) or {}
        lease_id = owner.get("lease_id")
        if ((expected_lease_id is not None and expected_lease_id != lease_id)
                or (owner and owner["deadline"] <= time.time())):
            return {"stop_requested": False}
        try:
            lease_stop_file(work, lease_id).touch(exist_ok=False)
        except FileExistsError:
            pass
        return {"stop_requested": True}


def active_lease(work):
    if not work.is_dir():
        raise ValueError("需要当前有效的连接。")
    with lease_control(work):
        state, url = lease_snapshot(work)
        if state["state"] != "ready":
            raise ValueError("本次连接未就绪或已经结束。")
        return state["lease_id"], url
