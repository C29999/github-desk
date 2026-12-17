"""春之雪工具库 · P4/C5 串口上位机。接线提示依据主板正面焊接助手。"""

import codecs
from collections import deque
import re
import time
from datetime import datetime
from pathlib import Path

from PyQt5.QtCore import Qt, QTimer, QRectF, QUrl, pyqtSignal
from PyQt5.QtGui import QDesktopServices, QColor, QPainter, QFont, QPen, QTextCursor
from PyQt5.QtWidgets import (
    QApplication, QButtonGroup, QCheckBox, QComboBox, QFileDialog, QFrame, QMessageBox, QProgressBar,
    QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QSizePolicy, QVBoxLayout, QWidget,
)

from esp_capture import SerialCapture, capture_root, elapsed_text
from esp_c5_flasher import IMAGE, backup_root, checked_image
from esp_install_job import InstallJob
from esp_diagnostics import BootInfo
from esp_serial import SerialSession, ports

ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
BOARDS = {
    "P4": ("U27", "RUN", "SW1", "U15", "SW705 的 2 脚应接近 3.3 V。"),
    "C5": ("U28", "SERVICE", "U33", "U34", "SW705 的 2 脚应接近 0 V。检查 U35、U36 两颗 100 Ω 串口电阻。"),
}


def label(text="", name="espText", wrap=False):
    w = QLabel(text)
    w.setObjectName(name)
    w.setTextFormat(Qt.PlainText)
    w.setWordWrap(wrap)
    if wrap:
        w.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
    return w


def button(text, callback, kind=""):
    w = QPushButton(text)
    w.setObjectName(kind)
    w.setCursor(Qt.PointingHandCursor)
    w.clicked.connect(callback)
    return w


def row(spacing=8):
    layout = QHBoxLayout()
    layout.setSpacing(spacing)
    return layout


def card(margin=14):
    w = QFrame()
    w.setObjectName("espCard")
    layout = QVBoxLayout(w)
    layout.setContentsMargins(margin, margin, margin, margin)
    layout.setSpacing(9)
    return w, layout


class BoardMap(QWidget):
    """Simplified front-side placement. The switch drawing never implies slider position."""
    def __init__(self):
        super().__init__()
        self.target = "P4"
        self.setMinimumHeight(74)
        self.setMaximumHeight(140)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setAccessibleName("主板正面局部示意，P4 模组在左，U27 和 U28 位于下方")

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.scale(self.width()/290, self.height()/140)
        def block(x, y, w, h, fill, border="#427369", radius=5):
            p.setBrush(QColor(fill))
            p.setPen(QPen(QColor(border), 1))
            p.drawRoundedRect(QRectF(x, y, w, h), radius, radius)

        def text(x, y, w, h, msg, color="#c0dfd6", size=11, bold=False):
            rect = p.transform().mapRect(QRectF(x, y, w, h))
            p.save()
            p.resetTransform()
            font = QFont("Microsoft YaHei UI")
            font.setPixelSize(size if self.height() >= 110 else max(10, size - 2))
            font.setBold(bold)
            p.setFont(font)
            p.setPen(QColor(color))
            p.drawText(rect, Qt.AlignCenter | Qt.TextDontClip, msg)
            p.restore()

        block(1, 1, 288, 138, "#123e39", "#123e39", 9)
        block(10, 12, 68, 81, "#28534f")
        for i in range(9):
            block(74, 18+8*i, 7, 3, "#edcd87", "#edcd87", 1)
        text(10, 24, 65, 20, "U8", "#e3f6eb", 14, True)
        text(10, 54, 65, 16, "P4 + C5")
        text(8, 101, 73, 23, "正面局部")
        selected = BOARDS[self.target]
        for ref, x, y, width in (("U15", 90, 10, 64), ("SW705", 171, 20, 108),
                                 ("SW1", 90, 62, 64), ("U33", 161, 62, 55),
                                 ("U34", 224, 62, 55), ("U27", 90, 103, 64),
                                 ("U28", 179, 103, 78)):
            active = ref in selected[:4]
            block(x, y, width, 28, "#acf0cd" if active else "#28534f",
                  "#b8f6cf" if active else "#54897d")
            text(x, y, width, 28, ref, "#123d33" if active else "#c3dfd9", 13, True)
        p.end()


