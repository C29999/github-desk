"""学习通的专用设置与多轮学习对话。"""
from __future__ import annotations

from html import escape

from PyQt5.QtCore import Qt, QUrl, pyqtSignal
from PyQt5.QtGui import QKeySequence, QTextCursor
from PyQt5.QtWidgets import (
    QApplication, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QLabel,
    QLineEdit, QPlainTextEdit, QPushButton, QShortcut, QSizePolicy, QTextBrowser,
    QVBoxLayout, QWidget,
)


STUDY_PROMPT = """你是我的中文学习助手，帮助我完成课程作业、解答考试题和整理复习资料。
解题时先给结论，再讲关键步骤和依据，选择题说明选项差异，计算题列出公式、代入和单位。
总结资料时按知识点归类，提炼重要定义、公式及适用条件，列出典型题型、易错点和自测题。
区分材料原文与补充说明。缺图、缺题干或条件不足时指出缺失信息，不要猜测。"""
SUMMARY_REQUEST = "请把下面的资料整理成一份考前复习提纲，附上重点、易错点和带答案的自测题。"
MAX_MATERIAL = 24000


def valid_url(value):
    url = QUrl(value)
    return url.isValid() and bool(url.host()) and url.scheme() in ("http", "https") and not url.userInfo()


class StudySettingsDialog(QDialog):
    def __init__(self, config, prompt, parent):
        super().__init__(parent)
        self.setWindowTitle("学习助手设置")
        self.resize(560, 460)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(10)
        layout.addWidget(QLabel("模型连接 · 与 BOSS 投递共用，修改后两边生效"))
        form = QFormLayout()
        self.url = QLineEdit(config.api_url)
        self.model = QLineEdit(config.model)
        self.key = QLineEdit()
        self.key.setEchoMode(QLineEdit.Password)
        self.key.setPlaceholderText("已保存，留空保持原值" if config.api_key else "输入 API Key")
        form.addRow("API 地址", self.url)
        form.addRow("模型", self.model)
        form.addRow("API Key", self.key)
        layout.addLayout(form)
        layout.addWidget(QLabel("学习提示词 · 仅用于学习通答题和对话"))
        self.prompt = QPlainTextEdit(prompt)
        layout.addWidget(self.prompt, 1)
        self.error = QLabel()
        self.error.setWordWrap(True)
        self.error.setStyleSheet("color: #a63a4a")
        self.error.hide()
        layout.addWidget(self.error)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Save).setText("保存")
        buttons.button(QDialogButtonBox.Cancel).setText("取消")
        restore = buttons.addButton("恢复学习提示词", QDialogButtonBox.ResetRole)
        restore.clicked.connect(lambda: self.prompt.setPlainText(STUDY_PROMPT))
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.original_url = config.api_url
        self.has_key = bool(config.api_key)

    def accept(self):
        url = self.url.text().strip()
        if not valid_url(url) or not self.model.text().strip():
            self.error.setText("请填写完整的 HTTP(S) 接口地址和模型名称。")
        elif self.has_key and QUrl(url).authority() != QUrl(self.original_url).authority() and not self.key.text().strip():
            self.error.setText("服务地址已更换，请为新服务填写 API Key。")
        else:
            return super().accept()
        self.error.show()


