import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QByteArray, QEvent, QObject
from PySide6.QtWidgets import QApplication
from zipmerge.core import MergeSession
from zipmerge.engine import create_archive
from zipmerge.ui.waveform import QAudioFormat, QMediaPlayer, backend_available
from PySide6.QtMultimedia import QAudioBuffer, QAudioBufferOutput
from zipmerge.ui.playback_audio import PREROLL_US, PreviewAudioOutput
from zipmerge.ui.preview_panel import PreviewPanel
from zipmerge.ui.video_preview import video_backend_available
from .test_waveform import wait_for, write_wav


class PreviewAudioOutputTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.player = QMediaPlayer()
        self.output = PreviewAudioOutput(self.player)
        fmt = QAudioFormat()
        fmt.setSampleRate(48_000)
        fmt.setChannelCount(2)
        fmt.setSampleFormat(QAudioFormat.SampleFormat.Int16)
        self.output._format = fmt
        self.tap = self.output._tap = QAudioBufferOutput(fmt, self.output)
        self.output._connect_buffers()
        self.player.setAudioBufferOutput(self.tap)
        self.sink = self.output._sink = Mock()
        self.sink.bytesFree.return_value = fmt.bytesForDuration(160_000)
        self.writer = self.sink.start.return_value
        self.writer.write.side_effect = len
        self.addCleanup(self.output.reset)

    def test_cold_output_waits_and_writes_first_samples_in_order(self):
        first = b"A" * self.output._format.bytesForDuration(PREROLL_US // 2)
        self.output._pending.append(first)
        self.output._write()
        self.sink.start.assert_not_called()
        second = b"B" * len(first)
        self.output._pending.append(second)
        self.output._write()
        self.sink.start.assert_called_once()
        self.assertEqual(bytes(self.writer.write.call_args.args[0]), first + second)

    def test_short_clip_drains_and_partial_device_writes_keep_the_tail(self):
        self.output._pending.append(b"12345678")
        self.output._ending = True
        self.sink.bytesFree.return_value = 4
        self.output._write()
        self.assertEqual(bytes(self.output._pending), b"5678")
        self.output._write()
        self.assertTrue(self.output._pending.isEmpty())
        self.assertFalse(self.output._retry.isActive())

    def test_large_first_packet_waits_for_next_packet_or_end(self):
        fmt = self.output._format
        data = b"A" * fmt.bytesForDuration(85_000)
        self.tap.audioBufferReceived.emit(QAudioBuffer(QByteArray(data), fmt))
        self.app.processEvents()
        self.sink.start.assert_not_called()
        self.tap.audioBufferReceived.emit(QAudioBuffer())
        self.app.processEvents()
        self.assertEqual(bytes(self.writer.write.call_args.args[0]), data)

    def test_seek_discards_pending_and_in_flight_pcm_but_keeps_the_tap(self):
        fmt = self.output._format
        self.output._pending.append(b"old!")
        self.output._retry.start()
        self.tap.audioBufferReceived.emit(QAudioBuffer(QByteArray(b"late"), fmt))
        self.tap.audioBufferReceived.emit(QAudioBuffer())
        self.output.seek(0)
        self.assertIs(self.player.audioBufferOutput(), self.tap)
        self.sink.reset.assert_called_once()
        self.assertFalse(self.output._retry.isActive())
        self.tap.audioBufferReceived.emit(QAudioBuffer(QByteArray(b"new!"), fmt))
        self.app.processEvents()
        self.assertEqual(bytes(self.output._pending), b"new!")
        self.assertFalse(self.output._ending)
        self.sink.start.assert_not_called()

    def test_reset_discards_queued_samples_and_releases_old_sink(self):
        self.output._pending.append(b"old file")
        self.output._ending = True
        self.output.reset()
        self.assertTrue(self.output._pending.isEmpty())
        self.assertIsNone(self.output._writer)
        self.assertFalse(self.output._ending)
        self.sink.reset.assert_called_once()

    def test_reset_retires_only_the_old_tap_before_rebinding(self):
        destroyed = []
        other = QObject()
        other.destroyed.connect(lambda: destroyed.append("other"))
        other.deleteLater()
        self.tap.destroyed.connect(lambda: destroyed.append("old"))

        self.output.reset()
        self.assertEqual(destroyed, ["old"])
        self.assertIsNone(self.player.audioBufferOutput())
        self.app.sendPostedEvents(other, QEvent.Type.DeferredDelete)
        self.assertEqual(destroyed, ["old", "other"])

    def test_failed_write_can_fall_back_during_buffer_delivery(self):
        events = []
        relay = self.output._relay
        relay.received.connect(lambda: events.append("delivered"))
        relay.destroyed.connect(lambda: events.append("destroyed"))
        self.writer.write.side_effect = lambda data: -1
        self.output._pending.append(b"tail")
        self.tap.audioBufferReceived.emit(QAudioBuffer())
        self.assertTrue(wait_for(lambda: "destroyed" in events, timeout_ms=2000))
        self.assertIsNone(self.player.audioBufferOutput())
        self.assertIs(self.player.audioOutput(), self.output)
        self.assertEqual(events, ["delivered", "destroyed"])


@unittest.skipUnless(backend_available() and os.environ.get("QT_MEDIA_BACKEND", "ffmpeg") == "ffmpeg",
                     "需要 Qt FFmpeg 后端")
class CachedPlaybackTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="zipmerge-replay-")))
        self.src = self.root / "素材"
        self.src.mkdir()

    def test_switch_back_to_cached_wav_writes_pcm(self):
        write_wav(self.src / "甲.wav", rate=48000, channels=2, bits=24)
        write_wav(self.src / "乙.wav", freq=880)
        self._check_playback("wav")

    @unittest.skipUnless(shutil.which("ffmpeg") and video_backend_available(), "需要 ffmpeg 和视频后端")
    def test_switch_back_to_cached_video_writes_pcm(self):
        for name, freq in (("甲", 440), ("乙", 880)):
            subprocess.run([
                shutil.which("ffmpeg"), "-loglevel", "error",
                "-f", "lavfi", "-i", "color=size=160x90:rate=25",
                "-f", "lavfi", "-i", f"sine=frequency={freq}:sample_rate=48000",
                "-t", "0.3", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
                str(self.src / f"{name}.mp4"),
            ], check=True)
        self._check_playback("mp4")

    def _check_playback(self, extension):
        archive = self.root / "重播测试.zip"
        create_archive(archive, "zip", self.src)
        session = MergeSession(name="重播", temp_root=self.root / "sessions")
        self.addCleanup(session.close)
        nodes = {n.name: n for n in session.import_archive(archive).iter_files()}

        # Keep the real Qt player, buffer output and queued callbacks even on CI without speakers.
        fmt = QAudioFormat()
        fmt.setSampleRate(48_000)
        fmt.setChannelCount(2)
        fmt.setSampleFormat(QAudioFormat.SampleFormat.Int16)
        devices = self.enterContext(patch("zipmerge.ui.playback_audio.QMediaDevices"))
        device = devices.return_value.defaultAudioOutput.return_value
        device.isNull.return_value = False
        device.preferredFormat.return_value = fmt
        sink = self.enterContext(patch("zipmerge.ui.playback_audio.QAudioSink")).return_value
        sink.bytesFree.return_value = fmt.bytesForDuration(160_000)
        write = sink.start.return_value.write
        write.side_effect = len

        panel = PreviewPanel(session)
        self.addCleanup(panel.deleteLater)
        self.addCleanup(panel.shutdown)
        preview = panel._audio if extension == "wav" else panel._video
        player = preview._player

        def play_and_check(label):
            write.reset_mock()
            panel.toggle_playback()
            self.assertTrue(wait_for(
                lambda: player.mediaStatus() == QMediaPlayer.MediaStatus.EndOfMedia,
                timeout_ms=5000,
            ), (label, player.mediaStatus(), player.errorString()))
            pcm = b"".join(bytes(call.args[0]) for call in write.call_args_list)
            self.assertGreaterEqual(len(pcm), fmt.bytesForDuration(250_000), label)
            self.assertTrue(any(pcm), label)

        first, second = nodes[f"甲.{extension}"], nodes[f"乙.{extension}"]
        for node in (first, second):
            panel.show_node(node)
            play_and_check(node.name)

        panel.show_node(first)
        self.assertFalse(panel._extract_jobs)
        self.assertIsNotNone(preview.source)
        self.assertEqual(preview.source, panel._cache.cached_path(first))
        play_and_check("切回缓存的甲")
        play_and_check("原地重播甲")
