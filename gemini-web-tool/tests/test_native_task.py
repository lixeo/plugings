"""Native UI contracts below are synthetic. The live post-consent layout is unverified."""
import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from gemini_web import AskError, GeminiWeb, Journal, START_URL
from native_cua import CuaTask, Surface, name
from native_task import dispatch, inbox_id, worker_token
from verify_native_page import verify_receipt_page


class TaskFixture(CuaTask):
    source = "offline Cua fixture"

    def __init__(self):
        self.window = {"pid": 12, "window_id": 123}
        self.version = "fixture"
        self.route = START_URL
        self.task_mode = self.menu = self.neon = self.gate = False
        self.enabled = True
        self.draft = ""
        self.turns = {}
        self.sends = self.opens = 0
        self.after_send = "completed"
        self.on_fill = None
        self.file_text = "<!doctype html>\n  <p>fixture</p>  \n"

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        pass

    async def connect(self, launch):
        self.opens += 1

    async def read(self):
        elements = []
        def node(role, label="", parent=None, **fields):
            index = len(elements)
            elements.append({"element_index": index, "element_token": str(index), "parent_index": parent,
                             "role": role, "label": label, "enabled": True, **fields})
            return index
        doc = node("Document", "Google Gemini", value=self.route)
        sidebar = node("Group", "Side Navigation", doc)
        node("Hyperlink", "New chat", sidebar, value=START_URL)
        for route in self.turns:
            node("Hyperlink", "Native task", sidebar, value=route)
        main = node("Group", "", doc)
        if self.gate:
            for label in ("Tasks tailored to you", "Works on your behalf", "Supervise sensitive tasks"):
                node("Text", label, main)
            for label in ("No thanks", "Continue"):
                node("Button", label, main)
        else:
            for wire, state in self.turns.get(self.route, []):
                node("Heading", "You said " + wire, main)
                answer = node("Group", "Task result", main)
                node("Text", "Task completed", answer)
                node("Edit", "intervals.html", answer, value=self.file_text)
                if state != "prose":
                    progress = node("Group", "Task progress", main)
                    text = {"completed": "Task completed", "running": "In progress",
                            "needs_user": "Needs your input", "failed": "Task failed"}[state]
                    node("Status", text, progress)
            editor = node("Group", "", main)
            node("Edit", "Enter a prompt for Gemini", editor, value=self.draft + "\n")
            node("Button", "Open mode picker, currently " + ("Neon" if self.neon else "Hydrogen"), editor)
            node("Button", "Send", editor, enabled=bool(self.draft))
            node("Button", "Chat", main, selected=not self.task_mode)
            node("Button", "Task", main, selected=self.task_mode)
            if self.menu:
                node("RadioButton", "Deeper analysis 4 Neon", main, selected=self.neon, enabled=self.enabled)
                node("RadioButton", "Everyday help 4 Hydrogen", main, selected=not self.neon)
        return Surface(dict(elements=elements, elements_complete=True, ui_tree_revision="synthetic"))

    async def wait(self, test, message, timeout=8):
        s = await self.read()
        if not test(s):
            raise AskError("NATIVE_UI_CHANGED", message)
        return s

    async def action(self, method, s, node, **args):
        if not node or not node.get("enabled"):
            raise AskError("NATIVE_UI_CHANGED", "Fixture control is unavailable")
        label = name(node)
        if method == "set_value":
            self.draft = args["value"]
            if self.on_fill:
                self.on_fill()
        elif label == "Task":
            self.task_mode = True
        elif label.startswith("Open mode picker"):
            self.menu = not self.menu
        elif node["role"] == "RadioButton":
            self.neon, self.menu = True, False
        elif label == "Send":
            self.sends += 1
            if self.after_send == "lost":
                raise AskError("DRIVER_UNAVAILABLE", "fixture lost action acknowledgement")
            if self.after_send == "gate":
                self.gate = True
                return
            if self.route == START_URL:
                self.route = "https://gemini.google.com/tasks/fixture-" + str(self.sends)
            self.turns.setdefault(self.route, []).append((self.draft, self.after_send))
            self.draft = ""
        elif node["role"] == "Hyperlink":
            self.route = node["value"]
            self.task_mode = self.route != START_URL
        else:
            raise AssertionError((method, label))


class NativeTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.svc = GeminiWeb(directory=Path(folder.name))
        self.ui = TaskFixture()
        self.a, self.b = uuid4(), uuid4()

    async def call(self, prompt=None, turn=1, task="same", owner=None):
        return await dispatch(self.svc, task, turn, prompt, owner=owner or self.a,
                              driver_factory=lambda: self.ui, wait_seconds=0)

    async def test_two_turns_exact_artifact_restart_and_collision(self):
        a = await self.call("Plan a synthetic page")
        self.assertEqual(a["status"], "completed")
        self.assertTrue(a["mode_before"]["selected"] and a["model_after"]["checked"])
        self.assertEqual(a["native_task_id"], "fixture-1")
        b = await self.call("Write the page", 2)
        self.assertEqual(a["native_view_url"], b["native_view_url"])
        self.assertEqual(b["output"]["files"], [{"filename": "intervals.html", "content": self.ui.file_text}])
        self.svc = GeminiWeb(directory=self.svc.directory)
        calls = self.ui.opens
        self.assertEqual(await self.call(turn=2), b)
        self.assertEqual(await self.call("Write the page", 2), b)
        with self.assertRaisesRegex(AskError, "不同的派单"):
            await self.call("Other content", 2)
        self.assertEqual(self.ui.opens, calls)
        self.assertEqual(self.ui.sends, 2)
        with self.assertRaisesRegex(AskError, "没有该原生"):
            await self.call(owner=self.b)
        other = await self.call("Plan a synthetic page", owner=self.b)
        self.assertNotEqual(other["native_view_url"], a["native_view_url"])

    async def test_unknown_is_never_resent_or_reused_by_other_owner(self):
        self.ui.after_send = "lost"
        first = await self.call("Test recovery")
        self.assertEqual(first["submission"], "unknown")
        self.svc = GeminiWeb(directory=self.svc.directory)
        self.assertEqual((await self.call("Test recovery"))["submission"], "unknown")
        self.assertEqual((await self.call("Other input", owner=self.b))["code"], "BUSY")
        self.assertEqual(self.ui.sends, 1)

    async def test_reviewed_window_release_preserves_unknown_and_prevents_resend(self):
        self.ui.after_send = "lost"
        await self.call("One")
        with self.assertRaisesRegex(AskError, "没有该原生"):
            await dispatch(self.svc, "same", owner=self.b, release_window=True)
        released = await dispatch(self.svc, "same", owner=self.a, release_window=True)
        self.assertEqual((released["submission"], released["window_released"]), ("unknown", True))
        self.ui.draft = ""
        self.ui.after_send = "completed"
        self.assertEqual((await self.call("Other", owner=self.b))["status"], "completed")
        self.assertEqual((await self.call("One"))["submission"], "unknown")
        self.assertEqual(self.ui.sends, 2)

    async def test_worker_scope_separate_from_other_bots_and_legacy(self):
        self.svc.directory.mkdir(exist_ok=True)
        with self.svc.database() as db:
            journal = Journal(db)
            own_token = worker_token(journal, self.a)
            with self.assertRaises(AskError):
                journal.resolve_owner(None, own_token, True)
        for other, token in [(self.b, own_token), (None, own_token + "0")]:
            with self.assertRaisesRegex(AskError, "范围无效"):
                await dispatch(self.svc, "worker-test", owner=other, scope_token=token)
        with self.assertRaisesRegex(AskError, "没有该原生"):
            await dispatch(self.svc, "worker-test", scope_token=own_token)

    async def test_real_gate_shape_read_only_then_recover_original(self):
        self.ui.after_send = "gate"
        a = await self.call("Test gate")
        self.assertEqual((a["status"], a["submission"]), ("needs_user", "unknown"))
        self.assertEqual(a, await self.call())
        self.assertEqual(a, await self.call("Test gate"))
        self.ui.gate = False
        restored = await self.call()
        self.assertEqual(restored["observation_code"], "DRAFT_RESTORED")
        self.assertEqual((restored["submission"], self.ui.sends), ("unknown", 1))
        self.ui.route = "https://gemini.google.com/tasks/after-consent"
        self.ui.turns[self.ui.route] = [(self.ui.draft, "running")]
        self.ui.draft = ""
        b = await self.call()
        self.assertEqual((b["status"], b["submission"]), ("running", "confirmed"))
        self.assertNotIn("code", b)
        self.assertEqual(self.ui.sends, 1)

    async def test_assistant_text_cannot_complete_a_task(self):
        self.ui.after_send = "prose"
        a = await self.call("Test status")
        self.assertEqual(a["status"], "submitted")
        self.assertNotIn("output", a)
        with self.assertRaisesRegex(AskError, "上一轮"):
            await self.call("Next task", 2)
        self.ui.task_mode = False
        self.ui.turns[self.ui.route][0] = (self.ui.turns[self.ui.route][0][0], "completed")
        self.assertEqual((await self.call())["status"], "submitted")

    async def test_terminal_with_model_fallback_withholds_output(self):
        self.ui.after_send = "running"
        await self.call("Check model")
        wire, _ = self.ui.turns[self.ui.route][0]
        self.ui.turns[self.ui.route][0] = (wire, "completed")
        self.ui.neon = False
        r = await self.call("Check model")
        self.assertNotEqual(r["status"], "completed")
        self.assertEqual(r["submission"], "confirmed")
        self.assertEqual(r["observation_code"], "MODEL_FALLBACK")
        self.assertNotIn("output", r)
        self.assertEqual(self.ui.sends, 1)

    async def test_failed_task_confirmed_with_independent_model_check(self):
        self.ui.after_send = "failed"
        a = await self.call("Test provider")
        self.assertEqual((a["status"], a["submission"], a["code"]), ("failed", "confirmed", "PROVIDER_ERROR"))
        self.assertNotIn("output", a)

    async def test_disabled_model_and_foreign_draft_not_sent(self):
        self.ui.enabled = False
        self.assertEqual((await self.call("Test draft"))["code"], "MODEL_UNAVAILABLE")
        self.ui.enabled = True
        self.ui.draft = "Private unrelated draft"
        result = await self.call("Test draft")
        self.assertEqual(result["submission"], "not_sent")
        self.assertEqual(self.ui.draft, "Private unrelated draft")
        self.assertEqual(self.ui.sends, 0)

    async def test_own_prepared_draft_can_recover_only_on_original_view(self):
        self.ui.on_fill = lambda: setattr(self.ui, "task_mode", False)
        a = await self.call("Test identical draft")
        self.assertEqual((a["submission"], self.ui.sends), ("not_sent", 0))
        self.ui.on_fill = None
        self.ui.task_mode = True
        self.ui.window["window_id"] += 1
        self.assertEqual((await self.call("Test identical draft"))["submission"], "not_sent")
        self.ui.window["window_id"] -= 1
        self.assertEqual((await self.call("Test identical draft"))["status"], "completed")
        self.assertEqual(self.ui.sends, 1)

    async def test_extra_human_turn_and_shared_window_lock(self):
        a = await self.call("Plan")
        self.ui.turns[a["native_view_url"]].append(("User input from outside", "completed"))
        self.assertEqual((await self.call("Write", 2))["submission"], "not_sent")
        with self.svc.lock(), self.assertRaisesRegex(AskError, "已有提交者"):
            await self.call("Blocked", task="independent")
        self.assertEqual(self.ui.sends, 1)

    async def test_two_senders_forward_same_id_to_one_inbox(self):
        sender_a = inbox_id("bot:" + str(self.a), "sample")
        sender_b = inbox_id("bot:" + str(self.b), "sample")
        self.assertNotEqual(sender_a, sender_b)
        a = await self.call("One", task=sender_a)
        b = await self.call("Two", task=sender_b)
        self.assertNotEqual(a["native_view_url"], b["native_view_url"])
        self.assertEqual(await self.call(task=inbox_id("bot:" + str(self.a), "sample")), a)
        self.assertEqual(self.ui.sends, 2)

    async def test_browser_verification_requires_exact_reviewed_receipt(self):
        receipt = await self.call("Synthetic source")
        html = self.svc.directory / "intervals.html"
        html.write_bytes(self.ui.file_text.encode())
        digest = hashlib.sha256(html.read_bytes()).hexdigest()
        with patch("verify_native_page.run_page") as run:
            with self.assertRaises(AskError):
                verify_receipt_page(receipt, html, digest)
            receipt = receipt | {"source": CuaTask.source}
            with self.assertRaises(AskError):
                verify_receipt_page(receipt, html, "0" * 64)
            html.write_bytes(b"changed")
            with self.assertRaises(AskError):
                verify_receipt_page(receipt, html, digest)
            run.assert_not_called()
            html.write_bytes(self.ui.file_text.encode())
            verify_receipt_page(receipt, html, digest)
            run.assert_called_once_with(html.read_bytes(), False)
