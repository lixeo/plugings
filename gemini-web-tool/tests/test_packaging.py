"""Offline regression tests for GemLatch CLI input handling, packaging, and preparation."""
import hashlib
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import gemlatch_cli


ROOT = Path(__file__).resolve().parents[1]


def _load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _synthetic_wheel(directory, name="demo-pkg", version="1.0.0", license_name="MIT"):
    directory.mkdir(parents=True, exist_ok=True)
    normalized = name.replace("-", "_")
    path = directory / f"{normalized}-{version}-py3-none-any.whl"
    dist_info = f"{normalized}-{version}.dist-info"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(f"{normalized}/__init__.py", "")
        archive.writestr(
            f"{dist_info}/METADATA",
            f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\nLicense: {license_name}\n",
        )
        archive.writestr(f"{dist_info}/LICENSE", "MIT\n")
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    return path, name, version, digest


class GemlatchCliStdinTests(unittest.TestCase):
    def run_cli(self, raw_bytes):
        argv = ["--gemlatch-task", "synthetic-demo", "--stdin-json"]
        stdin = io.TextIOWrapper(io.BytesIO(raw_bytes), encoding="utf-8")
        stdout = io.TextIOWrapper(io.BytesIO(), encoding="utf-8")
        stderr = io.TextIOWrapper(io.BytesIO(), encoding="utf-8")
        owner = uuid4()
        with ExitStack() as patches:
            patches.enter_context(patch.multiple(sys, argv=argv, stdin=stdin, stdout=stdout, stderr=stderr))
            patches.enter_context(patch("gemlatch_queue.owner_for", return_value=owner))
            manage = patches.enter_context(patch("gemlatch_queue.manage", return_value={"ok": True}))
            try:
                code = gemlatch_cli.main(argv)
            except SystemExit as error:
                code = error.code
            stdout.flush()
            stderr.flush()
            output = stdout.buffer.getvalue().decode("utf-8")
            errors = stderr.buffer.getvalue().decode("utf-8")
        return code, output, errors, manage, owner

    def test_invalid_json_reports_INVALID_INPUT(self):
        for raw in (b"{not json", b"", b"\xff\xfe", b"123\n", b'["a"]'):
            with self.subTest(raw=raw):
                code, output, errors, manage, _ = self.run_cli(raw)
                self.assertEqual(code, 1)
                self.assertEqual(output, "")
                self.assertNotIn("Traceback", errors)
                data = json.loads(errors)
                self.assertEqual(data["code"], "INVALID_INPUT")
                self.assertEqual(data["submission"], "not_sent")
                manage.assert_not_called()

    def test_valid_json_string_is_passed_to_manage(self):
        raw = b'\xef\xbb\xbf"\xe4\xbd\xa0\xe5\xa5\xbd"'
        code, output, errors, manage, owner = self.run_cli(raw)
        self.assertEqual(code, 0)
        self.assertEqual(errors, "")
        manage.assert_called_once_with(owner, "synthetic-demo", "你好")

    def test_standalone_plugin_cli_reports_INVALID_INPUT(self):
        with tempfile.TemporaryDirectory() as temp:
            home, local, roaming = (Path(temp) / part for part in ("home", "local", "roaming"))
            bot_home = home / ".orca" / "bots" / "sample"
            for folder in (home, local, roaming, bot_home):
                folder.mkdir(parents=True, exist_ok=True)
            (bot_home / "bot.json").write_text(json.dumps({"id": str(uuid4())}), encoding="utf-8")
            env = {**os.environ, "USERPROFILE": str(home), "LOCALAPPDATA": str(local),
                   "APPDATA": str(roaming), "HOME": str(home),
                   "PYTHONPATH": str(ROOT)}
            result = subprocess.run([sys.executable, "-B", "-s", "-X", "utf8",
                                          str(ROOT / "orca-plugin" / "plugin" / "gemlatch_orca.py"),
                                          "--gemlatch-task", "synthetic-demo", "--stdin-json"],
                                  input=b"{not json", capture_output=True, env=env, cwd=bot_home, timeout=20)
            self.assertEqual(result.returncode, 1)
            data = json.loads(result.stderr.decode("utf-8"))
            self.assertEqual(data["code"], "INVALID_INPUT")
            self.assertEqual(data["submission"], "not_sent")


class BuildReleaseTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.module = _load_module("build_release_packaging_test", ROOT / "orca-plugin" / "build_release.py")
        wheel, name, version, digest = _synthetic_wheel(self.base / "source")
        self.wheel, self.name, self.version, self.digest = wheel, name, version, digest
        assert self.module.wheelhouse_ready(self.base / "missing") is False
        lock = self.base / "synthetic.lock"
        lock.write_text(f"{name}=={version} --hash=sha256:{digest}\n", encoding="utf-8")
        self.module.LOCKFILE = lock

    def _fake_download(self, command, check=False, **kwargs):
        assert check is True
        self.assertEqual(command[1:6], ["-m", "pip", "download", "--only-binary=:all:", "--require-hashes"])
        self.assertIn("-r", command)
        self.assertEqual(command[command.index("-r") + 1], str(self.module.LOCKFILE))
        self.assertIn("-d", command)
        destination = Path(command[command.index("-d") + 1])
        destination.mkdir(parents=True, exist_ok=True)
        shutil.copy2(self.wheel, destination / self.wheel.name)
        return kwargs

    def test_auto_downloads_missing_wheelhouse_from_lock(self):
        target = self.base / "generated" / "wheelhouse"
        with patch.object(self.module.subprocess, "run", side_effect=self._fake_download) as run:
            result = self.module.ensure_wheelhouse(target)
        self.assertEqual(result, target)
        self.assertTrue((target / self.wheel.name).is_file())
        run.assert_called_once()
        command = run.call_args[0][0]
        self.assertEqual(command[:6], [sys.executable, "-m", "pip", "download",
                                           "--only-binary=:all:", "--require-hashes"])
        self.assertEqual(command[command.index("-r") + 1], str(self.module.LOCKFILE))
        self.assertNotEqual(command[command.index("-d") + 1], str(self.module.LOCKFILE))

    def test_existing_wheelhouse_is_reused_without_download(self):
        target = self.base / "generated" / "wheelhouse"
        target.mkdir(parents=True, exist_ok=True)
        shutil.copy2(self.wheel, target / self.wheel.name)
        with patch.object(self.module.subprocess, "run", side_effect=AssertionError("unexpected download")):
            self.assertEqual(self.module.ensure_wheelhouse(target), target)

    def test_download_failure_has_actionable_hint(self):
        target = self.base / "missing-wheels"
        error = subprocess.CalledProcessError(1, ["pip", "download"])
        with patch.object(self.module.subprocess, "run", side_effect=error):
            with self.assertRaises(RuntimeError) as caught:
                self.module.ensure_wheelhouse(target)
        message = str(caught.exception)
        self.assertIn("pip download", message)
        self.assertIn("--only-binary=:all:", message)
        self.assertIn("--require-hashes", message)

    def test_main_builds_zip_with_local_wheelhouse(self):
        wheelhouse = self.base / "ready-wheelhouse"
        wheelhouse.mkdir(parents=True, exist_ok=True)
        shutil.copy2(self.wheel, wheelhouse / self.wheel.name)
        out = self.base / "dist"
        stdout = io.TextIOWrapper(io.BytesIO(), encoding="utf-8")
        stderr = io.TextIOWrapper(io.BytesIO(), encoding="utf-8")
        argv = ["build_release.py", "--wheelhouse", str(wheelhouse), "--out", str(out)]
        with patch.object(self.module.sys, "argv", argv), \
                patch.object(self.module.sys, "stdout", stdout), \
                patch.object(self.module.sys, "stderr", stderr):
            self.module.main()
        target = out / (self.module.BUNDLE + ".zip")
        self.assertTrue(target.is_file())
        with zipfile.ZipFile(target) as archive:
            names = set(archive.namelist())
        self.assertIn(f"{self.module.BUNDLE}/wheelhouse/{self.wheel.name}", names)
        self.assertIn(f"{self.module.BUNDLE}/THIRD-PARTY-NOTICES.md", names)
        checksum = hashlib.sha256(target.read_bytes()).hexdigest()
        self.assertEqual(target.with_suffix(".zip.sha256").read_text(encoding="ascii"),
                         f"{checksum}  {target.name}\n")


class PrepareLayoutTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.module = _load_module("prepare_layout_test", ROOT / "orca-plugin" / "prepare.py")
        self.root = self.base / "bundle"
        (self.root / "plugin").mkdir(parents=True)

    def _write_release_files(self):
        (self.root / "plugin" / "orca-plugin.json").write_text(
            json.dumps({"contributes": {"mcpServers": [{"name": "gemlatch_orca",
                                                         "command": "gemlatch-prepare-required"}]}}),
            encoding="utf-8",
        )
        (self.root / "plugin" / "gemlatch_orca.py").write_text("", encoding="utf-8")
        (self.root / "requirements-win-x64-py312.lock").write_text("", encoding="utf-8")

    def test_missing_wheelhouse_gives_actionable_hint(self):
        self._write_release_files()
        with self.assertRaises(ValueError) as caught:
            self.module.check_layout(self.root)
        message = str(caught.exception)
        for expected in ("wheelhouse", "build_release.py", "pip download",
                            "--only-binary=:all:", "--require-hashes", "--wheelhouse", "--gemlatch-zip"):
            self.assertIn(expected, message)
        self.assertFalse((self.root / ".venv").exists())

    def test_missing_release_files_are_reported(self):
        with self.assertRaises(ValueError) as caught:
            self.module.check_layout(self.base / "empty")
        self.assertIn("发布包不完整", str(caught.exception))

    def test_external_wheelhouse_argument_is_used(self):
        self._write_release_files()
        external = self.base / "external-wheelhouse"
        external.mkdir()
        (external / "demo.whl").write_bytes(b"wheel")
        root, manifest, launcher, lockfile, wheels = self.module.check_layout(
            self.root, wheelhouse=external
        )
        self.assertEqual((root, manifest, launcher, lockfile, wheels),
                         (self.root, self.root / "plugin" / "orca-plugin.json",
                          self.root / "plugin" / "gemlatch_orca.py",
                          self.root / "requirements-win-x64-py312.lock", external))

    @unittest.skipUnless(sys.platform == "win32" and sys.version_info[:2] == (3, 12),
                         "requires Windows x64 and CPython 3.12")
    def test_prepare_missing_wheelhouse_mentions_fix(self):
        self._write_release_files()
        with patch.object(self.module, "ROOT", self.root):
            with self.assertRaises(ValueError) as caught:
                self.module.prepare(None)
        self.assertIn("wheelhouse", str(caught.exception))
        self.assertFalse((self.root / ".venv").exists())


class VerifyOfflineTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)

    def manifest_file(self, server):
        path = self.base / f"manifest-{uuid4().hex}.json"
        path.write_text(json.dumps({"contributes": {"mcpServers": [server]}}), encoding="utf-8")
        return path

    def test_prepared_server_rejects_unprepared_template(self):
        module = _load_module("verify_offline_packaging_test",
                            ROOT / "orca-plugin" / "verify_offline.py")
        template = self.manifest_file({"name": "gemlatch_orca", "command": "gemlatch-prepare-required"})
        with self.assertRaises(module.PluginNotPrepared) as caught:
            module.prepared_server(template)
        message = str(caught.exception)
        self.assertIn("prepare.py", message)
        self.assertIn("gemlatch-prepare-required", message)
        self.assertNotIn("KeyError", message)

    def test_prepared_server_rejects_missing_args(self):
        module = _load_module("verify_offline_packaging_test_missing",
                            ROOT / "orca-plugin" / "verify_offline.py")
        manifest = self.manifest_file({"name": "gemlatch_orca", "command": "C:/python.exe"})
        with self.assertRaises(module.PluginNotPrepared) as caught:
            module.prepared_server(manifest)
        self.assertIn("prepare.py", str(caught.exception))

    def test_prepared_server_accepts_prepared_manifest(self):
        module = _load_module("verify_offline_packaging_test_ok",
                            ROOT / "orca-plugin" / "verify_offline.py")
        server = {
            "name": "gemlatch_orca",
            "command": "C:/python.exe",
            "args": ["-E", "-B", "-s", "-X", "utf8", "C:/gemlatch_orca.py", "stdio"],
        }
        manifest = self.manifest_file(server)
        self.assertEqual(module.prepared_server(manifest), server)

    def test_verify_scripts_unprepared_have_clean_error(self):
        manifest_path = ROOT / "orca-plugin" / "plugin" / "orca-plugin.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        [server] = manifest["contributes"]["mcpServers"]
        if server.get("command") != "gemlatch-prepare-required":
            self.skipTest("source manifest is already prepared")
        for script in ("verify_offline.py", "verify_agent.py"):
            with self.subTest(script=script):
                result = subprocess.run([sys.executable, str(ROOT / "orca-plugin" / script)],
                                        capture_output=True, encoding="utf-8", timeout=30)
                self.assertEqual(result.returncode, 1)
                message = result.stderr
                self.assertIn("prepare.py", message)
                self.assertIn("gemlatch-prepare-required", message)
                self.assertNotIn("KeyError", message)
                self.assertNotIn("Traceback", message)
