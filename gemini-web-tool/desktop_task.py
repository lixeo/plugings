"""Bot-scoped, idempotent development turns in a Gemini Windows conversation."""
import hashlib
import hmac
import json
import re
import sqlite3
import time

from filelock import Timeout as LockTimeout

from desktop_ui import Desktop, NATIVE_ERRORS, changed, home
from gemini_web import AskError, Journal, normalized


TASK_ID = r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}"
PLAN = ('Give a short implementation and test plan for the supplied task. Return one JSON object '
        'with a string field "plan". Encode line breaks inside the string as JSON escapes.')
CODE = ('Use the preceding plan and the new requirements or test feedback to write or revise the code. '
        'Return one JSON object with "files": [{"filename": "relative filename", "content": '
        '"complete exact file text"}], or with "patch": "unified diff". Preserve all whitespace '
        'by using JSON string escapes. Put the JSON in a fenced code block. Do not run commands or access external files.')


def wire_text(turn, nonce, prompt, version=3):
    if version >= 3:
        if turn == 1 and not re.search(r"\bplan\b|how (?:would|should)|what steps|计划|规划|方案|如何|怎么", prompt, re.I):
            return "How should we implement and test this task? " + prompt
        if turn > 1 and not re.search(r"\b(?:implement|code|write|revise|fix|patch)\b|实现|代码|修订|补丁|修复", prompt, re.I):
            return "Please revise the code using our plan. " + prompt
        return prompt
    if version == 1:
        return json.dumps({"request": PLAN if turn == 1 else CODE, "turn_ref": nonce, "context": prompt},
                          ensure_ascii=False, separators=(",", ":"))
    request = ("Give a brief implementation and test plan." if turn == 1 else CODE)
    # A single-line JSON string retains embedded source lines and indentation in
    # the editor. Ordinary one-line feedback stays readable as written.
    context = json.dumps(prompt, ensure_ascii=False) if "\n" in prompt else prompt
    return f"{context} {request} [ref {nonce}]"


def visual_echo(text, version=2):
    # Verify the exact draft before Return. Rendered chat bubbles can fold source whitespace.
    if version >= 3:
        return " ".join(text.split())
    return re.sub(r"[ \t]+", " ", text)


def provider_error(text):
    return bool(isinstance(text, str) and re.fullmatch(
        r"I seem to be encountering an error\.(?: Can I try something else for you\?)?|"
        r"I'm having a hard time fulfilling your request\.(?: Can I help you with something else instead\?)?|"
        r"I encountered an error doing what you asked\.(?: Could you try again\?)?|"
        r"Sorry, something went wrong\.(?: Please try your request again\.)?|"
        r"Something went wrong\.?(?: Please try again\.?)?|出了点问题[。！]?.*", text.strip(), re.I))


def checked_output(output):
    for key in ("plan", "raw_answer"):
        if provider_error(output.get(key)):
            return {"provider_error": output[key], "format_status": "provider_error"}
    return output


def decode_answer(text, turn):
    # Decode a single legacy JSON object without evaluating any strings in it.
    if provider_error(text):
        return {"provider_error": text, "format_status": "provider_error"}
    decoder = json.JSONDecoder()
    candidates = []
    offset = 0
    while (start := text.find("{", offset)) >= 0:
        try:
            obj, used = decoder.raw_decode(text[start:])
        except ValueError:
            offset = start + 1
            continue
        offset = start + used
        if turn == 1 and isinstance(obj.get("plan"), str) and obj["plan"].strip():
            candidates.append({"plan": obj["plan"]})
        elif turn > 1 and isinstance(obj.get("patch"), str) and obj["patch"].strip():
            candidates.append({"patch": obj["patch"]})
        elif turn > 1 and isinstance(obj.get("files"), list) and obj["files"]:
            files = obj["files"]
            if all(isinstance(f, dict) and isinstance(f.get("filename"), str) and f["filename"].strip()
                   and isinstance(f.get("content"), str) for f in files):
                candidates.append({"files": [{"filename": f["filename"], "content": f["content"]} for f in files]})
    if len(candidates) == 1:
        return candidates[0]
    if turn == 1 and not candidates:
        return {"plan": text}
    # Keep a completed turn available for an explicit correction in the same chat.
    return {"raw_answer": text, "format_status": "unparsed"}


