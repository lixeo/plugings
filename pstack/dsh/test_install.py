"""Isolated installer tests; never write to the actual DSH home."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from install import InstallError, install, main


class InstallerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root / "source"
        self.target = self.root / "target"
        bundle = self.source / "example"
        (bundle / "scripts").mkdir(parents=True)
        (bundle / "SKILL.md").write_text("---\nname: example\ndescription: Example\n---\nInstructions\n")
        (bundle / "LICENSE").write_text("License text\n")
        script = bundle / "scripts" / "run.py"
        script.write_text("#!/usr/bin/env python3\nprint('example')\n")
        script.chmod(0o755)

    def test_first_install_preserves_resources_license_and_exec(self):
        self.assertEqual(install(self.source, self.target), 3)
        for src in self.source.rglob("*"):
            dst = self.target / src.relative_to(self.source)
            self.assertEqual(src.is_dir(), dst.is_dir())
            if src.is_file():
                self.assertEqual(src.read_bytes(), dst.read_bytes())
                self.assertEqual(src.stat().st_mode & 0o111, dst.stat().st_mode & 0o111)
        self.assertEqual(install(self.source, self.target, check=True), 0)

    def test_idempotent_and_unrelated_skills_untouched(self):
        install(self.source, self.target)
        unrelated = self.target / "other.md"
        unrelated.write_text("other")
        original = (self.target / "example" / "SKILL.md").stat().st_mtime_ns
        self.assertEqual(install(self.source, self.target), 0)
        self.assertEqual((self.target / "example" / "SKILL.md").stat().st_mtime_ns, original)
        self.assertEqual(unrelated.read_text(), "other")

    def test_conflict_has_no_partial_writes(self):
        (self.target / "example").mkdir(parents=True)
        conflict = self.target / "example" / "LICENSE"
        conflict.write_text("different")
        with self.assertRaises(InstallError):
            install(self.source, self.target)
        self.assertEqual(set(self.target.rglob("*")), {self.target / "example", conflict})
        self.assertEqual(conflict.read_text(), "different")

    def test_unknown_file_in_owned_bundle_rejected(self):
        (self.target / "example").mkdir(parents=True)
        (self.target / "example" / "unknown").write_text("untouched")
        with self.assertRaisesRegex(InstallError, "unknown"):
            install(self.source, self.target)
        self.assertFalse((self.target / "example" / "SKILL.md").exists())

    def test_symlink_source_descendant_rejected(self):
        (self.source / "example" / "linked").symlink_to(self.source / "example" / "LICENSE")
        with self.assertRaisesRegex(InstallError, "symlink"):
            install(self.source, self.target)
        self.assertFalse(self.target.exists())

    def test_symlink_target_descendant_rejected(self):
        self.target.mkdir()
        (self.target / "linked").symlink_to(self.source, target_is_directory=True)
        with self.assertRaisesRegex(InstallError, "symlink"):
            install(self.source, self.target)
        self.assertFalse((self.target / "example").exists())

    def test_symlink_ancestor_rejected(self):
        link = self.root / "alias"
        link.symlink_to(self.root, target_is_directory=True)
        for source, target in [(link / "source", self.target), (self.source, link / "target")]:
            with self.subTest(source=source, target=target):
                with self.assertRaisesRegex(InstallError, "symlink"):
                    install(source, target)
        self.assertFalse(self.target.exists())

    def test_check_missing_does_not_create_target(self):
        with self.assertRaisesRegex(InstallError, "missing"):
            install(self.source, self.target, check=True)
        self.assertFalse(self.target.exists())

    def test_check_byte_drift(self):
        install(self.source, self.target)
        path = self.target / "example" / "SKILL.md"
        path.write_text("drift")
        with self.assertRaisesRegex(InstallError, "conflict"):
            install(self.source, self.target, check=True)
        self.assertEqual(path.read_text(), "drift")

    def test_check_exec_drift(self):
        install(self.source, self.target)
        (self.target / "example" / "scripts" / "run.py").chmod(0o644)
        with self.assertRaisesRegex(InstallError, "permission"):
            install(self.source, self.target, check=True)

    def test_cli_environment_default(self):
        with patch.dict(os.environ, {"DSH_HOME": str(self.root / "home")}):
            self.assertEqual(main(["--source", str(self.source)]), 0)
            self.assertEqual(main(["--source", str(self.source), "--check"]), 0)
        self.assertTrue((self.root / "home" / "skills" / "example" / "LICENSE").is_file())

    def test_overlapping_paths_rejected(self):
        with self.assertRaisesRegex(InstallError, "disjoint"):
            install(self.source, self.source / "target")
        self.assertFalse((self.source / "target").exists())


if __name__ == "__main__":
    unittest.main()
