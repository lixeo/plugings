"""Drive the signed Gemini Windows app using its public Windows accessibility tree."""
import json
import os
import re
import subprocess
import time
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from gemini_web import AskError, OrcaBrowser, normalized


NATIVE_ERRORS = (OSError, subprocess.SubprocessError, ImportError)
if os.name == "nt":
    from _ctypes import COMError
    NATIVE_ERRORS += (COMError,)
    try:
        import pywintypes
        NATIVE_ERRORS += (pywintypes.error,)
    except ImportError:
        pass


def changed(message):
    return AskError("DESKTOP_CHANGED", message)


def chat_url(value):
    if not isinstance(value, str):
        return None
    parsed = urlsplit(value)
    if parsed.scheme != "https" or parsed.netloc != "gemini.google.com":
        return None
    if re.fullmatch(r"/(?:u/\d+/)?app(?:/[\w-]+)?/?", parsed.path):
        return parsed.scheme + "://" + parsed.netloc + parsed.path.rstrip("/")
    return None


def home(url):
    return bool(re.fullmatch(r"/(?:u/\d+/)?app/?", urlsplit(url).path))


def unique(items):
    return items[0] if len(items) == 1 else None


@dataclass
class Node:
    el: object
    role: str
    name: str
    classes: frozenset
    props: dict
    enabled: bool
    children: list

    def walk(self):
        yield self
        for child in self.children:
            yield from child.walk()

    def leaves(self):
        if self.role.lower() in {"statictext", "text", "inlinetextbox", "description"} and self.name:
            return [self.name]
        return [s for child in self.children for s in child.leaves()]

    def controls_outside_chat(self):
        if "chat-history" in self.classes or self.role == "navigation":
            return
        yield self
        for child in self.children:
            yield from child.controls_outside_chat()


def accessible_tree(element):
    """Read a cached accessibility subtree. Exclude account/sidebar data and controls."""
    def prop(pid):
        return element.GetCachedPropertyValue(pid)

    role = prop(30101) or ""
    name = prop(30005) or ""
    if role in {"navigation", "complementary"} or name in {"Side Navigation", "侧边导航栏"}:
        return Node(None, "navigation", "", frozenset(), {}, False, [])
    classes = frozenset((prop(30012) or "").split())
    props = dict(part.split("=", 1) for part in (prop(30102) or "").split(";") if "=" in part)
    children = element.GetCachedChildren()
    return Node(element, role, name, classes, props, bool(prop(30010)),
                [accessible_tree(children.GetElement(i)) for i in range(children.Length)] if children else [])


def controls(nodes, roles, pattern):
    return [n for n in nodes if n.role in roles and re.fullmatch(pattern, n.name, re.I)]


def rendered_code(block):
    # In this desktop build the language label and toolbar precede the highlighted
    # source. UIA TextRange adds spurious line breaks between syntax tokens;
    # the accessible text runs themselves carry the original spaces and newlines.
    toolbar = [i for i, child in enumerate(block.children)
               if controls(child.walk(), {"button"}, r"Copy code|复制代码|複製程式碼|Download code|下载代码")]
    if not toolbar:
        return None
    header = block.children[:min(toolbar)]
    labels = [s for n in header for s in n.leaves() if s.strip()]
    runs = [s for n in block.children[max(toolbar) + 1:] for s in n.leaves()]
    if not runs:
        return None
    return {"label": " ".join(labels), "content": "".join(runs)}


def read_message(message, message_text, authored_text=None):
    original = message_text(message)
    body = authored_text(message) if authored_text else original
    blocks, pieces, offset = [], [], 0
    for node in message.walk():
        if "code-block" not in node.classes:
            continue
        block = rendered_code(node)
        if not block:
            continue
        displayed = message_text(node)
        pos = body.find(displayed, offset) if displayed else -1
        if pos >= 0:
            before = body[offset:pos]
            block["preceding"] = before[-512:]
            # Preserve exact source separately even if a display fence needs a terminal newline.
            width = max([3] + [len(run) + 1 for run in re.findall(r"\x60+", block["content"])])
            fence = "\x60" * width
            pieces.extend([before, fence + block["label"] + "\n", block["content"],
                           "" if block["content"].endswith("\n") else "\n", fence])
            offset = pos + len(displayed)
        blocks.append(block)
    return original, "".join([*pieces, body[offset:]]), blocks


