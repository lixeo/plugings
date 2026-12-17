"""Prepare the extracted GemLatch bundle for this Windows user's Orca."""
import argparse
import hashlib
import json
import os
import platform
import shutil
import struct
import subprocess
import sys
import tempfile
import urllib.request
import venv
import zipfile
from pathlib import Path


ROOT = Path(__file__).resolve().parent
ARCHIVE = "gemlatch-v0.5.1-windows-x86_64.zip"
RELEASE_URL = "https://github.com/DicSeek/gemlatch/releases/download/v0.5.1/" + ARCHIVE
RELEASE_ASSET_API = "https://api.github.com/repos/DicSeek/gemlatch/releases/assets/836701479"
ARCHIVE_SHA256 = "a52bac8d6f47532805205fd43f192fd3003e94c7337172f7c2c2ae41ddef4164"
EXE_SHA256 = "f471c868d4378651f46be3c13578bd8681a60acaf3b6ca7f73b2c7289a284778"
PY_FLAGS = ["-E", "-B", "-s", "-X", "utf8"]
DOWNLOAD_HEADERS = {"Accept": "application/octet-stream", "User-Agent": "GemLatch-Orca-Prepare/1.8.0"}


def matches(path, digest):
    if not path.is_file():
        return False
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest() == digest


def extract_gemlatch(archive, executable):
    if not matches(archive, ARCHIVE_SHA256):
        raise ValueError("官方 GemLatch ZIP SHA-256 不匹配。")
    # Read only the known release asset. Ignore the upstream scripts and presets.
    with zipfile.ZipFile(archive) as vendor, tempfile.TemporaryDirectory(dir=executable.parent) as scratch:
        candidate = Path(scratch) / "gemlatch.exe"
        with vendor.open("gemlatch-v0.5.1-windows-x86_64/gemlatch.exe") as source, candidate.open("wb") as target:
            shutil.copyfileobj(source, target)
        if not matches(candidate, EXE_SHA256):
            raise ValueError("官方 gemlatch.exe SHA-256 不匹配。")
        os.replace(candidate, executable)


def download_gemlatch(destination):
    curl = Path(os.environ.get("SystemRoot", "")) / "System32" / "curl.exe"
    for url in (RELEASE_ASSET_API, RELEASE_URL):
        destination.unlink(missing_ok=True)
        if curl.is_absolute() and curl.is_file():
            subprocess.run([str(curl), "--disable", "--fail", "--silent", "--show-error", "--location",
                            "--proto", "=https", "--proto-redir", "=https", "--connect-timeout", "12",
                            "--max-time", "240", "--header", "Accept: application/octet-stream",
                            "--user-agent", DOWNLOAD_HEADERS["User-Agent"], "--output", str(destination), url])
        else:
            try:
                request = urllib.request.Request(url, headers=DOWNLOAD_HEADERS)
                with urllib.request.urlopen(request, timeout=45) as source, destination.open("wb") as target:
                    shutil.copyfileobj(source, target)
            except OSError:
                continue
        if matches(destination, ARCHIVE_SHA256):
            return
    raise OSError("官方发布地址未返回符合固定 SHA-256 的 GemLatch 归档。")


def check_layout(root=None, wheelhouse=None):
    root = Path(root or ROOT)
    manifest = root / "plugin" / "orca-plugin.json"
    launcher = root / "plugin" / "gemlatch_orca.py"
    lockfile = root / "requirements-win-x64-py312.lock"
    wheels = Path(wheelhouse) if wheelhouse is not None else root / "wheelhouse"
    missing = [str(path) for path in (manifest, launcher, lockfile) if not path.is_file()]
    if missing:
        raise ValueError("发布包不完整，缺少：" + "、".join(missing) + "。请先完整解包发布 ZIP，然后运行同目录下的 prepare.py。")
    if not wheels.is_dir() or not any(wheels.glob("*.whl")):
        raise ValueError(
            f"缺少 wheelhouse 目录或其中没有已锁定的 wheel 文件：{wheels}\n"
            "请先在源码检出运行 orca-plugin/build_release.py 生成完整发布 ZIP（会自动下载锁定依赖）并解包，再运行 prepare.py；"
            f"或手动执行 python -m pip --isolated download --only-binary=:all: --require-hashes -r \"{lockfile}\" -d \"{wheels}\"；"
            "也可用 --wheelhouse 指定已有 wheel 目录；GemLatch 官方归档可用 --gemlatch-zip 指定"
            "（wheelhouse 仍须由 build_release.py 或 pip download 准备）。"
        )
    return root, manifest, launcher, lockfile, wheels


