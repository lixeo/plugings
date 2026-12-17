"""Assemble the private, versioned Windows plugin ZIP from the workspace sources."""
import argparse
import ast
import email
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path


PACKAGING = Path(__file__).resolve().parent
WORKSPACE = PACKAGING.parent
LOCKFILE = PACKAGING / "requirements-win-x64-py312.lock"
DEFAULT_WHEELHOUSE = PACKAGING / "wheelhouse"
MANIFEST = json.loads((PACKAGING / "plugin" / "orca-plugin.json").read_text(encoding="utf-8"))
BUNDLE = "GemLatch-Orca-" + MANIFEST["version"]
MODULES = ("gemlatch_binding.py", "gemlatch_cli.py", "gemlatch_funnel.py", "gemlatch_lease.py",
           "gemlatch_mcp.py", "gemlatch_queue.py")
RELEASE_FILES = (
    "README.zh-CN.md", "prepare.py", "verify_offline.py", "verify_agent.py", "requirements-win-x64-py312.lock",
    "licenses/GemLatch-v0.5.1-MIT.txt", "skills/gemlatch-orca/SKILL.md", "plugin/orca-plugin.json",
    "plugin/gemlatch_identity.py", "plugin/gemlatch_orca.py", "plugin/gemlatch_agent.py", "plugin/gemlatch.test.mjs",
)


def wheel_detail(wheel):
    with zipfile.ZipFile(wheel) as archive:
        metadata, = (name for name in archive.namelist() if name.endswith(".dist-info/METADATA"))
        license_paths = [name for name in archive.namelist() if ".dist-info/" in name and not name.endswith("/")
                         and any(word in name.split(".dist-info/", 1)[1].casefold()
                                 for word in ("license", "copying", "notice"))]
        info = email.message_from_bytes(archive.read(metadata))
        legacy = [value.rsplit(" :: ", 1)[-1] for value in info.get_all("Classifier", [])
                  if value.startswith("License :: ")]
        license_name = info.get("License-Expression") or ", ".join(legacy) or str(info.get("License", "")).strip()
    if not license_paths or not license_name or "\n" in license_name:
        raise ValueError(f"Check distribution licensing for {wheel.name}")
    return str(info["Name"]), str(info["Version"]), str(license_name), license_paths


def canonical_name(name):
    return re.sub(r"[-_.]+", "-", name).lower()


def lock_entries(lock_path=None):
    path = Path(lock_path) if lock_path is not None else LOCKFILE
    lock = path.read_text(encoding="utf-8")
    entries = {(name.casefold(), version): sha for name, version, sha in
                re.findall(r"^([\w.-]+)==([^ ]+) --hash=sha256:([a-f0-9]{64})$", lock, re.M)}
    if not entries:
        raise ValueError(f"Lockfile has no pinned wheels: {path}")
    return entries


def wheel_distribution(wheel):
    return canonical_name(Path(wheel).name.split("-", 1)[0])


def wheel_inventory(wheelhouse, lock_path=None):
    expected = lock_entries(lock_path)
    locked = {canonical_name(name) for name, _ in expected}
    seen = set()
    notices = ["# 第三方依赖", "", "`wheelhouse/` 原样收录以下 PyPI wheel，许可及告知文本均在各 wheel 内。",
               "本包安装的是固定版本与 SHA-256。GemLatch 由 `prepare.py` 校验并从官方发布归档提取。",
               "GemLatch v0.5.1 源码的 MIT 许可见 `licenses/GemLatch-v0.5.1-MIT.txt`。",
               "[GemLatch v0.5.1](https://github.com/DicSeek/gemlatch/releases/tag/v0.5.1)", ""]
    for wheel in sorted(Path(wheelhouse).glob("*.whl")):
        if wheel_distribution(wheel) not in locked:
            continue
        name, version, license_name, paths = wheel_detail(wheel)
        key = (name.casefold(), version)
        with wheel.open("rb") as stream:
            sha = hashlib.file_digest(stream, "sha256").hexdigest()
        if key in seen or expected.get(key) != sha:
            raise ValueError(f"Wheel differs from the lock: {wheel.name}")
        seen.add(key)
        file_list = "、".join(f"`{path.split('.dist-info/', 1)[1]}`" for path in paths)
        notices.append(f"- [{name} {version}](https://pypi.org/project/{name}/{version}/) · {license_name} · {file_list}")
        yield "wheelhouse/" + wheel.name, wheel.read_bytes()
    if seen != expected.keys():
        raise ValueError("Wheelhouse is missing locked dependencies")
    yield "THIRD-PARTY-NOTICES.md", ("\n".join(notices) + "\n").encode()


