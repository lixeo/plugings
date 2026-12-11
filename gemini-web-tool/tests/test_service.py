import asyncio
import io
import json
import sqlite3
import sys
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import gemini_cli
from gemini_web import AskError, GeminiWeb, Journal, START_URL
from server import codex_root_owner


QUESTION = '  中文\n\n"quotes" 和 \'引号\'；$(Get-Date)  \n'


class ScriptedBrowser:
    def __init__(self):
        self.pages = 0
        self.sends = 0
        self.fills = 0
        self.text = ""
        self.prepare = {}
        self.verify = {}
        self.frames = []
        self.click_error = False
        self.last_answer_page = None

    async def create(self):
        self.pages += 1
        return f"page-{self.pages}"

    async def inspect(self, page, phase, marker, expected_path=None):
        state = dict(kind="app", url=START_URL, home=True, users=0, models=0,
                     files=False, stop=False, editor=True, hasDraft=False)
        if phase == "prepare":
            return state | self.prepare
        if phase in {"verify", "focused"}:
            return state | {"draft": self.text, "send": True, "focused": True} | self.verify
        self.last_answer_page = page
        frame = self.frames[0] if self.frames else {"users": 1, "models": 1, "echo": self.text}
        if len(self.frames) > 1:
            self.frames.pop(0)
        if expected_path and frame.get("threadPath") != expected_path:
            return {"kind": "other"}
        return state | frame

    async def fill(self, page, url, marker, question):
        self.fills += 1
        self.text = question

    async def send(self, page, url, marker):
        self.sends += 1
        if self.click_error:
            raise AskError("TIMEOUT", "click acknowledgement lost")

    async def focus_send(self, page, url, marker):
        pass


class ServiceTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.browser = ScriptedBrowser()
        self.service = self.new_service()

    def new_service(self):
        return GeminiWeb(self.browser, Path(self.tmp.name), ready_timeout=0.03,
                         answer_timeout=0.12, interval=0.002, settle_time=0.005)

    async def error(self, code, submission="not_sent", question=QUESTION):
        with self.assertRaises(AskError) as caught:
            await self.service.ask(question)
        self.assertEqual((caught.exception.code, caught.exception.submission), (code, submission))
        return caught.exception

    async def test_exact_input_and_answer_may_equal_question(self):
        self.browser.frames = [
            {"users": 1, "echo": QUESTION},  # user echo only
            {"users": 1, "models": 1, "echo": QUESTION, "done": False, "answer": "截断"},
            {"users": 1, "models": 1, "echo": QUESTION, "done": True, "answer": QUESTION},
        ]
        self.assertEqual(await self.service.ask(QUESTION.replace("\n", "\r\n")), QUESTION)
        self.assertEqual((self.browser.text, self.browser.sends), (QUESTION, 1))
        self.assertEqual(await self.new_service().ask(QUESTION), QUESTION)
        self.assertEqual(self.browser.sends, 1)

    async def test_reject_existing_draft_turn_or_file(self):
        for state in [{"hasDraft": True}, {"users": 1}, {"models": 1}, {"files": True}, {"home": False}]:
            self.browser.prepare = state
            await self.error("PAGE_CHANGED")
        self.assertEqual((self.browser.fills, self.browser.sends), (0, 0))

    async def test_gate_and_changed_input(self):
        self.browser.prepare = {"kind": "gate"}
        self.assertEqual((await self.error("USER_ACTION_REQUIRED")).page, "page-1")
        self.browser.prepare = {}
        self.browser.verify = {"draft": QUESTION.strip()}
        await self.error("PAGE_CHANGED")
        self.assertEqual(self.browser.sends, 0)

    async def test_concurrent_client_cannot_submit(self):
        with self.service.lock():
            await self.error("BUSY")
        self.assertEqual(self.browser.pages, 0)

    async def test_lock_is_shared_by_separate_processes(self):
        script = (
            "from filelock import FileLock\n"
            "import sys\n"
            "with FileLock(sys.argv[1]):\n"
            " print('held', flush=True)\n"
            " sys.stdin.buffer.read(1)\n"
        )
        child = await asyncio.create_subprocess_exec(
            sys.executable, "-c", script, str(Path(self.tmp.name) / "browser.lock"),
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE)
        try:
            self.assertEqual((await asyncio.wait_for(child.stdout.readline(), 5)).strip(), b"held")
            await self.error("BUSY")
        finally:
            child.stdin.close()
            await asyncio.wait_for(child.wait(), 5)
        self.assertEqual(self.browser.pages, 0)

    async def test_timeout_restart_reads_same_page_once(self):
        self.browser.frames = [{"users": 1, "models": 1, "echo": QUESTION, "done": False, "answer": "半句"}]
        await self.error("TIMEOUT", "confirmed")
        self.service = self.new_service()
        self.browser.frames = [{"users": 1, "models": 1, "echo": QUESTION, "done": True, "answer": "完成"}]
        self.assertEqual(await self.service.ask(QUESTION), "完成")
        self.assertEqual((self.browser.pages, self.browser.fills, self.browser.sends), (1, 1, 1))

    async def test_shared_bots_recover_only_their_own_page_after_restart(self):
        original, second = uuid4(), uuid4()
        with self.service.database() as db:
            journal = Journal(db)
            journal.bind_legacy_owner(original)
            second_token = journal.scope_token(second)
        self.browser.frames = [{"users": 1, "echo": QUESTION, "done": False}]
        await self.error("TIMEOUT", "confirmed")
        self.browser.frames = [{"users": 1, "models": 1, "echo": QUESTION, "done": True, "answer": "第二个 bot"}]
        self.assertEqual(await self.new_service().ask(QUESTION, scope_token=second_token, shared=True), "第二个 bot")
        self.assertEqual(self.browser.last_answer_page, "page-2")
        self.browser.frames[0]["answer"] = "原 bot 的回复"
        self.assertEqual(await self.new_service().ask(QUESTION, owner=original, shared=True), "原 bot 的回复")
        self.assertEqual(self.browser.last_answer_page, "page-1")
        self.browser.frames[0]["answer"] = "第二个 bot"
        self.assertEqual(await self.new_service().ask(QUESTION, owner=second, shared=True), "第二个 bot")
        self.assertEqual((self.browser.last_answer_page, self.browser.pages, self.browser.sends), ("page-2", 2, 2))

    async def test_shared_unknown_or_mismatched_owner_cannot_read_or_submit(self):
        owner = uuid4()
        with self.service.database() as db:
            valid = Journal(db).scope_token(owner)
        for options, code in [
            ({}, "SCOPE_REQUIRED"),
            ({"scope_token": owner.hex + "." + "0" * 64}, "INVALID_SCOPE"),
            ({"scope_token": valid, "owner": uuid4()}, "INVALID_SCOPE"),
        ]:
            with self.assertRaises(AskError) as error:
                await self.service.ask(QUESTION, shared=True, **options)
            self.assertEqual((error.exception.code, error.exception.submission, error.exception.page),
                             (code, "not_sent", None))
        self.assertEqual((self.browser.pages, self.browser.sends), (0, 0))

    async def test_codex_scope_follows_the_calling_turn(self):
        home = Path(self.tmp.name)
        client = SimpleNamespace(clientInfo=SimpleNamespace(name="codex-mcp-client"),
                                 capabilities=SimpleNamespace(roots=None))
        session = SimpleNamespace(client_params=client)
        with patch.object(Path, "home", return_value=home):
            for bot in ("first", "second"):
                owner = uuid4()
                folder = home / ".orca" / "bots" / bot
                folder.mkdir(parents=True)
                (folder / "bot.json").write_text(json.dumps({"id": str(owner)}), encoding="utf-8")
                meta = SimpleNamespace(model_extra={"codex/sandbox-state": {"sandboxCwd": folder.as_uri()}})
                self.assertEqual(await codex_root_owner(SimpleNamespace(session=session, meta=meta)), owner)
            self.assertIsNone(await codex_root_owner(SimpleNamespace(session=session, meta=None)))

    async def test_lost_click_receipt_and_wrong_echo_never_resend(self):
        self.browser.click_error = True
        await self.error("TIMEOUT", "unknown")
        self.service = self.new_service()
        self.browser.frames = [{"users": 1, "echo": "另一条消息", "done": True, "answer": "旧回复"}]
        await self.error("PAGE_CHANGED", "unknown")
        self.browser.frames = [{"kind": "gate"}]
        await self.error("USER_ACTION_REQUIRED", "unknown")
        self.assertEqual((self.browser.pages, self.browser.sends), (1, 1))

    async def test_unrelated_or_second_turn(self):
        for frame in [{"users": 2}, {"models": 2}, {"unrelated": True}]:
            self.browser.frames = [frame]
            await self.error("PAGE_CHANGED", "unknown")
        self.assertEqual(self.browser.sends, 1)

    async def test_lost_focus_and_covered_button_do_not_send(self):
        for update in [{"focused": False}, {"covered": True}]:
            self.browser.verify = update
            await self.error("PAGE_CHANGED")
        self.assertEqual(self.browser.sends, 0)

    def test_existing_and_new_servers_share_receipts_across_upgrade(self):
        with sqlite3.connect(":memory:") as db:
            db.execute("CREATE TABLE pending (digest TEXT PRIMARY KEY, page TEXT UNIQUE, confirmed INTEGER, marker TEXT)")
            db.execute("INSERT INTO pending VALUES ('earlier', 'owned-tab', 1, 'nonce')")
            db.commit()
            journal = Journal(db)
            self.assertEqual(journal.lookup("earlier"), ("owned-tab", 1, "nonce", None))
            db.execute("INSERT INTO pending VALUES ('from-old-host', 'another-tab', 0)")
            self.assertEqual(journal.lookup("from-old-host"), ("another-tab", 0, None, None))
            journal.record_attempt("from-new-host", "third-tab", "new-nonce")
            self.assertEqual(db.execute("SELECT page FROM pending WHERE digest='from-new-host'").fetchone(), ("third-tab",))

    async def test_replay_will_not_read_another_thread(self):
        answer = {"users": 1, "models": 1, "echo": QUESTION, "done": True, "answer": "完成"}
        self.browser.frames = [answer | {"threadPath": "/app/original"}]
        self.assertEqual(await self.service.ask(QUESTION), "完成")
        self.browser.frames = [answer | {"threadPath": "/app/something-else"}]
        await self.error("PAGE_CHANGED", "confirmed")
        self.assertEqual(self.browser.sends, 1)

    async def test_cancelled_call_preserves_submit_record(self):
        started = asyncio.Event()

        async def clicking(*_):
            started.set()
            await asyncio.Future()

        self.browser.send = clicking
        task = asyncio.create_task(self.service.ask(QUESTION))
        await started.wait()
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.browser.frames = [{"users": 1, "models": 1, "echo": QUESTION, "done": True, "answer": "完成"}]
        self.assertEqual(await self.new_service().ask(QUESTION), "完成")
        self.assertEqual(self.browser.pages, 1)


