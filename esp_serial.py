"""Event-driven, receive-only UART monitor and bounded esptool ROM query."""

import importlib.util
import os
import sys
from pathlib import Path

from PyQt5.QtCore import QIODevice, QObject, QProcess, QProcessEnvironment, QTimer, pyqtSignal
from PyQt5.QtSerialPort import QSerialPort, QSerialPortInfo


def ports():
    return {item.portName(): item.description() or item.manufacturer() or "串口"
            for item in QSerialPortInfo.availablePorts()}


def tool_python():
    # Prefer the application environment, then an installed ESP-IDF environment.
    if importlib.util.find_spec("esptool"):
        host = Path(sys.executable)
        console = host.with_name("python.exe") if host.name.lower() == "pythonw.exe" else host
        return str(console)
    candidates = []
    if os.getenv("IDF_PYTHON_ENV_PATH"):
        candidates.append(Path(os.environ["IDF_PYTHON_ENV_PATH"]))
    roots = [Path.home() / ".espressif"]
    if os.getenv("IDF_TOOLS_PATH"):
        roots.insert(0, Path(os.environ["IDF_TOOLS_PATH"]))
    if os.name == "nt":
        roots.append(Path("C:/Espressif"))
    for root in roots:
        candidates.extend(sorted((root / "python_env").glob("idf*_env"), reverse=True))
    for env in candidates:
        exe = env / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        if exe.is_file() and any(env.glob("Lib/site-packages/esptool/__main__.py")):
            return str(exe)
        if exe.is_file() and any(env.glob("lib/python*/site-packages/esptool/__main__.py")):
            return str(exe)
    return ""


def probe_args(port):
    return ["-X", "utf8", "-u", "-m", "esptool", "--chip", "auto", "--port", port,
            "--baud", "115200", "--before", "no-reset", "--after", "no-reset",
            "--no-stub", "--connect-attempts", "4", "flash-id"]


def probe_hint(output):
    line = output.lower()
    if "no serial data received" in line:
        return "握手无回包。确认串口线和档位，再按右侧步骤进入下载模式。"
    if "wrong boot mode" in line or "download mode" in line:
        return "未进入下载模式。按住 BOOT，点按 RESET，再松开 BOOT。"
    if any(k in line for k in ("access is denied", "permission", "could not open", "拒绝访问")):
        return "无法打开串口。关闭其他串口软件，检查转接器是否仍在线。"
    if "no module named" in line or "no such option" in line:
        return "请在工具库的 Python 环境安装 esptool 5.x。"
    if "invalid head" in line or "corrupt" in line:
        return "数据异常。检查 3.3 V 串口电平、共地和接线。"
    return "读取未完成，查看日志中的 esptool 提示。"


class SerialSession(QObject):
    received = pyqtSignal(bytes)
    stateChanged = pyqtSignal(str, str)
    result = pyqtSignal(bool, str, str)
    toolOutput = pyqtSignal(bytes)
    trace = False
    TIMEOUT_MS = 12000

    def __init__(self, parent=None):
        super().__init__(parent)
        self.uart = QSerialPort(self)
        self.uart.setReadBufferSize(262144)
        self.uart.readyRead.connect(self.drain)
        self.uart.errorOccurred.connect(self._error)
        self.state = "idle"
        self.port = ""
        self.baud = 115200
        self.job = None
        self.resume = False
        self.timeout = QTimer(self, singleShot=True)
        self.timeout.timeout.connect(self._expired)
        self.failure = ""

    def _state(self, state, message):
        self.state = state
        self.stateChanged.emit(state, message)

    def start(self, port, baud):
        if self.state != "idle" or not port:
            return
        self.port, self.baud = port, baud
        self._open()

    def _open(self):
        self.uart.setPortName(self.port)
        if not self.uart.setBaudRate(self.baud) or not self.uart.open(QIODevice.ReadOnly):
            detail = self.uart.errorString()
            self._state("idle", f"{self.port} 打开失败，检查占用或连接。{detail}")
            return
        self._state("listening", f"已打开 {self.port}，正在监听 {self.baud} 8N1。")
        self.drain()

    def drain(self):
        if self.uart.isOpen() and self.state == "listening" and self.uart.bytesAvailable():
            data = bytes(self.uart.readAll())
            if data:
                self.received.emit(data)

    def _error(self, code):
        if self.state == "listening" and code in (QSerialPort.ResourceError,
                QSerialPort.ReadError, QSerialPort.DeviceNotFoundError, QSerialPort.PermissionError):
            self.stop("串口连接中断。重新插入后刷新并开始监听。")

    def stop(self, reason="已停止，串口已释放。"):
        self.resume = False
        if self.job is not None:
            self.failure = reason
            self.job.kill()
            return
        self.drain()
        self.state = "idle"
        if self.uart.isOpen():
            self.uart.close()
        self._state("idle", reason)

    def probe(self, port, baud):
        if self.job is not None or not port:
            return
        exe = tool_python()
        if not exe:
            self.result.emit(False, "", "找不到 esptool 5.x。请安装项目依赖，串口监听仍可用。")
            return
        self.resume = self.state == "listening"
        if self.resume:
            if port != self.port:
                self.result.emit(False, "", "串口选择已改变，请先停止监听。")
                return
            self.drain()
            self.state = "probing"
            self.uart.close()
        self.port, self.baud = port, baud
        self.failure = ""
        proc = self.job = QProcess(self)
        proc.setProcessChannelMode(QProcess.MergedChannels)
        self._output = bytearray()
        proc.readyReadStandardOutput.connect(self._read_tool)
        env = QProcessEnvironment.systemEnvironment()
        env.insert("NO_COLOR", "1")
        env.insert("PYTHONIOENCODING", "utf-8")
        proc.setProcessEnvironment(env)
        proc.finished.connect(self._finish)
        proc.errorOccurred.connect(self._process_error)
        self._state("probing", f"通过 {port} 读取 ROM 和 Flash ID，115200 波特，无自动复位。")
        self.timeout.start(self.TIMEOUT_MS)
        args = probe_args(port)
        if self.trace and "esptool" in args:
            args.insert(args.index("esptool") + 1, "--trace")
        proc.start(exe, args, QIODevice.ReadOnly)

    def _read_tool(self):
        if self.job is not None:
            chunk = bytes(self.job.readAllStandardOutput())
            if chunk:
                self._output.extend(chunk)
                self.toolOutput.emit(chunk)

    def _expired(self):
        if self.job is not None:
            self.failure = "读取超时，已停止本次握手。"
            self.job.kill()

    def _process_error(self, error):
        if error == QProcess.FailedToStart and self.job is not None:
            self.failure = "无法启动 esptool，检查 Python 环境。"
            self._finish(-1)

    def _finish(self, code, *_):
        if self.job is None:
            return
        self._read_tool()
        proc, self.job = self.job, None
        self.timeout.stop()
        output = self._output.decode("utf8", "replace")
        self._output.clear()
        proc.deleteLater()
        ok = code == 0 and not self.failure
        hint = self.failure or ("ROM 握手成功。" if ok else probe_hint(output))
        self.result.emit(ok, output, hint)
        if self.resume:
            self.resume = False
            self._open()
        else:
            self._state("idle", "本次读取结束，串口已释放。")

    def shutdown(self):
        self.timeout.stop()
        proc, self.job = self.job, None
        self.resume = False
        if proc is not None:
            proc.kill()
            proc.waitForFinished(1500)
            proc.deleteLater()
        self.state = "idle"
        if self.uart.isOpen():
            self.uart.close()