class StudyChat(QWidget):
    sendRequested = pyqtSignal(str)
    stopRequested = pyqtSignal()
    materialRequested = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.history = []
        self.pending = ""
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(8)

        def line():
            layout = QHBoxLayout()
            layout.setSpacing(6)
            root.addLayout(layout)
            return layout

        def button(layout, text, slot, primary=False):
            widget = QPushButton(text)
            widget.setCursor(Qt.PointingHandCursor)
            widget.setObjectName("cxPrimary" if primary else "cxTool")
            widget.clicked.connect(slot)
            layout.addWidget(widget)
            return widget

        header = line()
        self.destination = QLabel()
        self.destination.setObjectName("cxHint")
        self.destination.setTextFormat(Qt.PlainText)
        self.destination.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        header.addWidget(self.destination, 1)
        self.clear_button = button(header, "新对话", self.clear)
        self.transcript = QTextBrowser()
        self.transcript.setObjectName("cxTranscript")
        self.transcript.setMinimumHeight(80)
        self.transcript.setOpenLinks(False)
        self.transcript.setPlaceholderText(
            "可以直接提问，也可以引用左侧网页里的文字。复习前，试试让助手把章节内容整理成提纲和自测题。")
        root.addWidget(self.transcript, 1)
        self.status = QLabel()
        self.status.setObjectName("cxHint")
        self.status.setWordWrap(True)
        root.addWidget(self.status)
        tools = line()
        self.current = button(tools, "引用本题", lambda: self.materialRequested.emit("question"))
        self.selection = button(tools, "引用选文", lambda: self.materialRequested.emit("selection"))
        self.summary = button(tools, "复习总结", lambda: self.materialRequested.emit("summary"))
        self.summary.setToolTip("整理输入框中的资料，或引用网页选文、本页题目、课程正文。发送前可编辑。")
        self.editor = QPlainTextEdit()
        self.editor.setPlaceholderText("提问或粘贴资料，Ctrl + Enter 发送")
        self.editor.setFixedHeight(94)
        root.addWidget(self.editor)
        footer = line()
        self.copy = button(footer, "复制回复", self.copy_reply)
        footer.addStretch(1)
        self.stop = button(footer, "停止", lambda: self.stopRequested.emit())
        self.send = button(footer, "发送", self.request, True)
        shortcut = QShortcut(QKeySequence("Ctrl+Return"), self.editor)
        shortcut.setContext(Qt.WidgetShortcut)
        shortcut.activated.connect(self.request)
        self.clear()

    def request(self):
        text = self.editor.toPlainText().strip()
        if not self.send.isEnabled():
            return
        if not text:
            self.status.setText("请先输入问题或粘贴学习资料。")
        elif len(text) > MAX_MATERIAL:
            self.status.setText(f"本次共 {len(text)} 字，请分段发送，每次最多 {MAX_MATERIAL} 字。")
        else:
            self.sendRequested.emit(text)

    def prepare(self, material, summary=False):
        if not material:
            self.status.setText("没有可引用的文字。请在网页选中文字，或直接粘贴资料。")
            return
        if summary:
            self.editor.setPlainText(SUMMARY_REQUEST + "\n\n" + material)
        else:
            self.editor.appendPlainText(material)
        self.editor.setFocus()
        self.status.setText("资料已放入输入框，核对后点击发送。")

    def clear(self):
        self.history.clear()
        self.transcript.clear()
        self.editor.clear()
        self.copy.setEnabled(False)
        self.set_busy(False)
        self.status.setText("对话仅保留在本次窗口，发送时附带近期对话。")

    def set_busy(self, busy):
        self.stop.setEnabled(busy)
        self.editor.setReadOnly(busy)
        for button in (self.clear_button, self.send, self.summary, self.current, self.selection):
            button.setEnabled(not busy)

    def messages(self, question):
        # 只携带完整的问答轮次，避免长资料在连续追问后无限累积。
        recent = []
        remaining = 48000 - len(question)
        for pair in reversed(self.history[-6:]):
            size = sum(len(message["content"]) for message in pair)
            if size > remaining:
                break
            remaining -= size
            recent[0:0] = pair
        return recent + [{"role": "user", "content": question}]

    def begin(self, question):
        self.pending = question
        self.set_busy(True)
        self.status.setText("正在生成回复…")

    def finish(self, answer="", error=""):
        self.set_busy(False)
        question, self.pending = self.pending, ""
        if error:
            self.status.setText(error)
            return
        self.history.append([{"role": "user", "content": question},
                             {"role": "assistant", "content": answer}])
        self.editor.clear()
        self.copy.setEnabled(True)
        self.status.setText("可继续追问，点击「新对话」清空上下文。")
        preview = question if len(question) < 400 else question[:380] + f"…（共 {len(question)} 字）"
        for name, color, message in (("我", "#526d70", preview), ("学习助手", "#007d73", answer)):
            body = escape(message).replace("\n", "<br>")
            self.transcript.append(f'<p style="margin-top:10px;color:{color}"><b>{name}</b></p>'
                                   f'<p style="margin-top:4px">{body}</p>')
        self.transcript.moveCursor(QTextCursor.End)
        self.editor.setFocus()

    def copy_reply(self):
        if self.history:
            QApplication.clipboard().setText(self.history[-1][1]["content"])
            self.status.setText("已复制最近一条回复。")
