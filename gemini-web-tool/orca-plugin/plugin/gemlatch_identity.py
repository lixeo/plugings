"""Keep GemLatch receipts scoped to the caller's Orca bot or assigned worker."""
import asyncio
import hmac
import json
import os
import re
import shutil
import sqlite3
import subprocess
from contextlib import closing
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import url2pathname
from uuid import UUID


VERSION = "1.8.0"
_PS_SINGLE_QUOTES = re.compile(r"['\u2018\u2019\u201a\u201b]")


def powershell_string(value):
    return "'" + _PS_SINGLE_QUOTES.sub(lambda match: match.group(0) * 2, str(value)) + "'"


class AskError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code

    def details(self):
        return {"code": self.code, "submission": "not_sent", "message": str(self)}


def bot_owner(directory):
    """Resolve the bot ID from Orca's local bot profile, including subdirectories."""
    try:
        homes = (Path.home() / ".orca" / "bots").resolve()
        candidate = Path(directory)
        if not candidate.is_absolute() or not candidate.is_relative_to(homes):
            return None
        relative = candidate.resolve().relative_to(homes)
        if relative.parts:
            profile = homes / relative.parts[0] / "bot.json"
            return UUID(str(json.loads(profile.read_text(encoding="utf-8-sig"))["id"]))
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def file_root_owner(uri):
    if isinstance(uri, str):
        try:
            location = urlsplit(uri)
            if location.scheme == "file" and location.netloc in ("", "localhost"):
                return bot_owner(url2pathname(location.path))
        except (OSError, ValueError):
            pass
    return None


async def codex_root_owner(context):
    """Use the Codex turn's cwd or roots. The server cwd is a host detail."""
    params = context.session.client_params
    if not params or "codex" not in params.clientInfo.name.lower():
        return None
    meta = context.meta.model_extra if context.meta else {}
    for key in ("codex/sandbox-state", "codex/sandbox-state-meta"):
        state = (meta or {}).get(key)
        if isinstance(state, dict):
            return file_root_owner(state.get("sandboxCwd"))
    if params.capabilities.roots is None:
        return None
    try:
        roots = await asyncio.wait_for(context.session.list_roots(), 3)
    except Exception:
        return None
    owners = {file_root_owner(str(root.uri)) for root in roots.roots}
    return owners.pop() if len(owners) == 1 else None


class ScopeStore:
    def __init__(self, directory):
        self.directory = directory

    def database(self):
        con = sqlite3.connect(self.directory / "orca-plugin-scope.sqlite3", timeout=8)
        try:
            con.execute("PRAGMA busy_timeout=8000")
            con.execute("PRAGMA journal_mode=WAL")
        except Exception:
            con.close()
            raise
        return closing(con)

    def token(self, owner, *, worker=False):
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        with self.database() as db:
            return Journal(db).token(owner, worker=worker)


class Journal:
    def __init__(self, db):
        with db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("CREATE TABLE IF NOT EXISTS key_material (id INTEGER PRIMARY KEY, secret BLOB NOT NULL)")
            db.execute("INSERT OR IGNORE INTO key_material VALUES (1, randomblob(32))")
            self.secret = db.execute("SELECT secret FROM key_material WHERE id=1").fetchone()[0]

    def token(self, owner, *, worker=False):
        purpose = b"native-worker\0" if worker else b"bot-scope\0"
        signature = hmac.digest(self.secret, purpose + owner.bytes, "sha256").hex()
        prefix = "worker." if worker else ""
        return f"{prefix}{owner.hex}.{signature}"


def resolve_native_owner(journal, owner, token):
    if token is not None:
        match = re.fullmatch(r"(worker\.)?([0-9a-f]{32})\.[0-9a-f]{64}", token)
        if match:
            verified = UUID(hex=match[2])
            if owner in (None, verified) and hmac.compare_digest(journal.token(verified, worker=bool(match[1])), token):
                return verified
        raise AskError("INVALID_SCOPE", "请在当前 bot 的主目录重新取得本机回执标识。")
    if owner is None:
        raise AskError("SCOPE_REQUIRED", "请在自己的 Orca bot 主目录运行工具说明中的 --receipt-scope 命令，"
                       "把输出作为 receipt_scope 再调用。")
    return owner


def worker_scope(service, dispatch_id):
    """Issue a scope only to the current Orca worker in its assigned workspace."""
    session = os.getenv("ORCA_AGENT_SESSION_ID", "").removeprefix("orca_session_id:")
    handle = os.getenv("ORCA_TERMINAL_HANDLE", "")
    cwd = Path.cwd().resolve()
    failure = AskError("SCOPE_REQUIRED", "需要本次 Orca 派单的工作终端和原工作区。")
    if (not re.fullmatch(r"ctx_[0-9a-f]+", dispatch_id) or not handle.startswith("structworker_") or
            not re.fullmatch(r"[0-9a-f-]{36}", session) or bot_owner(cwd)):
        raise failure
    orca = os.environ.get("ORCA_CLI_COMMAND") or shutil.which("orca.exe")
    if not orca:
        candidate = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs/orca/resources/bin/orca.exe"
        orca = str(candidate) if candidate.is_absolute() and candidate.is_file() else None
    if not orca:
        raise failure
    try:
        owner = UUID(session)
        raw = subprocess.run([orca, "orchestration", "worker-show", "--dispatch", dispatch_id,
                              "--environment", "local", "--json", "--full"], capture_output=True, check=True, timeout=12)
        data = json.loads(raw.stdout)["result"]
        assignment, worker = data["dispatch"], data["worker"]
        root = worker["worktreeId"].split("::", 1)[1]
        if (assignment["id"] != dispatch_id or assignment["status"] != "dispatched" or assignment.get("capabilityRevokedAt")
                or assignment["assigneeHandle"] != handle or worker["agentTerminalHandle"] != handle
                or not assignment["assigneePaneKey"].startswith(f"structured-agent-session-{owner}:")
                or not Path(root).is_absolute() or not cwd.is_relative_to(Path(root).resolve())):
            raise failure
    except (OSError, subprocess.SubprocessError, ValueError, TypeError, KeyError, IndexError):
        raise failure from None
    return service.token(owner, worker=True)
