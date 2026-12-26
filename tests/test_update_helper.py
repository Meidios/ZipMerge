"""No real installers, launch commands or user registry writes."""

import hashlib
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from tests.test_updates import BODY, metadata, policy
from zipmerge.platform import update_helper as helper


class UpdateHelperTests(unittest.TestCase):
    def setUp(self):
        work = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(work)
        self.host = self.root / "ZipMerge.exe"
        self.package = self.root / "ZipMerge-Setup-0.1.11.exe"
        self.package.write_bytes(BODY)
        self.manifest = self.package.with_suffix(".json")
        self.manifest.write_bytes(metadata())
        self.expected = hashlib.sha256(metadata()).hexdigest()
        self.enterContext(patch.object(helper, "__version__", "0.1.10"))
        self.enterContext(patch.object(helper, "installed_host", return_value=self.host))
        self.versions = {self.host: "0.1.10", self.package: "0.1.11"}
        self.enterContext(patch.object(helper, "file_version", side_effect=self.versions.get))
        self.install = self.enterContext(patch.object(helper, "install"))
        self.events = []

    def run_update(self, commit=True, exited=True, version="0.1.11"):
        def ready():
            self.events.append("locked")
            if os.name == "nt":
                for path in (self.package, self.manifest):
                    with self.assertRaises(PermissionError):
                        path.open("r+b").close()
        def signal():
            self.events.append("decision")
            return commit
        def wait():
            self.events.append("exit")
            return exited
        return helper.run_transaction(self.host, self.root, version, self.expected, policy(),
                                      ready, signal, wait)

    def test_commit_requires_exit_and_second_verification(self):
        with patch.object(helper, "verify_package", wraps=helper.verify_package) as verify:
            self.assertTrue(self.run_update())
            self.assertEqual(verify.call_count, 2)
        self.assertEqual(self.events, ["locked", "decision", "exit"])
        self.install.assert_called_once_with(self.host, self.package, "0.1.11")
        self.assertFalse(self.package.exists())
        self.assertFalse(self.manifest.exists())

    def test_busy_cache_does_not_block_a_successful_restart(self):
        with patch.object(Path, "unlink", side_effect=PermissionError("busy")):
            self.assertTrue(self.run_update())
        self.assertEqual(self.package.read_bytes(), BODY)
        self.assertEqual(self.manifest.read_bytes(), metadata())

    def test_cancel_and_timeout_never_install(self):
        self.assertFalse(self.run_update(commit=False))
        self.assertNotIn("exit", self.events)
        self.assertFalse(self.run_update(exited=False))
        self.install.assert_not_called()

    def test_invalid_host_package_and_manifest_fail_closed(self):
        self.versions[self.host] = "0.1.11"
        with self.assertRaises(ValueError):
            self.run_update()
        self.versions[self.host] = "0.1.10"
        self.versions[self.package] = "0.1.12"
        with self.assertRaises(ValueError):
            self.run_update()
        self.versions[self.package] = "0.1.11"
        self.package.write_bytes(b"x" * len(BODY))
        with self.assertRaises(ValueError):
            self.run_update()
        self.package.write_bytes(BODY)
        self.manifest.write_bytes(metadata("0.1.12"))
        with self.assertRaises(ValueError):
            self.run_update()
        with self.assertRaises(ValueError):
            self.run_update(version="../other")
        self.assertEqual(self.events, [])
        self.install.assert_not_called()

    def test_changes_after_ready_prevent_install(self):
        with patch.object(helper, "installed_host", side_effect=[self.host, self.root / "other.exe"]):
            with self.assertRaises(ValueError):
                self.run_update()
        self.install.assert_not_called()

    def test_installer_failure_preserves_download(self):
        self.install.side_effect = OSError("setup failed")
        with self.assertRaises(OSError):
            self.run_update()
        self.assertEqual(self.package.read_bytes(), BODY)
        self.assertEqual(self.manifest.read_bytes(), metadata())

    def test_host_timeout_never_runs_install(self):
        api = Mock()
        api.WaitForSingleObject.return_value = 258
        self.assertFalse(helper.await_exit(api, 123, self.host))
        api.GetExitCodeProcess.assert_not_called()