def prepare(archive, wheelhouse=None):
    if sys.platform != "win32" or platform.machine().upper() not in ("AMD64", "X86_64") or struct.calcsize("P") != 8:
        raise ValueError("此包需要 Windows x64 和 64 位 CPython 3.12。")
    if sys.version_info[:2] != (3, 12) or sys.implementation.name != "cpython":
        raise ValueError("请使用 py -3.12 或 CPython 3.12 的完整路径运行此脚本。")
    root, manifest, launcher, lockfile, wheels = check_layout(ROOT, wheelhouse)
    if archive is not None and not matches(archive, ARCHIVE_SHA256):
        raise ValueError("指定的官方 GemLatch ZIP SHA-256 不匹配。")

    env_dir = root / ".venv"
    venv.EnvBuilder(with_pip=True).create(env_dir)
    scripts = env_dir / "Scripts"
    python = scripts / "python.exe"
    executable = scripts / "gemlatch.exe"
    if archive is not None or not matches(executable, EXE_SHA256):
        if archive is not None:
            extract_gemlatch(archive, executable)
        else:
            print("下载并校验 GemLatch v0.5.1 官方 Windows x64 归档。", flush=True)
            with tempfile.TemporaryDirectory(prefix="gemlatch-download-") as scratch:
                downloaded = Path(scratch) / ARCHIVE
                download_gemlatch(downloaded)
                extract_gemlatch(downloaded, executable)

    pip = [str(python), *PY_FLAGS, "-m", "pip", "--isolated", "--disable-pip-version-check"]
    pip_env = {**os.environ, "PIP_CONFIG_FILE": os.devnull}
    subprocess.run([*pip, "install", "--no-index", "--no-cache-dir", "--only-binary=:all:", "--require-hashes",
                    "--no-compile", "--find-links", str(wheels), "-r", str(lockfile)], check=True, env=pip_env)
    subprocess.run([*pip, "check"], check=True, env=pip_env)
    subprocess.run([str(executable), "--version"], check=True)

    data = json.loads(manifest.read_text(encoding="utf-8"))
    server, = data["contributes"]["mcpServers"]
    server.update(command=str(python), args=[*PY_FLAGS, str(launcher), "stdio"])
    with tempfile.TemporaryDirectory(dir=manifest.parent) as scratch:
        chosen = Path(scratch) / manifest.name
        chosen.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(chosen, manifest)
    print(f"已准备 {manifest.parent}\n请在 Orca 执行目录安装并核对它给出的批准信息。")


def wheelhouse_argument(value):
    if not value or not value.strip():
        raise argparse.ArgumentTypeError("--wheelhouse 不能为空；请指定已就绪的目录，或省略以使用默认目录。")
    return Path(value)


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="准备 GemLatch Orca 插件及本地隔离环境。")
    parser.add_argument("--gemlatch-zip", type=Path, help="已下载的官方 v0.5.1 Windows x64 ZIP，用于离线准备")
    parser.add_argument("--wheelhouse", type=wheelhouse_argument, help="包含锁定依赖 wheel 的目录")
    args = parser.parse_args()
    try:
        prepare(args.gemlatch_zip, args.wheelhouse)
    except (OSError, ValueError, subprocess.SubprocessError, zipfile.BadZipFile) as error:
        parser.exit(1, f"准备失败。{error}\n若是下载失败，可使用 --gemlatch-zip 指定已下载的官方归档。\n")


if __name__ == "__main__":
    main()
