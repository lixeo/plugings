import tempfile
import time
import unittest
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor

from filelock import FileLock

from gemlatch_binding import ChromeWindow, Node, candidate, connector, draft, operate, window_guard
from gemlatch_queue import caller_state, read, web_instruction, write


TASK = "task_20260102_131415_abcdef"


def node(role, name, key, *children, enabled=True, selected=None):
    return Node(role, name, [key], list(children), enabled, selected)


class Fixture:
    def __init__(self):
        self.phase = "model"
        self.caption = ""
        self.chip = 100
        self.sent = 0
        self.fail_on_send = False
        self.selected = []
        self.source = "https://fixture.invalid/mcp/" + "a" * 43
        self.scope = "Apps"
        self.document = 99

    def window(self, hwnd, kind):
        if kind == "connector" and hwnd == 22:
            region = node("region", "GemLatch", 60, node("button", "Disconnect GemLatch", 61),
                          node("listitem", "", 67, node("text", "Handle", 68), node("text", "@GemLatch", 62)),
                          node("listitem", "", 69, node("text", "Categories", 70), node("text", "Custom MCP", 63)),
                          node("listitem", "", 71, node("text", "MCP URL", 72), node("text", self.source, 64)))
            return View(self, node("document", "", 40, region), [22, 1234, 41])
        if hwnd != 11 or kind != "task":
            raise ValueError("fixture window mismatch")
        children = [node("button", "Task", 1, selected=True), node("button", "Chat", 2, selected=False),
                    node("button", "Open mode picker, currently Neon", 3), node("button", "Send", 4)]
        editor = node("textbox", "Ask Gemini", 5)
        if self.phase == "model":
            children.append(node("menu", "", 6, node("menuitemradio", "Deeper analysis 4 Neon", 7, selected=True)))
        elif self.phase == "picker":
            people = node("group", "People", 8, node("option", "@GemLatch", 9))
            apps = node("group", self.scope, 10, node("option", "@GemLatchPro", 12),
                        node("option", "GemLatch @GemLatch", 13))
            children.append(node("listbox", "Suggestions", 11, people, apps))
        else:
            editor.children.append(node("text", "GemLatch", self.chip))
        return View(self, node("document", "", self.document, *children, editor), [11, 1234, self.document])


class View:
    def __init__(self, fixture, root, identity):
        self.fixture, self.root, self.identity = fixture, root, identity

    def value(self, target):
        return self.fixture.caption if target.role == "textbox" else ""

    def action(self, target):
        def activate():
            if target.key == [4]:
                self.fixture.sent += 1
                if self.fixture.fail_on_send:
                    raise RuntimeError("simulated lost UI acknowledgement")
            else:
                self.fixture.selected.append(target.key)
                self.fixture.phase = "bound"
                self.fixture.caption = "\ufeffGemLatch\ufeff "
        return "Invoke", activate


def ready(work, source):
    deadline = time.time() + 120
    write(work / "lease.ready", {"deadline": deadline, "url": source})
    write(work / "lease-status.json", {"state": "ready", "lease_id": "abcdef123456",
                                      "deadline": deadline, "provider": "ssh"})


def prepare(work, fixture):
    fixture.phase, fixture.caption = "model", ""
    operate(work, "model", 11, read_window=fixture.window)
    fixture.phase, fixture.caption = "picker", "@GemLatch"
    bound = operate(work, "bind", 11, 22, read_window=fixture.window)
    fixture.caption = "\ufeffGemLatch\ufeff" + bound["append_after_chip"]
    return bound