STYLE = """
#espRecord {background:#e6f4ef; color:#105c4d; border:1px solid #afd9cd; padding:5px 11px; font-weight:600;}
#espRecord:hover {background:#cdefe3;}
#espRecord[recording="true"] {background:#ac332c; border-color:#902b25; color:white;}
#espTimer {font-family:Consolas,monospace; font-size:16px; font-weight:bold; color:#526b6a;}
#espTimer[recording="true"] {color:#a53229;}
#espFlash {background:#b94c21; border:1px solid #a34120; color:white; font-weight:600;}
#espFlash:hover {background:#9a3717;}
#espFlash:disabled {background:#edf2f0; border-color:#dae4e1; color:#82938f;}
#espValue[mode="ready"] {color:#087557;}
#espValue[mode="normal"] {color:#ad511b;}
#espValue[mode="unstable"] {color:#b43e20;}
#espValue[mode="unknown"] {color:#607476;}
#espProgress {border:0; background:#e4eeeb; border-radius:3px;}
#espProgress::chunk {background:#16846c; border-radius:3px;}

#espCard {background:white; border:1px solid #d4e3df; border-radius:11px;}
#espTitle {font-size:24px; font-weight:700; color:#132f33;}
#espSub {font-size:12px; color:#53706b;}
#espSection {font-size:15px; font-weight:600; color:#153d39;}
#espValue {font-size:19px; font-weight:700; color:#134d45;}
#espStep {font-size:13px; color:#2d4c49;}
#espPort {font-weight:600; font-size:13px;}
#espHint {font-size:13px; padding:8px 11px; background:#e9f5f0; color:#154f48; border-radius:6px;}
#espHint[warning="true"] {background:#fff2de; color:#875412;}
#espBadge {border-radius:12px; padding:5px 12px; background:#e1eae7; color:#405d58; font-weight:600;}
#espBadge[active="true"] {background:#d4f5e7; color:#075b45;}
#espLog {background:#10272c; color:#ddf2ec; border-radius:8px; border:0;
         padding:10px; font-family:Consolas,'Microsoft YaHei UI'; font-size:13px;
         selection-background-color:#347b70; selection-color:white;}
QPushButton {padding:7px 11px; font-size:13px;}
QPushButton#small {padding:4px 9px; font-size:12px;}
QPushButton#action, QPushButton#target:checked {color:white; background:#125a50; border-color:#125a50; font-weight:600;}
QPushButton#action:hover, QPushButton#target:checked:hover {background:#0b7162;}
QPushButton#action[stop="true"] {color:#953a2c; background:#fff0eb; border-color:#edc8be;}
QPushButton:disabled, QPushButton#action:disabled {color:#8a9e98; background:#edf2f0; border-color:#dce6e1;}
QComboBox {padding:6px 8px; font-size:13px;}
QCheckBox {font-size:12px; color:#415d59;}
"""


def flag(widget, key, value):
    if widget.property(key) != value:
        widget.setProperty(key, value)
        widget.style().unpolish(widget)
        widget.style().polish(widget)