def model_notice(text):
    if re.search(r"quota|(?:reached|hit).{0,30}limit|usage limit|达到.{0,16}上限|额度.{0,8}用完", text, re.I):
        return "QUOTA_EXCEEDED"
    if re.search(r"(?:switched to|fall(?:ing)? back to|using|(?:answer|generat)ed (?:with|by)|"
                 r"response (?:used|by)).{0,25}(?:lightweight|Hydrogen|Carbon|Flash|fast model)|"
                 r"(?:改用|切换到|切换至|本次使用|此回复由).{0,18}(轻量|快速|Hydrogen|Carbon|Flash)", text, re.I):
        return "MODEL_FALLBACK"
    return None


class Desktop:
    source = "Gemini Windows"

    def __init__(self):
        self.window = None
        self.exe = OrcaBrowser().exe

    def orca(self, *args, stdin=None):
        if not self.exe:
            raise AskError("DESKTOP_UNAVAILABLE", "找不到本机 Orca。")
        r = subprocess.run([self.exe, "computer", *map(str, args), "--environment", "local", "--json"],
                           input=stdin, capture_output=True, timeout=25, creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            envelope = json.loads(r.stdout)
        except ValueError:
            raise changed("Orca 没有返回桌面操作结果。") from None
        if not envelope.get("ok"):
            code = (envelope.get("error") or {}).get("code", "")
            raise AskError("DESKTOP_UNAVAILABLE", f"Orca 桌面控件不可用（{code}）。")
        return envelope["result"]

    def signed(self, path):
        # Only a fixed Google installation path is passed to this constant OS command.
        command = ("$s=Get-AuthenticodeSignature -LiteralPath $env:GEMINI_VERIFY_FILE; "
                   "if($s.Status -ne 'Valid' -or $s.SignerCertificate.Subject -notmatch "
                   "'(?:^|, )O=Google LLC(?:,|$)'){exit 1}")
        p = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command],
                           env=os.environ | {"GEMINI_VERIFY_FILE": str(path)}, capture_output=True,
                           timeout=18, creationflags=subprocess.CREATE_NO_WINDOW)
        if p.returncode:
            raise AskError("DESKTOP_UNAVAILABLE", "Google LLC 应用签名未通过本机校验。")

    def connect(self):
        if os.name != "nt":
            raise AskError("DESKTOP_UNAVAILABLE", "此入口需要本机 Gemini Windows 应用。")
        import comtypes.client
        import win32api
        import win32gui
        import win32process

        self.u = comtypes.client.GetModule(str(Path(os.environ["SystemRoot"]) / "System32/UIAutomationCore.dll"))
        self.api = comtypes.client.CreateObject(self.u.CUIAutomation, interface=self.u.IUIAutomation)
        install = Path(os.environ["LOCALAPPDATA"]) / "Google/Gemini"
        launcher = install / "Gemini.exe"

        def candidates():
            windows = []
            def visit(hwnd, _):
                if not win32gui.IsWindowVisible(hwnd) or win32gui.GetWindowText(hwnd) != "Gemini":
                    return
                pid = win32process.GetWindowThreadProcessId(hwnd)[1]
                try:
                    with closing(win32api.OpenProcess(0x1000, False, pid)) as proc:
                        path = Path(win32process.GetModuleFileNameEx(proc, 0)).resolve()
                except NATIVE_ERRORS:
                    return
                if (path.parent.parent == install.resolve() and re.fullmatch(r"app-[\d.]+", path.parent.name)
                        and path.name.lower() == "gemini.exe") or path == launcher.resolve():
                    windows.append((hwnd, pid, path))
            win32gui.EnumWindows(visit, None)
            return windows

        windows = candidates()
        if not windows:
            if not launcher.is_file():
                raise AskError("DESKTOP_UNAVAILABLE", "未找到本机官方 Gemini Windows 应用。")
            self.signed(launcher)
            self.orca("launch-app", launcher)
            until = time.monotonic() + 12
            while not windows and time.monotonic() < until:
                time.sleep(.25)
                windows = candidates()
        if len(windows) != 1:
            raise AskError("DESKTOP_UNAVAILABLE", "无法唯一定位 Gemini 桌面主窗口。")
        self.hwnd, self.pid, path = windows[0]
        self.signed(path)
        self.window = self.api.ElementFromHandle(self.hwnd)
        self.version = path.parent.name.removeprefix("app-")
        self.cache = self.api.CreateCacheRequest()
        self.cache.TreeScope = 7  # Element and descendants in the visible UI Automation tree
        for prop in (30005, 30101, 30102, 30012, 30010):
            self.cache.AddProperty(prop)
        deadline = time.monotonic() + 12
        while True:
            try:
                self.document()
                break
            except AskError as exc:
                if exc.code != "DESKTOP_CHANGED" or time.monotonic() >= deadline:
                    raise
                time.sleep(.3)

    def document(self):
        docs = self.window.FindAll(4, self.api.CreatePropertyCondition(30003, 50030))
        matches = []
        signin = False
        for i in range(docs.Length):
            doc = docs.GetElement(i)
            value = doc.GetCurrentPropertyValue(30045)
            url = chat_url(value)
            if url:
                matches.append((doc, url))
            elif isinstance(value, str) and urlsplit(value).hostname in {"accounts.google.com", "consent.google.com"}:
                signin = True
        if signin:
            raise AskError("USER_ACTION_REQUIRED", "Gemini 桌面应用正在显示 Google 登录或同意界面。")
        if len(matches) != 1:
            for name in ("Sign in", "Sign in with Google", "登录", "使用 Google 账号登录"):
                action = self.window.FindFirst(4, self.api.CreatePropertyCondition(30005, name))
                if action and not action.CurrentIsOffscreen:
                    raise AskError("USER_ACTION_REQUIRED", "Gemini 桌面窗口显示登录入口。")
            raise changed("桌面主窗口中未找到唯一的 Gemini 对话界面。")
        return matches[0]

    def snapshot(self, expected=None):
        for _ in range(2):
            doc, url = self.document()
            if expected is not None and url != expected:
                break
            tree = accessible_tree(doc.BuildUpdatedCache(self.cache))
            screen = Screen(self, doc, url, tree)
            current, route = self.document()
            if route == url and current.GetRuntimeId() == doc.GetRuntimeId():
                return screen
            if expected is not None:
                break
        raise changed("读取桌面窗口时对话已切换。")

    def click(self, node, url):
        if (self.document()[1] != url or node.el.CurrentName != node.name or
                not node.el.CurrentIsEnabled or node.el.CurrentIsOffscreen):
            raise changed("窗口、对话或目标控件已改变。")
        invoke = node.el.GetCurrentPattern(10000)
        if invoke:
            invoke.QueryInterface(self.u.IUIAutomationInvokePattern).Invoke()
            return
        expand = node.el.GetCurrentPattern(10005)
        if expand:
            menu = expand.QueryInterface(self.u.IUIAutomationExpandCollapsePattern)
            if menu.CurrentExpandCollapseState == 1:
                menu.Collapse()
            else:
                menu.Expand()
            return
        raise changed("控件未提供所需的 Windows 辅助功能操作。")

    def sidebar_links(self, screen):
        for name in ("Side Navigation", "侧边导航栏", "側邊導覽列"):
            hits = screen.doc.FindAll(4, self.api.CreatePropertyCondition(30005, name))
            regions = [hits.GetElement(i) for i in range(hits.Length)]
            sidebar = unique([e for e in regions if e.CurrentAriaRole in {"region", "navigation", "complementary"}])
            if sidebar:
                links = sidebar.FindAll(4, self.api.CreatePropertyCondition(30003, 50005))
                return [links.GetElement(i) for i in range(links.Length)]
        return []

    def known_threads(self, screen):
        # Keep only conversation IDs visible to this native sidebar; never read or send their titles.
        return {url for link in self.sidebar_links(screen)
                if (url := chat_url(link.GetCurrentPropertyValue(30045))) and not home(url)}

    def navigate(self, screen, destination=None, *, expand=True):
        if screen.draft or screen.attached or screen.stop:
            raise changed("桌面窗口有草稿、附件或正在生成的回复，已保留原现场。")
        # Only use the native app's sidebar, never a link authored in an answer.
        found = []
        for e in self.sidebar_links(screen):
            url = chat_url(e.GetCurrentPropertyValue(30045))
            wanted = url == destination if destination else url and home(url) and e.CurrentName in {
                "New chat", "发起新对话", "新对话"}
            if wanted and e.CurrentIsEnabled:
                found.append(e)
        if not found and expand:
            toggle = unique(controls(screen.root.controls_outside_chat(), {"button"},
                                     r"Open sidebar|Expand sidebar|打开边栏|展开侧边栏"))
            if toggle:
                self.click(toggle, screen.url)
                deadline = time.monotonic() + 4
                while time.monotonic() < deadline:
                    fresh = self.snapshot(screen.url)
                    if not controls(fresh.root.controls_outside_chat(), {"button"}, re.escape(toggle.name)):
                        return self.navigate(fresh, destination, expand=False)
                    time.sleep(.2)
        if len(found) != 1:
            raise changed("请在桌面应用的历史列表打开原对话，当前无法唯一定位入口。")
        fresh = self.snapshot(screen.url)
        if not fresh.editor or fresh.draft or fresh.attached or fresh.stop:
            raise changed("当前输入框或生成状态变化，已停止切换会话。")
        e = found[0]
        if e.CurrentIsOffscreen:
            item = e.GetCurrentPattern(10017)
            if item:
                item.QueryInterface(self.u.IUIAutomationScrollItemPattern).ScrollIntoView()
        self.click(Node(e, "link", e.CurrentName, frozenset(), {}, True, []), screen.url)

    def focused_composer(self, screen, draft):
        import win32gui
        current = self.snapshot(screen.url)
        if (not current.editor or current.draft != draft or current.attached or current.stop or
                current.identity != screen.identity or current.editor_id != screen.editor_id or
                current.picker_name != screen.picker_name or current.pairs != screen.pairs):
            raise changed("会话、历史、草稿或输入框在键盘操作前发生变化。")
        if win32gui.GetForegroundWindow() != self.hwnd:
            raise AskError("DESKTOP_FOCUS_REQUIRED", "请将 Gemini 桌面对话置于前台后继续本轮。")
        current.editor.el.SetFocus()
        fresh = self.snapshot(screen.url)
        if (not fresh.editor or fresh.identity != current.identity or fresh.editor_id != current.editor_id or
                fresh.draft != draft or fresh.pairs != current.pairs or fresh.picker_name != current.picker_name or
                fresh.attached or fresh.stop):
            raise changed("定位输入焦点时桌面对话发生变化。")
        if (win32gui.GetForegroundWindow() != self.hwnd or
                not self.api.CompareElements(self.api.GetFocusedElement(), fresh.editor.el)):
            raise AskError("DESKTOP_FOCUS_REQUIRED", "请将 Gemini 桌面对话置于前台，焦点未落在已核验的输入框。")
        return fresh

    def fill(self, screen, text):
        self.focused_composer(screen, "")
        # A paste inserts multiline source as a single edit; embedded newlines must never submit a turn.
        command = "paste-text" if any(c in text for c in "\n\t") else "type-text"
        self.orca(command, "--app", f"pid:{self.pid}", "--window-id", self.hwnd, "--text-stdin",
                  "--restore-window", "--no-screenshot", stdin=text.encode("utf-8"))

    def submit(self, screen, text, record_attempt):
        current = self.focused_composer(screen, text)
        if not current.send or not current.send.enabled:
            raise changed("桌面发送按钮已不可用。")
        record_attempt()
        self.orca("press-key", "--app", f"pid:{self.pid}", "--window-id", self.hwnd, "--key", "Return",
                  "--restore-window", "--no-screenshot")


