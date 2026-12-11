"""After review, test a self-contained local intervals page in a fresh Ego Lite TaskSpace."""
import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from gemini_web import AskError


SMOKE = """<!doctype html><meta charset=utf-8><title>Local receipt check</title>
<button id="check">Check</button><output id="receipt"></output>
<script>document.querySelector("#check").onclick = () => {
  document.querySelector("#receipt").textContent = "orca-native:ready";
};</script>"""
CSP = """<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; form-action 'none'; base-uri 'none'">"""


def script(exe, code):
    result = subprocess.run([exe, "nodejs", "-e", code], capture_output=True, timeout=100,
                            encoding="utf-8", errors="replace")
    lines = (result.stdout + "\n" + result.stderr).splitlines()
    for line in lines:
        if "[ego-browser:notice]" in line:
            print(line, file=sys.stderr)
    if result.returncode:
        raise RuntimeError("\n".join(lines)[-2500:])
    return lines


def verify_receipt_page(receipt, path, reviewed_digest):
    evidence = [receipt.get(field, {}) for field in ("mode_before", "mode_after", "model_before", "model_after")]
    if (receipt.get("source") not in {"Gemini Windows Task", "Gemini Web Task (Ego Lite)"} or receipt.get("status") != "completed" or
            receipt.get("submission") != "confirmed" or not receipt.get("native_view_url") or
            not all(p.get("selected") for p in evidence[:2]) or
            not all(p.get("checked") and p.get("enabled") for p in evidence[2:])):
        raise AskError("ARTIFACT_UNAVAILABLE", "需要原生 Task 与 4 Neon 已核实的完成回执。")
    files = (receipt.get("output") or {}).get("files", [])
    matches = [f for f in files if f["filename"] == path.name == "intervals.html"]
    if len(matches) != 1:
        raise AskError("ARTIFACT_UNAVAILABLE", "回执中没有唯一的 intervals.html。")
    try:
        body = path.read_bytes()
    except OSError as exc:
        raise AskError("ARTIFACT_UNAVAILABLE", "无法读取已审阅的本机文件。") from exc
    receipt_digest = hashlib.sha256(matches[0]["content"].encode("utf-8")).hexdigest()
    if hashlib.sha256(body).hexdigest() != receipt_digest or receipt_digest != reviewed_digest.lower():
        raise AskError("ARTIFACT_MISMATCH", "回执原文、本机文件与已审阅摘要不一致。")
    try:
        return run_page(body, False)
    except (OSError, subprocess.SubprocessError, ValueError, RuntimeError, StopIteration) as exc:
        raise AskError("BROWSER_UNAVAILABLE", f"Ego Lite 未完成验收，{exc}") from exc


def run_page(body, smoke):
    exe = shutil.which("ego-browser")
    if not exe:
        raise AskError("BROWSER_UNAVAILABLE", "找不到已安装的 ego-browser。")
    with tempfile.TemporaryDirectory(prefix="orca-ego-local-") as temp:
        local = Path(temp) / "reviewed.html"
        html = body.decode("utf-8-sig")
        local.write_text("<!doctype html>" + CSP + html, encoding="utf-8")
        module = Path(__file__).with_suffix(".mjs").as_uri()
        start = f"await (await import({json.dumps(module)})).checkPage({json.dumps(local.as_uri())},{json.dumps(smoke)})"
        lines = script(exe, start)
        result = json.loads(next(s[12:] for s in lines if s.startswith("ORCA_RESULT ")))
        space_id = int(result["taskSpaceId"])
        script(exe, f"const space = await taskSpace({space_id}); await space.finish({{keep: []}})")
        result.update(reviewed_sha256=hashlib.sha256(body).hexdigest(), closed=True)
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--smoke", action="store_true", help="只验收独立的本地按钮及回执")
    mode.add_argument("--html", type=Path, help="人工审阅过的独立 HTML 文件")
    parser.add_argument("--sha256", help="已审阅文件的 SHA-256")
    args = parser.parse_args()
    if args.smoke:
        if args.sha256:
            parser.error("--sha256 用于 --html")
        body = SMOKE.encode()
    else:
        if not args.sha256 or args.html.suffix.lower() not in {".html", ".htm"}:
            parser.error("--html 需要已审阅的 HTML 和它的 --sha256")
        body = args.html.read_bytes()
        if hashlib.sha256(body).hexdigest() != args.sha256.lower():
            parser.error("文件摘要与审阅版本不符")
    result = run_page(body, args.smoke)
    print(json.dumps(result, ensure_ascii=False))
    return 0 if all(r["passed"] for r in result["results"]) else 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
