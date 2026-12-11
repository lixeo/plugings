"""Explicit native Task dispatches. Chat and web receipts live in separate tables."""
import asyncio
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import subprocess
from contextlib import closing
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID

from filelock import Timeout as LockTimeout
from mcp import McpError
from desktop_task import TASK_ID, file_label, provider_error
from gemini_web import AskError, Journal, OrcaBrowser, bot_owner, normalized
from native_cua import CuaTask, PROGRESS, RESPONSES, chat_home, name
from ego_task import EgoTask


TERMINAL = {"completed", "failed", "cancelled"}


def user_headings(s):
    headings = []
    for node in s.content:
        if node["role"] not in {"Heading", "Header", "Text"} or s.in_region(node, RESPONSES):
            continue
        echo = re.match(r"^(?:You said\s+|(?:你说|您说|你說|您說)[：:]\s*)([\s\S]+)$", name(node), re.I)
        if echo and not any(s.below(node, parent) for parent, _ in headings):
            headings.append((node, echo[1]))
    return headings


def matches(headings, markers):
    return len(headings) == len(markers) and all(
        echo.startswith(marker + ". ") for (_, echo), marker in zip(headings, markers))


def task_route(route):
    url = urlsplit(route)
    if url.scheme != "https" or url.netloc != "gemini.google.com":
        return None
    return re.fullmatch(r"/(?:u/\d+/)?(app|tasks?)/([\w-]+)/?", url.path)


def read_output(s, rows):
    """Read only values explicitly exposed within a Task result. Never execute them."""
    regions = [n for n in rows if n["role"] in {"Group", "Region", "Pane", "Section", "Article"}
               and name(n) in RESPONSES]
    leaves = [n for n in rows if any(s.below(n, r) for r in regions)]
    blocks = [n for n in leaves if n["role"] in {"Edit", "Code"} and isinstance(n.get("value"), str)]
    texts = [name(n) for n in leaves if n["role"] == "Text" and name(n) and
             not any(s.below(n, b) for b in blocks)]
    raw = "\n".join(texts)
    output = {"text": raw} if raw else {}
    # A named file/code control has a contiguous accessible value. Joining syntax
    # highlight tokens would silently corrupt indentation.
    files = [{"filename": file_label({"label": name(n)}), "content": n["value"]} for n in blocks]
    if files and all(f["filename"] for f in files) and len({f["filename"] for f in files}) == len(files):
        output["files"] = files
    elif blocks:
        output["code_blocks"] = [{"label": name(n), "content": n["value"]} for n in blocks]
    elif len(texts) == 1:
        try:
            data = json.loads(raw.removeprefix("```json\n").removesuffix("\n```"))
        except ValueError:
            data = None
        if isinstance(data, dict):
            if isinstance(data.get("plan"), str):
                output["plan"] = data["plan"]
            if isinstance(data.get("patch"), str):
                output["patch"] = data["patch"]
            files = data.get("files")
            if isinstance(files, list) and files and all(isinstance(f, dict) and
                    isinstance(f.get("filename"), str) and f["filename"].strip() and
                    isinstance(f.get("content"), str) for f in files):
                output["files"] = [{"filename": f["filename"], "content": f["content"]} for f in files]
        else:
            fences = list(re.finditer(r"(?m)^```([^\n`]*)\n([\s\S]*?)^```[ \t]*(?=\n|$)", raw))
            if fences:
                named = [{"filename": file_label({"label": m[1].strip(), "preceding": raw[:m.start()]}),
                          "content": m[2]} for m in fences]
                if all(f["filename"] for f in named) and len({f["filename"] for f in named}) == len(named):
                    output["files"] = named
    return output


