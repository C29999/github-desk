"""Keep the single flashing process separate from cancellable serial probes."""
import json
from pathlib import Path

from PyQt5.QtCore import QObject, QProcess, QProcessEnvironment, pyqtSignal

from esp_serial import tool_python


class InstallJob(QObject):
    progress = pyqtSignal(str, int, str)
    finished = pyqtSignal(bool, str)
    toolOutput = pyqtSignal(bytes)
    trace = False

    def __init__(self, parent):
        super().__init__(parent)
        self.proc = None

    @property
    def busy(self):
        return self.proc is not None

    def start(self, port):
        if self.busy:
            return
        exe = tool_python()
        if not exe:
            self.finished.emit(False, "未找到 esptool 5.x，请安装项目依赖。")
            return
        self.failure = ""
        self.done = ""
        self.buffer = b""
        self.stderr = b""
        self.proc = proc = QProcess(self)
        env = QProcessEnvironment.systemEnvironment()
        env.insert("NO_COLOR", "1")
        env.insert("PYTHONIOENCODING", "utf-8")
        proc.setProcessEnvironment(env)
        proc.readyReadStandardOutput.connect(self._read)
        proc.readyReadStandardError.connect(self._read_errors)
        proc.finished.connect(self._finish)
        proc.errorOccurred.connect(self._error)
        script = str(Path(__file__).with_name("esp_c5_flasher.py"))
        args = ["-X", "utf8", "-u", script, "--install-c5", port]
        if self.trace:
            args.append("--trace-handshake")
        proc.start(exe, args, QProcess.ReadOnly)

    def _read_errors(self):
        if self.proc:
            chunk = bytes(self.proc.readAllStandardError())
            self.stderr = (self.stderr + chunk)[-1024:]
            if chunk:
                self.toolOutput.emit(chunk)

    def _read(self):
        if not self.proc:
            return
        self.buffer += bytes(self.proc.readAllStandardOutput())
        while b"\n" in self.buffer:
            line, self.buffer = self.buffer.split(b"\n", 1)
            prefix = b"SPRING_C5 "
            if not line.startswith(prefix):
                continue
            try:
                stage, pct, message = json.loads(line[len(prefix):])
            except (ValueError, TypeError):
                continue
            if not (isinstance(stage, str) and isinstance(pct, int) and 0 <= pct <= 100
                    and isinstance(message, str)):
                continue
            if stage == "error":
                self.failure = message
            else:
                if stage == "done" and pct == 100:
                    self.done = message
                self.progress.emit(stage, pct, message)

    def _error(self, error):
        if error == QProcess.FailedToStart:
            self.failure = "无法启动烧录进程，请检查 Python 环境。"
            self._finish(-1)

    def _finish(self, code, status=QProcess.NormalExit):
        if self.proc is None:
            return
        self._read()
        self._read_errors()
        self.proc.deleteLater()
        self.proc = None
        success = status == QProcess.NormalExit and code == 0 and bool(self.done) and not self.failure
        reason = self.failure or self.stderr.decode("utf8", "replace").strip()[-280:] or "烧录异常中断"
        self.finished.emit(success, self.done if success else reason)