def file_label(block):
    filename = r"(?:[\w.-]+[/\\])*[\w.-]+\.[a-zA-Z0-9]{1,12}"
    if re.fullmatch(filename, block["label"]):
        return block["label"]
    for line in reversed(block.get("preceding", "").strip().splitlines()[-3:]):
        line = line.strip().strip("*# \x60")
        quoted = re.findall(r"[\x60“\"]([^\x60”\"\r\n]+\.[A-Za-z0-9]{1,12})[\x60”\"]", line)
        matches = quoted or re.findall(r"(?<![\w/\\.-])(" + filename + r")(?![\w/\\-])", line)
        if len(set(matches)) == 1:
            return matches[0].rstrip(".")
    return None


def turn_output(pair, stage):
    blocks = pair.get("blocks", [])
    text = pair.get("formatted", pair["text"])
    if not blocks or stage == 1:
        return decode_answer(text, stage)
    if len(blocks) == 1:
        block = blocks[0]
        if block["label"].lower() == "json":
            structured = decode_answer(block["content"], stage)
            if "raw_answer" not in structured:
                return structured
        if block["label"].lower() in {"diff", "patch"} or block["content"].startswith(("diff --git ", "--- ")):
            return {"patch": block["content"]}
    files = [{"filename": file_label(b), "content": b["content"]} for b in blocks]
    if all(f["filename"] for f in files) and len({f["filename"] for f in files}) == len(files):
        return {"files": files}
    return {"code_blocks": [{"label": b["label"], "content": b["content"]} for b in blocks], "raw_answer": text}


class Ledger:
    def __init__(self, db, journal, owner, task_id):
        self.db = db
        self.key = hmac.digest(journal.key(), b"desktop-task\0" + owner.bytes + task_id.encode(), "sha256").hex()
        db.row_factory = sqlite3.Row
        with db:
            db.execute("CREATE TABLE IF NOT EXISTS desktop_tasks "
                       "(task TEXT PRIMARY KEY, thread TEXT UNIQUE, identity TEXT)")
            db.execute("CREATE TABLE IF NOT EXISTS desktop_turns "
                       "(task TEXT, turn INTEGER, digest TEXT, nonce TEXT, echo TEXT, submission TEXT, "
                       "model TEXT, result TEXT, failure TEXT, PRIMARY KEY(task,turn))")
            columns = {r[1] for r in db.execute("PRAGMA table_info(desktop_turns)")}
            if "wire_version" not in columns:
                db.execute("ALTER TABLE desktop_turns ADD COLUMN wire_version INTEGER DEFAULT 1")
            if "body_digest" not in columns:
                db.execute("ALTER TABLE desktop_turns ADD COLUMN body_digest TEXT")
            if "prepared" not in columns:
                db.execute("ALTER TABLE desktop_turns ADD COLUMN prepared TEXT")

    def digest(self, text):
        return hmac.new(bytes.fromhex(self.key), text.encode("utf-8"), hashlib.sha256).hexdigest()

    def body_digest(self, pair):
        blocks = [(b["label"], b["content"]) for b in pair.get("blocks", [])]
        return self.digest(json.dumps([pair.get("formatted", pair["text"]), blocks], ensure_ascii=False))

    def row(self, turn):
        return self.db.execute("SELECT * FROM desktop_turns WHERE task=? AND turn=?", (self.key, turn)).fetchone()

    def session(self):
        return self.db.execute("SELECT * FROM desktop_tasks WHERE task=?", (self.key,)).fetchone()

    def reserve(self, turn, prompt, stage):
        row = self.row(turn)
        if row:
            if prompt is not None and self.digest(prompt) != row["digest"]:
                raise AskError("TURN_CONFLICT", "这个任务轮号已绑定不同的请求。")
            if prompt is not None:
                wire = wire_text(stage, row["nonce"], prompt, row["wire_version"])
                visible = visual_echo(wire, row["wire_version"])
                if row["echo"] == self.digest(wire) and visible != wire:
                    with self.db:
                        self.db.execute("UPDATE desktop_turns SET echo=? WHERE task=? AND turn=?",
                                        (self.digest(visible), self.key, turn))
                    row = self.row(turn)
            return row
        if prompt is None:
            raise AskError("TURN_NOT_FOUND", "此 bot 没有该任务轮次的回执。")
        previous = self.row(turn - 1)
        if turn != 1 and not (previous and previous["result"]):
            raise AskError("TURN_ORDER", "请先完成并取回上一轮。")
        nonce = ""
        with self.db:
            self.db.execute("INSERT OR IGNORE INTO desktop_tasks(task) VALUES (?)", (self.key,))
            self.db.execute("INSERT INTO desktop_turns(task,turn,digest,nonce,echo,submission,wire_version) "
                            "VALUES (?,?,?,?,?,'not_sent',3)",
                            (self.key, turn, self.digest(prompt), nonce, self.digest(visual_echo(wire_text(stage, nonce, prompt), 3))))
        return self.row(turn)

    def update(self, turn, **fields):
        assert fields.keys() <= {"submission", "model", "result", "failure", "body_digest", "prepared"}
        with self.db:
            self.db.execute("UPDATE desktop_turns SET " + ",".join(f"{k}=?" for k in fields) +
                            " WHERE task=? AND turn=?", (*fields.values(), self.key, turn))

    def pin(self, field, value):
        assert field in {"identity", "thread"}
        with self.db:
            self.db.execute(f"UPDATE desktop_tasks SET {field}=? WHERE task=?", (value, self.key))

    def confirm(self, turn, thread):
        with self.db:
            self.db.execute("UPDATE desktop_tasks SET thread=? WHERE task=?", (thread, self.key))
            self.db.execute("UPDATE desktop_turns SET submission='confirmed' WHERE task=? AND turn=?", (self.key, turn))


