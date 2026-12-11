import asyncio
import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import sqlite3
import subprocess
import time
from contextlib import closing
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import url2pathname
from uuid import UUID

from filelock import FileLock, Timeout as LockTimeout


VERSION = "1.8.0"
ROOT = Path(__file__).resolve().parent
START_URL = "https://gemini.google.com/app"
PROBE = (ROOT / "page.js").read_text(encoding="utf-8")
PAGE_ID = re.compile(r"[A-Za-z0-9_-]{1,160}\Z")
_PS_SINGLE_QUOTES = re.compile(r"['\u2018\u2019\u201a\u201b]")


def powershell_string(value):
    return "'" + _PS_SINGLE_QUOTES.sub(lambda match: match.group(0) * 2, str(value)) + "'"


class AskError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.page = None
        self.submission = "not_sent"
        self.signals = {}

    def details(self):
        info = {"code": self.code, "submission": self.submission, "message": str(self)}
        context = getattr(self, "context", {})
        if self.submission != "not_sent":
            info["answer_status"] = "unknown"
            info["recovery"] = "在同一 bot 下传入相同问题只会查看原标签页。"
            if "task_id" in context:
                info["recovery"] = "在同一 bot 下只传相同 task_id 和 turn 找回结果。"
        if self.page:
            info["page_id"] = self.page
        if self.signals:
            info["desktop_signals" if "task_id" in context else "page_signals"] = self.signals
        info.update(context)
        return info


def page_changed(message="页面控件或会话已变化，请检查专用标签页。"):
    return AskError("PAGE_CHANGED", message)


def normalized(text):
    return text.replace("\r\n", "\n").replace("\r", "\n")


def bot_owner(directory):
    """Resolve a local Orca bot home or one of its subdirectories."""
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
    if not isinstance(uri, str):
        return None
    try:
        location = urlsplit(uri)
        if location.scheme == "file" and location.netloc in ("", "localhost"):
            return bot_owner(url2pathname(location.path))
    except (OSError, ValueError):
        pass
    return None


async def codex_root_owner(context):
    # Read the calling turn's cwd or roots, never the server process's cwd.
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


