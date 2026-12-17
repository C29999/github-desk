"""Exercise recording through Qt signals without serial hardware or subprocesses."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication

from esp_page import EspPage

APP = QApplication.instance() or QApplication([])


class EspCaptureUiTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch("esp_page.ports", return_value={"COM20": "Mock UART"}))
        self.enterContext(patch("esp_page.capture_root", return_value=self.root))
        self.enterContext(patch("esp_page.SerialSession._open", autospec=True,
                                side_effect=lambda session: session._state("listening", "mock")))
        for target in ("esp_serial.QProcess", "esp_install_job.QProcess", "esp_page.InstallJob.start"):
            mock = self.enterContext(patch(target))
            self.addCleanup(mock.assert_not_called)
        self.page = EspPage()
        self.addCleanup(self.page.shutdown)
        self.page.refresh()

    def start_recording(self):
        previous = set(self.root.iterdir())
        self.page.record_button.click()
        self.assertTrue(self.page.capture.active)
        folder, = set(self.root.iterdir()) - previous
        self.assertTrue(folder.is_dir())
        return folder

    def test_clear_and_stop_listening_keep_timer_and_marks_active(self):
        p = self.page
        p.toggle.click()
        self.assertEqual(p.session.state, "listening")
        folder = self.start_recording()
        data = b"before-clear\xff\x00\r\n"
        p.session.received.emit(data)
        p.clear_button.click()
        self.assertNotIn("before-clear", p.log.toPlainText())
        self.assertTrue(p.capture.active)
        p.toggle.click()
        self.assertEqual(p.session.state, "idle")
        self.assertTrue(p.capture.active)

        before = p.record_time.text()
        for _ in range(50):
            QTest.qWait(20)
            if p.record_time.text() != before:
                break
        self.assertRegex(p.record_time.text(), r"\d{2}:\d{2}:\d{2}\.\d")
        self.assertGreater(p.record_time.text(), before)
        self.assertTrue(p.mark_button.isEnabled())
        p.mark_button.click()
        p.record_button.click()
        self.assertFalse(p.capture.active)
        self.assertFalse(p.mark_button.isEnabled())
        self.assertIn("[MARK]", (folder / "timeline.log").read_text(encoding="utf-8"))
        lines = (folder / "packets.jsonl").read_text(encoding="utf-8").splitlines()
        packets = [json.loads(line) for line in lines]
        self.assertEqual([row["hex"] for row in packets if row["direction"] == "RX"], [data.hex()])

    def test_flash_progress_and_failure_are_recorded(self):
        p = self.page
        p.group.buttons()[1].click()
        folder = self.start_recording()
        p._installing = True
        p.install_job.progress.emit("check", 1, "check")
        error = "Invalid head of packet (0x45)"
        p.install_job.finished.emit(False, error)
        self.assertTrue(p.capture.active)
        p.record_button.click()
        log = (folder / "timeline.log").read_text(encoding="utf-8")
        self.assertRegex(log, r"\[FLASH\](?=.*check).*1%")
        self.assertIn(error, log)

    def test_shutdown_flushes_new_recording_without_overwriting_previous_one(self):
        p = self.page
        p.toggle.click()
        first = self.start_recording()
        p.session.received.emit(b"first-run\n")
        p.record_button.click()
        self.assertFalse(p.capture.active)
        saved = (first / "timeline.log").read_bytes()
        self.assertIn(b"first-run", saved)

        second = self.start_recording()
        p.session.received.emit(b"second-run")
        p.shutdown()
        self.assertFalse(p.capture.active)
        self.assertEqual((first / "timeline.log").read_bytes(), saved)
        self.assertIn(b"second-run", (second / "timeline.log").read_bytes())
        self.assertIn(b"second-run".hex(), (second / "packets.jsonl").read_text(encoding="utf-8"))
