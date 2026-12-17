"""Local GemLatch management. Only the explicit send-once command activates a website submission."""
import argparse
import importlib.util
import json
import re
import sqlite3
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit


_STANDALONE_PLUGIN = importlib.util.find_spec("gemlatch_identity") is not None


def connection_state(work):
    from gemlatch_queue import lease_connection
    return lease_connection(work)


def main(argv):
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(prog=("gemlatch_orca.py " if _STANDALONE_PLUGIN else "gemini-web ") + argv[0])
    admin = argv[0] == "--gemlatch-admin"
    if admin:
        parser.add_argument("action", choices=("adopt", "open", "connection", "model", "bind", "reserve",
                                              "send-once", "confirm", "deliver", "close"))
    parser.add_argument("request_id")
    if admin:
        parser.add_argument("--sample", type=Path)
        parser.add_argument("--to-bot-home", type=Path, help="交回只读回执的原发起 bot 主目录")
        parser.add_argument("--minutes", type=int, default=12, choices=range(1, 21), metavar="1..20")
        parser.add_argument("--tunnel", choices=("funnel", "ssh"),
                            default="funnel" if _STANDALONE_PLUGIN else None,
                            help="funnel 保留本机固定样例地址，ssh 申请一次性地址")
        parser.add_argument("--google-url")
        parser.add_argument("--task-window", type=int, help="专用 Chrome 官网 Task 窗口的十进制 HWND")
        parser.add_argument("--app-window", type=int, help="已保存 GemLatch 连接详情所在的专用 Chrome 窗口 HWND")
        parser.add_argument("--view-complete", action="store_true", help="核实同一官网任务显示 Complete 后，将页面终态附到本地回执")
        parser.add_argument("--lease-id", help="close 仅停止此 lease_id 对应的租期")
    else:
        parser.add_argument("prompt", nargs="?")
        parser.add_argument("--stdin-json", action="store_true")
    parser.add_argument("--worker-dispatch", metavar="CTX")
    args = parser.parse_args(argv[1:])
    if admin and args.view_complete and args.action != "confirm":
        parser.error("--view-complete 仅用于核对同一官网回显的 confirm")
    if admin and args.lease_id is not None and args.action != "close":
        parser.error("--lease-id 仅用于 close")
    from filelock import FileLock, Timeout
    if _STANDALONE_PLUGIN:
        from gemlatch_identity import AskError, ScopeStore, bot_owner, worker_scope
        from gemlatch_queue import INSTALL, deliver, directory, manage, owner_for, read, write
        service = ScopeStore(INSTALL)
    else:
        from gemini_web import AskError, GeminiWeb, bot_owner
        from gemlatch_queue import deliver, directory, manage, owner_for, read, write
        service = GeminiWeb()
    try:
        if args.worker_dispatch:
            if _STANDALONE_PLUGIN:
                scope = worker_scope(service, args.worker_dispatch)
            else:
                from native_task import worker_scope
                scope = worker_scope(service, args.worker_dispatch)
        else:
            scope = None
        owner = owner_for(service, bot_owner(Path.cwd()), scope)
        if not admin:
            if args.stdin_json and args.prompt is not None:
                parser.error("请选择一种任务输入方式")
            if args.stdin_json:
                try:
                    prompt = json.loads(sys.stdin.buffer.read().decode("utf-8-sig"))
                except (ValueError, UnicodeError):
                    raise AskError("INVALID_INPUT", "标准输入必须是一个 UTF-8 JSON 字符串。") from None
                if not isinstance(prompt, str):
                    raise AskError("INVALID_INPUT", "标准输入必须是一个 UTF-8 JSON 字符串。")
            else:
                prompt = args.prompt
            result = manage(owner, args.request_id, prompt)
        elif args.action == "adopt":
            if not args.sample:
                parser.error("承接现有样例需要 --sample 及其原始任务号")
            result = manage(owner, args.request_id, adopt=args.sample)
        elif args.action == "deliver":
            recipient = bot_owner(args.to_bot_home.resolve()) if args.to_bot_home else None
            if not recipient:
                parser.error("交回时需要 --to-bot-home 指向实际收件 bot 的主目录")
            result = deliver(owner, args.request_id, recipient)
        else:
            work = directory(owner, args.request_id)
            if not (work / "receipt.json").is_file():
                raise AskError("GEMLATCH_NOT_FOUND", "当前 bot 没有这个派单号。")
            if args.action == "open":
                from gemlatch_lease import run
                try:
                    result = run(work, args.minutes, args.tunnel)
                except Exception:
                    raise AskError("GEMLATCH_LEASE_FAILED", "临时入口未就绪或已关闭。请查看本机 lease-status.json。") from None
            elif args.action == "connection":
                result = connection_state(work)
            elif args.action in ("model", "bind", "reserve", "send-once"):
                from gemlatch_binding import operate
                if args.action == "model" and not args.task_window:
                    parser.error("model 需要 --task-window 指定官网 Task 窗口")
                if args.action == "bind" and not args.app_window:
                    parser.error("bind 需要 --app-window 指定已保存连接的详情窗口")
                try:
                    result = operate(work, args.action, args.task_window, args.app_window)
                except ValueError:
                    raise
                except Exception:
                    raise AskError("GEMLATCH_UI_UNAVAILABLE", "指定窗口的辅助功能控件不可用。请按原号查提交状态。") from None
            elif args.action == "confirm":
                link = urlsplit(args.google_url or "")
                if (link.scheme != "https" or link.netloc != "gemini.google.com" or link.query or link.fragment
                        or not re.fullmatch(r"/app/[A-Za-z0-9_-]{1,160}", link.path)):
                    raise ValueError("需要该任务实际可见的 Gemini 官网专属链接")
                with FileLock(str(work / "receipt.lock"), timeout=5):
                    row = read(work / "receipt.json")
                    if row["google_submission"] == "not_sent" or row["google_url"] not in (None, args.google_url):
                        raise ValueError("请先核对这一笔官网发送和原生任务链接")
                    row.update(google_submission="confirmed", google_url=args.google_url)
                    if args.view_complete:
                        row["google_page_status"] = "complete"
                    write(work / "receipt.json", row)
                result = {"google_submission": "confirmed", "google_url": args.google_url,
                          "google_page_status": row.get("google_page_status")}
            else:
                from gemlatch_queue import request_lease_stop
                request_lease_stop(work, expected_lease_id=args.lease_id)
                # The legacy acknowledgement represents an accepted close, including a no-op.
                result = {"stop_requested": True}
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except (AskError, OSError, ValueError, Timeout, RuntimeError, sqlite3.Error, subprocess.SubprocessError) as error:
        # Connection errors may contain the private capability URL. Surface only known local text.
        data = error.details() if isinstance(error, AskError) else {"code": type(error).__name__,
            "message": str(error) if isinstance(error, ValueError) and "://" not in str(error) else "本机操作未完成，请查同一回执。"}
        print(json.dumps(data, ensure_ascii=False), file=sys.stderr)
        return 1
