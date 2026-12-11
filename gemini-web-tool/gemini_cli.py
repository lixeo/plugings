"""User-level console entry point for Gemini desktop tasks and explicit web questions."""
import argparse
import asyncio
import json
import sys
from pathlib import Path

from gemini_web import AskError, GeminiWeb, bot_owner


def main():
    if sys.argv[1:2] in (["--gemlatch-task"], ["--gemlatch-admin"]):
        from gemlatch_cli import main as gemlatch_main
        return gemlatch_main(sys.argv[1:])
    parser = argparse.ArgumentParser(prog="gemini-web", description="从当前 Orca bot 派单给 GemLatch、向官网提问或查询历史回执。",
        epilog="GemLatch 派单或查回使用 gemini-web --gemlatch-task 派单号 [目标]。本地连接管理见 gemini-web --gemlatch-admin --help。")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("question", nargs="?", help="要发送的文本")
    source.add_argument("--stdin-json", action="store_true", help="从标准输入读取一个 UTF-8 JSON 字符串")
    source.add_argument("--check", action="store_true", help="只检查本机命令和当前 bot 身份")
    source.add_argument("--verify-page", type=Path, metavar="FILE", help="用 Ego Lite 测试原生 Task 回执中已审阅的 intervals.html")
    source.add_argument("--release-reviewed-window", action="store_true", help="本人核对未知派单后，解除其输入窗口保留")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--task", metavar="ID", help="在既有桌面 Chat 流程委派或找回开发任务")
    mode.add_argument("--native-task", metavar="ID", help="向 Gemini 原生 Task 派单，省略文本时只查回执")
    parser.add_argument("--turn", type=int, metavar="N", help="1 请求计划，2 起编写或修订代码")
    parser.add_argument("--sha256", help="本机已审阅网页的 SHA-256，和 --verify-page 一起使用")
    parser.add_argument("--worker-dispatch", metavar="CTX", help="有正式 Orca 派单的工作终端在自身工作区使用的原生 Task 身份")
    parser.add_argument("--channel", choices=("web", "desktop"), help="原生 Task 使用 Ego 官方网页或桌面，首次登记后固定")
    parser.add_argument("--ego-space", type=int, metavar="N", help="初次网页派单时明确交给该任务的专用 Ego 空间")
    parser.add_argument("--resume-user-step", action="store_true", help="本人已完成网页人工步骤并交还原空间，只读查原轮")
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    args = parser.parse_args()
    if ((args.native_task is None and (args.task is None) != (args.turn is None))
            or args.check and (args.task or args.native_task)):
        parser.error("--task 和 --turn 须一起使用，--check 独立使用")
    if bool(args.verify_page) != bool(args.sha256) or args.verify_page and args.native_task is None:
        parser.error("--verify-page 与 --sha256 只用于指定的 --native-task")
    if args.release_reviewed_window and args.native_task is None:
        parser.error("--release-reviewed-window 需要 --native-task")
    if args.worker_dispatch and args.native_task is None:
        parser.error("--worker-dispatch 只用于 --native-task")
    if args.native_task is None and (args.channel or args.ego_space is not None or args.resume_user_step):
        parser.error("通道与 Ego 空间参数只用于 --native-task")
    if args.task is None and args.native_task is None and not (args.check or args.stdin_json or args.question is not None):
        parser.error("请提供网页问题或桌面任务参数")
    try:
        owner = bot_owner(Path.cwd())
        scope = None
        if args.worker_dispatch:
            from native_task import worker_scope
            scope = worker_scope(GeminiWeb(), args.worker_dispatch)
        if owner is None and scope is None:
            raise AskError("SCOPE_REQUIRED", "请从自己的 Orca bot 主目录或其子目录运行 gemini-web。")
        if args.check:
            print(json.dumps({"bot_id": str(owner), "submission": "not_sent"}))
            return 0
        question = args.question
        if args.stdin_json:
            try:
                question = json.loads(sys.stdin.buffer.read().decode("utf-8-sig"))
            except (ValueError, UnicodeError):
                raise AskError("INVALID_INPUT", "标准输入必须是一个 UTF-8 JSON 字符串。") from None
            if not isinstance(question, str):
                raise AskError("INVALID_INPUT", "标准输入必须是一个 UTF-8 JSON 字符串。")
        if args.native_task is not None:
            from native_task import dispatch
            result = asyncio.run(dispatch(GeminiWeb(), args.native_task,
                                 args.turn if args.turn is not None else 1, question, owner=owner,
                                 scope_token=scope, release_window=args.release_reviewed_window,
                                 channel=args.channel, ego_space=args.ego_space, resume_user_step=args.resume_user_step))
            if args.verify_page:
                from verify_native_page import verify_receipt_page
                try:
                    checks = verify_receipt_page(result, args.verify_page, args.sha256)
                except AskError as exc:
                    exc.submission = result["submission"]
                    exc.context = {"task_id": args.native_task, "turn": result["turn"]}
                    raise
                print(json.dumps({"task_id": args.native_task, "turn": result["turn"], "browser": checks}, ensure_ascii=False))
                return 0 if all(r["passed"] for r in checks["results"]) else 1
            answer = json.dumps(result, ensure_ascii=False)
        elif args.task is not None:
            from desktop_task import run_task
            answer = json.dumps(run_task(GeminiWeb(), args.task, args.turn, question, owner=owner), ensure_ascii=False)
        else:
            answer = asyncio.run(GeminiWeb().ask(question, owner=owner, shared=True))
    except AskError as exc:
        print(json.dumps(exc.details(), ensure_ascii=False), file=sys.stderr)
        return 1
    print(answer)
    return 0


if __name__ == "__main__":
    sys.exit(main())
