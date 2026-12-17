"""Exercise serial workflow with local pipes and synthetic log data, no real device."""
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt5.QtWidgets import QApplication
from PyQt5.QtTest import QTest
from PyQt5.QtSerialPort import QSerialPort

from esp_page import EspPage
from esp_serial import probe_args, probe_hint

APP = QApplication.instance() or QApplication([])


class EspPageTest(unittest.TestCase):
    def setUp(self):
        self.devices = {"COM9": "USB-UART"}
        ports = patch("esp_page.ports", side_effect=lambda: self.devices.copy())
        ports.start()
        self.addCleanup(ports.stop)
        self.view = EspPage()
        self.addCleanup(self.view.shutdown)
        self.view.refresh()
        self.session = self.view.session

    def wait_job(self):
        start = time.monotonic()
        while self.session.job is not None and time.monotonic() - start < 4:
            QTest.qWait(20)
        self.assertIsNone(self.session.job)

    def test_port_is_not_a_chip(self):
        page = self.view
        self.assertFalse(self.session.uart.isOpen())
        self.assertEqual(page.metrics[0].text(), "待识别")
        self.devices["COM11"] = "ESP32-C5"
        page.refresh()
        self.assertEqual(page.port.currentData(), "COM9")
        page.port.setCurrentIndex(page.port.findData("COM11"))
        self.assertEqual(page.info.chip, "")
        self.devices.clear()
        page.refresh()
        self.assertFalse(page.toggle.isEnabled())
        self.assertFalse(page.probe_button.isEnabled())
        self.devices.update(COM3="port1", COM6="port2")
        page.refresh()
        self.assertFalse(page.toggle.isEnabled())

    def test_serial_fragments_and_target(self):
        page = self.view
        self.session._state("listening", "test")
        self.session.received.emit(b"ESP-ROM:esp32")
        self.session.received.emit(b"p4-eco7-20260109\r\n")
        page.group.buttons()[1].click()
        self.assertIn("不同", page.hint.text())
        self.assertEqual(page.info.chip, "ESP32-P4")
        self.assertEqual(page.rx, len(b"ESP-ROM:esp32p4-eco7-20260109\r\n"))
        self.assertIn("ESP-ROM:esp32p4-eco7", page.log.toPlainText())
        self.session._error(QSerialPort.ResourceError)
        self.assertEqual(self.session.state, "idle")
        self.assertIn("中断", page.hint.text())
        page.clear()
        self.assertEqual(page.rx, 0)
        self.assertEqual(page.log.toPlainText(), "")
        self.assertEqual(page.info.chip, "")

    def test_only_read_only_commands(self):
        args = probe_args("COM9")
        self.assertEqual(args[-1], "flash-id")
        self.assertEqual(args[args.index("--before")+1], "no-reset")
        self.assertEqual(args[args.index("--after")+1], "no-reset")
        self.assertIn("--no-stub", args)
        self.assertEqual(args[args.index("--port")+1], "COM9")
        self.assertIn("回包", probe_hint("No serial data received."))
        self.assertIn("下载模式", probe_hint("Wrong boot mode detected"))
        self.assertIn("串口", probe_hint("Permission denied"))

    def test_failure_to_start(self):
        with patch("esp_serial.tool_python", return_value=""):
            self.view.probe()
        self.assertIn("esptool", self.view.hint.text())
        self.assertEqual(self.session.state, "idle")
        with patch("esp_serial.tool_python", return_value="Z:/nonexistent/no-esptool.exe"):
            self.view.probe()
            self.wait_job()
        self.assertIn("无法启动", self.view.hint.text())

    def test_async_probe_restores_listener(self):
        result = "Chip type: ESP32-P4 (revision v1.0)\nDetected flash size: 16MB\n"
        with patch("esp_serial.tool_python", return_value=sys.executable), \
                patch("esp_serial.probe_args", return_value=["-c", f"print({result!r})"]), \
                patch.object(self.session, "_open", side_effect=lambda: self.session._state("listening","open")), \
                patch.object(self.session.uart, "close") as close:
            self.view._toggle()
            self.assertEqual(self.session.state,"listening")
            self.view.probe()
            self.assertFalse(self.view.probe_button.isEnabled())
            self.assertEqual(self.session.state,"probing")
            self.wait_job()
            close.assert_called_once()
            self.assertEqual(self.session.state,"listening")
            self.assertEqual(self.view.info.chip,"ESP32-P4")
            self.assertEqual(self.view.info.flash,"16 MB")
            self.assertEqual(self.view.rx,0)
            self.assertIn("成功", self.view.hint.text())

    def test_timeout_and_cancel(self):
        with patch("esp_serial.tool_python", return_value=sys.executable), \
                patch("esp_serial.probe_args", return_value=["-c", "import time; time.sleep(10)"]):
            self.session.TIMEOUT_MS = 150
            self.view.probe()
            self.wait_job()
            self.assertIn("超时", self.view.hint.text())
            self.assertEqual(self.session.state,"idle")
            self.session.TIMEOUT_MS = 4000
            self.view.probe()
            QTest.qWait(50)
            self.view.toggle.click()
            self.wait_job()
            self.assertEqual(self.session.state,"idle")
            self.assertTrue(self.view.toggle.isEnabled())
            self.assertFalse(self.session.uart.isOpen())

    def test_export_and_bounded_history(self):
        text = "测试数据\n".encode()
        self.session.received.emit(text[:2])
        self.session.received.emit(text[2:])
        self.assertIn("测试数据",self.view.log.toPlainText())
        self.session.received.emit(b"hello\n"*4100)
        self.assertLessEqual(self.view.log.blockCount(), 4000)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/"串口.log"
            with patch("esp_page.QFileDialog.getSaveFileName", return_value=(str(path),"")):
                self.view.save_log()
            self.assertEqual(path.read_text(encoding="utf8"), self.view.log.toPlainText())