def wheelhouse_problem(wheelhouse):
    wheelhouse = Path(wheelhouse)
    if not wheelhouse.exists():
        return "目录不存在"
    if not wheelhouse.is_dir():
        return "路径不是目录"
    try:
        expected = lock_entries()
        locked = {canonical_name(name) for name, _ in expected}
        seen = set()
        for wheel in sorted(wheelhouse.glob("*.whl")):
            if wheel_distribution(wheel) not in locked:
                continue
            name, version, license_name, paths = wheel_detail(wheel)
            key = (name.casefold(), version)
            with wheel.open("rb") as stream:
                sha = hashlib.file_digest(stream, "sha256").hexdigest()
            if key in seen or expected.get(key) != sha:
                return f"Wheel differs from the lock: {wheel.name}"
            seen.add(key)
    except (OSError, ValueError, KeyError, TypeError, zipfile.BadZipFile) as error:
        return str(error) or type(error).__name__
    if seen != expected.keys():
        return "Wheelhouse is missing locked dependencies"
    return None


def wheelhouse_ready(wheelhouse):
    return wheelhouse_problem(wheelhouse) is None


def download_wheelhouse(wheelhouse):
    """Download every wheel pinned in the lockfile into ``wheelhouse``."""
    wheelhouse = Path(wheelhouse)
    expected = lock_entries()
    locked = {canonical_name(name) for name, _ in expected}
    if wheelhouse.exists() and not wheelhouse.is_dir():
        raise ValueError(f"wheelhouse 路径不是目录：{wheelhouse}")
    wheelhouse.parent.mkdir(parents=True, exist_ok=True)
    base = [sys.executable, "-m", "pip", "--isolated", "download", "--only-binary=:all:",
            "--require-hashes", "-r", str(LOCKFILE)]
    # Staging lives beside the managed directory, so each os.replace is an
    # atomic same-volume move and other files in the directory stay untouched.
    with tempfile.TemporaryDirectory(prefix=".wheelhouse-", dir=wheelhouse.parent) as scratch:
        staging = Path(scratch)
        download = [*base, "-d", str(staging)]
        print(f"Downloading locked wheels: {' '.join(download)}", flush=True)
        try:
            subprocess.run(download, check=True)
            for _ in wheel_inventory(staging):
                pass
        except (OSError, subprocess.SubprocessError, ValueError, zipfile.BadZipFile) as error:
            manual = subprocess.list2cmdline([*base, "-d", "<wheelhouse-dir>"])
            raise RuntimeError(f"无法从锁文件下载 wheelhouse：{error}\n请手动执行：{manual}") from None
        wheelhouse.mkdir(parents=True, exist_ok=True)
        copied = set()
        for wheel in sorted(staging.glob("*.whl")):
            if wheel_distribution(wheel) not in locked:
                continue
            os.replace(wheel, wheelhouse / wheel.name)
            copied.add(wheel.name)
        for existing in wheelhouse.glob("*.whl"):
            if existing.name not in copied and wheel_distribution(existing) in locked:
                existing.unlink()
    return wheelhouse


def ensure_wheelhouse(wheelhouse, *, download=None):
    wheelhouse = Path(wheelhouse)
    if download is None:
        download = wheelhouse.resolve() == DEFAULT_WHEELHOUSE.resolve()
    problem = wheelhouse_problem(wheelhouse)
    if problem is None:
        return wheelhouse
    if not download:
        raise ValueError(wheelhouse_not_ready_message(wheelhouse, problem))
    return download_wheelhouse(wheelhouse)


