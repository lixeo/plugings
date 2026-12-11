"""Verify a saved Gemini connector and the one Task composer through Chrome's Windows accessibility tree."""
import os
import re
import time
from contextlib import ExitStack, closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from filelock import FileLock

from gemlatch_queue import active_lease, read, web_instruction, write


CATEGORIES = {"Apps", "Connectors", "Connected apps", "应用", "连接器", "已连接的应用"}
CATEGORY_NAMES = {name.casefold() for name in CATEGORIES}
POPUPS = {"listbox", "menu", "tree"}
OPTIONS = {"option", "menuitem", "treeitem", "button", "listitem"}
TEXT = {"text", "statictext", "inlinetextbox", "description"}
HANDLE = re.compile(r"@[\w.-]+(?: [\w.-]+)*")
EDITORS = {"Enter a prompt for Gemini", "Ask Gemini", "为 Gemini 输入提示", "问问 Gemini", "询问 Gemini"}
SEND = {"Send", "Send message", "Send prompt", "发送", "发送消息", "发送提示"}


def one(items, error):
    items = list(items)
    if len(items) != 1:
        raise ValueError(error)
    return items[0]


@dataclass
class Node:
    role: str
    name: str
    key: list
    children: list
    enabled: bool = True
    selected: bool | None = None
    el: object = None
    classes: frozenset = frozenset()

    def walk(self):
        yield self
        for child in self.children:
            yield from child.walk()


def in_category(popup):
    # A labelled group owns its descendants. A heading owns the following siblings until the next heading.
    def visit(parent, group):
        for node in parent.children:
            if node.role == "heading":
                group = node.name
            elif node.role in OPTIONS:
                yield group, node
            elif node.role not in POPUPS:
                child_group = node.name if node.role in {"group", "region"} and node.name else group
                yield from visit(node, child_group)
    yield from visit(popup, popup.name if popup.name.strip().casefold() in CATEGORY_NAMES else "")


def candidate(root, handle, display_name="GemLatch", *, typed_query=None):
    matches = []
    labels = {handle, display_name + " " + handle, handle + " " + display_name}
    options = [(group, item) for popup in root.walk() if popup.role in POPUPS
               for group, item in in_category(popup) if group.strip().casefold() in CATEGORY_NAMES]
    for group, item in options:
        names = {" ".join(n.name.split()) for n in item.walk()}
        label = " ".join(item.name.split())
        exact = label in labels or (label in {"", display_name} and handle in names)
        # Gemini also renders a single filtered connector as the full saved handle without its leading @.
        filtered = (typed_query == handle and len(options) == 1 and label == display_name == handle[1:])
        if (exact or filtered) and all("@" not in name or name in labels for name in names):
            matches.append((group, item))
    group, target = one(matches, "应用候选中须能唯一读到已保存的完整 @handle 及其 Apps 或 Connectors 分类。")
    if not target.enabled:
        raise ValueError("选中的应用候选不可用。")
    return group, target


def task_editor(root):
    nodes = list(root.walk())
    for n in nodes:
        if (n.role in {"dialog", "alertdialog"} or n.classes & {"user-query", "model-response", "attachment-chip",
                "file-preview", "uploaded-file"} or n.name.startswith("model-response-message-content")
                or (n.role == "button" and re.match(r"Stop response|Remove (?:file|attachment)|停止回答|移除文件", n.name, re.I))):
            raise ValueError("专用 Task 正在显示对话、附件、回复或已有消息。请保留现场。")
    def mode(names, selected):
        button = one((n for n in nodes if n.role in {"button", "tab", "radio"} and n.name in names),
                     "未能唯一定位官网 Task 和 Chat 开关。")
        if button.selected is not selected or not button.enabled:
            raise ValueError("官网须已选 Task 并关闭 Chat。")
    mode({"Task", "任务"}, True)
    mode({"Chat", "聊天"}, False)
    return one((n for n in nodes if n.role == "textbox" and n.name in EDITORS and n.enabled),
               "未能唯一定位专用 Task 的可用输入框。")


def neon_menu(root):
    checked = [n for menu in root.walk() if menu.role in {"menu", "listbox"}
               for n in menu.walk() if n.role in {"menuitemradio", "radio", "option"} and n.selected is True]
    model = one(checked, "请展开模型菜单，核对唯一选中的 4 Neon。")
    if not model.enabled or not re.search(r"(?<![\w])4\s+Neon(?![\w])", model.name, re.I):
        raise ValueError("当前选中项未证实为可用的 4 Neon。")
    return "4 Neon"