class OrcaBrowser:
    start_url = START_URL

    def __init__(self):
        self.worktree = "path:" + str(ROOT)
        self.exe = os.environ.get("ORCA_CLI_COMMAND") or shutil.which("orca.exe" if os.name == "nt" else "orca-ide")
        if not self.exe and os.name == "nt":
            local = os.environ.get("LOCALAPPDATA")
            candidate = Path(local or "") / "Programs/orca/resources/bin/orca.exe"
            if local and candidate.is_file():
                self.exe = str(candidate)

    async def command(self, *args, stdin=None, timeout=20):
        if not self.exe:
            raise AskError("BROWSER_UNAVAILABLE", "找不到 Orca CLI。请在这台机器上安装或启动 Orca。")
        try:
            proc = await asyncio.create_subprocess_exec(
                self.exe, *args, "--worktree", self.worktree, "--environment", "local", "--json",
                cwd=ROOT, stdin=asyncio.subprocess.PIPE if stdin is not None else asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
        except OSError:
            raise AskError("BROWSER_UNAVAILABLE", "无法启动本机 Orca CLI。") from None
        try:
            data, _ = await asyncio.wait_for(proc.communicate(stdin), timeout)
        except TimeoutError:
            raise AskError("TIMEOUT", "Orca 浏览器操作超时。") from None
        finally:
            if proc.returncode is None:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
                await proc.wait()
        try:
            envelope = json.loads(data)
        except (ValueError, UnicodeError):
            raise AskError("BROWSER_UNAVAILABLE", "Orca 没有返回可识别的结果。") from None
        if envelope.get("ok") is True:
            return envelope["result"]
        code = (envelope.get("error") or {}).get("code", "")
        if code in {"browser_dialog_open", "browser_dialog_opened", "browser_user_composing",
                    "browser_focus_guard_unavailable", "browser_file_chooser_opened"}:
            raise AskError("USER_ACTION_REQUIRED", "请在专用标签页检查浏览器提示，再继续。")
        if "timeout" in code:
            raise AskError("TIMEOUT", "Orca 浏览器操作超时。")
        if code.startswith("browser_") and code != "browser_host_unavailable":
            raise page_changed()
        raise AskError("BROWSER_UNAVAILABLE", "Orca 无法操作项目的专用标签页，请确认桌面和项目已打开。")

    async def create(self):
        result = await self.command("tab", "create", "--url", self.start_url)
        page = result.get("browserPageId")
        if not isinstance(page, str) or not PAGE_ID.fullmatch(page):
            raise AskError("BROWSER_UNAVAILABLE", "Orca 没有返回新建标签页的标识。")
        return page

    async def inspect(self, page, phase, marker, expected_path=None):
        options = json.dumps({"startUrl": self.start_url, "phase": phase, "marker": marker,
                              "expectedPath": expected_path})
        result = await self.command("eval", "--page", page, "--expression", f"({PROBE})({options})")
        state = result.get("result")
        if isinstance(state, str):
            try:
                state = json.loads(state)
            except ValueError:
                raise page_changed() from None
        if not isinstance(state, dict) or not isinstance(state.get("kind"), str):
            raise page_changed()
        return state

    async def fill(self, page, url, marker, question):
        # Orca removes exactly one terminating newline from --value-stdin.
        await self.command("fill", "--page", page, "--expect-url", url,
                           "--selector", f'[data-gw-editor="{marker}"]', "--value-stdin",
                           stdin=(question + "\n").encode("utf-8"))

    async def focus_send(self, page, url, marker):
        await self.command("focus", "--page", page, "--expect-url", url,
                           "--selector", f'button[data-gw-send="{marker}"],[role=button][data-gw-send="{marker}"]')

    async def send(self, page, url, marker):
        # Native keyboard activation of the checked, focused Send button.
        # A space on a displaced text caret cannot itself submit that field.
        result = await self.command("keypress", "--page", page, "--expect-url", url, "--key", "Space")
        effects = result.get("effects") or {}
        if effects.get("passkeyRequest") or effects.get("newTabs") or effects.get("popups"):
            raise AskError("USER_ACTION_REQUIRED", "浏览器报告新的弹窗或验证提示，请在专用标签页检查。")


class Journal:
    """Local submission receipts contain no question or answer text."""

    def __init__(self, db, *, initialize=True):
        self.db = db
        if not initialize:
            return
        with db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("CREATE TABLE IF NOT EXISTS key_material (id INTEGER PRIMARY KEY, secret BLOB NOT NULL)")
            db.execute("INSERT OR IGNORE INTO key_material VALUES (1, randomblob(32))")
            db.execute("CREATE TABLE IF NOT EXISTS legacy_owner (id INTEGER PRIMARY KEY CHECK (id=1), owner TEXT NOT NULL)")
            # Existing stdio clients may outlive a server update. Keep the
            # three-column pending layout their positional INSERT expects.
            db.execute("CREATE TABLE IF NOT EXISTS pending (digest TEXT PRIMARY KEY, page TEXT UNIQUE, confirmed INTEGER)")
            db.execute("CREATE TABLE IF NOT EXISTS turn_info (digest TEXT PRIMARY KEY, marker TEXT, thread_path TEXT)")
            columns = {row[1] for row in db.execute("PRAGMA table_info(pending)")}
            if "marker" in columns:
                path_column = "thread_path" if "thread_path" in columns else "NULL"
                db.execute(f"INSERT OR REPLACE INTO turn_info SELECT digest, marker, {path_column} FROM pending")
                db.execute("ALTER TABLE pending DROP COLUMN marker")
                if "thread_path" in columns:
                    db.execute("ALTER TABLE pending DROP COLUMN thread_path")

    def key(self):
        return self.db.execute("SELECT secret FROM key_material WHERE id=1").fetchone()[0]

    def scope_token(self, owner):
        signature = hmac.digest(self.key(), b"bot-scope\0" + owner.bytes, "sha256")
        return f"{owner.hex}.{signature.hex()}"

    def token_owner(self, token):
        if isinstance(token, str) and re.fullmatch(r"[0-9a-f]{32}\.[0-9a-f]{64}", token):
            owner = UUID(hex=token[:32])
            if hmac.compare_digest(token, self.scope_token(owner)):
                return owner
        raise AskError("INVALID_SCOPE", "请在当前 bot 的主目录重新取得本机回执标识。")

    def resolve_owner(self, owner, token, required):
        if token is not None:
            signed = self.token_owner(token)
            if owner is not None and signed != owner:
                raise AskError("INVALID_SCOPE", "回执标识与当前 bot 的工作区不匹配。")
            owner = signed
        if required and owner is None:
            raise AskError("SCOPE_REQUIRED", "请在自己的 Orca bot 主目录运行工具说明中的 --receipt-scope 命令，"
                           "把输出作为 receipt_scope 再调用。")
        return owner

    def bind_legacy_owner(self, owner):
        with self.db:
            self.db.execute("INSERT OR IGNORE INTO legacy_owner VALUES (1, ?)", (owner.hex,))
            if self.db.execute("SELECT owner FROM legacy_owner WHERE id=1").fetchone()[0] != owner.hex:
                raise ValueError("旧回执已绑定其他 bot。")

    def fingerprint(self, question, owner=None):
        key = self.key()
        if owner is not None:
            # The old single-bot server can stay alive with its original digest.
            legacy = self.db.execute("SELECT owner FROM legacy_owner WHERE id=1").fetchone()
            if not legacy or legacy[0] != owner.hex:
                key = hmac.digest(key, b"bot-receipts\0" + owner.bytes, "sha256")
        return hashlib.blake2b(question.encode("utf-8"), key=key, digest_size=32).hexdigest()

    def lookup(self, digest):
        return self.db.execute("SELECT page, confirmed, marker, thread_path FROM pending LEFT JOIN turn_info "
                               "USING (digest) WHERE digest=?", (digest,)).fetchone()

    def record_attempt(self, digest, page, marker):
        with self.db:
            self.db.execute("INSERT INTO pending (digest, page, confirmed) VALUES (?, ?, 0)", (digest, page))
            self.db.execute("INSERT OR REPLACE INTO turn_info (digest, marker) VALUES (?, ?)", (digest, marker))

    def confirm(self, digest, thread_path):
        with self.db:
            self.db.execute("UPDATE pending SET confirmed=1 WHERE digest=?", (digest,))
            self.db.execute("INSERT INTO turn_info (digest, thread_path) VALUES (?, ?) "
                            "ON CONFLICT(digest) DO UPDATE SET thread_path=excluded.thread_path", (digest, thread_path))

    def forget(self, page):
        with self.db:
            self.db.execute("DELETE FROM turn_info WHERE digest=(SELECT digest FROM pending WHERE page=?)", (page,))
            return self.db.execute("DELETE FROM pending WHERE page=?", (page,)).rowcount == 1


class GeminiWeb:
    def __init__(self, browser=None, directory=None, ready_timeout=25, answer_timeout=120,
                 interval=0.45, settle_time=1.2):
        self.browser = browser or OrcaBrowser()
        self.directory = directory or ROOT / ".gemini-state"
        self.ready_timeout = ready_timeout
        self.answer_timeout = answer_timeout
        self.interval = interval
        self.settle_time = settle_time

    def lock(self):
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        return FileLock(self.directory / "browser.lock", timeout=0)

    def database(self):
        con = sqlite3.connect(self.directory / "pending.sqlite3", timeout=5.0)
        try:
            con.execute("PRAGMA busy_timeout=5000")
            con.execute("PRAGMA journal_mode=WAL")
        except Exception:
            con.close()
            raise
        return closing(con)

    async def read(self, page, phase, marker, expected_path=None):
        state = await self.browser.inspect(page, phase, marker, expected_path)
        kind = state["kind"]
        if kind == "gate":
            raise AskError("USER_ACTION_REQUIRED", "请本人在专用标签页完成登录、验证或同意提示。")
        if kind == "site_error":
            raise AskError("SITE_ERROR", "Gemini 页面显示服务错误或用量限制，请检查专用标签页。")
        if kind not in {"app", "loading"}:
            raise page_changed("专用标签页已离开 Gemini 提问界面。")
        return state

    async def composer(self, page, marker, phase, question):
        deadline = time.monotonic() + self.ready_timeout
        while True:
            state = await self.read(page, phase, marker)
            if state["kind"] == "app":
                if not state["home"] or state["users"] or state["models"] or state["files"] or state["stop"]:
                    raise page_changed("专用标签页已有对话、文件或活动回复，请检查该标签页。")
                if state["editor"]:
                    if phase == "prepare":
                        if state["hasDraft"]:
                            raise page_changed("专用标签页已有草稿，已保留原文。")
                        return state["url"]
                    if state.get("draft") is None or normalized(state["draft"]) != question:
                        raise page_changed("输入框内的文本与本次问题不一致，已停止提交。")
                    if state.get("covered"):
                        raise page_changed("发送按钮被遮挡，已停止提交。")
                    if phase == "focused" and not state.get("focused"):
                        raise page_changed("发送按钮未获得键盘焦点，已停止提交。")
                    if state.get("send"):
                        return state["url"]
            if time.monotonic() >= deadline:
                if state.get("login"):
                    raise AskError("USER_ACTION_REQUIRED", "页面要求登录，请本人在专用标签页操作。")
                if state["kind"] == "app":
                    raise page_changed("未能唯一识别 Gemini 输入框或可用的发送按钮。")
                raise AskError("TIMEOUT", "等待 Gemini 提问页面超时。")
            await asyncio.sleep(self.interval)

    async def response(self, question, page, marker, journal, digest):
        deadline = time.monotonic() + self.answer_timeout
        _, confirmed, _, thread_path = journal.lookup(digest)
        candidate, since = None, 0
        while True:
            state = await self.read(page, "answer", marker, thread_path)
            if state.get("users", 0) > 1 or state.get("models", 0) > 1 or state.get("unrelated"):
                raise page_changed("标签页出现其他轮次，无法唯一确定本轮回复。")
            echo = state.get("echo")
            if echo is not None and normalized(echo) != question:
                raise page_changed("网页回显与本次问题不一致。")
            if echo is not None and (not confirmed or (not thread_path and state.get("threadPath"))):
                thread_path = state.get("threadPath")
                journal.confirm(digest, thread_path)
                confirmed = True
            answer = state.get("answer") if echo is not None and state.get("done") else None
            now = time.monotonic()
            if answer and answer == candidate and now - since >= self.settle_time:
                return answer
            if answer != candidate:
                candidate, since = answer, now
            if now >= deadline:
                err = AskError("TIMEOUT", "等待本轮完整回答超时，请查看专用标签页。")
                err.signals = {"draft_visible": bool(state.get("hasDraft")),
                               "matching_echo": echo is not None, "trusted_button_activation": state.get("trustedActivation")}
                raise err
            await asyncio.sleep(self.interval)

    async def ask(self, question, *, owner=None, scope_token=None, shared=False):
        if not isinstance(question, str) or not question.strip():
            raise AskError("INVALID_INPUT", "question 必须是非空文本。")
        question = normalized(question)
        try:
            question.encode("utf-8")
        except UnicodeEncodeError:
            raise AskError("INVALID_INPUT", "question 必须是有效的 Unicode 文本。") from None
        page = None
        submission = "not_sent"
        try:
            with self.lock(), self.database() as db:
                journal = Journal(db)
                owner = journal.resolve_owner(owner, scope_token, shared)
                digest = journal.fingerprint(question, owner)
                pending = journal.lookup(digest)
                if pending:
                    page, confirmed, marker, _ = pending
                    submission = "confirmed" if confirmed else "unknown"
                else:
                    marker = secrets.token_hex(16)
                    page = await self.browser.create()
                    url = await self.composer(page, marker, "prepare", question)
                    await self.browser.fill(page, url, marker, question)
                    url = await self.composer(page, marker, "verify", question)
                    await self.browser.focus_send(page, url, marker)
                    url = await self.composer(page, marker, "focused", question)
                    # Commit before the click, including the case where the
                    # transport dies between dispatch and acknowledgement.
                    journal.record_attempt(digest, page, marker)
                    submission = "unknown"
                    await self.browser.send(page, url, marker)
                try:
                    answer = await self.response(question, page, marker, journal, digest)
                finally:
                    if journal.lookup(digest)[1]:
                        submission = "confirmed"
                # Retain the receipt because a disconnected client can lose
                # even a successful MCP reply. Duplicate calls only re-read.
                return answer
        except LockTimeout:
            raise AskError("BUSY", "本机已有 Gemini 调用进行中。当前调用尚未发送。") from None
        except sqlite3.Error as exc:
            code = getattr(exc, "sqlite_errorname", "SQLITE_ERROR")
            err = AskError("LOCAL_ERROR", f"提交记录数据库操作失败（{code}），请检查空间、权限和服务版本。")
        except OSError:
            err = AskError("LOCAL_ERROR", "无法读写本机的提交记录，请检查项目目录。")
        except AskError as exc:
            err = exc
        err.page = page
        err.submission = submission
        raise err