class Run:
    def __init__(self, ui, ledger, task_id, turn, prompt, timeout, interval):
        self.ui, self.ledger = ui, ledger
        self.task_id, self.turn, self.prompt = task_id, turn, prompt
        self.timeout, self.interval = timeout, interval
        self.prior = list(ledger.db.execute("SELECT * FROM desktop_turns WHERE task=? AND turn<? ORDER BY turn",
                                            (ledger.key, turn)))
        self.stage = 2 if any(row["result"] and "plan" in checked_output(json.loads(row["result"])["output"])
                              for row in self.prior) else 1
        self.row = ledger.reserve(turn, prompt, self.stage)
        self.submission = self.row["submission"]
        self.thread = ledger.session()["thread"]
        self.witnessed_attempt = False
        self.existing_threads = set()

    def echo_matches(self, pair, expected):
        alternatives = [pair["echo"], *pair.get("other_echoes", ())]
        return any(self.ledger.digest(visual_echo(text, expected["wire_version"])) == expected["echo"]
                   for text in alternatives)

    def guard(self, screen, after=False):
        pairs = screen.pairs
        if not len(self.prior) <= len(pairs) <= len(self.prior) + int(after):
            raise changed("当前桌面对话的轮数与本机回执不符。")
        for pair, expected in zip(pairs, self.prior):
            if not self.echo_matches(pair, expected) or not pair["done"]:
                raise changed("已有对话与本任务的历史轮次不符。")
            if pair.get("notice"):
                code, message = pair["notice"]
                err = AskError(code, "桌面历史回复带有用量限制或模型回退提示。")
                err.signals = {"notice": message}
                raise err
            original = json.loads(expected["result"])
            if expected["body_digest"]:
                if self.ledger.body_digest(pair) != expected["body_digest"]:
                    raise changed("先前回复的正文或代码已改变。")
            elif self.ledger.digest(pair["text"]) != original["visible_digest"]:
                raise changed("先前回复已改变，无法确认当前计划或代码版本。")
            elif (expected["wire_version"] >= 3 and
                    turn_output(pair, 1 if original["stage"] == "plan" else 2) != checked_output(original["output"])):
                raise changed("先前回复的代码或格式已变化。")
        if len(pairs) == self.turn and not self.echo_matches(pairs[-1], self.row):
            raise changed("当前输入回显与本轮回执不符。")
        return screen

    def wait(self, read, predicate, message, seconds=7):
        deadline = time.monotonic() + seconds
        while True:
            screen = read()
            if predicate(screen):
                return screen
            if time.monotonic() >= deadline:
                raise changed(message)
            time.sleep(self.interval)

    def position(self, after):
        s = self.ui.snapshot()
        other = self.ledger.db.execute(
            "SELECT 1 FROM desktop_tasks JOIN desktop_turns USING(task) WHERE task<>? "
            "AND thread IS NULL AND submission<>'not_sent' AND identity=?", (self.ledger.key, s.identity)).fetchone()
        if other:
            raise AskError("BUSY", "另一任务的首次提交仍待核实，当前窗口已保留。")
        if self.thread and self.thread != s.url:
            self.ui.navigate(s, self.thread)
            s = self.wait(self.ui.snapshot, lambda x: x.url == self.thread, "桌面未打开回执记录的会话。")
        elif not self.thread and after:
            if not self.first_receipt_matches(s):
                raise changed("原窗口已变化，首次发送结果未知，已保留回执。")
        elif not self.thread:
            self.existing_threads = self.ui.known_threads(s)
            if not home(s.url):
                self.existing_threads.add(s.url)
                self.ui.navigate(s)
                s = self.wait(self.ui.snapshot, lambda x: home(x.url), "桌面未切到空白新对话。")
            expected = (s.url, s.identity, s.editor_id)
            since = time.monotonic()
            def stable():
                current = self.ui.snapshot(expected[0])
                if (current.url, current.identity, current.editor_id) != expected or not current.editor or current.pairs:
                    raise changed("新对话未稳定，已停止填写。")
                return current
            s = self.wait(stable, lambda _: time.monotonic() - since >= min(1.2, self.interval * 3),
                          "新对话未稳定。")
            self.ledger.pin("identity", s.identity)
        return self.guard(s, after)

    def first_receipt_matches(self, screen):
        if self.row["wire_version"] >= 3:
            # Human-readable prompts need no public marker. Only the submitting operation
            # may bind its first echo to a newly created native conversation. After a crash,
            # an unbound plain echo in an arbitrary window cannot establish ownership.
            if not self.witnessed_attempt or screen.identity != self.ledger.session()["identity"]:
                return False
            if home(screen.url):
                return True
            claimed = self.ledger.db.execute("SELECT 1 FROM desktop_tasks WHERE thread=?", (screen.url,)).fetchone()
            return screen.url not in self.existing_threads and not claimed
        if screen.identity == self.ledger.session()["identity"]:
            return True
        # After a renderer restart, a complete nonce-bearing first echo on a real
        # thread still identifies this request. A blank restart does not.
        return (not home(screen.url) and len(screen.pairs) == 1 and
                self.echo_matches(screen.pairs[0], self.row))

    def model(self, s, *, choose, after):
        def read():
            return self.guard(self.ui.snapshot(s.url), after)
        if not s.picker:
            if s.login:
                raise AskError("USER_ACTION_REQUIRED", "Gemini 桌面应用显示登录入口。")
            raise AskError("MODEL_UNVERIFIED", "桌面窗口没有可确认的模型菜单。")
        def listed(screen):
            if not screen.options and not screen.list_view and screen.picker.props.get("expanded") != "true":
                self.ui.click(screen.picker, screen.url)
            screen = self.wait(read, lambda x: bool(x.options or x.list_view or x.login), "未能打开桌面模型菜单。")
            if screen.list_view and not screen.options:
                self.ui.click(screen.list_view, screen.url)
                screen = self.wait(read, lambda x: not x.list_view or bool(x.options), "桌面仍在显示模型周期表。")
                if not screen.options and screen.picker.props.get("expanded") != "true":
                    self.ui.click(screen.picker, screen.url)
                screen = self.wait(read, lambda x: bool(x.options), "模型列表视图未显示可核验的选项。")
            return screen
        s = listed(s)
        if not s.option or not s.option.enabled:
            err = AskError("USER_ACTION_REQUIRED" if s.login else "MODEL_UNAVAILABLE",
                           "桌面模型菜单中的 Gemini 4 Neon 缺失、锁定或禁用。")
            err.signals = {"picker": s.picker_name, "option": s.option.name if s.option else None, "enabled": False}
            raise err
        if choose and not s.selected():
            self.ui.click(s.option, s.url)
            selection_settled = time.monotonic() + .8
            s = self.wait(read, lambda x: not x.options or (x.selected() and time.monotonic() >= selection_settled),
                          "桌面模型选择未生效。")
            s = listed(s)
        if not s.selected():
            err = AskError("MODEL_FALLBACK" if not choose else "MODEL_UNVERIFIED", "桌面模型菜单未确认选中 Gemini 4 Neon。")
            err.signals = {"picker": s.picker_name, "option": s.option.name if s.option else None}
            raise err
        evidence = {"picker": s.picker_name, "option": s.option.name, "checked": True, "enabled": True}
        self.ui.click(s.picker, s.url)
        s = self.wait(read, lambda x: not x.options and not x.list_view and x.picker.props.get("expanded") != "true",
                      "模型菜单仍然打开。")
        if s.picker_name != evidence["picker"]:
            raise AskError("MODEL_FALLBACK", "关闭菜单后桌面模型选择发生变化。")
        return s, evidence

    def send(self, s):
        wire = wire_text(self.stage, self.row["nonce"], self.prompt, self.row["wire_version"])
        target = (s.url, s.identity, s.editor_id)
        def marker(screen):
            return json.dumps([screen.identity, screen.editor_id, screen.url])
        def can_fill(screen):
            known_draft = self.row["prepared"] == marker(screen) or self.row["wire_version"] < 3 and self.row["nonce"]
            return (screen.editor and not screen.attached and not screen.stop and
                    (not screen.draft or screen.draft == wire and known_draft))
        if not can_fill(s):
            raise changed("输入框有其他草稿、附件或正在生成的回复。")
        s, evidence = self.model(s, choose=self.turn == 1, after=False)
        if (s.url, s.identity, s.editor_id) != target or not can_fill(s):
            raise changed("选择模型期间桌面输入框发生变化。")
        if not s.draft:
            self.ui.fill(s, wire)
        since = None
        def checked():
            nonlocal since
            current = self.guard(self.ui.snapshot(s.url))
            if (current.identity != s.identity or current.editor_id != s.editor_id or
                    current.picker_name != evidence["picker"] or current.attached or current.stop):
                raise changed("准备发送时会话、模型或输入区域发生变化。")
            if current.draft and current.draft != wire:
                raise changed("桌面输入框回读与本轮原文不一致。")
            if current.draft == wire and current.send and current.send.enabled:
                if since is None:
                    since = time.monotonic()
            else:
                since = None
            return current
        s = self.wait(checked, lambda _: since is not None and time.monotonic() - since >= min(.8, self.interval * 2),
                      "未能在桌面端核实完整原文和可用的发送按钮。")
        self.ledger.update(self.turn, prepared=marker(s))
        def record_attempt():
            self.ledger.update(self.turn, submission="unknown", model=json.dumps(evidence, ensure_ascii=False))
            self.submission = "unknown"
            self.witnessed_attempt = True
        try:
            self.ui.submit(s, wire, record_attempt)
        except (AskError, *NATIVE_ERRORS):
            if not self.witnessed_attempt:
                raise
            # A lost transport acknowledgement can follow a successful Return. Observe
            # the same foreground transition; it is never safe to press Return again.
            if self.thread:
                raise
            until = time.monotonic() + min(3, self.timeout)
            while time.monotonic() < until:
                current = self.guard(self.ui.snapshot(), True)
                if not home(current.url) and len(current.pairs) == 1 and self.first_receipt_matches(current):
                    self.ledger.pin("thread", current.url)
                    self.thread = current.url
                    break
                time.sleep(self.interval)
            raise

    def response(self):
        deadline = time.monotonic() + self.timeout
        before = json.loads(self.ledger.row(self.turn)["model"])
        previous = None
        while True:
            s = self.guard(self.ui.snapshot(self.thread), True)
            if not self.thread and not self.first_receipt_matches(s):
                raise changed("尚未绑定对话时桌面文档已变化。")
            if len(s.pairs) == self.turn:
                if not home(s.url) and (not self.thread or self.submission != "confirmed"):
                    self.ledger.confirm(self.turn, s.url)
                    self.thread = s.url
                    self.submission = "confirmed"
                if s.pairs[-1].get("notice"):
                    code, message = s.pairs[-1]["notice"]
                    err = AskError(code, "桌面当前回复的状态控件报告用量限制或模型回退。")
                    err.signals = {"notice": message}
                    raise err
            if s.picker_name and s.picker_name != before["picker"]:
                err = AskError("MODEL_FALLBACK", "生成期间桌面模型选择已改变。")
                err.signals = {"picker": s.picker_name, "expected": before["picker"]}
                raise err
            if len(s.pairs) == self.turn:
                pair = s.pairs[-1]
                if self.thread and pair["done"] and not s.stop and pair["text"]:
                    body = self.ledger.body_digest(pair)
                    if body == previous:
                        s, after = self.model(s, choose=False, after=True)
                        final = s.pairs[-1]
                        if s.stop or not final["done"] or self.ledger.body_digest(final) != body:
                            raise changed("核对模型期间当前回复发生变化。")
                        result = {"source": self.ui.source, "app_version": self.ui.version, "task_id": self.task_id,
                                  "turn": self.turn, "conversation": self.thread, "submission": "confirmed",
                                  "model_before": before, "model_after": after,
                                  "visible_digest": self.ledger.digest(final["text"]),
                                  "stage": "plan" if self.stage == 1 else "code",
                                  "output": turn_output(final, self.stage)}
                        self.ledger.update(self.turn, result=json.dumps(result, ensure_ascii=False),
                                           body_digest=body)
                        return result
                    previous = body
                else:
                    previous = None
            if time.monotonic() >= deadline:
                raise AskError("TIMEOUT", "等待桌面应用显示本轮完整回复超时。")
            time.sleep(self.interval)

    def execute(self):
        if self.row["result"]:
            return json.loads(self.row["result"])
        if self.row["failure"]:
            failure = json.loads(self.row["failure"])
            err = AskError(failure["code"], failure["message"])
            err.signals = failure["signals"]
            raise err
        after = self.row["submission"] != "not_sent"
        if not after and self.prompt is None:
            raise AskError("TURN_NOT_SENT", "该轮尚未发送，继续时提供原 prompt。")
        self.ui.connect()
        s = self.position(after)
        if not after:
            self.send(s)
        return self.response()