def closed_neon(root):
    one((n for n in root.walk() if n.role == "button" and n.enabled and re.fullmatch(
        r"Open mode picker, currently (?:4 )?Neon|打开模式选择器[，,]\s*当前(?:为|是)\s*(?:4 )?Neon", n.name, re.I)),
        "当前输入框旁的模型选择器未显示 Neon。")


def draft(view, editor):
    text = view.value(editor).strip()
    if "ql-blank" in editor.classes and (text in EDITORS or text == "Describe a task"):
        return ""
    return text


def connector(view, capability):
    def connected(region):
        controls = {"Disconnect " + region.name, "断开与 " + region.name + " 的连接"}
        return any(n.role == "button" and n.name in controls for n in region.walk())
    region = one((n for n in view.root.walk() if n.role == "region" and n.name and connected(n)),
                 "请在另一个专用 Chrome 窗口打开已连接 GemLatch 应用的详情。")
    def field(labels):
        result = []
        headings = {"Categories", "Handle", "MCP URL", "Last synced", "Made by", "类别", "标识", "MCP 网址"}
        for parent in region.walk():
            for index, child in enumerate(parent.children):
                if child.name.strip() not in labels:
                    continue
                for sibling in parent.children[index+1:]:
                    if sibling.name.strip() in headings or sibling.role == "heading":
                        break
                    result.extend(sibling.walk())
        return result
    if (not any(n.name == "Custom MCP" for n in field({"Categories", "类别"}))
            or not any(n.name == capability or (n.role in {"link", "textbox"} and view.value(n) == capability)
                       for n in field({"MCP URL", "MCP 网址"}))):
        raise ValueError("应用详情未能证实 Custom MCP、已连接及与本次临时入口一致。")
    handle = one({n.name for n in field({"Handle", "标识"}) if HANDLE.fullmatch(n.name)},
                 "应用详情的 Handle 字段须公开显示唯一的完整 @handle。")
    return region.name, handle


def mention(editor, handle):
    # Ignore a text leaf that repeats its enclosing chip name. Keep the control identity for the final read.
    def find(node):
        for child in node.children:
            if child.name in {handle, handle[1:]} and child.role in TEXT | {"link", "button", "group"}:
                yield child
            else:
                yield from find(child)
    return one(find(editor), "未能在输入框中唯一定位从应用候选插入的标签。")


def clean_composition(text, handle, tail=""):
    # Chromium may surround a selected chip with BOMs, and use a nonbreaking space after it.
    # Preserve every character in the instruction and task ID.
    prefix = r"\ufeff*@?" + re.escape(handle[1:]) + r"\ufeff*"
    suffix = r"[ \u00a0]+" + re.escape(tail) if tail else r"[ \u00a0]*"
    return re.fullmatch(prefix + suffix, text) is not None


def send_control(view, proof):
    editor = task_editor(view.root)
    if view.identity != proof["window"] or editor.key != proof["editor"]:
        raise ValueError("临发送时 Task 页面或输入框已改变。")
    closed_neon(view.root)
    if any(n.role in POPUPS for n in view.root.walk()):
        raise ValueError("发送前仍有菜单打开。")
    handle = proof["handle"]
    if (mention(editor, handle).key != proof["chip"]
            or not clean_composition(draft(view, editor), handle, web_instruction(proof["task_id"]))):
        raise ValueError("原应用标签或派单正文已变化。只可在原标签后追加本号固定取单指令。")
    return one((n for n in view.root.walk() if n.role == "button" and n.name in SEND and n.enabled),
               "未能唯一定位可用的 Send 按钮。")


@contextmanager
def window_guard(hwnd):
    if not hwnd:
        raise ValueError("请先指定专用 Task 窗口，核对模式和模型。")
    import win32event
    with closing(win32event.CreateMutex(None, False, f"Local\\Orca-GemLatch-Task-{hwnd}")) as mutex:
        if win32event.WaitForSingleObject(mutex, 0) not in (0, 128):
            raise ValueError("另一个本机调用正在操作同一任务窗口。")
        try:
            yield
        finally:
            win32event.ReleaseMutex(mutex)