class EspPage(QWidget):
    statusChanged = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.capture = SerialCapture()
        self.record_clock = QTimer(self)
        self.record_clock.timeout.connect(self._refresh_record)
        self.session = SerialSession(self)
        self.install_job = InstallJob(self)
        self.session.toolOutput.connect(self.capture.tool_bytes)
        self.install_job.toolOutput.connect(self.capture.tool_bytes)
        self.install_job.progress.connect(self._install_progress)
        self.install_job.finished.connect(self._install_done)
        self._installing = False
        self._resume_after = False
        self._file_error = ""
        try:
            checked_image(IMAGE)
        except (ValueError, OSError) as exc:
            self._file_error = str(exc)
        self.target = "P4"
        self._known = None
        self._selected = ""
        self._started = None
        self._new_run()
        self._build()
        self.setStyleSheet(STYLE)
        self.session.received.connect(self._receive)
        self.session.stateChanged.connect(self._state)
        self.session.result.connect(self._result)
        self.clock = QTimer(self)
        self.clock.timeout.connect(self._tick)
        self.discovery = QTimer(self)
        self.discovery.timeout.connect(self.refresh)
        self._board("P4")
        self._update()

    def _build(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(21, 15, 21, 15)
        layout.setSpacing(11)
        top = row()
        top.addWidget(label("串口上位机", "espTitle"))
        top.addSpacing(7)
        self._make_recorder(top)
        top.addSpacing(6)
        self.badge = label("●   未连接", "espBadge")
        top.addWidget(self.badge)
        layout.addLayout(top)

        connection, box = card(12)
        line = row()
        self.port = QComboBox()
        self.port.setObjectName("espPort")
        self.port.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.port.setMinimumContentsLength(8)
        self.port.currentIndexChanged.connect(self._selection)
        self.baud = QComboBox()
        self.baud.addItems(["9600", "19200", "38400", "57600", "115200", "230400", "460800", "921600"])
        self.baud.setCurrentText("115200")
        self.baud.currentIndexChanged.connect(self._selection)
        self.refresh_button = button("刷新", lambda: self.refresh(True))
        self.toggle = button("开始监听", self._toggle, "action")
        self.probe_button = button("读取芯片", self.probe)
        self.probe_button.setToolTip("手动进入下载模式后尝试 ROM 握手，读取芯片和 Flash ID。不会擦写或复位。")
        self.port.setAccessibleName("串口")
        self.baud.setAccessibleName("波特率")
        line.addWidget(label("端口", "espSub"))
        line.addWidget(self.port, 1)
        line.addWidget(self.refresh_button)
        line.addSpacing(5)
        line.addWidget(label("波特率", "espSub"))
        line.addWidget(self.baud)
        line.addWidget(self.toggle)
        line.addWidget(self.probe_button)
        box.addLayout(line)
        layout.addWidget(connection)
        cards = row(10)
        self.metrics = []
        for name in ("实测芯片", "烧录模式", "Flash 容量", "接收字节"):
            frame, inner = card(11)
            inner.setSpacing(3)
            inner.addWidget(label(name, "espSub"))
            value = label("—", "espValue")
            value.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            inner.addWidget(value)
            self.metrics.append(value)
            cards.addWidget(frame, 1)
        layout.addLayout(cards)

        self.firmware, fw = card(10)
        fw.setSpacing(5)
        line = row(10)
        line.addWidget(label("C5   ·   ESP-Hosted 2.12.9", "espSection"))
        self.fw_state = label("内置已校验    /    0x0", "espSub")
        self.fw_state.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.fw_state.setToolTip(IMAGE.name + "    ·    0x0")
        line.addWidget(self.fw_state, 1)
        self.flash_button = button("烧录固件", self._confirm_install, "espFlash")
        line.addWidget(self.flash_button)
        fw.addLayout(line)
        self.progress = QProgressBar()
        self.progress.setObjectName("espProgress")
        self.progress.setRange(0, 100)
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(6)
        self.progress.hide()
        fw.addWidget(self.progress)
        layout.addWidget(self.firmware)
        content = row(12)
        terminal, column = card(12)
        bar = row(6)
        bar.addWidget(label("实时日志", "espSection"))
        self.duration = label("00:00", "espSub")
        bar.addWidget(self.duration)
        bar.addStretch()
        self.follow = QCheckBox("跟随")
        self.follow.setChecked(True)
        self.follow.toggled.connect(self._follow)
        bar.addWidget(self.follow)
        bar.addWidget(button("复制", self.copy_log, "small"))
        bar.addWidget(button("保存", self.save_log, "small"))
        self.clear_button = button("清空", self.clear, "small")
        bar.addWidget(self.clear_button)
        column.addLayout(bar)
        self.hint = label("", "espHint", True)
        column.addWidget(self.hint)
        self.log = QPlainTextEdit()
        self.log.setObjectName("espLog")
        self.log.setReadOnly(True)
        self.log.setUndoRedoEnabled(False)
        self.log.setMaximumBlockCount(4000)
        self.log.setPlaceholderText("点击「开始监听」，再按板上的复位键。")
        self.log.setMinimumHeight(100)
        self.log.setMinimumWidth(260)
        self.log.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)
        column.addWidget(self.log, 1)
        self.stats = label("", "espSub", True)
        self.stats.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        column.addWidget(self.stats)
        content.addWidget(terminal, 1)

        guide, steps = card(11)
        guide.setMinimumWidth(290)
        steps.setSpacing(6)
        guide.setMaximumWidth(340)
        guide.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Expanding)
        title = row()
        title.addWidget(label("接线与按键", "espSection"))
        title.addStretch()
        self.group = QButtonGroup(self)
        for key in BOARDS:
            b = button(key, lambda checked, k=key: self._board(k), "target")
            b.setCheckable(True)
            self.group.addButton(b)
            b.setChecked(key == self.target)
            title.addWidget(b)
        steps.addLayout(title)
        self.map = BoardMap()
        steps.addWidget(self.map, 2)
        self.board_name = label("", "espSection")
        steps.addWidget(self.board_name)
        steps.addWidget(label("1 GND → GND    2 RX → TX    3 TX → RX", "espSub"))
        steps.addWidget(label("3.3 V TTL，断电换线，主板独立供电。", "espSub"))
        self.manual = label("", "espStep", True)
        steps.addWidget(self.manual)
        self.voltage = label("", "espSub", True)
        steps.addWidget(self.voltage)
        steps.addStretch(1)
        content.addWidget(guide)
        layout.addLayout(content, 1)

    def _make_recorder(self, top):
        self.record_button = button("开始记录", self.toggle_record, "espRecord")
        self.record_button.setToolTip("本地记录原始数据和烧录事件。空闲时会开始监听，停止记录不会中断监听或烧录。")
        self.record_time = label("00:00:00.0", "espTimer")
        self.record_time.setAccessibleName("记录用时")
        self.record_summary = label("未记录", "espSub")
        self.record_summary.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.record_summary.setToolTip("记录独立计时，自动存到本机文件夹")
        self.mark_button = button("打标记", self.mark_record, "small")
        self.mark_button.setToolTip("在记录中标出按键、换线或供电操作的时刻")
        self.mark_button.setEnabled(False)
        self.folder_button = button("打开目录", self.open_record_folder, "small")
        self.folder_button.setToolTip(str(capture_root()))
        top.addWidget(self.record_button)
        top.addWidget(self.record_time)
        top.addWidget(self.record_summary, 1)
        top.addWidget(self.mark_button)
        top.addWidget(self.folder_button)

    def _refresh_record(self):
        c = self.capture
        self.record_time.setText(elapsed_text(c.elapsed_ms)[:-2])
        self.record_button.setText("停止记录" if c.active else "开始记录")
        flag(self.record_button, "recording", c.active)
        flag(self.record_time, "recording", c.active)
        self.mark_button.setEnabled(c.active)
        self.folder_button.setToolTip(str(c.folder or capture_root()))
        if c.error:
            self.record_summary.setText("保存出错，记录已停")
            self.record_summary.setToolTip(c.error)
            if self.record_clock.isActive():
                self._append("记录已停止，保存失败。" + c.error, "记录")
                self.statusChanged.emit("记录文件写入失败  ·  " + c.error)
        elif c.folder:
            state = "记录中" if c.active else "已保存"
            size = f"{c.size:,} B" if c.size < 1024 else f"{c.size/1024:.1f} KB"
            if c.size >= 1024*1024:
                size = f"{c.size/(1024*1024):.1f} MB"
            marks = f"  ·  #{c.marks}" if c.marks else ""
            self.record_summary.setText(f"{state}  ·  {c.count:,} 块  ·  {size}{marks}")
            self.record_summary.setToolTip(f"{c.folder}\n监听数据块 {c.count}，{c.size} 字节，标记 {c.marks} 次")
        if not c.active:
            self.record_clock.stop()

    def toggle_record(self):
        c = self.capture
        if c.active:
            self.session.drain()
            self._stop_record("手动停止")
            return
        self.record_clock.start(100)
        c.start(capture_root(), self._selected, self.baud.currentText(), self.target)
        self._refresh_record()
        if not c.active:
            return
        self._append(f"开始记录到 {c.folder}", "记录")
        self.statusChanged.emit("正在记录  ·  " + str(c.folder))
        c.event("STATE", f"串口 {self.session.state}  实测 {self.info.chip or '待识别'}  "
                         f"模式 {self.metrics[1].text()}  Flash {self.info.flash or '待确认'}")
        if self.installing or self.session.state == "probing":
            c.tool_start("操作进行中，开始记录后续输出。完整握手跟踪请在操作前开始记录。")
            if self.installing:
                c.event("FLASH", f"记录从烧录中途开始  {self._install_stage} {self.progress.value()}%")
        elif self.session.state == "idle" and self._selected and not self._confirmed:
            self._toggle()

    def _stop_record(self, reason):
        c = self.capture
        c.stop(reason)
        self._refresh_record()
        if not c.error:
            self._append(f"已保存 {elapsed_text(c.elapsed_ms)} 的记录到 {c.folder}", "记录")
            self.statusChanged.emit("记录已保存  ·  " + str(c.folder))

    def mark_record(self):
        if self.capture.active:
            self.capture.mark()
            self._refresh_record()
            if self.capture.active:
                self._append(f"标记 #{self.capture.marks}   +{elapsed_text(self.capture.elapsed_ms)}", "记录")

    def open_record_folder(self):
        folder = self.capture.folder or capture_root()
        try:
            folder.mkdir(parents=True, exist_ok=True)
            if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder))):
                raise OSError(str(folder))
        except OSError as exc:
            self.statusChanged.emit(f"无法打开记录目录  ·  {exc}")

    def _board(self, key):
        if self._installing:
            return
        if key != self.target:
            self.capture.event("TARGET", "切换指引到 " + key)
        self.target = self.map.target = key
        self.map.update()
        plug, switch, boot, reset, voltage = BOARDS[key]
        self.board_name.setText(f"{plug}   ·   SW705 置于 {switch}")
        self.manual.setText(f"看日志时先监听，再点按 {reset}。\n"
                            f"进入烧录模式请按住 {boot}，点按 {reset}，等 1 秒松开 {boot}，再点「读取芯片」。")
        self.voltage.setText(f"松开按键后，{voltage}")
        self._update()

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh(True)
        self.discovery.start(1800)

    def hideEvent(self, event):
        self.discovery.stop()
        super().hideEvent(event)

    def refresh(self, force=False):
        if self._installing or self.session.state != "idle":
            return
        current = ports()
        if current == self._known and not force:
            return
        previous = self._selected
        if previous and self._known is not None and self._known.get(previous) != current.get(previous):
            self._new_run()
        self._known = current
        self.port.blockSignals(True)
        self.port.clear()
        for name, desc in current.items():
            self.port.addItem(f"{name}   ·   {desc}", name)
            self.port.setItemData(self.port.count()-1, f"{name}   ·   {desc}", Qt.ToolTipRole)
        if not current:
            self.port.addItem("未发现串口", "")
        if previous in current:
            self.port.setCurrentIndex(self.port.findData(previous))
        elif len(current) > 1:
            self.port.insertItem(0, "选择串口", "")
            self.port.setCurrentIndex(0)
        self.port.blockSignals(False)
        self._selection()

    def _selection(self, *_):
        port = self.port.currentData() or ""
        if port != self._selected:
            self._new_run()
            self._selected = port
        self.capture.event("PORT", f"选择 {port or '无串口'}  {self.baud.currentText()} 8N1")
        self.port.setToolTip(self.port.currentText())
        self._buttons()
        self._update()

    def _buttons(self):
        busy = self._installing or self.session.state != "idle"
        probing = self.session.state == "probing"
        for w in (self.port, self.baud, self.refresh_button):
            w.setEnabled(not busy)
        self.toggle.setText("取消读取" if probing else ("停止监听" if busy else "开始监听"))
        self.toggle.setEnabled(not self._installing and (busy or bool(self._selected)))
        self.clear_button.setEnabled(not self._installing)
        for item in self.group.buttons():
            item.setEnabled(not self._installing)
        flag(self.toggle, "stop", busy)
        self.probe_button.setEnabled(bool(self._selected) and not probing and not self._installing)
        self.badge.setText({"idle":"●   未连接", "listening":"●   正在监听", "probing":"●   读取中"}[self.session.state])
        if self._installing:
            self.toggle.setText("串口占用中")
            self.badge.setText("●   烧录中")
        flag(self.badge, "active", busy)

    def _new_run(self):
        self.info = BootInfo()
        self._boot_times = deque(maxlen=3)
        self._confirmed = False
        self._prior_state = self.session.state
        self._install_stage = ""
        self._install_note = ""
        if hasattr(self, "progress"):
            self.progress.hide()
        self.decoder = codecs.getincrementaldecoder("utf-8")("replace")
        self.rx = 0
        self._outcome = ""
        self._warn = False
        self._started = None
        self._elapsed = 0
        self._partial = False

    def start_port(self, port):
        self.refresh(True)
        idx = self.port.findData(port)
        if idx >= 0 and port and self.session.state == "idle":
            self.port.setCurrentIndex(idx)
            self._toggle()
        elif idx < 0:
            self._message(f"找不到 {port}，请检查连接后刷新。", True)

    @property
    def installing(self):
        return self._installing or self.install_job.busy

    def _rapid_boots(self):
        times = self._boot_times
        return (self.session.state == "listening" and len(times) == times.maxlen
                and time.monotonic() - times[0] <= 1.0)

    def _ready(self):
        return (not self.installing and not self._file_error and self.target == "C5"
                and bool(self._selected) and self.session.state != "probing"
                and self.info.chip == "ESP32-C5" and self.info.mode == "下载模式"
                and self._confirmed and not self._rapid_boots())

    def _confirm_install(self):
        if not self._ready():
            return
        port = self._selected
        self.capture.event("FLASH", f"点击烧录固件  {port}  {IMAGE.name}  0x0")
        choice = QMessageBox.question(
            self, "确认烧录 ESP32-C5",
            f"{port}   /   ESP32-C5   /   ESP-Hosted 2.12.9\n"
            f"{IMAGE.name}  ·  0x0\n\n"
            f"先备份整片 Flash 到 {backup_root()}，再写入并读回校验。"
            "会覆盖原固件、分区表及相关配置。请保持供电，断开推进器动力。\n\n现在烧录吗？",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if choice != QMessageBox.Yes or not self._ready() or port != self._selected:
            self.capture.event("FLASH", "取消烧录" if choice != QMessageBox.Yes else "状态变化，未启动烧录")
            return
        self.capture.event("FLASH", "确认烧录，准备交接串口")
        self._resume_after = self.session.state == "listening"
        if self._resume_after:
            self.session.drain()
            if not self._ready():
                self.capture.event("FLASH", "检测到新串口数据，未启动烧录")
                return
            self.session.stop("暂停监听，将串口交给 C5 烧录进程。")
        self._installing = True
        self._confirmed = False
        self._install_stage = "check"
        self._install_note = "正在核对芯片与固件，请勿断电。"
        self._buttons()
        self.progress.setValue(0)
        self.progress.show()
        self._update()
        self.install_job.trace = self.capture.active
        self.capture.tool_start(f"烧录握手  {port}  115200  {IMAGE.name}  0x0")
        self.install_job.start(port)

    def _install_progress(self, stage, pct, message):
        names = {"check":"检查芯片", "backup":"备份原固件", "write":"写入固件",
                 "verify":"读回校验", "done":"校验完成"}
        self.capture.event("FLASH", f"{stage} {pct}%  {names.get(stage, stage)}  {message}")
        self._install_stage = stage
        self.progress.setValue(pct)
        self.fw_state.setText(f"{names.get(stage, stage)}    {pct}%")
        if message:
            self._append(message, "烧录")
            self._install_note = ("已保存备份，路径见日志。" if stage == "backup" and pct == 55
                                  else message)
            self._update()

    def _install_done(self, ok, message):
        self.capture.event("FLASH", ("完成  " if ok else "失败  ") + message)
        self._installing = False
        self._confirmed = False
        self.info.feed("\n")
        self.info.mode = ""
        self._append(message, "烧录")
        self._warn = not ok
        if ok:
            self._install_note = "校验通过"
            self._outcome = "校验通过。松开 U33，点按 U34 运行 C5。联调 P4 时切回 RUN。"
        else:
            self.progress.hide()
            # Only the check and backup stages precede all flash write calls.
            if self._install_stage in ("check", "backup"):
                stage = "备份" if self._install_stage == "backup" else "检查"
                self._install_note = stage + "失败，未写入"
                if self._install_stage == "check" and "invalid head of packet (0x45)" in message.lower():
                    self._install_note = "握手失败 0x45，未写入"
                self._outcome = self._install_note + "。查看日志，待启动稳定后点「读取芯片」。"
            else:
                self._install_note = "未完成，详见日志"
                self._outcome = "烧录未完成。请检查日志和备份，重新确认芯片状态。"
        self._buttons()
        self._update()
        if self._resume_after:
            self.session.start(self._selected, int(self.baud.currentText()))

    def _toggle(self):
        if self.installing:
            return
        if self.session.state != "idle":
            self.session.stop()
            return
        if self._selected:
            self._new_run()
            self.session.start(self._selected, int(self.baud.currentText()))

    def probe(self):
        if self.installing:
            return
        if self._selected and self.session.state != "probing":
            if self.session.state == "idle":
                self._new_run()
            self.capture.event("PROBE", f"点击读取芯片  {self._selected}  115200 8N1")
            self.session.trace = self.capture.active
            self.capture.tool_start(f"读取芯片  {self._selected}  115200  flash-id")
            self.session.probe(self._selected, int(self.baud.currentText()))

    def _state(self, state, message):
        self.capture.event("STATE", f"{state}  {message}")
        previous, self._prior_state = self._prior_state, state
        self._buttons()
        if state == "listening":
            # Resuming the monitor after flash-id keeps the fresh handshake.
            if self._started is None:
                self._started = time.monotonic()
            self.clock.start(500)
        elif state == "idle":
            self.clock.stop()
            self._started = None
            if "已停止" in message:
                self._outcome = ""
                self._warn = False
            # Keep a standalone probe result after its port is released.
            failed = "失败" in message or "中断" in message
            if previous != "probing" or failed:
                self._confirmed = False
            if failed:
                self._outcome, self._warn = message, True
            if not self._confirmed and self.info.mode == "下载模式":
                self.info.mode = ""
        self.log.setPlaceholderText("等待串口数据…" if state == "listening" else "点击「开始监听」，再按板上的复位键。")
        self._append(message, "系统")
        self._update()

    def _result(self, ok, output, hint):
        self._outcome, self._warn = hint, not ok
        # Commit an unfinished UART line before changing parser state. A later
        # fragment must never restore a download banner from before a failed probe.
        self.info.feed("\n")
        self._confirmed = False
        self.decoder.reset()
        self.info.mode = self.info.flash = ""
        self._install_note = ""
        self._boot_times.clear()
        self.progress.hide()
        if ok and not output:
            self._outcome, self._warn = "芯片未返回识别信息。", True
        if output:
            # Keep the raw --trace transcript in esptool.log. A multi-line
            # hexdump in the terminal would bury the actual probe result.
            if self.session.trace:
                output = "\n".join(line for line in output.splitlines()
                                   if "TRACE +" not in line and " | " not in line and line.strip())
            self._append(output.strip(), "ROM")
            # Only esptool's own identification and flash-id fields count.
            # A banner or a firmware log echoed by a failed probe is not proof.
            probe = BootInfo()
            for raw in ANSI.sub("", output).splitlines():
                line = raw.strip()
                if re.match(r"^(?:Chip (?:type\s*:|is\s)|Detected flash size\s*:)", line, re.I):
                    probe.feed(line + "\n")
            if probe.chip:
                self.info.chip = probe.chip
                self.info.revision = probe.revision
                self.info.flash = probe.flash
                if ok:
                    self.info.mode = "下载模式"
                    self._confirmed = bool(probe.flash)
                    if not probe.flash:
                        self._outcome = "ROM 已回应，未读到 Flash 容量。检查供电后再点「读取芯片」。"
                        self._warn = True
            elif ok:
                self._outcome, self._warn = "未识别芯片型号，请核对读取日志。", True
            if not ok and "wrong boot mode" in output.lower():
                self.info.mode = "非下载启动"
        self.capture.event("ROM", output.strip() or "无工具输出")
        self.capture.event("PROBE", ("成功  " if ok else "失败  ") + self._outcome)
        self._append(self._outcome, "系统")
        self._update()

    def _receive(self, data):
        if self.capture.active:
            self.capture.receive(data, self.session.port or self._selected, self.session.baud)
        self.rx += len(data)
        # After a ROM query the loader stays quiet. New UART traffic, even a
        # split or corrupted reset banner, invalidates the previous handshake.
        if self._confirmed and data.strip():
            self._confirmed = False
            self.info.mode = self.info.flash = ""
            self._outcome = ""
            self._warn = False
        text = self.decoder.decode(data)
        if text:
            before = self.info.boots
            self.info.feed(text)
            if self.info.boots > before:
                now = time.monotonic()
                for _ in range(min(self.info.boots - before, self._boot_times.maxlen)):
                    self._boot_times.append(now)
            if data.strip() and (not self._warn or self.info.mode == "下载模式"):
                self._outcome = ""
                self._warn = False
            self._append(text, "RX")
        self._update()

    def _append(self, text, kind):
        # Plain text only. Preserve partial lines without prefixing every serial fragment.
        text = ANSI.sub("", text).replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "␀")
        stamp = datetime.now().strftime("%H:%M:%S.%f")[:-3]
        lines = []
        if not self._partial and not self.log.document().isEmpty() and self.log.document().lastBlock().text():
            lines.append("\n")
        if self._partial and kind != "RX":
            lines.append("\n")
            self._partial = False
        for item in text.splitlines(keepends=True):
            if not self._partial:
                lines.append(f"{stamp}  {kind}  ")
            lines.append(item)
            self._partial = not item.endswith("\n")
        if self._partial and (kind != "RX" or self.log.document().lastBlock().length()+len(text)>4096):
            lines.append("\n")
            self._partial = False
        scrollbar = self.log.verticalScrollBar()
        position = scrollbar.value()
        cursor = QTextCursor(self.log.document())
        cursor.movePosition(QTextCursor.End)
        cursor.insertText("".join(lines))
        scrollbar.setValue(scrollbar.maximum() if self.follow.isChecked() else position)

    def _tick(self):
        if self._started is not None:
            self._elapsed = int(time.monotonic()-self._started)
        self._update()

    def _update(self):
        info = self.info
        chip = info.chip or "待识别"
        normal = info.mode in ("Flash 启动", "非下载启动")
        unstable = self._rapid_boots()
        mode, color = "待确认", "unknown"
        if self.session.state == "probing":
            mode = "检测中"
        elif self.installing:
            mode = "烧录中"
        elif unstable:
            mode, color = "反复重启", "unstable"
        elif info.mode == "下载模式":
            mode, color = ("已进入", "ready") if self._confirmed else ("待握手", "normal")
        elif normal:
            mode, color = "未进入", "normal"
        if self.capture.active and mode != self.metrics[1].text():
            self.capture.event("MODE", f"{chip}  {mode}  启动 {info.boots} 次  看门狗 {info.watchdogs} 次")
        flag(self.metrics[1], "mode", color)
        self.flash_button.setEnabled(self._ready())
        if not self.installing:
            if self._file_error:
                fw_text = "内置文件校验失败"
            elif self._install_note:
                fw_text = self._install_note
            elif self.target != "C5":
                fw_text = "仅供 C5 使用，请切换右侧指引"
            elif unstable:
                fw_text = "启动不稳定，暂不可烧录"
            elif self._ready():
                fw_text = "ROM 握手成功    ·    0x0    ·    可烧录"
            elif self._selected and info.mode == "下载模式":
                fw_text = "已收到下载提示，请点「读取芯片」"
            else:
                fw_text = "内置文件已校验    ·    等待 C5 进入烧录模式"
            self.fw_state.setText(fw_text)
            self.fw_state.setToolTip(self._file_error or f"{IMAGE.name}   /   0x0")
            self.flash_button.setToolTip(fw_text)
        for widget, value in zip(self.metrics, (chip, mode, info.flash or "—", f"{self.rx:,} B")):
            widget.setText(value)
            widget.setToolTip(value)
        if self.installing:
            return self._message(self._install_note)
        self.duration.setText(f"{self._elapsed//60:02}:{self._elapsed%60:02}")
        self.stats.setText(f"启动 {info.boots} 次    ·    看门狗 {info.watchdogs} 次    ·    "
                           f"最近复位  {info.reset or '—'}    ·    版本  {info.revision or '—'}")
        self.stats.setToolTip(self.stats.text())
        plug, switch, boot, reset, _ = BOARDS[self.target]
        if self.session.state == "probing":
            return self._message("正在读取 ROM 和 Flash ID，请保持供电。")
        if not self._selected:
            return self._message("插入 USB 转串口后选择端口。这里只会列出本机串口。")
        if self._file_error and self.target == "C5":
            return self._message("内置固件缺失或校验失败，已禁用烧录。请恢复原始 BIN。", True)
        if self._outcome and self._warn and self.session.state == "idle":
            return self._message(self._outcome, True)
        if info.chip and info.chip != "ESP32-"+self.target:
            return self._message(f"实际收到 {info.chip}，与右侧 {self.target} 指引不同。请核对串口线。", True)
        if unstable:
            hint = ("C5 反复重启，先别烧录。检查 U31 上端 3.3 V、下端 EN 是否稳定。"
                    if self.target == "C5" else "启动信息反复出现，请检查 P4 供电和 EN 复位信号。")
            return self._message(hint, True)
        if self._ready():
            return self._message("已读到 C5 和 Flash 容量。点击「烧录固件」后将再次核对目标，先备份再写入。")
        if self._outcome:
            return self._message(self._outcome, self._warn)
        if self.session.state == "idle":
            return self._message("串口已释放。上方保留最近一次的结果。" if self.rx else
                                 f"选好 {self.target} 接线后，点「开始监听」，再按 {reset} 复位。")
        if info.mode == "下载模式":
            return self._message("收到下载提示，等启动日志停止滚动后点「读取芯片」确认型号和 Flash 容量。")
        if normal and self.target == "C5":
            return self._message("未进入烧录模式。按住 U33，点按 U34，等 1 秒松开 U33。", True)
        if info.watchdogs >= 2:
            return self._message(f"已记录 {info.watchdogs} 次看门狗复位，请检查供电和固件启动日志。", True)
        if info.chip:
            return self._message(f"已收到 {chip} 的启动日志。需要读 Flash 时请先进入下载模式。")
        if self.rx:
            return self._message("已收到数据，尚无芯片标识。请核对 115200 波特率并点按复位。")
        if self._elapsed >= 6:
            return self._message(f"未收到数据。若已按键，点「读取芯片」确认。否则检查 {plug} 和 {switch} 档。", True)
        return self._message(f"已开始监听。按住 {boot}，点按 {reset}，等 1 秒松开 {boot}。已操作可点「读取芯片」。")

    def _message(self, text, warning=False):
        self.hint.setText(text)
        flag(self.hint, "warning", warning)

    def _follow(self, enabled):
        if enabled:
            bar = self.log.verticalScrollBar()
            bar.setValue(bar.maximum())

    def copy_log(self):
        if self.log.toPlainText():
            QApplication.clipboard().setText(self.log.toPlainText())
            self.statusChanged.emit("日志已复制")

    def save_log(self):
        name = datetime.now().strftime("ESP-%Y%m%d-%H%M%S.log")
        dest, _ = QFileDialog.getSaveFileName(self, "保存串口日志", name, "日志 (*.log);;文本 (*.txt)")
        if dest:
            try:
                Path(dest).write_text(self.log.toPlainText(), encoding="utf-8")
                self.statusChanged.emit("已保存到 " + dest)
            except OSError as exc:
                self.statusChanged.emit(f"日志保存失败，{exc}")

    def clear(self):
        self.capture.event("CLEAR", "清空界面日志，文件继续记录")
        self.log.clear()
        self._new_run()
        if self.session.state == "listening":
            self._started = time.monotonic()
        self._update()

    def shutdown(self):
        if self.capture.active:
            self.session.drain()
            self._stop_record("窗口关闭")
        self.record_clock.stop()
        self.clock.stop()
        self.discovery.stop()
        self.session.shutdown()