def outcome(s, headings):
    """The native status control and latest echo must belong to the same Task.

    Ordinary reply text may quote a status. It cannot establish the task lifecycle.
    """
    latest = headings[-1][0]["element_index"]
    rows = [n for n in s.content if n["element_index"] > latest]
    status_nodes = [n for n in rows if n["role"] in {"Status", "Text", "Alert"} and
                    s.in_region(n, PROGRESS) and not s.in_region(n, RESPONSES)]
    states = {"Task completed": "completed", "Task complete": "completed", "任务已完成": "completed",
              "Task failed": "failed", "任务失败": "failed", "Task cancelled": "cancelled", "任务已取消": "cancelled",
              "Needs your input": "needs_user",
              "Waiting for your input": "needs_user", "需要你确认": "needs_user",
              "In progress": "running", "Task in progress": "running", "进行中": "running"}
    signals = [(name(n), states.get(name(n))) for n in status_nodes if name(n) in states]
    if len({state for _, state in signals}) != 1:
        return "submitted", {}
    label, state = signals[-1]
    details = {"native_status": label}
    progress = [name(n) for n in status_nodes if n["role"] == "Text" and name(n) and name(n) not in states]
    if progress:
        details["progress"] = progress
    if state == "completed":
        output = read_output(s, rows)
        details["artifact_status"] = ("readable" if any(k in output for k in ("files", "patch", "code_blocks"))
                                      else "text_only" if output else "unavailable")
        if output:
            details["output"] = output
    elif state == "failed":
        errors = [name(n) for n in status_nodes if provider_error(name(n))]
        details.update(code="PROVIDER_ERROR", message=errors[-1] if errors else label)
    elif state == "needs_user":
        details.update(code="USER_ACTION_REQUIRED", message=label)
    return state, details


def native_key(journal, owner, task_id):
    return hmac.digest(journal.key(), b"native-task\0" + owner.bytes + task_id.encode(), "sha256").hex()


def worker_token(journal, owner):
    mac = hmac.digest(journal.key(), b"native-worker\0" + owner.bytes, "sha256").hex()
    return f"worker.{owner.hex}.{mac}"


def readonly_database(service):
    path = (service.directory / "pending.sqlite3").resolve().as_uri()
    return closing(sqlite3.connect(path + "?mode=ro", uri=True, timeout=1))


def worker_scope(service, dispatch_id):
    """Issue a native-only scope to the currently assigned Orca worker in its own checkout."""
    session = os.getenv("ORCA_AGENT_SESSION_ID", "").removeprefix("orca_session_id:")
    handle = os.getenv("ORCA_TERMINAL_HANDLE", "")
    cwd = Path.cwd().resolve()
    failure = AskError("SCOPE_REQUIRED", "需要本次 Orca 派单的工作终端和原工作区。")
    if (not re.fullmatch(r"ctx_[0-9a-f]+", dispatch_id) or not handle.startswith("structworker_") or
            not re.fullmatch(r"[0-9a-f-]{36}", session) or bot_owner(cwd)):
        raise failure
    try:
        owner = UUID(session)
        raw = subprocess.run([OrcaBrowser().exe, "orchestration", "worker-show", "--dispatch", dispatch_id,
                              "--environment", "local", "--json", "--full"], capture_output=True, check=True, timeout=12)
        data = json.loads(raw.stdout)["result"]
        assignment, worker = data["dispatch"], data["worker"]
        root = worker["worktreeId"].split("::", 1)[1]
        if (assignment["id"] != dispatch_id or assignment["status"] != "dispatched" or assignment.get("capabilityRevokedAt")
                or assignment["assigneeHandle"] != handle or worker["agentTerminalHandle"] != handle or
                not assignment["assigneePaneKey"].startswith(f"structured-agent-session-{owner}:") or
                not Path(root).is_absolute() or not cwd.is_relative_to(Path(root).resolve())):
            raise failure
    except (OSError, subprocess.SubprocessError, ValueError, TypeError, KeyError, IndexError):
        raise failure from None
    try:
        with service.lock(), service.database() as db:
            return worker_token(Journal(db), owner)
    except LockTimeout:
        try:
            with readonly_database(service) as db:
                return worker_token(Journal(db, initialize=False), owner)
        except sqlite3.OperationalError:
            pass
        raise AskError("BUSY", "本机 Gemini 输入窗口已有提交者。") from None


def resolve_native_owner(journal, owner, token):
    if isinstance(token, str) and token.startswith("worker."):
        match = re.fullmatch(r"worker\.([0-9a-f]{32})\.[0-9a-f]{64}", token)
        if match:
            verified = UUID(hex=match[1])
            if owner in (None, verified) and hmac.compare_digest(worker_token(journal, verified), token):
                return verified
        raise AskError("INVALID_SCOPE", "本地原生 Task 派单范围无效。")
    return journal.resolve_owner(owner, token, True)


def inbox_id(sender, task_id):
    """Namespace a forwarded task inside one receiving bot. Sender comes from Orca's envelope."""
    if not sender or not re.fullmatch(TASK_ID, task_id):
        raise ValueError("需要 Orca 信封中的发起者和稳定的本地任务号。")
    encoded = json.dumps([sender, task_id], ensure_ascii=False, separators=(",", ":")).encode()
    return "inbox-" + hashlib.sha256(encoded).hexdigest()