class ChromeWindow:
    """Take a fresh snapshot of just the visible document of the explicitly named Chrome window."""
    def __init__(self, hwnd, kind):
        import comtypes.client
        import win32api
        import win32gui
        import win32process
        if not hwnd or not win32gui.IsWindowVisible(hwnd) or win32gui.IsIconic(hwnd):
            raise ValueError("指定的 Chrome 窗口未在显示。")
        pid = win32process.GetWindowThreadProcessId(hwnd)[1]
        with closing(win32api.OpenProcess(0x1000, False, pid)) as proc:
            if Path(win32process.GetModuleFileNameEx(proc, 0)).name.lower() != "chrome.exe":
                raise ValueError("指定窗口未归属 Google Chrome。")
        self.u = comtypes.client.GetModule(str(Path(os.environ["SystemRoot"]) / "System32/UIAutomationCore.dll"))
        self.api = comtypes.client.CreateObject(self.u.CUIAutomation, interface=self.u.IUIAutomation)
        window = self.api.ElementFromHandle(hwnd)
        docs = window.FindAll(4, self.api.CreatePropertyCondition(30003, 50030))
        def top_document(doc):
            parent = self.api.ControlViewWalker.GetParentElement(doc)
            while parent and not self.api.CompareElements(parent, window):
                if parent.CurrentControlType == 50030:
                    return False
                parent = self.api.ControlViewWalker.GetParentElement(parent)
            return bool(parent)
        visible = [doc for i in range(docs.Length) if not (doc := docs.GetElement(i)).CurrentIsOffscreen
                   and top_document(doc)]
        doc = one(visible, "指定窗口须显示唯一的官网文档。")
        self.check_page(doc.GetCurrentPropertyValue(30045), kind)
        self.identity = [hwnd, pid, *doc.GetRuntimeId()]
        cache = self.api.CreateCacheRequest()
        cache.TreeScope = 7
        cache.TreeFilter = self.api.RawViewCondition  # Include text runs inside the rich editor.
        for prop in (30101, 30005, 30003, 30012, 30102, 30010, 30022, 30036, 30041, 30079, 30086):
            cache.AddProperty(prop)
        self.root = self.node(doc.BuildUpdatedCache(cache))

    @staticmethod
    def check_page(url, kind):
        parsed = urlsplit(url if isinstance(url, str) else "")
        path = (r"/(?:u/\d+/)?app/?" if kind == "task" else
                r"/(?:u/\d+/)?(?:apps|customize/connectors)(?:/[^/?#]+)?/?")
        if parsed.scheme != "https" or parsed.netloc != "gemini.google.com" or not re.fullmatch(path, parsed.path):
            raise ValueError("专用窗口未显示预期的官网空白 Task 或已保存的连接详情。")

    def node(self, el, *, nested=False):
        p = el.GetCachedPropertyValue
        if nested and p(30003) == 50030:
            return None
        role = str(p(30101) or "").lower()
        if not role:
            role = {50000:"button", 50004:"textbox", 50005:"link", 50007:"listitem", 50008:"list",
                    50011:"menuitem", 50020:"text", 50026:"group", 50030:"document"}.get(p(30003), "")
        name = str(p(30005) or "")
        if role in {"navigation", "complementary"} or name in {"Side Navigation", "侧边导航栏"} or p(30022):
            return None
        props = dict(part.split("=", 1) for part in (p(30102) or "").split(";") if "=" in part)
        flags = [props[k] for k in ("pressed", "checked", "selected") if k in props]
        selected = None
        if flags:
            selected = all(v == "true" for v in flags)
        elif p(30041):  # IsTogglePatternAvailable
            selected = p(30086) == 1
        elif p(30036):  # IsSelectionItemPatternAvailable
            selected = bool(p(30079))
        children = el.GetCachedChildren()
        kids = [] if not children else [child for i in range(children.Length)
                                        if (child := self.node(children.GetElement(i), nested=True)) is not None]
        return Node(role, name, list(el.GetRuntimeId()), kids, bool(p(30010)), selected, el,
                    frozenset((p(30012) or "").split()))

    def value(self, node):
        value = node.el.GetCurrentPattern(10002)
        if value:
            return value.QueryInterface(self.u.IUIAutomationValuePattern).CurrentValue or ""
        value = node.el.GetCurrentPropertyValue(30045)
        if isinstance(value, str) and value:
            return value
        if node.role == "textbox":
            raise ValueError("输入框没有公开可核验的 Value。")
        return ""

    def action(self, node):
        if (node.el.CurrentIsOffscreen or not node.el.CurrentIsEnabled or node.el.CurrentName != node.name
                or list(node.el.GetRuntimeId()) != node.key):
            raise ValueError("目标控件已变化。")
        invoke = node.el.GetCurrentPattern(10000)
        if invoke:
            return "Invoke", invoke.QueryInterface(self.u.IUIAutomationInvokePattern).Invoke
        selection = node.el.GetCurrentPattern(10010)
        if node.role != "button" and selection:
            return "Select", selection.QueryInterface(self.u.IUIAutomationSelectionItemPattern).Select
        raise ValueError("该控件没有可核对的激活操作。")


