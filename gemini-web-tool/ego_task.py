"""Operate one official Gemini Task page through the installed Ego Lite CLI."""
import asyncio
import json
import shutil
import tempfile
from pathlib import Path

from desktop_task import file_label
from gemini_web import AskError
from native_cua import Surface, chat_home


class WebSurface(Surface):
    def __init__(self, state):
        self.state = state
        # Present the rendered groups to the shared Task receipt decoder.
        self.rows = []
        def add(role, label, parent=None, **attrs):
            idx = len(self.rows)
            self.rows.append(dict(role=role, label=label, element_index=idx, parent_index=parent, **attrs))
            return idx
        for turn in state.get("turns", []):
            add("Heading", "You said " + turn["echo"])
            if turn["status"]:
                group = add("Group", "Task progress")
                for line in turn["status"].splitlines():
                    add("Status", line.strip(), group)
            if turn["text"] or turn["blocks"]:
                group = add("Group", "Task result")
                blocks = turn["blocks"]
                # JSON is authored data inside one contiguous code element.
                if len(blocks) == 1:
                    raw = blocks[0]["content"]
                    try:
                        structured = json.loads(raw)
                    except ValueError:
                        structured = None
                    if isinstance(structured, dict) and any(k in structured for k in ("files", "plan", "patch")):
                        add("Text", raw, group)
                        continue
                if turn["text"]:
                    add("Text", turn["text"], group)
                for block in blocks:
                    add("Code", file_label(block) or block["label"], group, value=block["content"])
        self.index = {n["element_index"]: n for n in self.rows}
        self.content = self.rows
        self.route = state["route"]
        self.picker = {"label": state.get("picker", "")}

    def mode(self):
        return self.state.get("task") is True and self.state.get("chat") is False

    def draft(self):
        draft = self.state.get("draft")
        return "" if draft in {"", "\n"} else draft

    def user_gate(self):
        return self.state.get("gate") or None

    def sidebar_link(self, route=None):
        return None


class EgoTask:
    source = "Gemini Web Task (Ego Lite)"
    version = "Ego Lite"

    def __init__(self, record, markers, place, space_id, bound_route, resume=False):
        self.record = record
        self.markers = markers
        self.window = dict(place or {})
        self.space_id = self.window.get("ego_space_id") or space_id
        self.space_name = self.window.get("ego_space_name") or (None if space_id else "Orca Gemini Task " + markers[0])
        self.bound_route = bound_route
        self.resume = resume
        self.page_hint = record.get("ego_page_hint")

    async def __aenter__(self):
        self.exe = shutil.which("ego-browser")
        if not self.exe:
            raise AskError("BROWSER_UNAVAILABLE", "找不到本机 ego-browser。")
        return self

    async def __aexit__(self, *exc):
        return False

    async def call(self, action, **fields):
        request = dict(action=action, markers=self.markers, spaceId=self.space_id, spaceName=self.space_name,
                       boundRoute=self.bound_route, pageHint=self.page_hint, **fields)
        with tempfile.TemporaryDirectory(prefix="orca-ego-task-") as temp:
            payload = Path(temp) / "request.json"
            payload.write_text(json.dumps(request, ensure_ascii=False), encoding="utf-8")
            module = Path(__file__).with_suffix(".mjs").as_uri()
            entry = f"await (await import({json.dumps(module)})).run({json.dumps(payload.as_uri())})"
            proc = await asyncio.create_subprocess_exec(self.exe, "nodejs", "-e", entry,
                                                       stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
            try:
                out, err = await asyncio.wait_for(proc.communicate(), 35)
            except TimeoutError:
                if proc.returncode is None:
                    proc.kill()
                await proc.wait()
                raise AskError("BROWSER_UNAVAILABLE", "Ego 操作超时。请按原任务号读取回执。") from None
        rows = [s[9:] for s in (out + b"\n" + err).decode("utf-8", errors="replace").splitlines() if s.startswith("ORCA_EGO ")]
        if proc.returncode or len(rows) != 1:
            raise AskError("BROWSER_UNAVAILABLE", "Ego 没有返回可核实的操作结果。")
        response = json.loads(rows[0])
        if "error" in response:
            raise AskError(response["error"], response["message"])
        place = response["place"]
        if self.window and place != self.window:
            raise AskError("PAGE_CHANGED", "Ego 专用空间已改变。")
        self.window, self.space_id, self.space_name = place, place["ego_space_id"], place["ego_space_name"]
        if "pageHint" in response:
            self.page_hint = response["pageHint"]
        return response

    async def connect(self, launch):
        response = await self.call("connect", create=launch, resume=self.resume,
                                   claim=self.record.get("ego_kept") is True or self.resume)
        self.current = WebSurface(response["state"])

    async def read(self):
        activation = self.record.get("activation") or {}
        return WebSurface((await self.call("read", collectEvents="button" in activation,
                              clearEvents=(activation.get("button") or {}).get("closed") is True))["state"])

    async def model(self, s, choose=False):
        return (await self.call("model", route=s.route, choose=choose))["model"]

    async def prepare(self, route, verify_history, wire, prepared):
        s = self.current
        if s.user_gate():
            raise AskError("USER_ACTION_REQUIRED", s.user_gate())
        verify_history(s)
        own = prepared == dict(self.window, route=s.route) and s.draft() == wire
        if s.draft() is None:
            raise AskError("PAGE_CHANGED", "专用网页没有可核实的编辑器。")
        if s.draft() != "" and not own:
            raise AskError("FOREIGN_DRAFT", "新任务的官网编辑器已有其他草稿。请本人保留原稿，准备一个空白的专用任务编辑器。")
        if not s.mode():
            if route or not chat_home(s.route) or not s.state.get("chat"):
                raise AskError("TASK_UNVERIFIED", "无法核对原生 Task。")
            s = WebSurface((await self.call("task", route=s.route, prior=self.markers[:-1]))["state"])
        if not s.mode():
            raise AskError("TASK_UNVERIFIED", "官网没有回读到 Task 选中。")
        model = await self.model(s, choose=not route)
        return await self.read(), model

    async def submit(self, s, wire, model, verify_history, record_attempt):
        verify_history(s)
        args = dict(route=s.route, wire=wire, prior=self.markers[:-1], picker=model["picker"])
        if s.draft() == "":
            s = WebSurface((await self.call("fill", **args))["state"])
        verify_history(s)
        if not s.mode() or s.draft() != wire or s.state["picker"] != model["picker"] or not s.state["send"]:
            raise AskError("PAGE_CHANGED", "未回读到原 Task、完整原草稿、已选模型和唯一发送按钮。")
        trace = (await self.call("arm_send", **args))["trace"]
        activation = dict(action_returned=None, popups=None, browser_dialog=None, **trace)
        record_attempt(activation=activation)
        try:
            activation.update((await self.call("send", **args))["activation"])
        except AskError as exc:
            # A missing SDK response cannot prove whether the click was dispatched.
            activation["action_error"] = exc.code
        return activation

    async def handoff(self):
        await self.call("handoff")

    async def keep(self):
        await self.call("finish")