def table(db):
    db.row_factory = sqlite3.Row
    with db:
        db.execute("CREATE TABLE IF NOT EXISTS native_turns (job TEXT, turn INTEGER, digest TEXT, "
                   "marker TEXT UNIQUE, route TEXT, receipt TEXT NOT NULL, PRIMARY KEY(job, turn))")
        db.execute("CREATE UNIQUE INDEX IF NOT EXISTS native_first_route ON native_turns(route) WHERE turn=1")


async def dispatch(service, task_id, turn=1, prompt=None, *, owner=None, scope_token=None, release_window=False,
                   channel=None, ego_space=None, resume_user_step=False, driver_factory=None, wait_seconds=12):
    if (not isinstance(task_id, str) or not re.fullmatch(TASK_ID, task_id) or type(turn) is not int or
            not 1 <= turn <= 10000 or prompt is not None and
            (not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 100000)):
        raise AskError("INVALID_INPUT", "需要稳定任务号、正整数轮号和可选的限定任务原文。")
    if (channel not in (None, "desktop", "web") or ego_space is not None and
            (type(ego_space) is not int or ego_space < 1) or type(resume_user_step) is not bool or
            resume_user_step and prompt is not None):
        raise AskError("INVALID_INPUT", "网页交接使用正整数 Ego 空间号，交还控制时只查询原轮。")
    if prompt is not None:
        prompt = normalized(prompt)
    try:
        with service.lock(), service.database() as db:
            journal = Journal(db)
            owner = resolve_native_owner(journal, owner, scope_token)
            key = native_key(journal, owner, task_id)
            table(db)
            digest = hmac.digest(bytes.fromhex(key), prompt.encode(), "sha256").hex() if prompt else None
            rows = db.execute("SELECT * FROM native_turns WHERE job=? ORDER BY turn", (key,)).fetchall()
            prior = [r for r in rows if r["turn"] < turn]
            row = next((r for r in rows if r["turn"] == turn), None)
            first = json.loads(rows[0]["receipt"]) if rows else {}
            bound_channel = first.get("channel", "desktop") if rows else channel or "desktop"
            if channel and channel != bound_channel:
                exc = AskError("CHANNEL_CONFLICT", "原任务已绑定 " + bound_channel + "，请用原通道和原编号查回。")
                exc.context = {"task_id":task_id, "channel":bound_channel, "original_submission":first["submission"]}
                raise exc
            web = bound_channel == "web"
            if not web and (ego_space is not None or resume_user_step) or web and release_window:
                raise AskError("INVALID_INPUT", "派单通道与控制参数不符。")
            place = first.get("browser", {})
            fixed_space = place.get("ego_space_id") or first.get("requested_ego_space")
            if fixed_space and ego_space and ego_space != fixed_space:
                raise AskError("CHANNEL_CONFLICT", "此任务已绑定其他 Ego 空间。")
            ego_space = fixed_space or ego_space
            # Ego can reuse a number for an independently created space. A verified
            # binding is the pair (id, name); openPage rechecks both before use.
            known_place = place.get("ego_space_id") == ego_space and bool(place.get("ego_space_name"))
            if ego_space and not known_place and db.execute("SELECT 1 FROM native_turns WHERE job<>? AND "
                    "(json_extract(receipt,'$.browser.ego_space_id')=? OR json_extract(receipt,'$.requested_ego_space')=?)",
                    (key, ego_space, ego_space)).fetchone():
                raise AskError("SPACE_IN_USE", "此 Ego 空间已属于另一项派单。")
            if row is None:
                if prompt is None:
                    raise AskError("TURN_NOT_FOUND", "此发起者没有该原生任务轮次。")
                if len(rows) != turn - 1 or (prior and (not prior[-1]["route"] or
                        json.loads(prior[-1]["receipt"])["status"] not in TERMINAL)):
                    raise AskError("TURN_ORDER", "请先在同一任务取得上一轮的终态回执。")
                result = {"source": EgoTask.source if web else CuaTask.source, "channel":bound_channel,
                          "task_id": task_id, "turn": turn, "status": "not_sent",
                          "submission": "not_sent", "reference": "ORCA-" + secrets.token_hex(8)}
                if ego_space:
                    result["requested_ego_space"] = ego_space
                if web and prior and json.loads(prior[-1]["receipt"]).get("ego_kept"):
                    result["ego_kept"] = True
                if web:
                    wire = result["reference"] + ". " + prompt
                    result["echo_hash"] = hashlib.sha256(" ".join(wire.split()).encode()).hexdigest()
                with db:
                    db.execute("INSERT INTO native_turns VALUES (?,?,?,?,NULL,?)",
                               (key, turn, digest, result["reference"], json.dumps(result)))
            else:
                if digest is not None and digest != row["digest"]:
                    raise AskError("TURN_CONFLICT", "该轮号已登记不同的派单原文。")
                result = json.loads(row["receipt"])
            def save(**updates):
                if "status" in updates:
                    for field in ("code", "message", "observation", "observation_code"):
                        result.pop(field, None)
                result.update(updates)
                with db:
                    db.execute("UPDATE native_turns SET route=?,receipt=? WHERE job=? AND turn=?",
                               (result.get("native_view_url"), json.dumps(result, ensure_ascii=False), key, turn))
            if release_window:
                if prompt is not None or result.get("native_view_url") or result["submission"] != "unknown":
                    raise AskError("INVALID_INPUT", "只可解除人工核对后仍未绑定原生视图的未知提交。")
                save(window_released=True)
                return result
            if result["status"] in TERMINAL or result.get("ego_handed_off") and not resume_user_step:
                return result
            if result["submission"] == "not_sent" and prompt is None and not resume_user_step:
                if web and place and result.get("code") == "PAGE_CHANGED":
                    # A user may have received the preflight tab after an older client
                    # returned. Read only the named space's ownership, never the editor.
                    try:
                        async with EgoTask(result, [result["reference"]], place, ego_space, None) as ui:
                            ownership = (await ui.call("ownership")).get("ownership")
                        if ownership == "agentDelegatedToUser":
                            save(ego_handed_off=True, observation_code="USER_HAS_CONTROL",
                                 observation="原专用空间已交本人。尚未发送，查询没有操作页面。")
                    except (AskError, OSError, TimeoutError):
                        pass
                return result
            route = next((r["route"] for r in rows if r["route"]), None)
            marker = result["reference"]
            markers = [r["marker"] for r in prior]
            def echoes(headings, include_current):
                expected = [*markers, marker] if include_current else markers
                if not matches(headings, expected):
                    return False
                if not web:
                    return True
                records = [json.loads(r["receipt"]) for r in prior] + ([result] if include_current else [])
                return all(hashlib.sha256(" ".join(echo.split()).encode()).hexdigest() == saved.get("echo_hash")
                           for (_,echo),saved in zip(headings, records))
            def history(s):
                if route and s.route != route:
                    raise AskError("NATIVE_UI_CHANGED", "当前窗口与已登记任务不符。")
                if not route and not chat_home(s.route):
                    raise AskError("NATIVE_UI_CHANGED", "新派单需要空白专用视图。")
                if not echoes(user_headings(s), False):
                    raise AskError("NATIVE_UI_CHANGED", "当前任务的轮数、顺序或回显与回执不符。")
            async def handoff(ui):
                save(ego_handoff_pending=True)
                await ui.handoff()
                save(ego_handed_off=True, ego_handoff_pending=False)
            try:
                sending = result["submission"] == "not_sent" and prompt is not None
                attempted_here = False
                if sending and not web and db.execute("SELECT 1 FROM native_turns WHERE job<>? AND route IS NULL "
                                          "AND coalesce(json_extract(receipt,'$.channel'),'desktop')='desktop' "
                                          "AND json_extract(receipt,'$.submission')='unknown' "
                                          "AND coalesce(json_extract(receipt,'$.window_released'),0)=0 LIMIT 1", (key,)).fetchone():
                    save(status="not_sent", code="BUSY", message="其他派单的发送尚未得到原任务确认。")
                    return result
                driver = driver_factory() if driver_factory else (
                    EgoTask(result, [*markers, marker], place, ego_space, route, resume_user_step) if web else CuaTask())
                async with driver as ui:
                    await ui.connect(launch=sending)
                    if web:
                        save(browser=ui.window, ego_handed_off=False, ego_kept=False)
                        if getattr(ui,"page_hint",None) or result.get("ego_page_hint"):
                            save(ego_page_hint=ui.page_hint)
                        gate = ui.current.user_gate()
                        if gate:
                            save(status="needs_user", code="USER_ACTION_REQUIRED", message=gate)
                            await handoff(ui)
                            return result
                        if resume_user_step and result["submission"] == "not_sent":
                            if not ui.current.mode() or ui.current.draft() != "":
                                save(status="needs_user", code="USER_ACTION_REQUIRED",
                                     message="交回的标签尚未显示空白 Task 编辑器。请本人保留原稿并选择准备好的 Task 标签。")
                                await handoff(ui)
                                return result
                            save(status="not_sent")
                            return result
                    if sending:
                        wire = f'{marker}. {prompt}'
                        try:
                            s, model = await ui.prepare(route, history, wire, result.get("prepared"))
                        except AskError as exc:
                            if not web or exc.code != "FOREIGN_DRAFT":
                                raise
                            save(status="needs_user", code="USER_ACTION_REQUIRED", observation_code=exc.code, message=str(exc))
                            await handoff(ui)
                            return result
                        save(status="not_sent", source=ui.source, prepared=dict(ui.window, route=s.route),
                             mode_before={"control": "Task", "selected": True}, model_before=model,
                             app_version=ui.version)
                        def attempt(**evidence):
                            nonlocal attempted_here
                            save(status="unconfirmed", submission="unknown", **evidence)
                            attempted_here = True
                        activation = await ui.submit(s, wire, model, history, attempt)
                        if web and activation:
                            save(activation=activation)
                            if activation.get("browser_dialog") or activation.get("popups"):
                                save(status="needs_user", code="USER_ACTION_REQUIRED",
                                     message="Ego 的发送回执显示新窗口或浏览器对话框，请本人在原专用空间检查。")
                                await handoff(ui)
                                return result
                    clock = asyncio.get_running_loop().time
                    started = clock()
                    end = started + (wait_seconds if attempted_here else 0)
                    reads = 0
                    def log_wait(reason):
                        if web and attempted_here:
                            save(web_wait={"reason":reason,"reads":reads,"elapsed_ms":round((clock()-started)*1000)})
                    while True:
                        s = await ui.read()
                        reads += 1
                        if web and result.get("activation") and s.state.get("control_events"):
                            latest = {k:s.state["control_events"][k] for k in ("input", "button") if k in s.state["control_events"]}
                            updated = result["activation"] | latest
                            if updated != result["activation"]:
                                save(activation=updated)
                        if s.user_gate():
                            if result.get("window_released"):
                                return result
                            prepared = result.get("prepared")
                            if not (web and ui.window == result.get("browser") or route and s.route == route or
                                    prepared == dict(ui.window, route=s.route) or
                                    result.get("code") == "USER_ACTION_REQUIRED" and chat_home(s.route) and not route):
                                return result | {"observation": "当前窗口未能归属本派单。"}
                            save(status="needs_user", code="USER_ACTION_REQUIRED", message=s.user_gate())
                            if web:
                                log_wait("user_action")
                                await handoff(ui)
                            return result
                        if web and s.state.get("notice") and s.route == (route or result.get("prepared",{}).get("route")):
                            save(observation_code="WEB_INTERFACE_NOTICE", observation=s.state["notice"])
                            log_wait("visible_notice")
                            return result
                        draft = s.draft()
                        prefix = marker + ". "
                        if (not route and chat_home(s.route) and isinstance(draft, str) and draft.startswith(prefix)
                                and result["submission"] == "unknown"):
                            draft_digest = hmac.digest(bytes.fromhex(key), draft[len(prefix):].encode(), "sha256").hex()
                            if hmac.compare_digest(row["digest"] if row else digest or "", draft_digest):
                                if web and attempted_here and clock() < end:
                                    await asyncio.sleep(min(.6, end-clock()))
                                    continue
                                if web:
                                    log_wait("draft_at_deadline")
                                    save(observation_code="WEB_DRAFT_UNCONFIRMED", observation=(
                                        "官网仍显示本轮的完整原草稿和发送按钮，尚无本轮回显或稳定任务链接。"
                                        "请本人在所列 Ego 空间核对原页，提交仍未知。"))
                                    if attempted_here:
                                        await handoff(ui)
                                else:
                                    save(observation_code="DRAFT_RESTORED", observation=(
                                        "当前官方窗口保留这轮的完整原草稿，未显示首次使用确认页，也未见原生任务回显。"
                                        "原发送状态仍未知，本轮查询不会再次按发送。"))
                                return result
                        if route and s.route != route:
                            link = s.sidebar_link(route)
                            if sending or not link or s.draft() != "":
                                return result | {"observation": "请在 Gemini 应用打开回执中的原任务。"}
                            await ui.action("click", s, link)
                            s = await ui.wait(lambda x: x.route == route, "无法定位已登记的原任务。")
                        identity = task_route(s.route)
                        headings = user_headings(s)
                        if route == s.route and not s.mode():
                            save(observation_code="TASK_UNVERIFIED", observation="原视图未显示 Task 选中。")
                            log_wait("task_mode_changed")
                            return result
                        if (route == s.route and headings and not matches(headings, markers)
                                and not matches(headings, [*markers, marker])):
                            save(observation_code="NATIVE_UI_CHANGED", observation="原任务当前回显与已登记轮次不同。")
                            log_wait("different_turn")
                            return result
                        if identity and s.mode() and echoes(headings, True):
                            if not route:
                                taken = db.execute("SELECT 1 FROM native_turns WHERE route=? AND job<>?",
                                                   (s.route, key)).fetchone()
                                if taken:
                                    return result | {"observation": "该原生界面已属于另一任务。"}
                                route = s.route
                            state, details = outcome(s, headings)
                            if identity[1] != "app":
                                details["native_task_id"] = identity[2]
                            if result["submission"] != "confirmed":
                                save(status="submitted", submission="confirmed", native_view_url=route)
                            if state in TERMINAL:
                                after = await ui.model(s)
                                check = await ui.read()
                                check_headings = user_headings(check)
                                if (check.route != route or not check.mode() or not echoes(check_headings, True)
                                        or outcome(check, check_headings) != outcome(s, headings)):
                                    raise AskError("NATIVE_UI_CHANGED", "验证模型期间原任务终态发生变化。")
                                save(model_after=after, mode_after={"control": "Task", "selected": True})
                            save(status=state, submission="confirmed", native_view_url=route, **details)
                            if web and state in TERMINAL:
                                await ui.keep()
                                save(ego_kept=True)
                            elif web and state == "needs_user":
                                await handoff(ui)
                            if state in TERMINAL or state == "needs_user":
                                log_wait("task_" + state)
                                return result
                        if clock() >= end:
                            log_wait("task_acknowledged" if result["submission"] == "confirmed" else "no_matching_task_at_deadline")
                            return result
                        await asyncio.sleep(min(.6, end-clock()))
            except (AskError, McpError, OSError, TimeoutError) as exc:
                code = getattr(exc, "code", "DRIVER_UNAVAILABLE")
                if web and code == "USER_HAS_CONTROL":
                    save(ego_handed_off=True, ego_handoff_pending=False, observation_code=code, observation=str(exc))
                    return result
                if result["submission"] == "not_sent" or code == "USER_ACTION_REQUIRED":
                    save(status="needs_user" if code == "USER_ACTION_REQUIRED" else result["status"],
                         code=code, message=str(exc))
                else:
                    save(observation_code=code, observation=str(exc))
                return result
    except LockTimeout:
        # An in-flight sender owns the UI. Concurrent callers can still recover its
        # last committed receipt through a read-only connection and the same owner check.
        if not (resume_user_step or release_window):
            try:
                with readonly_database(service) as db:
                    journal = Journal(db, initialize=False)
                    scoped_owner = resolve_native_owner(journal, owner, scope_token)
                    key = native_key(journal, scoped_owner, task_id)
                    existing = db.execute("SELECT digest,receipt FROM native_turns WHERE job=? AND turn=?", (key,turn)).fetchone()
                    if existing:
                        cached = json.loads(existing[1])
                        if channel and channel != cached.get("channel","desktop"):
                            raise AskError("CHANNEL_CONFLICT", "该轮已绑定其他通道。")
                        space = (cached.get("browser") or {}).get("ego_space_id") or cached.get("requested_ego_space")
                        if ego_space and space != ego_space:
                            raise AskError("CHANNEL_CONFLICT", "该轮未绑定所指的 Ego 空间。")
                        if prompt is not None and not hmac.compare_digest(existing[0],
                                hmac.digest(bytes.fromhex(key), prompt.encode(), "sha256").hex()):
                            raise AskError("TURN_CONFLICT", "该轮号已登记不同的派单原文。")
                        return cached
            except sqlite3.OperationalError:
                pass
        raise AskError("BUSY", "本机 Gemini 输入窗口已有提交者。") from None


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="把实际 Orca 来信的发件方和业务任务号转换成收件 bot 的稳定任务号。")
    parser.add_argument("--inbox-id", nargs=2, metavar=("SENDER", "TASK_ID"), required=True)
    args = parser.parse_args()
    try:
        print(inbox_id(*args.inbox_id))
    except ValueError as exc:
        parser.error(str(exc))
