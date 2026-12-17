"""Assemble the private, versioned Windows plugin ZIP from the workspace sources."""
import argparse
import ast
import email
import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path


PACKAGING = Path(__file__).resolve().parent
WORKSPACE = PACKAGING.parent
LOCKFILE = PACKAGING / "requirements-win-x64-py312.lock"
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


def wheel_inventory(wheelhouse, lock_path=None):
    lock = (Path(lock_path) if lock_path is not None else LOCKFILE).read_text(encoding="utf-8")
    expected = {(name.casefold(), version): sha for name, version, sha in
                re.findall(r"^([\w.-]+)==([^ ]+) --hash=sha256:([a-f0-9]{64})$", lock, re.M)}
    seen = set()
    notices = ["# 第三方依赖", "", "`wheelhouse/` 原样收录以下 PyPI wheel，许可及告知文本均在各 wheel 内。",
               "本包安装的是固定版本与 SHA-256。GemLatch 由 `prepare.py` 校验并从官方发布归档提取。",
               "GemLatch v0.5.1 源码的 MIT 许可见 `licenses/GemLatch-v0.5.1-MIT.txt`。",
               "[GemLatch v0.5.1](https://github.com/DicSeek/gemlatch/releases/tag/v0.5.1)", ""]
    for wheel in sorted(wheelhouse.glob("*.whl")):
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


def wheelhouse_ready(wheelhouse):
    if not wheelhouse.is_dir():
        return False
    try:
        for _ in wheel_inventory(wheelhouse):
            pass
    except (OSError, ValueError, KeyError, TypeError, zipfile.BadZipFile):
        return False
    return True


def download_wheelhouse(wheelhouse):
    """Download every wheel pinned in the lockfile into ``wheelhouse``."""
    wheelhouse = Path(wheelhouse)
    if wheelhouse.exists() and not wheelhouse.is_dir():
        raise ValueError(f"wheelhouse 路径不是目录：{wheelhouse}")
    wheelhouse.parent.mkdir(parents=True, exist_ok=True)
    base = [sys.executable, "-m", "pip", "download", "--only-binary=:all:", "--require-hashes",
            "-r", str(LOCKFILE)]
    with tempfile.TemporaryDirectory(prefix=".wheelhouse-", dir=wheelhouse.parent) as scratch:
        staging = Path(scratch)
        download = [*base, "-d", str(staging)]
        print(f"Downloading locked wheels: {' '.join(download)}", flush=True)
        try:
            subprocess.run(download, check=True)
            for _ in wheel_inventory(staging):
                pass
        except (OSError, subprocess.SubprocessError, ValueError, zipfile.BadZipFile) as error:
            raise RuntimeError(
                f"无法从锁文件下载 wheelhouse：{error}\n"
                f"请手动执行：{' '.join([*base, '-d', '<wheelhouse-dir>'])}"
            ) from None
        wheelhouse.mkdir(parents=True, exist_ok=True)
        copied = set()
        for wheel in sorted(staging.glob("*.whl")):
            shutil.copy2(wheel, wheelhouse / wheel.name)
            copied.add(wheel.name)
        for stale in wheelhouse.glob("*.whl"):
            if stale.name not in copied:
                stale.unlink()
    return wheelhouse


def ensure_wheelhouse(wheelhouse):
    wheelhouse = Path(wheelhouse)
    if not wheelhouse_ready(wheelhouse):
        return download_wheelhouse(wheelhouse)
    return wheelhouse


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


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wheelhouse", type=Path,
                        help="包含锁定依赖 wheel 的目录；省略时使用 orca-plugin/wheelhouse 并在缺失时自动下载")
    parser.add_argument("--out", type=Path, default=WORKSPACE / "dist")
    args = parser.parse_args()
    try:
        wheelhouse = ensure_wheelhouse(args.wheelhouse or PACKAGING / "wheelhouse")
        args.out.mkdir(parents=True, exist_ok=True)
        target = args.out / (BUNDLE + ".zip")
        temporary = target.with_suffix(".tmp")
        try:
            with zipfile.ZipFile(temporary, "w") as archive:
                for relative in RELEASE_FILES:
                    write_member(archive, relative, (PACKAGING / relative).read_bytes())
                for filename in MODULES:
                    write_member(archive, "plugin/" + filename, adapted_module(filename))
                for relative, data in wheel_inventory(wheelhouse):
                    write_member(archive, relative, data)
            temporary.replace(target)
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