class BindingTests(unittest.TestCase):
    def test_saved_alias_and_handle_with_space_require_exact_target_and_candidate(self):
        view = self.ui.window(22, "connector")
        name, handle = "GemLatch Sample", "@GemLatch Sample"
        for n in view.root.walk():
            n.name = {"GemLatch": name, "Disconnect GemLatch": "Disconnect " + name,
                      "@GemLatch": handle}.get(n.name, n.name)
        self.assertEqual(connector(view, self.ui.source), (name, handle))
        with self.assertRaises(ValueError):
            connector(view, self.ui.source + "/other")
        item = node("option", name + " " + handle, 1)
        picker = node("listbox", "", 2, node("group", "Apps", 3, item))
        self.assertEqual(candidate(picker, handle, name), ("Apps", item))
        for label in (name, handle + " Plus", name + " @Another", "Use " + handle):
            item.name = label
            with self.assertRaises(ValueError):
                candidate(picker, handle, name)
        item.name = name
        self.assertEqual(candidate(picker, handle, name, typed_query=handle), ("Apps", item))
        for query in ("@", "@GemLatch", "@gemlatch sample"):
            with self.assertRaises(ValueError):
                candidate(picker, handle, name, typed_query=query)
        picker.children[0].children.append(node("option", "Another connector", 5))
        with self.assertRaises(ValueError):
            candidate(picker, handle, name, typed_query=handle)
        picker.children[0].children.pop()
        picker.children[0].name = "People"
        with self.assertRaises(ValueError):
            candidate(picker, handle, name, typed_query=handle)

    def test_empty_chrome_editor_can_expose_its_placeholder_as_value(self):
        ui = Fixture()
        ui.caption = "Ask Gemini"
        view = ui.window(11, "task")
        editor = next(n for n in view.root.walk() if n.role == "textbox")
        self.assertEqual(draft(view, editor), "Ask Gemini")
        editor.classes = frozenset({"ql-editor", "ql-blank"})
        self.assertEqual(draft(view, editor), "")
        ui.caption = "Describe a task"
        self.assertEqual(draft(view, editor), "")
        ui.caption = "A real draft"
        self.assertEqual(draft(view, editor), "A real draft")

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.work = Path(self.tmp.name)
        self.ui = Fixture()
        write(self.work / "receipt.json", {"task_id": TASK, "google_submission": "not_sent"})
        ready(self.work, self.ui.source)
        lock = FileLock(str(self.work/"public.lock"))
        lock.acquire()
        self.addCleanup(lock.release)

    def send(self, action="send-once"):
        return operate(self.work, action, read_window=self.ui.window)

    def test_bare_feff_or_reservation_has_no_proof(self):
        self.ui.phase, self.ui.caption = "bound", "\ufeffGemLatch\ufeff " + web_instruction(TASK)
        for action in ("send-once", "reserve"):
            with self.assertRaises(ValueError):
                operate(self.work, action, 11, read_window=self.ui.window)
        self.assertEqual(self.ui.sent, 0)
        self.assertEqual(read(self.work/"receipt.json")["google_submission"], "not_sent")

    def test_pick_exact_saved_handle_and_do_not_send_twice(self):
        proof = prepare(self.work, self.ui)
        self.assertEqual((proof["web_binding"]["category"], self.ui.selected), ("Apps", [[13]]))
        self.assertEqual(self.send()["web_binding"]["send_action"], "invoke_returned")
        with self.assertRaises(ValueError):
            self.send()
        self.assertEqual(self.ui.sent, 1)

    def test_lost_ack_is_unknown_and_cannot_repeat(self):
        prepare(self.work, self.ui)
        self.ui.fail_on_send = True
        with self.assertRaises(RuntimeError):
            self.send()
        self.assertEqual(read(self.work/"receipt.json")["google_submission"], "unknown")
        with self.assertRaises(ValueError):
            self.send()
        self.assertEqual(self.ui.sent, 1)

    def test_edit_between_durable_reservation_and_activation_keeps_send_unused(self):
        prepare(self.work, self.ui)
        def changed_window(hwnd, kind):
            if read(self.work/"receipt.json")["google_submission"] == "unknown" and kind == "task":
                self.ui.caption += " unexpected edit"
            return self.ui.window(hwnd, kind)
        with self.assertRaises(ValueError):
            operate(self.work, "send-once", read_window=changed_window)
        row = read(self.work/"receipt.json")
        self.assertEqual((row["google_submission"], row["web_binding"]["send_action"], self.ui.sent),
                         ("unknown", "reserved_before_recheck", 0))
        with self.assertRaises(ValueError):
            self.send()

    def test_binding_cannot_transfer_or_replace_chip_or_extend_prompt(self):
        prepare(self.work, self.ui)
        clean = self.ui.caption
        self.ui.caption = clean.replace("get_pending_task", "get_\ufeffpending_task")
        with self.assertRaises(ValueError):
            self.send()
        self.ui.caption = clean
        self.ui.caption += " add my business hint"
        with self.assertRaises(ValueError):
            self.send()
        self.ui.caption = clean
        self.ui.chip += 1
        with self.assertRaises(ValueError):
            self.send()
        self.ui.chip -= 1
        self.ui.document += 1
        with self.assertRaises(ValueError):
            self.send()
        self.ui.document -= 1
        write(self.work/"lease-status.json", {"state":"ready", "lease_id":"new"})
        with self.assertRaises(ValueError):
            self.send()
        self.assertEqual(self.ui.sent, 0)

    def test_wrong_detail_or_wrong_category_stops_before_selection(self):
        operate(self.work, "model", 11, read_window=self.ui.window)
        self.ui.phase, self.ui.caption = "picker", "@GemLatch"
        self.ui.scope = "People"
        with self.assertRaises(ValueError):
            operate(self.work, "bind", 11, 22, read_window=self.ui.window)
        self.ui.scope = "Apps"
        self.ui.source += "/other"
        with self.assertRaises(ValueError):
            operate(self.work, "bind", 11, 22, read_window=self.ui.window)
        self.assertFalse(self.ui.selected)

    def test_section_bounds_ambiguity_disabled_and_display_name(self):
        heading = node("heading", "Apps", 1)
        match = node("option", "@GemLatch", 2)
        picker = node("listbox", "", 3, heading, match, node("heading", "People", 4), node("option", "@GemLatch", 5))
        self.assertEqual(candidate(picker, "@GemLatch"), ("Apps", match))
        picker.children.insert(2, node("option", "@GemLatch", 6))
        with self.assertRaises(ValueError):
            candidate(picker, "@GemLatch")
        del picker.children[2]
        match.enabled = False
        with self.assertRaises(ValueError):
            candidate(picker, "@GemLatch")
        match.name, match.enabled = "GemLatch", True
        with self.assertRaises(ValueError):
            candidate(picker, "@GemLatch")
        match.name = "Other app that describes @GemLatch"
        with self.assertRaises(ValueError):
            candidate(picker, "@GemLatch")

    def test_state_needs_confirmed_locus_and_preserves_gemlatch_terminals(self):
        row = {"google_submission":"confirmed","google_url":"https://gemini.google.com/app/synthetic","google_page_status":"complete"}
        pending = {"status":"pending","report":None}
        self.assertEqual(caller_state(pending,row), {"workflow_status":"completed_unreported","should_wait":False})
        for changes in ({"google_url":None}, {"google_url":"https://example.org/app/no"}, {"google_submission":"unknown"},
                        {"google_page_status":None}):
            self.assertEqual(caller_state(pending,row | changes), {"workflow_status":"pending","should_wait":True})
        for status in ("failed", "needs_input", "completed_unreported", "cancelled"):
            self.assertEqual(caller_state({"status":status,"report":None},row), {"workflow_status":status,"should_wait":False})
        self.assertEqual(caller_state({"status":"completed","report":None},row)["workflow_status"], "completed_unreported")
        self.assertEqual(caller_state({"status":"completed","report":{"summary":"via tool"}},row)["workflow_status"], "completed")

    def test_second_caller_cannot_activate_same_visible_window(self):
        prepare(self.work, self.ui)
        with window_guard(11), ThreadPoolExecutor(1) as callers:
            with self.assertRaises(ValueError):
                callers.submit(self.send).result()
        self.assertEqual(self.ui.sent, 0)
        self.assertEqual(read(self.work/"receipt.json")["google_submission"], "not_sent")

    def test_task_actions_require_empty_official_route(self):
        ChromeWindow.check_page("https://gemini.google.com/app", "task")
        ChromeWindow.check_page("https://gemini.google.com/customize/connectors", "connector")
        ChromeWindow.check_page("https://gemini.google.com/apps", "connector")
        for url in ("https://gemini.google.com/app/previous", "https://example.com/app", "file:///app"):
            with self.assertRaises(ValueError):
                ChromeWindow.check_page(url, "task")