class Screen:
    def __init__(self, driver, doc, url, root):
        self.doc, self.url, self.root = doc, url, root
        self.identity = f"{driver.pid}/{driver.hwnd}/" + ".".join(map(str, doc.GetRuntimeId()))
        ui = list(root.controls_outside_chat())
        if any(n.role in {"alertdialog", "dialog"} for n in ui):
            raise AskError("USER_ACTION_REQUIRED", "桌面应用显示对话框，请在官方应用中检查。")
        self.editor = unique(controls(ui, {"textbox"}, r"Enter a prompt for Gemini|为 Gemini 输入提示|Ask Gemini|问问 Gemini"))
        self.editor_id = tuple(self.editor.el.GetRuntimeId()) if self.editor else None
        self.draft = ""
        if self.editor:
            value = normalized(self.editor.el.GetCurrentPropertyValue(30045) or "")
            # Chromium appends a structural newline even for a single-line value.
            self.draft = value.removesuffix("\n")
            if "ql-blank" in self.editor.classes and self.draft in {"", "Ask Gemini", "问问 Gemini", "询问 Gemini"}:
                self.draft = ""
        self.picker = unique(controls(ui, {"button"}, r".*(?:(?:mode|model) picker|(?:模式|模型)选择器).*"))
        self.picker_name = self.picker.name if self.picker else ""
        expanded = bool(self.picker and self.picker.props.get("expanded") == "true")
        menu = unique([n for n in ui if n.role in {"menu", "listbox"}]) if expanded else None
        self.options = [n for n in menu.walk() if n.role in {"menuitemradio", "option"}] if menu else []
        # The periodic table also highlights unavailable elements for preview.
        # Its "List view" returns to the model radios that expose the actual selection.
        self.list_view = unique([b for n in ui if "compact-picker" in n.classes
                                 for b in controls(n.walk(), {"button"}, r"List view|列表视图|列表檢視")])
        self.option = unique([n for n in self.options if re.search(r"\b4\s+Neon\b", n.name, re.I)])
        if self.option and (self.option.props.get("disabled") == "true" or any(
                re.search(r"\blocked\b|\bupgrade to unlock\b|已锁定|已鎖定|需要升级", n.name, re.I)
                for n in self.option.walk())):
            self.option.enabled = False
        self.login = bool(controls(ui, {"button", "menuitem", "link"}, r"(?:Sign in|Log in|登录|登入)(?:\s.*)?"))
        self.stop = bool(controls(ui, {"button"}, r"(?:stop|cancel response|停止|中止)(?:[ ]?.*)?"))
        self.send = unique(controls(ui, {"button"}, r"(?:send|submit)(?: message| prompt)?|发送(?:消息|提示)?|提交"))
        self.attached = any(n.classes & {"file-preview", "file-chip", "attachment-chip", "uploaded-file"} or
                            n.role == "button" and re.match(r"Remove (?:file|attachment)|Stop (?:screen )?sharing|"
                                                          r"移除(?:文件|附件)|停止(?:屏幕)?共享", n.name, re.I)
                            for n in ui)
        for n in ui:
            if n.role in {"alert", "status"} or n.classes & {"banner", "error-message", "snackbar"}:
                notice = (n.name + " " + " ".join(n.leaves())).strip()
                issue = model_notice(notice)
                if issue:
                    err = AskError(issue, "桌面界面显示用量限制或模型回退。")
                    err.signals = {"notice": notice[:300]}
                    raise err
        def text_pattern():
            pattern = doc.GetCurrentPattern(10014)
            if not pattern:
                raise changed("桌面对话没有公开文本范围，无法无损读取答复。")
            return pattern.QueryInterface(driver.u.IUIAutomationTextPattern)
        def message_text(n):
            return normalized(text_pattern().RangeFromChild(n.el).GetText(-1))
        def authored_text(message):
            pattern = text_pattern()
            content = pattern.RangeFromChild(message.el)
            # The provider's enclosing text range can run into its sibling suggestions.
            # Bound it to the last authored child, which persists when a later turn hides the suggestions.
            children = [n for n in message.children if n.role not in {"button", "toolbar"} and
                        not n.classes.intersection({"follow-up-suggestions", "suggestion-chips", "fast-follows"})]
            if children:
                last = pattern.RangeFromChild(children[-1].el)
                content.MoveEndpointByRange(1, last, 1)
            return normalized(content.GetText(-1))
        self.pairs = transcript(root, message_text, authored_text)

    def selected(self):
        checked = [n for n in self.options if n.props.get("checked") == "true" or n.props.get("selected") == "true"]
        return bool(self.option and self.option.enabled and checked == [self.option] and
                    re.search(r"\bNeon\b", self.picker_name, re.I))


