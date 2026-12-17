"""Offline checks only. No physical serial access and no real firmware writes."""
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch, MagicMock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt5.QtWidgets import QApplication, QMessageBox
from PyQt5.QtTest import QTest

from esp_page import EspPage
from esp_c5_flasher import EspRom, IMAGE, checked_image

APP = QApplication.instance() or QApplication([])


class C5UiTests(unittest.TestCase):
    def setUp(self):
        self.ports = patch("esp_page.ports", return_value={"COM20": "Mock port"})
        self.ports.start()
        self.addCleanup(self.ports.stop)
        self.page = EspPage()
        self.addCleanup(self.page.shutdown)
        self.page.refresh()
        self.page.group.buttons()[1].click()

    def enter(self):
        self.page.session._state("listening", "mock")
        self.page.session.received.emit(b"ESP-ROM:esp32c5-eco3-20250704\r\nwaiting for download\r\n")

    def handshake(self):
        self.page._result(True, "Chip type: ESP32-C5 (revision v1.0)\nDetected flash size: 4MB\n", "ok")

    def test_boot_status_and_no_passive_writes(self):
        p = self.page
        with patch.object(p.install_job, "start") as launch:
            self.assertEqual(p.metrics[1].text(), "待确认")
            p.session._state("listening","mock")
            p.session.received.emit(b"ESP-ROM:esp32c5-eco3-20250704\r\nrst:0x7 (TG0_WDT_HPSYS),boot:0x38 (SPI_FAST_FLASH_BOOT)\r\n")
            self.assertEqual(p.metrics[1].text(), "未进入")
            self.assertFalse(p.flash_button.isEnabled())
            self.enter()
            self.assertFalse(p.flash_button.isEnabled())
            self.assertEqual(p.metrics[1].text(), "待握手")
            self.handshake()
            self.assertTrue(p.flash_button.isEnabled())
            self.assertEqual(p.metrics[1].text(), "已进入")
            p.session.received.emit(b"ESP-ROM:esp32p4-eco7-20260109\r\nwaiting for download\r\n")
            self.assertFalse(p.flash_button.isEnabled())
            self.enter()
            self.handshake()
            p.group.buttons()[0].click()
            self.assertFalse(p.flash_button.isEnabled())
            p.group.buttons()[1].click()
            p._result(False,"Chip type: ESP32-C5 (revision v1.0)\n","test failure")
            self.assertFalse(p.flash_button.isEnabled())
            self.assertEqual(p.metrics[1].text(), "待确认")
            launch.assert_not_called()

    def test_failed_probe_cannot_reuse_previous_partial_banner(self):
        p = self.page
        self.enter()
        p.session.received.emit(b"unfinished")
        p._result(False, "", "no reply")
        p.session.received.emit(b" text\r\n")
        self.assertEqual(p.metrics[1].text(), "待确认")
        self.assertFalse(p.flash_button.isEnabled())
        p._result(False, "Chip type: ESP32-C5\nwaiting for download\n", "failed")
        self.assertFalse(p.flash_button.isEnabled())
        self.assertEqual(p.metrics[1].text(), "待确认")

    def test_probe_does_not_follow_port_or_adapter(self):
        p = self.page
        p._result(True, "Chip type: ESP32-C5 (revision v1.0)\nDetected flash size: 4MB\n", "ok")
        self.assertTrue(p.flash_button.isEnabled())
        with patch("esp_page.ports", return_value={"COM20":"Replacement adapter"}):
            p.refresh()
        self.assertFalse(p.flash_button.isEnabled())
        self.assertEqual(p.metrics[1].text(), "待确认")
        p._result(True, "Chip type: ESP32-C5 (revision v1.0)\n", "ok")
        self.assertFalse(p.flash_button.isEnabled())
        self.handshake()
        self.assertTrue(p.flash_button.isEnabled())
        with patch("esp_page.ports", return_value={"COM22":"Mock port"}):
            p.refresh()
        self.assertFalse(p.flash_button.isEnabled())
        self.assertEqual(p.metrics[1].text(), "待确认")

    def test_reset_loop_and_recovery(self):
        p = self.page
        self.enter()
        self.handshake()
        p.session._state("listening", "resumed")
        self.assertTrue(p.flash_button.isEnabled())
        with patch("esp_page.time.monotonic", return_value=42.0):
            p.session.received.emit(b"rst:0x1")
            self.assertFalse(p.flash_button.isEnabled())
            self.assertEqual(p.metrics[2].text(), "—")
            for part in (b"ESP-ROM:esp32c5-eco3-20250704\n",
                         b"rst:0x1 (POWERON),boot:0x28 (DOWNLOAD(UART0/UESP-ROM:esp32c5-eco3-20250704\n",
                         b"Build:Jul  4ESP-ROM:esp32c5-eco3-20250704\n"):
                p.session.received.emit(part)
                self.assertFalse(p.flash_button.isEnabled())
            self.assertEqual(p.metrics[1].text(), "反复重启")
            self.assertIn("U31", p.hint.text())
        with patch("esp_page.time.monotonic", return_value=44.0):
            p._tick()
            self.assertEqual(p.metrics[1].text(), "待确认")
            p.session.received.emit(b"waiting for download\r\n")
            self.assertEqual(p.metrics[1].text(), "待握手")
            self.assertFalse(p.flash_button.isEnabled())
            self.handshake()
            self.assertTrue(p.flash_button.isEnabled())
            p.session.stop()
            self.assertFalse(p.flash_button.isEnabled())

    def test_probe_needs_esptool_fields_and_survives_normal_release(self):
        p = self.page
        for output in ("", "ESP-ROM:esp32c5-eco3-20250704\nSPI Flash Size: 4MB\n",
                       "Chip type: ESP32-C5\nI (1) boot: SPI Flash Size: 4MB\n"):
            p._result(True, output, "ok")
            self.assertFalse(p.flash_button.isEnabled())
        p.session._state("probing", "probe")
        self.handshake()
        p.session._state("idle", "probe finished")
        self.assertTrue(p.flash_button.isEnabled())
        p._result(False, "Invalid head of packet (0x45)", "handshake failed")
        self.assertFalse(p.flash_button.isEnabled())

    def test_restart_during_confirmation_prevents_launch(self):
        p = self.page
        self.enter()
        self.handshake()
        def restart(*_):
            p.session.received.emit(b"\xef\xbf\xbdESP-RO")
            return QMessageBox.Yes
        with patch.object(p.install_job, "start") as launch, \
                patch("esp_page.QMessageBox.question", side_effect=restart):
            p.flash_button.click()
            launch.assert_not_called()
            self.assertFalse(p.flash_button.isEnabled())

    def test_check_failure_does_not_claim_writes_or_lose_error(self):
        p = self.page
        p._installing = True
        p._install_progress("check", 1, "check")
        p._install_done(False, "Invalid head of packet (0x45)")
        p.session._state("listening", "resumed")
        p.session.received.emit(b"BESP-ROM:esp32c5-eco3-20250704\n" * 6)
        self.assertIn("0x45", p.fw_state.text())
        self.assertIn("未写入", p.fw_state.text())
        self.assertFalse(p.flash_button.isEnabled())
        p._install_progress("write", 57, "write")
        p._install_done(False, "Invalid head of packet (0x45)")
        self.assertNotIn("未写入", p.fw_state.text())

    def test_confirmation_and_completion(self):
        self.enter()
        self.handshake()
        p = self.page
        with patch.object(p.install_job,"start") as launch, \
                patch("esp_page.QMessageBox.question", return_value=QMessageBox.No) as question, \
                patch.object(p.session,"start") as resume:
            p.flash_button.click()
            launch.assert_not_called()
            self.assertEqual(p.session.state,"listening")
            question.return_value = QMessageBox.Yes
            p.flash_button.click()
            launch.assert_called_once_with("COM20")
            self.assertTrue(p.installing)
            self.assertFalse(p.toggle.isEnabled())
            self.assertFalse(p.flash_button.isEnabled())
            p.install_job.progress.emit("verify",93,"")
            self.assertEqual(p.progress.value(),93)
            p.install_job.finished.emit(True,"模拟通过")
            resume.assert_called_once_with("COM20",115200)
            self.assertFalse(p.installing)
            self.assertFalse(p.flash_button.isEnabled())

    def test_no_success_without_done(self):
        p = self.page
        with tempfile.TemporaryDirectory() as d:
            fake = Path(d)/"esp_c5_flasher.py"
            fake.write_text("print('SPRING_C5 [\"backup\",33,\"test\"]')\n")
            with patch("esp_install_job.__file__",str(Path(d)/"esp_install_job.py")), \
                    patch("esp_install_job.tool_python",return_value=sys.executable):
                self.assertEqual(p.install_job.busy, False)
                p._resume_after = False
                p.install_job.start("COM20")
                self.wait_end()
                self.assertIn("备份失败，未写入",p.fw_state.text())
                fake.write_text("print('SPRING_C5 [\"done\",100,\"ok\"]')\n")
                p.install_job.start("COM20")
                self.wait_end()
                self.assertEqual(p.progress.value(),100)
                self.assertIn("校验通过", p.fw_state.text())

    def wait_end(self):
        end = time.monotonic() + 4
        while self.page.install_job.busy and time.monotonic() < end:
            QTest.qWait(25)
        self.assertFalse(self.page.install_job.busy)

    def test_esptool_adapter(self):
        esp, tool = MagicMock(), MagicMock()
        esp.CHIP_NAME = "ESP32-P4"
        with self.assertRaises(ValueError):
            EspRom(esp, tool, lambda *_: None)
        tool.run_stub.assert_not_called()
        esp.CHIP_NAME = "ESP32-C5"
        esp.secure_download_mode = False
        esp.get_chip_revision.return_value = 103
        esp.get_secure_boot_enabled.return_value = 0
        esp.get_flash_encryption_enabled.return_value = False
        esp.read_mac.return_value = tuple(range(6))
        tool.detect_flash_size.return_value = "4MB"
        tool.run_stub.return_value = esp
        esp.IS_STUB = True
        r = EspRom(esp, tool, lambda *_: None)
        data = checked_image(IMAGE)
        r.write(0, data)
        tool.write_flash.assert_called_once_with(esp, [(0,data)], flash_size="keep",
                                                erase_all=False, force=False, compress=True, no_progress=True)
        self.assertEqual(esp.WRITE_FLASH_ATTEMPTS,1)
        esp.read_mac.return_value = tuple(range(1,7))
        with self.assertRaises(RuntimeError):
            r.write(0,data)
        self.assertEqual(tool.write_flash.call_count,1)
