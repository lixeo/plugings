"""Offline desktop acceptance. The fixture uses the same accessibility roles as Gemini Windows."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

from desktop_task import checked_output, decode_answer, run_task, turn_output, wire_text
from desktop_ui import Desktop, Node, changed, home, transcript
from gemini_web import AskError, GeminiWeb, Journal, START_URL


PLAN = "Sort a copy of the input by start, merge overlaps, then test unsorted, touching and empty inputs."
SOURCE = (
    "def merge_intervals(intervals):\n"
    "    merged = []\n"
    "    for start, end in sorted(intervals):\n"
    "        if merged and start <= merged[-1][1]:\n"
    "            merged[-1] = (merged[-1][0], max(merged[-1][1], end))\n"
    "        else:\n"
    "            merged.append((start, end))\n"
    "    return merged\n"
)


def check_sample(root, output):
    # The fixture artifact is known and reviewed. Never derive a path or a test command from a reply.
    if output != {"files": [{"filename": "intervals.py", "content": SOURCE}]}:
        raise AssertionError("The returned module differs from the reviewed fixture")
    (root / "intervals.py").write_bytes(output["files"][0]["content"].encode("utf-8"))
    checks = (
        "from intervals import merge_intervals as merge\n"
        "assert merge([]) == []\n"
        "assert merge([(8, 9), (2, 4), (1, 3)]) == [(1, 4), (8, 9)]\n"
        "assert merge([(3, 7), (1, 3)]) == [(1, 7)]\n"
        "assert merge([(1, 8), (2, 3), (8, 8)]) == [(1, 8)]\n"
        "a = [(7, 9), (1, 2)]\n"
        "assert merge(a) == [(1, 2), (7, 9)] and a == [(7, 9), (1, 2)]\n"
    )
    subprocess.run([sys.executable, "-E", "-s", "-c", checks], cwd=root, check=True, timeout=10)


def button(name, enabled=True, **props):
    return SimpleNamespace(name=name, enabled=enabled, props=props)


class DesktopFixture:
    source = "offline desktop fixture"
    version = "fixture"

    def __init__(self):
        self.url = START_URL
        self.identity = "fixture-window"
        self.threads = {START_URL: []}
        self.draft = ""
        self.menu = False
        self.neon = False
        self.enabled = True
        self.login = False
        self.fallback = False
        self.quota = False
        self.click_lost = False
        self.uncertain_unsent = False
        self.inaccessible = False
        self.attachment = False
        self.generating = False
        self.count = self.fills = self.connects = self.selects = 0
        self.terminal_error = None

    def connect(self):
        self.connects += 1

    def snapshot(self, expected=None):
        if self.quota:
            raise AskError("QUOTA_EXCEEDED", "Fixture usage limit")
        if expected and self.url != expected:
            raise changed("fixture thread changed")
        picker = button("Open mode picker, currently " + ("Neon" if self.neon else "Auto"),
                        expanded=str(self.menu).lower())
        option = button(("Selected " if self.neon else "") + "Deeper analysis 4 Neon", self.enabled)
        return SimpleNamespace(
            url=self.url, identity=self.identity, picker=picker, picker_name=picker.name, list_view=None,
            options=[option] if self.menu else [], option=option if self.menu else None, login=self.login,
            selected=lambda: self.menu and self.enabled and self.neon, draft=self.draft,
            editor=True, editor_id=self.identity + "/editor", attached=self.attachment, stop=self.generating, pairs=self.threads[self.url],
            send=button("Send", bool(self.draft)),
        )

    def navigate(self, screen, destination=None):
        if screen.draft or screen.attached or screen.stop or self.inaccessible:
            raise changed("fixture navigation blocked")
        if destination and destination not in self.threads:
            raise changed("original thread missing")
        self.url = destination or START_URL
        self.menu = False

    def known_threads(self, screen):
        return set(self.threads) - {START_URL}

    def fill(self, screen, text):
        assert screen.url == self.url and not self.draft
        self.fills += 1
        self.draft = text

    def submit(self, screen, text, record_attempt):
        fresh = self.snapshot(screen.url)
        if fresh.identity != screen.identity or fresh.draft != text or fresh.pairs != screen.pairs:
            raise changed("fixture changed at activation")
        record_attempt()
        self.click(screen.send, screen.url)

    def click(self, node, url):
        assert self.url == url and node.enabled
        if node.name.startswith("Open mode picker"):
            self.menu = not self.menu
        elif "4 Neon" in node.name:
            self.selects += 1
            self.neon = True
            self.menu = False
        elif node.name == "Send":
            self.count += 1
            if self.uncertain_unsent:
                raise AskError("TIMEOUT", "send acknowledgement lost")
            if home(self.url):
                self.url += "/fixture-" + str(self.count)
                self.threads[self.url] = []
            output = {"plan": PLAN} if not self.threads[self.url] else {"files": [{"filename": "intervals.py", "content": SOURCE}]}
            self.threads[self.url].append({"echo": self.draft, "done": True,
                                           "text": self.terminal_error or json.dumps(output, ensure_ascii=False)})
            self.draft = ""
            if self.fallback:
                self.neon = False
            if self.click_lost:
                self.click_lost = False
                raise AskError("TIMEOUT", "send acknowledgement lost")
        else:
            raise AssertionError(node.name)


class DesktopTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.service = GeminiWeb(directory=self.root)
        self.desktop = DesktopFixture()
        self.owner = uuid4()

    def call(self, task, turn, prompt=None, **options):
        options.setdefault("owner", self.owner)
        return run_task(self.service, task, turn, prompt, ui=self.desktop, timeout=.05, interval=.001, **options)

    def error(self, code, status, *args, **kwargs):
        with self.assertRaises(AskError) as error:
            self.call(*args, **kwargs)
        self.assertEqual((error.exception.code, error.exception.submission), (code, status))
        return error.exception.details()

    def test_review_returned_module_and_execute_independent_cases(self):
        first = self.call("intervals", 1, 'intervals.py\n\ndef merge_intervals(intervals):\n    raise NotImplementedError')
        second = self.call("intervals", 2, "Merge equal endpoints too. Include the empty case.")
        self.assertEqual(first["output"]["plan"], PLAN)
        self.assertEqual(first["conversation"], second["conversation"])
        self.assertEqual(first["source"], "offline desktop fixture")
        self.assertTrue(all(r[k]["checked"] for r in (first, second) for k in ("model_before", "model_after")))
        self.assertEqual(self.desktop.count, 2)
        self.assertEqual(self.desktop.selects, 1)
        echoes = self.desktop.threads[first["conversation"]]
        self.assertIn('intervals.py\n\ndef merge_intervals(intervals):\n    raise NotImplementedError', echoes[0]["echo"])
        self.assertIn("Merge equal endpoints too. Include the empty case.", echoes[1]["echo"])
        self.assertEqual(self.call("intervals", 1), first)
        self.assertEqual(self.call("intervals", 2), second)
        self.assertEqual(self.desktop.count, 2)
        check_sample(self.root, second["output"])

    def test_revision_uses_original_thread_and_only_the_new_feedback(self):
        first = self.call("revise", 1, "Initial file zero.py")
        self.call("revise", 2, "Implement the plan")
        feedback = "The empty input assertion failed. Fix only that case."
        revision = self.call("revise", 3, feedback)
        self.assertEqual(first["conversation"], revision["conversation"])
        last = self.desktop.threads[first["conversation"]][-1]["echo"]
        self.assertIn(feedback, last)
        self.assertNotIn("Initial file zero.py", last)
        self.assertNotIn(self.owner.hex, last)
        self.assertEqual(self.call("revise", 3), revision)
        self.assertEqual(self.desktop.count, 3)

    def test_locked_login_quota_draft_and_attachment_never_send(self):
        self.desktop.enabled = False
        self.desktop.login = True
        self.error("USER_ACTION_REQUIRED", "not_sent", "locked", 1, "plan")
        self.desktop.login = False
        self.error("MODEL_UNAVAILABLE", "not_sent", "locked", 1, "plan")
        self.desktop.quota = True
        self.error("QUOTA_EXCEEDED", "not_sent", "locked", 1, "plan")
        self.desktop.quota = False
        self.desktop.enabled = True
        self.desktop.draft = "keep me"
        self.error("DESKTOP_CHANGED", "not_sent", "locked", 1, "plan")
        self.assertEqual(self.desktop.draft, "keep me")
        self.desktop.draft = ""
        self.desktop.attachment = True
        self.error("DESKTOP_CHANGED", "not_sent", "locked", 1, "plan")
        self.assertEqual((self.desktop.fills, self.desktop.count), (0, 0))

    def test_two_bots_and_two_tasks_reopen_their_own_threads(self):
        a = self.call("same", 1, "same")
        b = self.call("same", 1, "same", owner=uuid4())
        c = self.call("other", 1, "same")
        self.assertEqual(len({r["conversation"] for r in (a, b, c)}), 3)
        self.assertEqual(self.call("same", 2, "code")["conversation"], a["conversation"])
        self.error("TURN_NOT_FOUND", "not_sent", "same", 1, owner=uuid4())
        self.error("TURN_CONFLICT", "not_sent", "same", 1, "changed")
        self.error("TURN_ORDER", "not_sent", "unused", 2, "code")
        self.assertEqual(self.desktop.count, 4)

    def test_lost_activation_recovers_by_ids_and_never_clicks_again(self):
        self.desktop.click_lost = True
        self.error("TIMEOUT", "unknown", "one", 1, "plan")
        self.service = GeminiWeb(directory=self.root)
        self.assertEqual(self.call("one", 1)["output"]["plan"], PLAN)
        self.assertEqual(self.desktop.count, 1)

    def test_unknown_without_echo_stays_unknown(self):
        self.desktop.uncertain_unsent = True
        self.error("TIMEOUT", "unknown", "one", 1, "plan")
        self.error("DESKTOP_CHANGED", "unknown", "one", 1)
        self.assertEqual(self.desktop.count, 1)
        self.desktop.identity = "another-window"
        self.error("DESKTOP_CHANGED", "unknown", "one", 1)

    def test_changed_history_wrong_page_or_draft_blocks_followup(self):
        answer = self.call("A", 1, "plan")
        self.call("B", 1, "plan")
        self.desktop.draft = "manual edit"
        self.error("DESKTOP_CHANGED", "not_sent", "A", 2, "fix")
        self.desktop.draft = ""
        self.desktop.inaccessible = True
        self.error("DESKTOP_CHANGED", "not_sent", "A", 2, "fix")
        self.desktop.inaccessible = False
        self.desktop.threads[answer["conversation"]][0]["text"] = '{"plan":"regenerated"}'
        self.error("DESKTOP_CHANGED", "not_sent", "A", 2, "fix")
        self.assertEqual(self.desktop.count, 2)

    def test_visible_fallback_after_activation_remains_a_failure(self):
        self.desktop.fallback = True
        self.error("MODEL_FALLBACK", "confirmed", "A", 1, "plan")
        self.desktop.neon = True
        self.error("MODEL_FALLBACK", "confirmed", "A", 1)
        self.assertEqual(self.desktop.count, 1)

    def test_new_chat_reverting_to_old_thread_before_fill_keeps_it_intact(self):
        old = self.call("old", 1, "What steps would you take?")
        old_url = old["conversation"]
        original = self.desktop.snapshot
        def snapshot(expected=None):
            if expected == START_URL and self.desktop.url == START_URL:
                self.desktop.url = old_url
            return original(expected)
        self.desktop.snapshot = snapshot
        self.error("DESKTOP_CHANGED", "not_sent", "new", 1, "How should we implement this?")
        self.assertEqual((self.desktop.fills, self.desktop.count), (1, 1))
        self.assertEqual(len(self.desktop.threads[old_url]), 1)
        self.assertEqual(self.call("old", 1), old)

    def test_switch_immediately_before_return_preserves_old_thread_and_draft(self):
        old = self.call("old", 1, "Plan the original task")
        submit = self.desktop.submit
        def switching(screen, text, record_attempt):
            self.desktop.url = old["conversation"]
            self.desktop.draft = "unsent draft in the old conversation"
            submit(screen, text, record_attempt)
        self.desktop.submit = switching
        self.error("DESKTOP_CHANGED", "not_sent", "new", 1, "Plan the new task")
        self.assertEqual(self.desktop.count, 1)
        self.assertEqual(len(self.desktop.threads[old["conversation"]]), 1)
        self.assertEqual(self.desktop.draft, "unsent draft in the old conversation")

    def test_same_new_chat_route_with_replaced_document_never_fills(self):
        self.desktop.neon = True
        original = self.desktop.click
        def replace_document(node, url):
            original(node, url)
            if node.name.startswith("Open mode picker") and not self.desktop.menu:
                self.desktop.identity = "replacement-renderer"
        self.desktop.click = replace_document
        self.error("DESKTOP_CHANGED", "not_sent", "new", 1, "Plan the new task")
        self.assertEqual((self.desktop.fills, self.desktop.count), (0, 0))

    def test_native_multiline_text_is_one_paste_without_an_activation(self):
        desktop = object.__new__(Desktop)
        desktop.pid, desktop.hwnd = 32, 128
        screen = SimpleNamespace(send=button("Send"))
        actions = []
        def focus(target, draft):
            self.assertIs(target, screen)
            actions.append(("focus", draft))
            return target
        def operate(command, *args, stdin=None):
            actions.append((command, args, stdin))
        desktop.focused_composer, desktop.orca = focus, operate
        source = "helpers.py\n\ndef café():\n\treturn '好'  \n"
        desktop.fill(screen, source)
        self.assertEqual([a[0] for a in actions], ["focus", "paste-text"])
        self.assertEqual(actions[1][2], source.encode("utf-8"))
        self.assertIn("--text-stdin", actions[1][1])
        desktop.submit(screen, source, lambda: actions.append(("record",)))
        self.assertEqual([a[0] for a in actions], ["focus", "paste-text", "focus", "record", "press-key"])
        self.assertIn("Return", actions[-1][1])

    def test_matching_plain_draft_requires_ownership_but_prepared_turn_can_resume(self):
        prompt = "What steps would you use?"
        self.desktop.draft = prompt
        self.error("DESKTOP_CHANGED", "not_sent", "resume", 1, prompt)
        self.assertEqual((self.desktop.fills, self.desktop.count, self.desktop.draft), (0, 0, prompt))
        self.desktop.draft = ""
        submit = self.desktop.submit
        def interrupted(*args):
            raise changed("focus temporarily changed")
        self.desktop.submit = interrupted
        self.error("DESKTOP_CHANGED", "not_sent", "resume", 1, prompt)
        self.desktop.submit = submit
        self.error("DESKTOP_CHANGED", "not_sent", "another", 1, prompt)
        self.assertEqual(self.call("resume", 1, prompt)["stage"], "plan")
        self.assertEqual((self.desktop.fills, self.desktop.count), (1, 1))

    def test_plain_echo_in_preexisting_thread_cannot_claim_a_new_task(self):
        prompt = "What steps would you use?"
        old = self.call("old", 1, prompt)
        click = self.desktop.click
        def switched(node, url):
            if node.name == "Send":
                self.desktop.count += 1
                self.desktop.url = old["conversation"]
                self.desktop.draft = ""
            else:
                click(node, url)
        self.desktop.click = switched
        self.error("DESKTOP_CHANGED", "unknown", "new", 1, prompt)
        self.error("DESKTOP_CHANGED", "unknown", "new", 1)
        self.assertEqual(len(self.desktop.threads[old["conversation"]]), 1)
        self.assertEqual(self.desktop.count, 2)

    def test_disappearing_suggestions_do_not_hide_edited_author_content(self):
        click = self.desktop.click
        def suggestions(node, url):
            click(node, url)
            if node.name == "Send":
                pair = self.desktop.threads[self.desktop.url][0]
                if "formatted" not in pair:
                    pair["formatted"] = pair["text"]
                    pair["text"] += "\nExplore related questions"
                else:
                    pair["text"] = pair["formatted"] + "\n\ufffc"
        self.desktop.click = suggestions
        one = self.call("x", 1, "What steps would you use?")
        self.assertEqual(self.call("x", 2, "Write code")["conversation"], one["conversation"])
        self.desktop.threads[one["conversation"]][0]["formatted"] = "A different plan"
        self.error("DESKTOP_CHANGED", "not_sent", "x", 3, "Revise the code")
        self.assertEqual(self.desktop.count, 2)

    def test_unmodified_requests_and_each_observed_provider_terminal(self):
        for t, p in [(1, "What steps would you use?"), (2, "Please write the code.\n    pass")]:
            self.assertEqual(wire_text(t, "never-display-this", p), p)
        for i, text in enumerate(("I encountered an error doing what you asked. Could you try again?",
                                  "Sorry, something went wrong. Please try your request again.")):
            self.desktop.terminal_error = text
            details = self.error("PROVIDER_ERROR", "confirmed", str(i), 1, "What steps would you use?")
            self.assertEqual(self.error("PROVIDER_ERROR", "confirmed", str(i), 1), details)
            self.assertEqual(checked_output({"plan": text})["provider_error"], text)
        self.assertEqual(self.desktop.count, 2)
        self.assertEqual(checked_output({"plan": "When something goes wrong, report the exception."}),
                         {"plan": "When something goes wrong, report the exception."})

    def test_completed_provider_error_has_a_durable_terminal_receipt(self):
        self.desktop.terminal_error = "I seem to be encountering an error. Can I try something else for you?"
        details = self.error("PROVIDER_ERROR", "confirmed", "A", 1, "plan")
        self.assertEqual(details["answer_status"], "provider_error")
        self.assertEqual(self.error("PROVIDER_ERROR", "confirmed", "A", 1), details)
        self.assertEqual((self.desktop.count, self.desktop.connects), (1, 1))

    def test_json_files_and_unified_diff_preserve_exact_text(self):
        source = "\t# Ω and three backticks: \x60\x60\x60\r\n\r\n    pass  \n"
        files = {"files": [{"filename": "src/有 空格.py", "content": source}]}
        patch = {"patch": "--- a/a.py\n+++ b/a.py\n@@ -1 +1 @@\n-    a\n+    b\n"}
        for output in (files, patch):
            wrapped = "JSON\nCopy code\n" + json.dumps(output, ensure_ascii=False) + "\n"
            self.assertEqual(decode_answer(wrapped, 2), output)

    def test_mismatched_scope_and_browser_lock(self):
        with self.service.database() as db:
            token = Journal(db).scope_token(uuid4())
        self.error("INVALID_SCOPE", "not_sent", "A", 1, "plan", scope_token=token)
        with self.service.lock():
            self.error("BUSY", "not_sent", "A", 1, "plan")
        self.assertEqual(self.desktop.connects, 0)

    def test_rendered_code_and_controls_are_bound_to_the_correct_turn(self):
        def node(role="group", name="", cls="", children=()):
            return Node(None, role, name, frozenset(cls.split()), {}, True, list(children))
        body = node(cls="markdown-main-panel", children=[node("button", "Good response")])
        query = node(cls="query-content", children=[node("description", "my request")])
        assistant = node(children=[node(cls="response-container", children=[body])])
        tree = node(cls="chat-history", children=[query, assistant])
        text = '{"files":[{"filename":"x.py","content":"\\t# x\\n    pass\\n"}]}'
        pair = transcript(tree, lambda _: text)[0]
        self.assertFalse(pair["done"])
        self.assertEqual((pair["echo"], pair["text"]), ("my request", text))
        assistant.children.append(node("button", "Good response"))
        self.assertTrue(transcript(tree, lambda _: text)[0]["done"])
        self.assertFalse(list(tree.controls_outside_chat()))

    def test_short_heading_echo_and_native_source_runs_preserve_file_and_indentation(self):
        def node(role="group", name="", cls="", children=()):
            return Node(None, role, name, frozenset(cls.split()), {}, True, list(children))
        query = node(cls="query-content", children=[node("heading", "You said Write the code.", "screen-reader-user-query-label")])
        pieces = ["def", " ", "f", "():\n    ", "return", " ", "42", "\n"]
        block = node(cls="code-block", children=[node("description", "Python"), node("button", "Copy code"),
                                                 *(node("description", s) for s in pieces)])
        message = node(cls="markdown-main-panel", children=[node("heading", "src/f.py"), block])
        answer = node(children=[node(cls="response-container", children=[message]), node("button", "Good response")])
        tree = node(cls="chat-history", children=[query, answer])
        damaged = "Python\nCopy code\ndef\n f\n():\n    return\n 42\n"
        body = "src/f.py\n" + damaged
        original = body + "Explore another topic"
        pair, = transcript(tree, lambda n: original if n is message else damaged, lambda _: body)
        self.assertEqual((pair["echo"], pair["text"], pair["done"]), ("Write the code.", original, True))
        self.assertNotIn("Explore another topic", pair["formatted"])
        self.assertEqual(turn_output(pair, 2), {"files": [{"filename": "src/f.py", "content": "".join(pieces)}]})
