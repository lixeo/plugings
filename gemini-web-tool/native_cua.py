"""The official Gemini Task surface, operated through the Cua Driver stdio MCP."""
import asyncio
import json
import os
import re
from contextlib import AsyncExitStack
from datetime import timedelta
from pathlib import Path
from urllib.parse import urlsplit

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from desktop_ui import Desktop
from gemini_web import AskError, normalized


def name(node):
    return node.get("label") or node.get("name") or ""


def once(nodes):
    return nodes[0] if len(nodes) == 1 else None


def chat_home(route):
    return bool(re.fullmatch(r"/(?:u/\d+/)?app/?", urlsplit(route).path))


RESPONSES = {"Gemini said", "Gemini 说", "Task result", "Task output", "任务结果", "任务输出"}
PROGRESS = {"Task status", "Task progress", "任务状态", "任务进度"}


class Surface:
    def __init__(self, payload):
        if (not isinstance(payload, dict) or not payload.get("elements_complete") or payload.get("truncated") or
                not isinstance(payload.get("elements"), list) or not payload.get("ui_tree_revision")):
            raise AskError("NATIVE_UI_CHANGED", "Cua 返回的窗口控件不完整。")
        self.data = payload
        self.rows = payload["elements"]
        self.index = {n["element_index"]: n for n in self.rows}
        docs = [n for n in self.rows if n["role"] == "Document" and
                urlsplit(str(n.get("value", ""))).netloc == "gemini.google.com" and
                urlsplit(n["value"]).scheme == "https"]
        if len(docs) != 1:
            raise AskError("NATIVE_UI_CHANGED", "无法确认官方 Gemini 会话窗口。")
        self.route = docs[0]["value"]
        self.content = [n for n in self.rows if self.below(n, docs[0]) and
                        not self.in_named_group(n, {"Side Navigation", "侧边导航栏"})]
        self.editor = once([n for n in self.content if n["role"] == "Edit" and
                            name(n) in {"Enter a prompt for Gemini", "为 Gemini 输入提示", "Ask Gemini"} and
                            not self.in_region(n, RESPONSES)])
        self.task = self.button("Task", "任务")
        self.chat = self.button("Chat", "聊天")
        self.picker = once([n for n in self.content if n["role"] == "Button" and
                            not self.in_region(n, RESPONSES) and
                            re.match(r"Open (?:mode|model) picker\b|打开(?:模式|模型)选择器", name(n), re.I)])

    def ancestors(self, node):
        while node is not None:
            yield node
            node = self.index.get(node.get("parent_index"))

    def below(self, node, parent):
        return any(n is parent for n in self.ancestors(node))

    def in_named_group(self, node, labels):
        return any(n["role"] == "Group" and name(n) in labels for n in self.ancestors(node))

    def in_region(self, node, labels):
        return any(n["role"] in {"Group", "Region", "Pane", "Section", "Article"} and name(n) in labels
                   for n in self.ancestors(node))

    def button(self, *labels):
        return once([n for n in self.content if n["role"] == "Button" and name(n) in labels and
                     not self.in_region(n, RESPONSES)])

    def send_button(self):
        button = self.button("Send", "Send message", "Submit", "发送")
        if self.editor and self.picker and button:
            for parent in self.ancestors(self.editor):
                if self.below(self.picker, parent):
                    return button if parent["role"] != "Document" and self.below(button, parent) else None
        return None

    def draft(self):
        if self.editor is None:
            return None
        value = normalized(self.editor.get("value", "")).removesuffix("\n")
        if value in {"Ask Gemini", "Type @ for connectors, skills and more", "Describe a task", "问问 Gemini", "描述任务"}:
            return ""
        return value

    def mode(self):
        return bool(self.task and self.chat and self.task.get("enabled") and
                    self.task.get("selected") is True and self.chat.get("selected") is False)

    def sidebar_link(self, route=None):
        links = [n for n in self.rows if n["role"] == "Hyperlink" and n.get("enabled") and
                 self.in_named_group(n, {"Side Navigation", "侧边导航栏"})]
        if route:
            return once([n for n in links if n.get("value") == route])
        return once([n for n in links if name(n) in {"New chat", "新对话", "发起新对话"} and chat_home(n.get("value", ""))])

    def user_gate(self):
        labels = {name(n) for n in self.content}
        if (not self.editor and self.button("No thanks") and self.button("Continue") and
                {"Tasks tailored to you", "Works on your behalf", "Supervise sensitive tasks"} <= labels):
            return ("Gemini 首次使用 Task，显示 Tasks tailored to you、Works on your behalf、"
                    "Supervise sensitive tasks。请本人在 Gemini 阅读数据使用说明并自行选择 No thanks 或 Continue。")
        for n in self.content:
            if self.in_region(n, RESPONSES):
                continue
            if n["role"] in {"Dialog", "AlertDialog"}:
                return name(n) or "Gemini 显示需要本人检查的对话框。"
            if n["role"] in {"Button", "CheckBox", "Hyperlink"} and re.fullmatch(
                    r"(?:Sign in|Log in|登录|登入|Allow access|Grant access|Connect (?:account|Google Workspace)|"
                    r"Agree and continue|同意并继续|授权访问|连接账号)", name(n), re.I):
                return name(n)
        return None

    def safe_editor(self):
        if gate := self.user_gate():
            raise AskError("USER_ACTION_REQUIRED", gate)
        if self.draft() is None or any(n["role"] == "Button" and re.match(
                r"(?:Stop (?:response|screen sharing)|Remove (?:attachment|file)|停止生成|移除附件)", name(n), re.I)
                for n in self.content):
            raise AskError("NATIVE_UI_CHANGED", "输入框、附件或当前运行状态阻止操作。")


