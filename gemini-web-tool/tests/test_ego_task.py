"""Offline contracts for scoped Ego Task dispatches and recorded interface shapes."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from ego_task import EgoTask
from gemini_web import AskError, GeminiWeb, START_URL
from native_task import dispatch
from test_native_task import TaskFixture


class Website:
    def __init__(self):
        self.route, self.draft = START_URL, ""
        self.gate, self.notice, self.next = "", "", "complete"
        self.turns = []
        self.sends, self.actions = 0, []
        self.after_send_reads = 0
        self.trace = None
        self.owned = True
        self.file = "<!doctype html>\n  <p>fixture</p>  \n"
        self.model = {"picker":"Open mode picker, currently Neon", "option":"Deeper analysis 4 Neon",
                      "checked":True, "enabled":True}

    def state(self):
        return dict(route=self.route, draft=self.draft, task=True, chat=False, picker=self.model["picker"],
                    send=bool(self.draft), turns=self.turns, gate=self.gate, notice=self.notice)

    def accept(self, mode):
        self.route = "https://gemini.google.com/tasks/fixture"
        payload = json.dumps({"plan":"Sort a copy", "files":[{"filename":"intervals.html","content":self.file}]})
        echo = self.draft if mode != "wrong_echo" else self.draft.split(". ",1)[0]+". different request"
        if mode == "wrong_round":
            echo = self.turns[-1]["echo"]
        self.turns.append(dict(echo=echo, status="Task completed" if mode!="prose" else "",
                               text="Task completed", blocks=[dict(label="json",preceding="",content=payload)]))
        self.draft = ""

    def action(self, ui, action, fields):
        self.actions.append(action)
        if action == "ownership":
            return {"ownership":"agent" if self.owned else "agentDelegatedToUser"}
        if action == "connect" and (fields.get("resume") or fields.get("claim")):
            self.owned = True
        if not self.owned:
            raise AskError("USER_HAS_CONTROL", "fixture is under human control")
        place = {"ego_space_id":ui.space_id or 40, "ego_space_name":"offline site"}
        ui.window = place
        if action == "model":
            if not self.model["checked"]:
                raise AskError("MODEL_UNVERIFIED", "fixture model fallback")
            return {"model":self.model}
        if action == "fill":
            self.draft = fields["wire"]
        if action == "arm_send":
            self.trace = {"input":{"closed":True,"events":[{"type":"input","ms":1,"trusted":True}]},
                          "button":{"closed":False,"center_hit":True,"clicks":0,"trusted_clicks":0,"events":[]}}
            return {"trace":self.trace.copy()}
        if action == "send":
            self.sends += 1
            if self.next == "gate":
                self.gate = "Tasks tailored to you — No thanks / Continue"
            elif self.next == "notice":
                self.notice = "Something went wrong. Please try again."
            elif self.next not in {"draft","delayed","lost_sdk"}:
                self.accept(self.next)
            button = {"closed":True,"center_hit":True,"clicks":1,"trusted_clicks":1,
                      "events":[{"type":"click","ms":5,"trusted":True}]}
            trace = dict(self.trace or {}, button=button)
            self.trace = trace
            if self.next == "lost_sdk":
                raise AskError("BROWSER_UNAVAILABLE","fixture lost the SDK response")
            return {"activation":{"action_returned":True,"popups":0,"browser_dialog":False,**trace}}
        if action == "read" and self.sends:
            self.after_send_reads += 1
            if self.next == "delayed" and self.after_send_reads == 2:
                self.accept("complete")
            if fields.get("collectEvents"):
                return {"state":dict(self.state(), control_events=self.trace), "place":place}
        if action in {"handoff", "finish"}:
            self.owned = False
        return {"state":self.state(), "place":place}


class WebDispatchTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.service = GeminiWeb(directory=Path(tmp.name))
        self.owner, self.other = uuid4(), uuid4()
        self.site = Website()
        site = self.site
        class OfflineEgo(EgoTask):
            source = "offline Ego fixture"
            async def __aenter__(self):
                return self
            async def call(self, action, **fields):
                return site.action(self, action, fields)
        selected = patch("native_task.EgoTask", OfflineEgo)
        selected.start()
        self.addCleanup(selected.stop)

    async def work(self, prompt=None, turn=1, task="sample", owner=None, **kwargs):
        return await dispatch(self.service, task, turn, prompt, owner=owner or self.owner,
                              wait_seconds=kwargs.pop("wait_seconds",0), **kwargs)

    async def test_existing_not_sent_row_waits_through_draft_for_late_task(self):
        self.site.model["checked"] = False
        self.assertEqual((await self.work("Plan",channel="web"))["submission"],"not_sent")
        self.site.model["checked"] = True
        self.site.next = "delayed"
        r = await self.work("Plan",wait_seconds=.15)
        self.assertEqual((r["submission"],r["native_task_id"],self.site.sends),("confirmed","fixture",1))
        self.assertGreaterEqual(r["web_wait"]["reads"],2)
        self.assertEqual(r["activation"]["button"]["trusted_clicks"],1)
        self.assertTrue(r["activation"]["action_returned"])

    async def test_wait_deadline_and_busy_read_only_receipts(self):
        self.site.next = "draft"
        r = await self.work("One",channel="web",wait_seconds=.09)
        self.assertEqual(r["web_wait"]["reason"],"draft_at_deadline")
        self.assertGreaterEqual(r["web_wait"]["elapsed_ms"],85)
        self.assertGreaterEqual(r["web_wait"]["reads"],2)
        self.assertEqual(r["submission"],"unknown")
        self.service = GeminiWeb(directory=self.service.directory)
        before = self.site.actions.copy()
        with self.service.lock():
            self.assertEqual(await self.work(),r)
            self.assertEqual(await self.work("One"),r)
            with self.assertRaises(AskError):
                await self.work(owner=self.other)
        self.assertEqual(await self.work(),r)
        self.assertEqual(self.site.actions,before)
        self.assertEqual(self.site.sends,1)

    async def test_historical_unknown_with_missing_trace_only_reads_once(self):
        self.site.next = "draft"
        original = await self.work("One",channel="web")
        old = dict(original)
        for field in ("ego_handed_off","activation","web_wait","ego_handoff_pending"):
            old.pop(field, None)
        with self.service.database() as db, db:
            db.execute("UPDATE native_turns SET receipt=? WHERE marker=?",(json.dumps(old),old["reference"]))
        self.site.owned = True
        self.site.actions.clear()
        self.service = GeminiWeb(directory=self.service.directory)
        for prompt in (None,"One"):
            r = await self.work(prompt,wait_seconds=5)
            self.assertEqual(r["submission"],"unknown")
            self.assertNotIn("activation",r)
            self.assertNotIn("web_wait",r)
        self.assertEqual(self.site.actions,["connect","read","connect","read"])
        self.assertEqual(self.site.sends,1)

    async def test_lost_sdk_result_and_visible_notice_keep_submission_independent(self):
        self.site.next = "lost_sdk"
        r = await self.work("One",channel="web")
        self.assertIsNone(r["activation"]["action_returned"])
        self.assertEqual(r["activation"]["button"]["trusted_clicks"],1)
        self.assertEqual(r["submission"],"unknown")
        self.site.next = "notice"
        self.site.owned, self.site.draft = True, ""
        r = await self.work("Two",task="second",channel="web")
        self.assertEqual((r["submission"],r["observation_code"],r["web_wait"]["reason"]),
                         ("unknown","WEB_INTERFACE_NOTICE","visible_notice"))
        self.assertEqual(self.site.sends,2)

    async def test_web_revisions_and_cached_restart(self):
        first = await self.work("Plan", channel="web", ego_space=40)
        self.assertEqual((first["status"], first["source"]), ("completed", "offline Ego fixture"))
        second = await self.work("Return the exact file", turn=2)
        self.assertEqual(first["native_task_id"], second["native_task_id"])
        self.assertEqual(second["output"]["files"], [{"filename":"intervals.html", "content":self.site.file}])
        self.assertEqual(second["output"]["plan"], "Sort a copy")
        self.service = GeminiWeb(directory=self.service.directory)
        before = len(self.site.actions)
        self.assertEqual(second, await self.work(turn=2))
        self.assertEqual(second, await self.work("Return the exact file", 2))
        self.assertEqual((self.site.sends,len(self.site.actions)), (2,before))

    async def test_handoff_in_flight_and_read_only_resume(self):
        self.site.next = "gate"
        result = await self.work("One", channel="web")
        self.assertEqual((result["submission"],result["status"],result["ego_handed_off"]), ("unknown","needs_user",True))
        before = self.site.actions.copy()
        self.assertEqual(await self.work(),result)
        self.assertEqual(await self.work("One"),result)
        self.assertEqual(self.site.actions, before)
        self.site.gate, self.site.draft = "", ""
        await self.work(resume_user_step=True)
        self.assertEqual(self.site.sends,1)
        with self.assertRaises(AskError):
            await self.work("One", resume_user_step=True)

    async def test_draft_unknown_keeps_receipt_and_control(self):
        self.site.next = "draft"
        result = await self.work("One", channel="web", ego_space=40)
        self.assertEqual((result["submission"],result["observation_code"]), ("unknown","WEB_DRAFT_UNCONFIRMED"))
        self.assertTrue(result["ego_handed_off"])
        self.assertEqual(await self.work("One"),result)
        with self.assertRaisesRegex(AskError,"已绑定"):
            await self.work("One",channel="desktop")
        with self.assertRaisesRegex(AskError,"另一项派单"):
            await self.work("Other",task="different",owner=self.other,channel="web",ego_space=40)
        with self.assertRaisesRegex(AskError,"没有该原生"):
            await self.work(owner=self.other)
        self.assertEqual(self.site.sends,1)

    async def test_desktop_unknown_does_not_block_different_web_task(self):
        desktop = TaskFixture()
        desktop.after_send = "lost"
        result = await self.work("Desktop",task="older",driver_factory=lambda:desktop)
        self.assertEqual(result["submission"], "unknown")
        self.assertEqual((await self.work("Web", channel="web"))["status"], "completed")
        with self.assertRaisesRegex(AskError,"已绑定"):
            await self.work("Desktop",task="older",channel="web")
        self.assertEqual((desktop.sends,self.site.sends),(1,1))

    async def test_recycled_number_cannot_block_read_of_distinct_named_space(self):
        self.site.next = "gate"
        old = await self.work("Earlier",channel="web",ego_space=40)
        old["browser"]["ego_space_name"] = "retired space"
        with self.service.database() as db, db:
            db.execute("UPDATE native_turns SET receipt=? WHERE marker=?", (json.dumps(old),old["reference"]))
        self.site.gate, self.site.draft, self.site.owned, self.site.next = "", "", True, "complete"
        current = await self.work("New", task="other", owner=self.other, channel="web")
        self.assertNotEqual(current["browser"]["ego_space_name"],old["browser"]["ego_space_name"])
        self.assertEqual(current["browser"]["ego_space_id"],old["browser"]["ego_space_id"])
        before = self.site.actions.copy()
        self.assertEqual(current,await self.work(task="other",owner=self.other))
        self.assertEqual(old,await self.work())
        self.assertEqual(self.site.actions,before)
        with self.assertRaisesRegex(AskError,"另一项派单"):
            await self.work("Unbound", task="third", owner=self.other, channel="web", ego_space=40)

    async def test_matching_marker_with_different_echo_cannot_bind(self):
        self.site.next = "wrong_echo"
        result = await self.work("Exact assignment",channel="web")
        self.assertEqual(result["submission"],"unknown")
        self.assertNotIn("native_view_url",result)

    async def test_previous_round_echo_on_the_right_route_does_not_confirm_revision(self):
        first = await self.work("Plan",channel="web")
        self.site.next = "wrong_round"
        second = await self.work("Implement",turn=2)
        self.assertEqual(first["submission"],"confirmed")
        self.assertEqual((second["submission"],second["web_wait"]["reason"]),("unknown","different_turn"))
        self.assertEqual((await self.work(turn=2))["observation_code"],"NATIVE_UI_CHANGED")
        self.assertEqual(self.site.sends,2)

    async def test_text_cannot_declare_completion(self):
        self.site.next = "prose"
        result = await self.work("One",channel="web")
        self.assertEqual((result["status"],result["submission"]), ("submitted","confirmed"))
        self.assertNotIn("output",result)

    async def test_disabled_model_and_foreign_drafts_are_preserved(self):
        self.site.model["checked"] = False
        self.assertEqual((await self.work("One",channel="web"))["code"],"MODEL_UNVERIFIED")
        self.site.draft = "unrelated manual draft"
        self.site.model["checked"] = True
        held = await self.work("One")
        self.assertEqual((held["submission"],held["observation_code"],held["ego_handed_off"]),
                         ("not_sent","FOREIGN_DRAFT",True))
        self.assertEqual((self.site.draft,self.site.sends),("unrelated manual draft",0))

    async def test_legacy_preflight_handoff_reads_space_metadata_without_opening_tab(self):
        self.site.draft = "unrelated manual draft"
        held = await self.work("One",channel="web")
        old = dict(held, status="not_sent", code="PAGE_CHANGED", ego_handed_off=False)
        with self.service.database() as db, db:
            db.execute("UPDATE native_turns SET receipt=? WHERE marker=?", (json.dumps(old),old["reference"]))
        self.site.actions.clear()
        r = await self.work()
        self.assertEqual((r["submission"],r["ego_handed_off"],r["observation_code"]),
                         ("not_sent",True,"USER_HAS_CONTROL"))
        self.assertEqual(self.site.actions,["ownership"])

    async def test_return_with_foreign_draft_hands_back_without_fill(self):
        self.site.draft = "preserved"
        first = await self.work("Plan",channel="web")
        self.assertTrue(first["ego_handed_off"])
        still_held = await self.work(resume_user_step=True)
        self.assertTrue(still_held["ego_handed_off"])
        self.assertEqual((self.site.sends,self.site.draft),(0,"preserved"))
        self.site.draft = ""
        ready = await self.work(resume_user_step=True)
        self.assertEqual((ready["status"],ready["submission"], self.site.sends),("not_sent","not_sent",0))

    async def test_user_control_before_send_requires_explicit_return(self):
        self.site.owned = False
        first = await self.work("One", channel="web", ego_space=40)
        self.assertTrue(first["ego_handed_off"])
        self.assertEqual((await self.work(resume_user_step=True))["status"],"not_sent")
        self.assertEqual(self.site.sends, 0)