def run_task(service, task_id, turn, prompt=None, *, owner=None, scope_token=None, ui=None,
             timeout=120, interval=.55):
    if (not isinstance(task_id, str) or not re.fullmatch(TASK_ID, task_id)
            or type(turn) is not int or not 1 <= turn <= 10000
            or prompt is not None and (not isinstance(prompt, str) or not prompt.strip())):
        raise AskError("INVALID_INPUT", "请传入有效 task_id、从 1 开始的整数 turn 和可选的非空 prompt。")
    if prompt is not None:
        try:
            prompt = normalized(prompt)
            prompt.encode("utf-8")
        except UnicodeError:
            raise AskError("INVALID_INPUT", "prompt 必须是有效的 Unicode 文本。") from None
    run = None
    try:
        with service.lock(), service.database() as db:
            journal = Journal(db)
            owner = journal.resolve_owner(owner, scope_token, True)
            ledger = Ledger(db, journal, owner, task_id)
            run = Run(ui or Desktop(), ledger, task_id, turn, prompt, timeout, interval)
            try:
                result = run.execute()
                output = checked_output(result["output"])
                if "provider_error" in output:
                    err = AskError("PROVIDER_ERROR", output["provider_error"])
                    err.context = {"conversation": result["conversation"], "model_before": result["model_before"],
                                   "model_after": result["model_after"], "answer_status": "provider_error"}
                    raise err
                return {k: v for k, v in result.items() if k != "visible_digest"}
            except Exception as exc:
                if isinstance(exc, AskError):
                    err = exc
                elif isinstance(exc, NATIVE_ERRORS):
                    err = AskError("DESKTOP_UNAVAILABLE", f"桌面辅助功能操作未完成（{type(exc).__name__}）。")
                else:
                    raise
                err.submission = run.submission
                if err.submission != "not_sent" and err.code in {"MODEL_FALLBACK", "QUOTA_EXCEEDED"}:
                    err.context = {"model_before": json.loads(ledger.row(turn)["model"])}
                    ledger.update(turn, failure=json.dumps({"code": err.code, "message": str(err), "signals": err.signals}))
                raise err
    except LockTimeout:
        err = AskError("BUSY", "本机已有调用进行中。")
    except sqlite3.Error as exc:
        err = AskError("LOCAL_ERROR", f"本机任务回执不可用（{exc.sqlite_errorname}）。")
        if run:
            err.submission = run.submission
    except OSError:
        err = AskError("LOCAL_ERROR", "无法读写本机任务回执。")
        if run:
            err.submission = run.submission
    except AskError as exc:
        err = exc
    err.context = getattr(err, "context", {}) | {"source": ui.source if ui else "Gemini Windows", "task_id": task_id, "turn": turn}
    if run and run.thread:
        err.context["conversation"] = run.thread
    raise err