def transcript(root, message_text, authored_text=None):
    """Pair visible user/assistant regions in display order; ignore thinking and controls."""
    pairs = []
    histories = [n for n in root.walk() if "chat-history" in n.classes]
    if len(histories) > 1:
        raise changed("桌面窗口存在多个对话记录区域。")
    for group in histories[0].children if histories else ():
        queries = [n for n in group.walk() if "query-content" in n.classes]
        responses = [n for n in group.walk() if "response-container" in n.classes]
        if len(queries) > 1 or len(responses) > 1:
            raise changed("桌面记录中的消息归属不明确。")
        if queries:
            query = queries[0]
            echo = "".join(query.leaves())
            if not echo:
                # Short bubbles can expose only this accessible heading. The caller
                # still compares the full extracted text to the recorded request.
                heading = unique([n for n in query.walk() if n.role == "heading" and
                                  "screen-reader-user-query-label" in n.classes])
                if heading:
                    label = re.match(r"^(?:You said\s+|(?:你说|您说|你說|您說)[：:]\s*)([\s\S]+)$", heading.name, re.I)
                    if label:
                        echo = label[1]
            pairs.append({"echo": echo, "text": "", "done": False, "response": False})
            pieces = query.leaves()
            if len(pieces) > 1:
                pairs[-1]["other_echoes"] = [" ".join(pieces)]
        if responses:
            if not pairs or pairs[-1]["response"]:
                raise changed("桌面回复与提问无法一一归属。")
            pairs[-1]["response"] = True
            messages = [child for child in responses[0].walk() if "markdown-main-panel" in child.classes]
            if len(messages) == 1:
                message = messages[0]
                pairs[-1]["text"], pairs[-1]["formatted"], pairs[-1]["blocks"] = read_message(message, message_text, authored_text)
                body = {id(n) for n in message.walk()}
                footer = [n for n in group.walk() if id(n) not in body]
                pairs[-1]["done"] = any(n.role == "button" and n.enabled and re.fullmatch(
                    r"Copy response|Copy answer|Good response|Bad response|复制回答|复制回复|赞同|不赞同", n.name, re.I)
                    for n in footer)
                for item in footer:
                    if item.role in {"alert", "status", "button"} or item.classes & {
                            "model-disclaimer", "response-container-footer", "model-response-label-announcer"}:
                        label = item.name or " ".join(item.leaves())
                        issue = model_notice(label)
                        if issue:
                            pairs[-1]["notice"] = (issue, label[:300])
                            break
    return pairs