class CuaTask:
    source = "Gemini Windows Task"

    def __init__(self):
        self.stack = AsyncExitStack()
        self.window = None

    async def __aenter__(self):
        if os.name != "nt":
            raise AskError("DRIVER_UNAVAILABLE", "此入口需要本机 Windows 版 Cua Driver。")
        root = Path(os.environ["LOCALAPPDATA"])
        driver = root / "Programs/Cua/cua-driver/bin/cua-driver.exe"
        if not driver.is_file():
            raise AskError("DRIVER_UNAVAILABLE", "未找到已安装的 cua-driver.exe。")
        self.install = root / "Google/Gemini"
        try:
            read, write = await self.stack.enter_async_context(stdio_client(
                StdioServerParameters(command=str(driver), args=["mcp", "--text-only"])))
            self.client = await self.stack.enter_async_context(ClientSession(read, write, read_timeout_seconds=timedelta(seconds=50)))
            await self.client.initialize()
        except BaseException:
            await self.stack.aclose()
            raise
        return self

    async def __aexit__(self, *exc):
        await self.stack.aclose()

    async def call(self, tool, **args):
        result = await self.client.call_tool(tool, args | {"session": "orca-gemini-passive-task"})
        if result.isError:
            raise AskError("DRIVER_UNAVAILABLE", f"Cua Driver 无法完成 {tool}。")
        value = result.structuredContent
        if value is None:
            try:
                value = json.loads(result.content[0].text)
            except (IndexError, AttributeError, ValueError):
                raise AskError("DRIVER_UNAVAILABLE", f"Cua Driver 未返回可读的 {tool} 结果。") from None
        if not isinstance(value, dict):
            raise AskError("DRIVER_UNAVAILABLE", f"Cua Driver 的 {tool} 结果无法核实。")
        return value

    async def connect(self, launch):
        import win32api
        import win32process
        from contextlib import closing
        def check(pid):
            with closing(win32api.OpenProcess(0x1000, False, pid)) as process:
                path = Path(win32process.GetModuleFileNameEx(process, 0)).resolve()
            if (path.name.lower() != "gemini.exe" or path.parent.parent != self.install.resolve() or
                    not re.fullmatch(r"app-[\d.]+", path.parent.name)):
                raise AskError("DESKTOP_UNAVAILABLE", "窗口进程与官方安装目录不符。")
            Desktop().signed(path)
            self.version = path.parent.name[4:]
        async def windows():
            result = await self.call("list_windows", app="Gemini.exe")
            return [w for w in result["windows"] if w.get("app_name", "").lower() == "gemini.exe"
                    and w.get("window_id") and w.get("pid") and w.get("title") == "Gemini"]
        visible = await windows()
        starting = not visible and launch
        if starting:
            launcher = self.install / "Gemini.exe"
            Desktop().signed(launcher)
            await asyncio.to_thread(self.check_start_entry, launcher)
            # The MCP Python client places its stdio subprocesses in a Windows
            # job. Starting Gemini as a direct child also closes its confirmation
            # window on disconnect. Explorer activates the installed Start entry
            # in the user's desktop session. Neither argument comes from a task.
            await self.call("launch_app", path=str(Path(os.environ["WINDIR"]) / "explorer.exe"),
                            additional_arguments=["shell:AppsFolder\\com.google.gemini.windows"])
            for _ in range(25):
                visible = await windows()
                if visible:
                    break
                await asyncio.sleep(.4)
        if len(visible) != 1:
            raise AskError("DESKTOP_UNAVAILABLE", "请打开唯一的 Gemini 桌面主窗口。")
        self.minimized = bool(visible[0].get("minimized"))
        if launch and self.minimized:
            raise AskError("DESKTOP_UNAVAILABLE", "请从任务栏还原 Gemini 桌面主窗口后派单。")
        self.window = {k: visible[0][k] for k in ("pid", "window_id")}
        await asyncio.to_thread(check, self.window["pid"])
        if starting:
            for attempt in range(24):
                try:
                    await self.read()
                    break
                except AskError as exc:
                    if exc.code != "NATIVE_UI_CHANGED" or attempt == 23:
                        raise
                    await asyncio.sleep(.45)

    @staticmethod
    def check_start_entry(launcher):
        import pythoncom
        from win32com.client import Dispatch
        shortcut = Path("Microsoft/Windows/Start Menu/Programs/Gemini.lnk")
        pythoncom.CoInitialize()
        try:
            shell = Dispatch("WScript.Shell")
            for location in ("APPDATA", "ProgramData"):
                path = Path(os.environ[location]) / shortcut
                if path.is_file() and Path(shell.CreateShortcut(str(path)).TargetPath).resolve() == launcher.resolve():
                    return
        finally:
            shell = None
            pythoncom.CoUninitialize()
        raise AskError("DESKTOP_UNAVAILABLE", "开始菜单 Gemini 快捷方式未指向已核验的 Google 启动器。")

    async def read(self):
        return Surface(await self.call("get_window_state", **self.window, include_screenshot=False,
                                      tree_format="elements", full_output=True, max_depth=90,
                                      max_elements=4000, timeout_ms=5000))

    async def action(self, method, s, node, **args):
        if not node or not node.get("enabled") or not node.get("element_token"):
            raise AskError("NATIVE_UI_CHANGED", "目标桌面控件不可用。")
        return await self.call(method, **self.window, element_token=node["element_token"],
                               ui_tree_revision=s.data["ui_tree_revision"], **args)

    async def wait(self, test, message, timeout=8):
        end = asyncio.get_running_loop().time() + timeout
        while True:
            s = await self.read()
            if test(s):
                return s
            if asyncio.get_running_loop().time() >= end:
                raise AskError("NATIVE_UI_CHANGED", message)
            await asyncio.sleep(.3)

    async def prepare(self, route, verify_history, wire, prepared):
        s = await self.read()
        s.safe_editor()
        def own_draft(x):
            return (prepared == dict(self.window, route=x.route) and x.draft() == wire and
                    (x.route == route if route else chat_home(x.route)))
        if s.draft() and not own_draft(s):
            raise AskError("NATIVE_UI_CHANGED", "窗口中已有草稿。")
        if (route and route != s.route) or (not route and not chat_home(s.route)):
            await self.action("click", s, s.sidebar_link(route))
            s = await self.wait(lambda x: x.route == route if route else chat_home(x.route), "无法定位专用任务。")
        s.safe_editor()
        if s.draft() and not own_draft(s):
            raise AskError("NATIVE_UI_CHANGED", "目标视图中已有其他草稿。")
        verify_history(s)
        if not s.mode():
            if route or not chat_home(s.route) or not s.chat or s.chat.get("selected") is not True:
                raise AskError("TASK_UNVERIFIED", "无法核实原生 Task 模式。")
            await self.action("click", s, s.task)
            s = await self.wait(lambda x: x.mode() or x.user_gate(), "Task 标签没有变为选中。")
        s.safe_editor()
        model = await self.model(s, choose=not route)
        s = await self.read()
        verify_history(s)
        if not s.mode() or (s.draft() != "" and not own_draft(s)) or not s.picker or name(s.picker) != model["picker"]:
            raise AskError("TASK_UNVERIFIED", "填写前的 Task、模型或草稿已改变。")
        return s, model

    async def model(self, s, choose=False):
        if not s.mode():
            raise AskError("TASK_UNVERIFIED", "Task 标签未选中。")
        route = s.route
        def radios(x):
            return [n for n in x.content if n["role"] in {"RadioButton", "MenuItemRadio"} and not x.in_region(n, RESPONSES)]
        if not radios(s):
            await self.action("click", s, s.picker)
            s = await self.wait(lambda x: radios(x) or x.button("List view", "列表视图") or x.user_gate(),
                                "未读到可核实的模型菜单。")
        if s.button("List view", "列表视图") and not radios(s):
            await self.action("click", s, s.button("List view", "列表视图"))
            s = await self.read()
            if not radios(s):
                await self.action("click", s, s.picker)
                s = await self.wait(radios, "未读到模型单选项。")
        option = once([n for n in radios(s) if re.search(r"\b4\s+Neon\b", name(n), re.I)])
        if gate := s.user_gate():
            raise AskError("USER_ACTION_REQUIRED", gate)
        if s.route != route or not s.mode() or not option or not option.get("enabled"):
            raise AskError("MODEL_UNAVAILABLE", "Task 菜单没有可用的 4 Neon。")
        if choose and not option.get("selected"):
            await self.action("click", s, option)
            s = await self.wait(lambda x: x.picker and "Neon" in name(x.picker), "选中 Neon 后按钮未确认。")
            return await self.model(s)
        selected = [n for n in radios(s) if n.get("selected")]
        if len(selected) == 1 and selected[0] is not option:
            raise AskError("MODEL_FALLBACK", "Task 模型菜单当前选中 " + name(selected[0]) + "。")
        if selected != [option] or not s.picker or "Neon" not in name(s.picker):
            raise AskError("MODEL_UNVERIFIED", "Task 模型菜单未确认唯一选中的 4 Neon。")
        result = {"picker": name(s.picker), "option": name(option), "checked": True, "enabled": True}
        await self.action("click", s, s.picker)
        await self.wait(lambda x: x.route == route and x.mode() and not radios(x), "模型菜单关闭后状态不一致。")
        return result

    async def submit(self, s, wire, model, verify_history, record_attempt):
        origin = s.route
        def verify(x):
            verify_history(x)
            x.safe_editor()
            if x.route != origin or not x.mode() or not x.picker or name(x.picker) != model["picker"]:
                raise AskError("NATIVE_UI_CHANGED", "发送前任务或模型发生变化。")
        verify(s)
        if s.draft() not in {"", wire}:
            raise AskError("NATIVE_UI_CHANGED", "已有其他草稿。")
        if not s.draft():
            await self.action("set_value", s, s.editor, value=wire)
        s = await self.wait(lambda x: x.draft() == wire and x.send_button(),
                            "未回读到完整草稿和发送按钮。")
        verify(s)
        button = s.send_button()
        if not button["enabled"]:
            raise AskError("NATIVE_UI_CHANGED", "发送按钮已禁用。")
        record_attempt()
        await self.action("click", s, button)