def operate(work, action, task_window=None, app_window=None, *, read_window=ChromeWindow):
    with FileLock(str(work / "receipt.lock"), timeout=6), ExitStack() as locks:
        receipt = work / "receipt.json"
        row = read(receipt)
        if row["google_submission"] != "not_sent":
            raise ValueError("此号已提交或提交状态待核实。请按原号查询。")
        lease, private_url = active_lease(work)
        proof = row.get("web_binding") or {}
        hwnd = task_window or (proof.get("window") or [None])[0]
        locks.enter_context(window_guard(hwnd))
        view = read_window(hwnd, "task")
        editor = task_editor(view.root)
        common = {"task_id": row["task_id"], "lease_id": lease, "window": view.identity, "editor": editor.key}
        if action == "model":
            if draft(view, editor):
                raise ValueError("核验模型前需要空白输入框。")
            row["web_binding"] = {**common, "model": neon_menu(view.root), "model_selected_enabled": True,
                                  "task_selected": True, "chat_selected": False}
            write(receipt, row)
            return row["web_binding"]
        if proof.get("model") != "4 Neon" or any(proof.get(k) != v for k, v in common.items()):
            raise ValueError("请先在同一连接和同一空白 Task 输入框核验 4 Neon。")
        closed_neon(view.root)
        if action == "bind":
            if not app_window or app_window == hwnd:
                raise ValueError("请明确指定第二个已保存应用详情窗口。")
            detail = read_window(app_window, "connector")
            display_name, handle = connector(detail, private_url)
            # A second window was read. Re-scope the candidate to the same, still-visible Task editor.
            view = read_window(hwnd, "task")
            editor = task_editor(view.root)
            if view.identity != common["window"] or editor.key != common["editor"]:
                raise ValueError("核对应用详情期间，Task 页面或输入框发生变化。")
            closed_neon(view.root)
            query = draft(view, editor)
            if query not in {"@", handle}:
                raise ValueError("应用选择前输入框中只能有 @ 或已保存的 @handle。")
            group, option = candidate(view.root, handle, display_name, typed_query=query)
            old_ids = [n.key for n in editor.walk()]
            method, activate = view.action(option)
            activate()
            end = time.monotonic() + 3
            while True:
                current = read_window(hwnd, "task")
                fresh = task_editor(current.root)
                if current.identity != view.identity or fresh.key != editor.key:
                    raise ValueError("选择应用时页面或输入框已改变。")
                closed_neon(current.root)
                if not any(n.role in POPUPS for n in current.root.walk()) and clean_composition(draft(current, fresh), handle):
                    try:
                        chip = mention(fresh, handle)
                    except ValueError:
                        chip = None
                    if chip is not None and chip.key not in old_ids:
                        break
                if time.monotonic() >= end:
                    raise ValueError("已尝试选择候选，未能核实菜单关闭及应用标签插入。")
                time.sleep(.1)
            proof = {**proof, "display_name": display_name, "handle": handle, "category": group, "candidate_handle": handle,
                     "candidate": option.key, "candidate_role": option.role, "candidate_label": option.name,
                     "full_handle_query": query == handle, "action": method,
                     "saved_app_window": detail.identity, "endpoint_matches_current_lease": True, "chip": chip.key,
                     "binding_checked_at": time.time()}
            row["web_binding"] = proof
            write(receipt, row)
            return {"web_binding": proof, "append_after_chip": " " + web_instruction(row["task_id"])}
        if (action not in {"reserve", "send-once"} or not proof.get("chip")
                or proof.get("category", "").strip().casefold() not in CATEGORY_NAMES):
            raise ValueError("尚未从已核对的应用分类激活确切的已保存候选。")
        detail = read_window(proof["saved_app_window"][0], "connector")
        if (detail.identity != proof["saved_app_window"]
                or connector(detail, private_url) != (proof.get("display_name", "GemLatch"), proof["handle"])):
            raise ValueError("原应用详情或与本次连接匹配的 handle 已变化。")
        view = read_window(hwnd, "task")
        send = send_control(view, proof)
        view.action(send)
        if active_lease(work)[0] != lease:
            raise ValueError("临发送时连接已变化。")
        row["google_submission"] = "unknown"  # Persist before the only allowed activation, including on process loss.
        proof["send_control"] = send.key
        proof["send_action"] = "operator_reserved" if action == "reserve" else "reserved_before_recheck"
        write(receipt, row)
        if action == "send-once":
            last = read_window(hwnd, "task")
            target = send_control(last, proof)
            if target.key != send.key or active_lease(work)[0] != lease:
                raise ValueError("临发送时 Send 控件或连接发生变化。请按原号查回。")
            _, activate = last.action(target)
            proof.update(send_action="invoke_unknown", send_checked_at=time.time())
            write(receipt, row)
            activate()
            proof["send_action"] = "invoke_returned"
            write(receipt, row)
        return {"google_submission": "unknown", "single_activation_reserved": True, "web_binding": proof}
