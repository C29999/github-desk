"""Render local test fixtures only. No access to a serial port or online accounts."""
import os
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app
from PyQt5.QtCore import Qt
from PyQt5.QtGui import QFontDatabase
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication

QApplication.setAttribute(Qt.AA_EnableHighDpiScaling)
a = QApplication([])
a.setStyle("Fusion")
if os.name == "nt":
    for face in ("msyh.ttc", "msyhbd.ttc", "seguisb.ttf", "consola.ttf"):
        QFontDatabase.addApplicationFont(str(Path(os.environ["WINDIR"]) / "Fonts" / face))
with tempfile.TemporaryDirectory() as logs, patch("esp_page.capture_root", return_value=Path(logs)), \
        patch.object(app, "BossDeliveryPage", None), patch.object(app, "ChaoxingPage", None), \
        patch("esp_page.ports", return_value={"COM21": "Prolific USB-to-Serial Comm Port"}):
    window = app.MainWindow()
    window._last_scan = time.time()
    window.timer.stop()
    window.show()
    window.nav_buttons["esp"].click()
    esp = window.esp_page
    assert esp is window.stack.currentWidget()
    assert esp._selected == "COM21"
    assert not esp.session.uart.isOpen()
    window.resize(1280, 780)
    QTest.qWait(130)
    print("Desktop",window.size(),esp.size(),esp.log.size(),esp.map.size())
    window.grab().save("ui-esp-start.png")
    esp.session._state("listening","测试数据 · 串口日志回放")
    for chunk in (b"ESP-ROM:esp32p4-eco7-20260109\r\n", b"rst:0x7 (HP_SYS_HP_W",
                  b"DT_RESET),boot:0xb (SPI_FAST_FLASH_BOOT)\r\n" ,
                  b"ESP-ROM:esp32p4-eco7-20260109\r\nrst:0x10 (CHIP_LP_WDT_RESET),boot:0xb (SPI_FAST_FLASH_BOOT)\r\n"):
        esp.session.received.emit(chunk)
    assert esp.info.watchdogs==2 and esp.metrics[0].text()=="ESP32-P4"
    window.resize(1024,660)
    QTest.qWait(100)
    print("Compact",window.size(),esp.size(),esp.log.size(),esp.map.size())
    assert esp.board_name.y() > esp.map.geometry().bottom()
    window.grab().save("ui-esp-small.png")
    esp.group.buttons()[1].click()
    assert esp.target == "C5" and "不同" in esp.hint.text()
    esp.clear()
    esp.record_button.click()
    assert esp.capture.active
    esp.mark_button.click()
    esp.session.received.emit(b"rst:0x1 (POWERON),boot:0x28 (DOWNLOAD(UART0/UESP-ROM:esp32c5-eco3-20250704\r\n"
                              + b"Build:Jul  4ESP-ROM:esp32c5-eco3-20250704\r\n"*5)
    assert not esp.flash_button.isEnabled() and esp.metrics[1].text() == "反复重启"
    QTest.qWait(50)
    window.grab().save("ui-esp-restarts.png")
    esp.clear()
    esp.session.received.emit(b"ESP-ROM:esp32c5-20240126\r\nwaiting for download\r\n")
    assert not esp.flash_button.isEnabled() and esp.metrics[1].text() == "待握手"
    esp.session.result.emit(True,"Chip type: ESP32-C5 (revision v1.0)\nDetected flash size: 4MB\n","模拟读取成功")
    assert esp.info.flash=="4 MB" and esp.info.mode=="下载模式"
    assert esp.flash_button.isEnabled()
    assert esp.metrics[1].text()=="已进入"
    esp._installing=True
    esp._buttons()
    esp.progress.show()
    esp._install_progress("backup",23,"模拟备份，不访问设备")
    window.close()
    QTest.qWait(100)
    assert window.isVisible()
    assert esp.progress.isVisible() and esp.progress.value() == 23
    assert esp.capture.active and esp.capture.marks == 1 and esp.capture.count == 2
    assert esp.folder_button.geometry().left() > esp.mark_button.geometry().right()
    assert esp.record_time.text() != "00:00:00.0"
    assert esp.board_name.y() > esp.map.geometry().bottom()
    assert esp.voltage.geometry().bottom() < esp.voltage.parentWidget().height()
    window.grab().save("ui-esp-compact-c5.png")
    esp.record_button.click()
    assert not esp.capture.active and esp._installing
    assert "[FLASH] backup 23%" in (esp.capture.folder / "timeline.log").read_text(encoding="utf8")
    esp._installing=False
    esp.progress.hide()
    esp._install_note=""
    esp._buttons()
    esp._update()
    window.resize(1450,880)
    QTest.qWait(150)
    window.grab().save("ui-esp-c5.png")
    window.nav_buttons["monitor"].click()
    assert esp.session.state=="listening"
    window.nav_buttons["esp"].click()
    esp.toggle.click()
    assert esp.session.state=="idle"
    window.close()
    a.processEvents()
    print("GUI smoke OK")