class SharedCliTests(unittest.TestCase):
    def test_json_stdin_uses_the_same_receipt_as_mcp(self):
        browser = ScriptedBrowser()
        browser.frames = [{"users": 1, "models": 1, "echo": QUESTION, "done": True, "answer": "本地夹具回答"}]
        owner = uuid4()
        with tempfile.TemporaryDirectory() as temp:
            service = GeminiWeb(browser, Path(temp), interval=0.002, settle_time=0)
            request = (json.dumps(QUESTION, ensure_ascii=False) + "\r\n").encode("utf-8")
            with (io.TextIOWrapper(io.BytesIO(request), encoding="utf-8") as stdin,
                  io.TextIOWrapper(io.BytesIO(), encoding="utf-8") as stdout,
                  io.TextIOWrapper(io.BytesIO(), encoding="utf-8") as stderr, ExitStack() as patches):
                patches.enter_context(patch.multiple(sys, argv=["gemini-web", "--stdin-json"],
                                                     stdin=stdin, stdout=stdout, stderr=stderr))
                patches.enter_context(patch.object(gemini_cli, "bot_owner", return_value=owner))
                patches.enter_context(patch.object(gemini_cli, "GeminiWeb", return_value=service))
                self.assertEqual(gemini_cli.main(), 0)
                stdout.flush()
                self.assertEqual(stdout.buffer.getvalue().decode().rstrip("\r\n"), "本地夹具回答")
            same_bot_reply = asyncio.run(service.ask(QUESTION, owner=owner, shared=True))
            self.assertEqual(same_bot_reply, "本地夹具回答")
            self.assertEqual((browser.text, browser.pages, browser.sends), (QUESTION, 1, 1))


if __name__ == "__main__":
    unittest.main()
