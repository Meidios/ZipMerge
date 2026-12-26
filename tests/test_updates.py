"""Exercise release selection, prompt choices and the real Qt download pipeline."""
from dataclasses import replace
import http.client
import io
import json
import os
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEventLoop, QSettings, QStandardPaths, QTimer, QUrl
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkProxy, QNetworkReply, QNetworkRequest
from PySide6.QtWidgets import QApplication, QMainWindow, QDialogButtonBox, QMessageBox

from tools import update_probe, github_update
from zipmerge import update_transport
from zipmerge.core.updates import GITHUB_API, github_manifest, github_installer, github_notes, github_cdn
from zipmerge.core.updates import UpdatePolicy, check_release, localized_notes, verify_manifest
from zipmerge.ui import update_checker
from zipmerge.ui.update_checker import UpdateChecker
from zipmerge.util.settings import KEY_UPDATE_AUTO, KEY_UPDATE_SKIPPED, Settings

BODY = b"update fixture" * 20000


# Synthetic SDK vectors, validated by PaidPlan verifyManifest, runUpdateProbe
# and verifyGrant. No signing material or live endpoints in this fixture.
FIXTURE = json.loads(Path(__file__).with_name("meidios_synthetic.json").read_text(encoding="utf-8"))


def policy():
    return UpdatePolicy("https://example.invalid/zipmerge/updates/", FIXTURE["update"], 268435456, 1, True)


def metadata(version="0.1.11"):
    return FIXTURE["releases"][version].encode()


def parse(info):
    return verify_manifest(info, policy())


class ReleaseTests(unittest.TestCase):
    def test_signed_localized_notes_and_version_order(self):
        release = parse(metadata())
        self.assertEqual(localized_notes(release.notes, "zh_TW"), "修复预览。")
        self.assertEqual(localized_notes(release.notes, "en"), "Preview fix.")
        self.assertEqual(parse(metadata("0.1.10")).notes, "")
        for version, phase in (("0.1.9", "obsolete"), ("0.1.10", "current"), ("0.1.11", "available")):
            self.assertEqual(check_release(metadata(version), "0.1.10", policy())[0], phase)

    def test_strict_wire_signature_binding_and_policy(self):
        raw = metadata()
        for bad in (raw.replace(b"Preview", b"Changed"), raw[:-1], raw[:-1]+b"\r\n", raw+b" ",
                    b'{"product":"zipmerge",' + raw[1:], b"<html>", b"x"*65537, metadata("2.0.0"),
                    raw.replace(b"zipmerge", b"other"), raw.replace(b"stable", b"beta"),
                    raw.replace(b"x64", b"arm"), raw.replace(b"Setup-", b"../"),
                    raw.replace(b"0.1.11", b"0.1.01")):
            with self.assertRaises(ValueError):
                parse(bad)
        for invalid in (dict(max_bytes=1), dict(include_zero_major=False), dict(public_blob=FIXTURE["license"]),
                        dict(base="http://example.invalid/zipmerge/updates/"), dict(public_blob="")):
            with self.assertRaises(ValueError):
                verify_manifest(raw, replace(policy(), **invalid))

    @patch.object(update_probe, "__version__", "0.1.10")
    def test_probe_matches_paidplan_byte_for_byte(self):
        flag = ["--meidios-update-probe"]
        for version, expected in FIXTURE["reports"].items():
            requests = []
            def fetch(url, limit, consume, *, asset):
                requests.append(url)
                consume(BODY if asset else metadata(version))
            self.assertEqual(update_probe.run(flag, policy(), fetch), expected.encode())
            urls = [policy().base + "latest.json"]
            if version == "0.1.11":
                urls.append(policy().base + "releases/0.1.11/ZipMerge-Setup-0.1.11.exe")
            self.assertEqual(requests, urls)
        for manifest, body in ((metadata("0.1.9"), BODY), (metadata()[:-1], BODY), (metadata(), BODY[:-1]),
                               (metadata(), b"x"*len(BODY)), (metadata(), BODY+b"x")):
            with self.assertRaises(ValueError):
                update_probe.run(flag, policy(), lambda *a, asset: a[2](body if asset else manifest))
        with self.assertRaises(ValueError):
            update_probe.run(flag + ["--base"], policy(), self.fail)
        with self.assertRaises(ValueError):
            update_probe.run(flag, None, self.fail)
        info = update_probe.run(["--meidios-update-probe-info"], policy(), self.fail)
        self.assertEqual(json.loads(info)["running"], "0.1.10")


    def test_github_format_and_repository_scoped_handoff(self):
        raw = metadata()
        info = dict(tag_name="v0.1.11", draft=False, prerelease=False, body=github_notes("说明", raw))
        self.assertIn("\n[zipmerge-update]: <!-- Meidios.Update.v1 ", info["body"])
        legacy = info["body"].replace("[zipmerge-update]: ", "")
        self.assertEqual(github_manifest(json.dumps(info | {"body": legacy}).encode()), raw)
        self.assertEqual(github_manifest(json.dumps(info).encode()), raw)
        for override in (dict(draft=True), dict(prerelease=True), dict(tag_name="v0.1.12"),
                         dict(body="unsigned"), dict(body=info["body"]*2)):
            with self.assertRaises(ValueError):
                github_manifest(json.dumps(info | override).encode())
        original = github_installer("0.1.11")
        url = ("https://release-assets.githubusercontent.com/github-production-release-asset/"
               "1437910067/00000000-0000-4000-8000-000000000001?test=1")
        self.assertTrue(github_cdn(original, url))
        for src, dst in ((original, url.replace("1437910067", "123")), (original, url.replace("https:", "http:")),
                         (original, url.replace(".com/", ".com.evil/")), (url, url),
                         (original.replace("Meidios", "other"), url), (policy().base, url)):
            self.assertFalse(github_cdn(src, dst))

    def test_mirror_verifies_bytes_before_staging(self):
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder)
            def fetch(url, limit, consume):
                consume(metadata() if url.endswith("latest.json") else body)
            body = BODY
            github_update.stage(out/"ok", "0.1.11", "release", policy(), fetch)
            self.assertEqual((out/"ok/latest.json").read_bytes(), metadata())
            self.assertEqual((out/"ok/ZipMerge-Setup-0.1.11.exe").read_bytes(), BODY)
            with self.assertRaises(ValueError):
                github_update.stage(out/"wrong", "0.1.12", "release", policy(), fetch)
            body = b"x"*len(BODY)
            with self.assertRaises(ValueError):
                github_update.stage(out/"bad", "0.1.11", "release", policy(), fetch)
            self.assertFalse(list((out/"bad").glob("*.exe")))


class UpdateUITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.window = QMainWindow()
        self.window.settings = Settings("ZipMergeTest", "Updater")
        self.window.settings._store = QSettings(str(self.root / "settings.ini"), QSettings.Format.IniFormat)
        self.enterContext(patch.object(update_checker, "build_policy", return_value=policy()))
        self.enterContext(patch.object(update_checker, "__version__", "0.1.10"))
        self.window.settings.set_value(update_checker.KEY_UPDATE_SOURCE, "cos")
        self.u = UpdateChecker(self.window)
        self.enterContext(patch.object(QStandardPaths, "writableLocation", return_value=str(self.root)))
        self.u.add_menu(self.window.menuBar().addMenu("帮助"))
        self.addCleanup(self.window.deleteLater)
        self.addCleanup(self.window.close)
        self.addCleanup(self.u.shutdown)
        self.window.show()
        self.app.processEvents()

    def restart(self):
        self.u.shutdown()
        self.u = UpdateChecker(self.window)
        self.addCleanup(self.u.shutdown)
        self.u.startup()

    def test_no_fallback_or_download_on_untrusted_input(self):
        with patch.object(update_checker, "build_policy", return_value=None):
            disabled = UpdateChecker(self.window)
        with patch.object(disabled, "_get") as fetch:
            disabled.check(manual=True)
            disabled.startup()
            self.assertIn("停用", disabled.status)
            fetch.assert_not_called()
        with patch.object(self.u, "_get") as fetch:
            self.u.release = replace(parse(metadata()), version="1.0.0")
            self.u._download(self.u.release)
            fetch.assert_not_called()
            self.assertIsNone(self.u.release)

    def click(self, label):
        def choose():
            box = self.app.activeModalWidget()
            button = next(b for b in box.findChild(QDialogButtonBox).buttons() if b.text() == label)
            button.click()
        QTimer.singleShot(0, choose)

    def test_auto_selects_newest_signed_feed_and_rejects_conflicts(self):
        calls = []
        def fetch(url, limit, consume, done):
            calls.append(url)
            if url == GITHUB_API:
                consume(json.dumps(dict(tag_name="v0.1.12", draft=False, prerelease=False,
                                        body=github_notes("", metadata("0.1.12")))).encode())
            else:
                consume(metadata())
            done("", False)
        with patch.object(self.u, "_get", side_effect=fetch), patch.object(self.u, "_offer"):
            self.u.check(manual=True, source="auto")
            self.assertEqual(self.u.release.version, "0.1.12")
            self.assertEqual(self.u._mirrors, ("github",))
            self.assertEqual(calls, [policy().base+"latest.json", GITHUB_API])
            calls.clear()
            self.u.check(manual=True, source="github")
            self.assertEqual(calls, [GITHUB_API])
            other = parse(metadata())
            changed = replace(other, installer=replace(other.installer, sha256="0"*64))
            with patch.object(update_checker, "check_release",
                              side_effect=[("available", other), ("available", changed)]):
                self.u.check(manual=True, inline=True, source="auto")
                self.assertIsNone(self.u.release)
                self.assertIn("不一致", self.u.status)

    def test_dual_download_restarts_on_network_failure_and_preserves_identity(self):
        urls = []
        def fetch(url, limit, consume, done, *, asset=False):
            urls.append(url)
            if asset:
                if url.startswith(policy().base):
                    consume(BODY[:300])
                    done("offline", False)
                    return
                consume(BODY)
            elif url == GITHUB_API:
                consume(json.dumps(dict(tag_name="v0.1.11", draft=False, prerelease=False,
                                        body=github_notes("", metadata()))).encode())
            else:
                consume(metadata())
            done("", False)
        with patch.object(self.u, "_get", side_effect=fetch), patch.object(
            self.u, "_offer", side_effect=lambda release: self.u._download(release)
        ):
            self.u.check(source="auto")
            self.u.activate()
            self.wait_until_idle()
            self.assertEqual(self.u.state, "ready")
            self.assertEqual(self.u.cache_path.read_bytes(), BODY)
            self.assertEqual(urls[-2:], [parse(metadata()).installer.url, github_installer("0.1.11")])
            self.assertFalse(list(self.u.cache_path.parent.glob("*.part")))

    def test_update_capsule_opens_signed_notes_before_download(self):
        release = parse(metadata())
        self.u.release = release
        self.u._transition("available", "")
        with patch.object(self.u, "_offer") as offer, patch.object(self.u, "_download") as download:
            self.u.activate()
            offer.assert_called_once_with(release)
            download.assert_not_called()

    def test_unavailable_or_invalid_feed_never_supplies_download(self):
        def fetch(url, limit, consume, done):
            if url == GITHUB_API:
                consume(b"{}")
            else:
                consume(metadata())
            done("", False)
        with patch.object(self.u, "_get", side_effect=fetch):
            self.u.check(source="auto")
            self.assertEqual(self.u._mirrors, ("cos",))
            self.u.check(source="github", manual=True, inline=True)
            self.assertIsNone(self.u.release)
            self.assertIn("GitHub", self.u.status)

    def test_skip_survives_restart_manual_check_and_next_version(self):
        info = metadata()
        def fetch(url, limit, consume, done):
            consume(info)
            done("", False)
        with patch.object(self.u, "_get", side_effect=fetch) as get, patch.object(update_checker, "__version__", "0.1.10"):
            self.click("跳过此版本")
            self.u.check(manual=True)
            self.assertEqual(self.window.settings.value(KEY_UPDATE_SKIPPED), "0.1.11")
            with patch.object(self.u, "_offer") as offer:
                self.u.startup()
                self.assertEqual(get.call_count, 1)
                self.u._startup_checked = False
                self.u.startup()
                self.assertEqual(get.call_count, 2)
                offer.assert_not_called()
                self.u.check(manual=True)
                self.assertEqual(offer.call_args.args[0].version, "0.1.11")
                self.u._startup_checked = False
                info = metadata("0.1.12")
                self.u.startup()
                self.assertEqual(self.u.release.version, "0.1.12")
                offer.assert_called_once()
            self.window.settings.set_value(KEY_UPDATE_AUTO, False)
            prior = get.call_count
            self.u.check()
            self.assertEqual(get.call_count, prior)
            with patch.object(self.u, "_offer") as offer:
                self.u.check(manual=True)
                self.assertEqual(offer.call_args.args[0].version, "0.1.12")

    def test_new_release_between_launches_after_recent_or_failed_check(self):
        self.window.settings.set_value("updates/last_check", int(time.time()))
        responses = iter([("0.1.14", ""), ("0.1.14", "offline"), ("0.1.15", "")])

        def fetch(url, limit, consume, done):
            version, error = next(responses)
            consume(metadata(version))
            done(error, False)

        with (patch.object(update_checker, "__version__", "0.1.14"),
              patch.object(self.u, "_get", side_effect=fetch) as get,
              patch.object(self.u, "_offer") as offer):
            self.u.startup()
            self.u.startup()
            self.assertEqual(get.call_count, 1)
            self.u._startup_checked = False
            self.u.startup()
            self.assertIn("offline", self.u.status)
            offer.assert_not_called()
            self.u._startup_checked = False
            self.u.startup()
            self.assertEqual(get.call_count, 3)
            offer.assert_not_called()
            self.assertEqual(self.u.state, "available")
            self.assertEqual(self.u.release.version, "0.1.15")

    def test_update_and_dismiss_are_distinct(self):
        release = parse(metadata())
        with patch.object(self.u, "_download") as download:
            self.u.release = release
            self.click("稍后")
            self.u._offer(release)
            download.assert_not_called()
            self.assertFalse(self.window.settings.contains(KEY_UPDATE_SKIPPED))
            self.click("立即更新")
            self.u._offer(release)
            download.assert_called_once_with(release, manual=True)

    def test_escape_and_outside_press_do_not_authorize_update(self):
        from PySide6.QtTest import QTest
        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtGui import QMouseEvent
        from PySide6.QtCore import QEvent
        self.u.release = parse(metadata())
        self.u._transition("available", "")
        def outside():
            dialog = self.app.activeModalWidget()
            point = dialog.frameGeometry().topLeft() - QPoint(10, 10)
            event = QMouseEvent(QEvent.Type.MouseButtonPress, QPoint(1, 1), point,
                                Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)
            self.app.sendEvent(self.window, event)
        with patch.object(self.u, "_download") as download:
            for dismiss in (lambda: QTest.keyClick(self.app.activeModalWidget(), Qt.Key_Escape), outside):
                QTimer.singleShot(0, dismiss)
                self.u.activate()
                self.assertEqual(self.u.state, "available")
            download.assert_not_called()

    def test_retry_still_shows_signed_offer_and_can_be_dismissed(self):
        self.u.release = parse(metadata())
        self.u._transition("failed", "offline")
        with patch.object(self.u, "_download") as download:
            self.click("稍后")
            self.u.activate()
            download.assert_not_called()
            self.click("立即更新")
            self.u.activate()
            download.assert_called_once_with(self.u.release, manual=True)

    def test_missing_cache_location_leaves_a_retryable_error(self):
        self.u.release = parse(metadata())
        self.u._transition("available", "")
        with patch.object(QStandardPaths, "writableLocation", return_value=""), patch.object(self.u, "_get") as get:
            self.click("立即更新")
            self.u.activate()
            get.assert_not_called()
            self.assertEqual(self.u.state, "failed")
            self.assertIn("缓存目录", self.u.status)
            self.assertIsNotNone(self.u.release)

    def test_check_errors_and_no_update(self):
        def stub(error, body):
            def fetch(url, limit, consume, done):
                consume(body)
                done(error, False)
            return fetch
        with patch.object(self.u, "_error") as error, patch.object(QMessageBox, "information") as notice:
            with patch.object(self.u, "_get", side_effect=stub("offline", b"")):
                self.u.check()
                error.assert_not_called()
                self.u.check(manual=True)
                error.assert_called_once()
            with patch.object(self.u, "_get", side_effect=stub("", metadata("0.1.10"))):
                self.u.check(manual=True)
                notice.assert_not_called()
                self.assertIn("没有可用", self.u.status)

    def test_inline_check_keeps_status_on_page_with_no_modal_notice(self):
        body = metadata("0.1.10")
        def fetch(url, limit, consume, done):
            consume(body)
            done("", False)
        with (patch.object(self.u, "_get", side_effect=fetch), patch.object(QMessageBox, "information") as notice):
            self.u.check(manual=True, inline=True)
            self.assertIn("没有可用", self.u.status)
            notice.assert_not_called()
        with (patch.object(self.u, "_get", side_effect=lambda url, limit, consume, done: done("offline", False)),
              patch.object(self.u, "_error") as popup):
            self.u.check(manual=True, inline=True)
            self.assertIn("offline", self.u.status)
            popup.assert_not_called()

    def test_history_only_after_successful_upgrade_even_when_checks_are_off(self):
        self.window.settings.set_value(KEY_UPDATE_AUTO, False)
        with patch.object(update_checker, "HistoryDialog") as history:
            with patch.object(update_checker, "__version__", "0.1.14"):
                self.u.startup()
                self.u.startup()
                history.assert_not_called()
            with patch.object(update_checker, "__version__", "0.1.15"):
                self.restart()
                self.u.startup()
                history.assert_called_once_with(self.window, "0.1.14")
            with patch.object(update_checker, "__version__", "0.1.13"):
                self.u.startup()
                self.assertEqual(history.call_count, 1)

    def test_completed_upgrade_removes_its_cached_installer(self):
        path = self.u.cache_path.with_name('ZipMerge-Setup-0.1.15.exe')
        path.parent.mkdir(parents=True)
        path.write_bytes(BODY)
        self.window.settings.set_value(update_checker.KEY_LAST_RUN_VERSION, "0.1.14")
        self.window.settings.set_value(update_checker.KEY_UPDATE_CACHED_VERSION, "0.1.15")
        self.window.settings.set_value(update_checker.KEY_UPDATE_AUTO, False)
        with patch.object(update_checker, "HistoryDialog"), patch.object(update_checker, "__version__", "0.1.15"):
            self.u.startup()
        self.assertFalse(path.exists())
        self.assertEqual(self.window.settings.value(update_checker.KEY_UPDATE_CACHED_VERSION, "x"), "")
        self.assertEqual(self.window.settings.value(update_checker.KEY_UPDATE_CLEANUP_PENDING, "x"), "")

    def test_cached_installer_survives_without_a_confirmed_upgrade(self):
        path = self.u.cache_path.with_name('ZipMerge-Setup-0.1.15.exe')
        path.parent.mkdir(parents=True)
        path.write_bytes(BODY)
        self.window.settings.set_value(update_checker.KEY_LAST_RUN_VERSION, "0.1.15")
        self.window.settings.set_value(update_checker.KEY_UPDATE_CACHED_VERSION, "0.1.15")
        self.window.settings.set_value(update_checker.KEY_UPDATE_AUTO, False)
        with patch.object(update_checker, "__version__", "0.1.15"):
            self.u.startup()
        self.assertTrue(path.exists())
        self.assertEqual(self.window.settings.value(update_checker.KEY_UPDATE_CACHED_VERSION, "x"), "0.1.15")

    def test_cached_installer_cleanup_retries_a_short_windows_lock(self):
        path = self.u.cache_path.with_name('ZipMerge-Setup-0.1.15.exe')
        path.parent.mkdir(parents=True)
        path.write_bytes(BODY)
        self.window.settings.set_value(update_checker.KEY_LAST_RUN_VERSION, "0.1.14")
        self.window.settings.set_value(update_checker.KEY_UPDATE_CACHED_VERSION, "0.1.15")
        self.window.settings.set_value(update_checker.KEY_UPDATE_AUTO, False)
        original_unlink = Path.unlink
        calls = []

        def unlink(target, *, missing_ok=False):
            calls.append(path)
            if len(calls) == 1:
                raise OSError("installer is still running")
            return original_unlink(target, missing_ok=missing_ok)

        with (patch.object(update_checker, "HistoryDialog"),
              patch.object(update_checker, "__version__", "0.1.15"),
              patch.object(Path, "unlink", new=unlink),
              patch.object(QTimer, "singleShot", side_effect=lambda _delay, callback: callback())):
            self.u.startup()
        self.assertGreaterEqual(len(calls), 2)
        self.assertFalse(path.exists())
        self.assertEqual(self.window.settings.value(update_checker.KEY_UPDATE_CLEANUP_PENDING, "x"), "")

    def test_cleanup_retry_protects_later_target(self):
        s = self.window.settings
        path = self.u.cache_path
        path.parent.mkdir(parents=True)
        path.write_bytes(BODY)
        newer = path.with_name("ZipMerge-Setup-0.1.11.exe")
        newer.write_bytes(b"keep")
        s.set_value(update_checker.KEY_UPDATE_CLEANUP_PENDING, "0.1.10")
        s.set_value(update_checker.KEY_UPDATE_CACHED_VERSION, "0.1.10")
        with patch.object(Path, "unlink", side_effect=PermissionError()), patch.object(QTimer, "singleShot") as later:
            self.u._cleanup_update_cache()
        s.set_value(update_checker.KEY_UPDATE_CACHED_VERSION, "0.1.11")
        later.call_args.args[1]()
        self.assertEqual(newer.read_bytes(), b"keep")
        self.assertEqual(s.value(update_checker.KEY_UPDATE_CACHED_VERSION), "0.1.11")

    def test_partial_status_and_source_invalidation(self):
        from zipmerge.ui.settings_info import UpdatesPage
        page = UpdatesPage(self.u, self.window.settings)
        self.addCleanup(page.deleteLater)
        def fetch(url, limit, consume, done):
            consume(metadata("0.1.10"))
            done("503" if url == GITHUB_API else "", False)
        with patch.object(self.u, "_get", side_effect=fetch):
            self.u.check(source="auto")
            self.assertIn("GitHub", self.u.status)
            self.assertIn("503", self.u.status)
        self.u.release = parse(metadata())
        self.u._transition("available", "")
        page.source.setCurrentIndex(page.source.findData("github"))
        self.assertEqual(self.u.state, "idle")
        self.assertIsNone(self.u.release)
        self.assertFalse(self.u._mirrors)

    def test_user_download_reuse_copies_and_never_launches_original(self):
        self.u.release = parse(metadata())
        cached = self.u.cache_path
        original = self.root / cached.name
        original.write_bytes(BODY)
        self.u._confirmed = True
        with patch.object(self.u, "_get") as fetch:
            self.u._download(self.u.release)
            self.wait_until_idle()
            fetch.assert_not_called()
        self.assertEqual(cached.read_bytes(), BODY)
        self.assertFalse(original.samefile(cached))
        self.assertEqual(original.read_bytes(), BODY)

    def test_disk_error_is_local_and_off_gui_thread(self):
        from zipmerge.ui import update_storage
        self.u.release = parse(metadata())
        self.u._mirrors = ("cos", "github")
        threads = []
        def broken(*args):
            threads.append(threading.get_ident())
            raise OSError("disk full")
        with patch.object(update_storage, "commit", side_effect=broken), patch.object(self.u, "_get") as get:
            self.u._download(self.u.release)
            write, finish = get.call_args.args[-2:]
            write(BODY)
            finish("", False)
            self.wait_until_idle()
            get.assert_called_once()
        self.assertNotIn(threading.get_ident(), threads)
        self.assertIn("disk full", self.u.status)
        self.assertFalse(list(self.u.cache_path.parent.iterdir()))

    def wait_until_idle(self):
        loop = QEventLoop()
        def changed():
            if not self.u.busy:
                loop.quit()
        if self.u.busy:
            self.u.state_changed.connect(changed)
            timer = QTimer(loop)
            timer.timeout.connect(loop.quit)
            timer.start(3000)
            loop.exec()
            self.u.state_changed.disconnect(changed)
        self.assertFalse(self.u.busy)

    def test_cache_requires_fresh_metadata_version_size_and_digest(self):
        release = parse(metadata())
        self.u.release = release
        self.u.cache_path.parent.mkdir(parents=True)
        self.u.cache_path.write_bytes(BODY)
        self.window.settings.set_value(update_checker.KEY_UPDATE_CACHED_VERSION, release.version)

        def fetch(url, limit, consume, done):
            consume(metadata())
            done("", False)

        with (patch.object(update_checker, "__version__", "0.1.10"),
              patch.object(self.u, "_get", side_effect=fetch),
              patch.object(self.u, "_offer") as offer):
            self.u.check()
            self.wait_until_idle()
            self.assertEqual(self.u.state, "ready")
            self.u.check(manual=True)
            self.wait_until_idle()
            offer.assert_called_once_with(release)
            with patch.object(self.u, "_get", side_effect=lambda *args: args[-1]("offline", False)):
                self.u.check(manual=True, inline=True)
                self.assertEqual(self.u.action_label(), "")
            self.window.settings.set_value(update_checker.KEY_UPDATE_CACHED_VERSION, "0.1.9")
            self.u._startup_checked = False
            self.u.check()
            self.assertEqual(self.u.state, "available")
            for invalid in (b"x" * len(BODY), b"truncated"):
                self.window.settings.set_value(update_checker.KEY_UPDATE_CACHED_VERSION, release.version)
                self.u.cache_path.write_bytes(invalid)
                self.u._startup_checked = False
                self.u.check()
                self.wait_until_idle()
                self.assertEqual(self.u.state, "available")

    def test_download_progress_is_shared_and_manual_install_can_wait(self):
        release = parse(metadata())
        from zipmerge.ui.settings_info import UpdatesPage
        page = UpdatesPage(self.u, self.window.settings)
        self.addCleanup(page.deleteLater)
        with patch.object(self.u, "_get") as fetch:
            self.u.release = release
            self.u._transition("available", "")
            with patch.object(self.u, "_offer", side_effect=lambda target: self.u._download(target)):
                page.action.click()
            consume, finish = fetch.call_args.args[-2:]
            consume(BODY[:len(BODY)//2])
            self.assertIn("50%", page.action.text())
            self.u.activate()
            self.u.check(manual=True)
            fetch.assert_called_once()
            consume(BODY[len(BODY)//2:])
            finish("", False)
            self.assertEqual(self.u.state, "verifying")
            self.wait_until_idle()
            self.assertEqual(page.action.text(), "重启更新")
            self.assertTrue(self.u.cache_path.is_file())

    def test_only_prepare_with_verified_handle_and_no_implicit_commit(self):
        self.u.release = parse(metadata())
        path = self.u.cache_path
        path.parent.mkdir(parents=True)
        path.write_bytes(BODY)
        self.u._transition("ready", "")
        ticket = Mock()
        def prepare(path, release, cancelled):
            if os.name == "nt":
                with self.assertRaises(PermissionError):
                    path.open("r+b").close()
            return ticket
        received = []
        self.u.install_verified.connect(lambda job: (received.append(job), self.u._transition("ready", "")))
        with patch.object(update_checker, "prepare", side_effect=prepare) as launch:
            self.u.verify_for_install()
            self.wait_until_idle()
            launch.assert_called_once()
        self.assertEqual(received, [ticket])
        ticket.finish.assert_not_called()
        path.write_bytes(b"unlocked")

    def proxy_connection(self):
        self.enterContext(patch.object(update_transport, "build_policy", return_value=policy()))
        self.u.network.setProxy(QNetworkProxy(QNetworkProxy.HttpProxy, "proxy.invalid", 8123))
        factory = self.enterContext(patch.object(http.client, "HTTPSConnection"))
        factory.return_value.sock = None
        self.u.release = parse(metadata())
        return factory

    @staticmethod
    def proxy_response(body=BODY, headers="", status=200):
        wire = f"HTTP/1.1 {status} Test\r\n{headers}\r\n".encode("ascii") + body
        sock = Mock()
        sock.makefile.return_value = io.BytesIO(wire)
        response = http.client.HTTPResponse(sock)
        response.begin()
        return response

    def test_cos_proxy_route_and_verified_download(self):
        factory = self.proxy_connection()
        connection = factory.return_value
        connection.getresponse.return_value = self.proxy_response(headers=f"Content-Length: {len(BODY)}\r\n")
        url = self.u.release.installer.url
        with patch.object(self.u.network, "get") as qt_get:
            self.u._download(self.u.release)
            self.wait_until_idle()
            qt_get.assert_not_called()
        self.assertEqual(self.u.state, "ready")
        self.assertEqual(self.u.cache_path.read_bytes(), BODY)
        self.assertEqual(factory.call_args.args, ("proxy.invalid", 8123))
        self.assertTrue(factory.call_args.kwargs["context"].check_hostname)
        connection.set_tunnel.assert_called_once_with("example.invalid", 443)
        self.assertEqual(connection.request.call_args.args, ("GET", QUrl(url).path()))
        self.assertEqual(connection.request.call_args.kwargs["headers"]["Accept-Encoding"], "identity")
        connection.close.assert_called_once()
        for other in (github_installer("0.1.11"), policy().base + "latest.json",
                      url.replace("example.invalid", "elsewhere.invalid")):
            self.assertIsNone(update_transport._cos_proxy(self.u.network, other))
        for kind in (QNetworkProxy.NoProxy, QNetworkProxy.Socks5Proxy):
            self.u.network.setProxy(QNetworkProxy(kind))
            self.assertIsNone(update_transport._cos_proxy(self.u.network, url))

    def test_cos_proxy_rejects_invalid_transfers_and_preserves_cache(self):
        connection = self.proxy_connection().return_value
        path = self.u.cache_path
        path.parent.mkdir(parents=True)
        path.write_bytes(b"previous")
        for name, response in (
            ("redirect", self.proxy_response(status=302, headers="Location: /other\r\n")),
            ("invalid length", self.proxy_response(headers="Content-Length: -1\r\n")),
            ("oversized header", self.proxy_response(headers=f"Content-Length: {len(BODY)+1}\r\n")),
            ("oversized body", self.proxy_response(BODY + b"x")),
            ("truncated", self.proxy_response(BODY[:-1], f"Content-Length: {len(BODY)}\r\n")),
            ("encoded", self.proxy_response(headers="Content-Encoding: gzip\r\n")),
            ("wrong digest", self.proxy_response(b"x" * len(BODY))),
            ("timeout", TimeoutError()),
        ):
            with self.subTest(name=name):
                connection.getresponse.side_effect = [response]
                self.u._download(self.u.release)
                self.wait_until_idle()
                self.assertEqual(self.u.state, "failed")
                self.assertEqual(list(path.parent.iterdir()), [path])
                self.assertEqual(path.read_bytes(), b"previous")
                if name == "timeout":
                    self.assertIn("超时", self.u.status)

    def test_cos_proxy_cancel_during_progress_then_retry(self):
        connection = self.proxy_connection().return_value
        connection.getresponse.side_effect = [self.proxy_response(), self.proxy_response()]
        self.u._mirrors = ("cos", "github")
        threads = []

        def cancel_after_progress():
            if self.u.downloading and self.u.progress:
                threads.append(threading.get_ident())
                self.u.cancel_download()

        self.u.state_changed.connect(cancel_after_progress)
        with patch.object(self.u.network, "get") as qt_get:
            self.u._download(self.u.release)
            self.wait_until_idle()
            self.u.state_changed.disconnect(cancel_after_progress)
            self.assertEqual(threads, [threading.get_ident()])
            self.assertEqual(self.u.state, "available")
            self.assertFalse(list(self.u.cache_path.parent.iterdir()))
            self.u._download(self.u.release)
            self.wait_until_idle()
            self.assertEqual(self.u.state, "ready")
            self.assertEqual(self.u.cache_path.read_bytes(), BODY)
            qt_get.assert_not_called()

    def test_cos_proxy_deadline_and_shutdown_ignore_late_data(self):
        connection = self.proxy_connection().return_value
        for shutdown in (False, True):
            with self.subTest(shutdown=shutdown):
                entered, release, closed = threading.Event(), threading.Event(), threading.Event()
                def wait_for_release():
                    entered.set()
                    release.wait(3)
                    return self.proxy_response()
                connection.getresponse.side_effect = wait_for_release
                connection.close.side_effect = closed.set
                consume, done = Mock(), Mock()
                with patch.object(update_transport, "_TOTAL_SECONDS", 0):
                    cancel = update_transport.get(self.u.network, self.u.release.installer.url,
                                                  len(BODY), consume, done, asset=True)
                try:
                    self.assertTrue(entered.wait(2))
                    if shutdown:
                        cancel(shutdown=True)
                    else:
                        loop = QEventLoop()
                        QTimer.singleShot(100, loop.quit)
                        loop.exec()
                finally:
                    release.set()
                self.assertTrue(closed.wait(2))
                self.app.processEvents()
                cancel()
                consume.assert_not_called()
                done.assert_called_once_with("" if shutdown else "更新请求超时。", shutdown)

    def test_cos_proxy_authentication_delegates_to_qt_before_reading(self):
        connection = self.proxy_connection().return_value
        connection.connect.side_effect = OSError()
        connection.get_proxy_response_headers.return_value = {"Proxy-Authenticate": "Negotiate"}
        def qt_request(manager, url, limit, consume, done, asset):
            consume(BODY)
            QTimer.singleShot(0, lambda: done("", False))
            return Mock()
        with patch.object(update_transport, "_request", side_effect=qt_request) as qt:
            self.u._download(self.u.release)
            self.wait_until_idle()
            self.assertEqual(qt.call_args.args[1], self.u.release.installer.url)
            self.assertEqual(self.u.state, "ready")
        connection.request.assert_not_called()

    def test_transfer_integrity_and_cancel(self):
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(server.status)
                if server.status == 302:
                    self.send_header("Location", "/redirected")
                self.end_headers()
                try:
                    self.wfile.write(server.payload)
                except OSError:
                    pass

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

        class LoopbackNetwork(QNetworkAccessManager):
            def get(self, request):
                local = QNetworkRequest(request)
                local.setUrl(QUrl(f"http://127.0.0.1:{server.server_port}/setup"))
                return super().get(local)

        self.u.network = LoopbackNetwork(self.u)
        self.u.release = parse(metadata())
        path = self.u.cache_path
        with (patch.object(QStandardPaths, "writableLocation", return_value=str(self.root)),
              patch.object(update_checker, "prepare") as launch,
              patch.object(self.u, "_error") as error):
            for case in ("ok", "wrong_digest", "truncated", "oversize", "redirect", "missing", "forbidden", "limited", "cancel"):
                with self.subTest(case=case):
                    server.payload = {"wrong_digest": b"x"*len(BODY), "truncated": BODY[:-1],
                                      "oversize": BODY+b"x"}.get(case, BODY)
                    server.status = {"redirect": 302, "missing": 404, "forbidden": 403, "limited": 429}.get(case, 200)
                    if case != "ok":
                        path.write_bytes(b"keep")
                    self.u.release = parse(metadata())
                    self.u._download(self.u.release)
                    if case == "cancel":
                        self.u.cancel_download()
                    self.wait_until_idle()
                    self.assertIsNone(self.u._cancel_request)
                    self.assertEqual(self.u.network.findChildren(QNetworkReply), [])
                    self.assertEqual(path.read_bytes(), BODY if case == "ok" else b"keep")
                    if case == "ok" and os.name == "nt":
                        self.assertIn(b"ZoneId=3", Path(str(path)+":Zone.Identifier").read_bytes())
                    messages = {"redirect": "重定向", "missing": "未找到安装包", "forbidden": "拒绝访问", "limited": "频繁"}
                    if case in messages:
                        self.assertIn(messages[case], self.u.status)
                    launch.assert_not_called()
                    error.assert_not_called()
                    self.assertEqual(self.u.state, {"ok": "ready", "cancel": "available"}.get(case, "failed"))
                    self.assertEqual(list(path.parent.iterdir()), [path])
                    launch.reset_mock()
                    error.reset_mock()