def wheelhouse_not_ready_message(wheelhouse, problem):
    manual = subprocess.list2cmdline([
        sys.executable, "-m", "pip", "--isolated", "download", "--only-binary=:all:",
        "--require-hashes", "-r", str(LOCKFILE), "-d", str(wheelhouse),
    ])
    return (
        f"显式指定的 --wheelhouse 目录未就绪：{wheelhouse}\n"
        f"原因：{problem}\n"
        "显式目录不会被自动下载或清理。请手动补齐锁定 wheel（同包旧版本请先移除）后重试：\n"
        f"  {manual}\n"
        "可省略 --wheelhouse 使用默认目录 orca-plugin/wheelhouse（缺失或不完整时自动下载，"
        "并仅清理与锁定包名对应的过期 wheel）。"
    )


def resolve_wheelhouse(explicit=None):
    if explicit is not None:
        return ensure_wheelhouse(explicit, download=False)
    return ensure_wheelhouse(DEFAULT_WHEELHOUSE, download=True)


def adapted_module(filename):
    """Validate and return a workspace module that natively supports standalone plugin mode."""
    source = (WORKSPACE / filename).read_text(encoding="utf-8")
    tree = ast.parse(source, filename=filename)
    required_standalone = {
        "gemlatch_queue.py": ("gemlatch_identity", "_STANDALONE_PLUGIN"),
        "gemlatch_cli.py": ("gemlatch_identity", "_STANDALONE_PLUGIN"),
    }
    for token in required_standalone.get(filename, ()):
        if token not in source:
            raise ValueError(f"Module {filename} is missing required standalone plugin symbol: {token}")
    compile(tree, filename, "exec")
    return source.encode("utf-8")


def write_member(archive, relative, data):
    info = zipfile.ZipInfo(f"{BUNDLE}/{relative}", date_time=(2026, 12, 9, 0, 0, 0))
    info.compress_type = zipfile.ZIP_DEFLATED
    info.external_attr = 0o100644 << 16
    archive.writestr(info, data, compresslevel=6)


def wheelhouse_argument(value):
    if not value or not value.strip():
        raise argparse.ArgumentTypeError("--wheelhouse 不能为空；请指定已就绪的目录，或省略以使用默认目录。")
    return Path(value)


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wheelhouse", type=wheelhouse_argument,
                        help="显式复用的锁定 wheel 目录：未就绪时直接报错，不联网下载且不改动目录内容；省略时使用 orca-plugin/wheelhouse（缺失或不完整时自动下载）")
    parser.add_argument("--out", type=Path, default=WORKSPACE / "dist")
    args = parser.parse_args()
    try:
        wheelhouse = resolve_wheelhouse(args.wheelhouse)
        args.out.mkdir(parents=True, exist_ok=True)
        target = args.out / (BUNDLE + ".zip")
        with tempfile.NamedTemporaryFile(prefix=f".{BUNDLE}.", suffix=".tmp",
                                     dir=args.out, delete=False) as handle:
            temporary = Path(handle.name)
            # The sibling temp file plus os.replace keeps ZIP publishing atomic.
        try:
            with zipfile.ZipFile(temporary, "w") as archive:
                for relative in RELEASE_FILES:
                    write_member(archive, relative, (PACKAGING / relative).read_bytes())
                for filename in MODULES:
                    write_member(archive, "plugin/" + filename, adapted_module(filename))
                for relative, data in wheel_inventory(wheelhouse):
                    write_member(archive, relative, data)
            os.replace(temporary, target)
        finally:
            temporary.unlink(missing_ok=True)
        checksum = hashlib.sha256(target.read_bytes()).hexdigest()
        target.with_suffix(".zip.sha256").write_text(f"{checksum}  {target.name}\n", encoding="ascii", newline="\n")
        (args.out / (BUNDLE + "-README.zh-CN.md")).write_bytes((PACKAGING / "README.zh-CN.md").read_bytes())
        print(f"{target}  {target.stat().st_size} bytes  {checksum}")
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, zipfile.BadZipFile) as error:
        parser.exit(1, f"构建失败。{error}\n")


if __name__ == "__main__":
    main()
