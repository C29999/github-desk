"""Local UART recordings, independent of the terminal's bounded display history."""
import json
import re
import time
from contextlib import ExitStack
from datetime import datetime
from pathlib import Path


def capture_root():
    return Path.home() / "SpringSnow" / "Serial-Logs"


def elapsed_text(ms):
    hours, rest = divmod(ms, 3600000)
    minutes, rest = divmod(rest, 60000)
    return f"{hours:02}:{minutes:02}:{rest//1000:02}.{rest%1000:03}"


class SerialCapture:
    """One timed recording per folder. Only the GUI thread writes these streams."""

    def __init__(self):
        self.folder = None
        self._files = None
        self.error = ""
        self.count = self.size = self.marks = self._elapsed = 0

    @property
    def active(self):
        return self._files is not None

    @property
    def elapsed_ms(self):
        if self.active:
            return (time.monotonic_ns() - self._start) // 1_000_000
        return self._elapsed

    def start(self, root, port, baud, target):
        if self.active:
            return
        self.error = ""
        self.count = self.size = self.marks = self._elapsed = 0
        self.folder = None
        safe = re.sub(r"[^a-zA-Z0-9_-]", "_", port or "UART")
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        folder = Path(root) / f"{stamp}-{safe}-{target}"
        try:
            folder.mkdir(mode=0o700, parents=True, exist_ok=False)
            self.folder = folder
            with ExitStack() as files:
                def output(name):
                    return files.enter_context((folder / name).open("x", encoding="utf-8",
                                                                     newline="\n", buffering=1))
                self._timeline = output("timeline.log")
                self._packets = output("packets.jsonl")
                self._tool = files.enter_context((folder / "esptool.log").open("xb", buffering=0))
                self._files = files.pop_all()
            self._start = time.monotonic_ns()
            self._previous = None
            self.event("START", f"开始记录  {port}  {baud} 8N1  指引 {target}  本机时间及相对用时")
        except OSError as exc:
            self._close(exc)

    def _close(self, exc=None):
        if exc is not None:
            self.error = str(exc)
        if self.active:
            self._elapsed = self.elapsed_ms
            files, self._files = self._files, None
            try:
                files.close()
            except OSError as err:
                self.error = self.error or str(err)

    def _line(self, stamp, ms, tag, text):
        prefix = f"{stamp}  +{elapsed_text(ms)}  [{tag}] "
        for line in str(text).splitlines() or [""]:
            self._timeline.write(prefix + line + "\n")

    def event(self, tag, message):
        if not self.active:
            return
        try:
            self._line(datetime.now().isoformat(timespec="milliseconds"), self.elapsed_ms, tag, message)
        except OSError as exc:
            self._close(exc)

    def tool_bytes(self, data):
        """Keep esptool output, including hex traces, separate from live UART reads."""
        if self.active and data:
            try:
                if self._tool.write(data) != len(data):
                    raise OSError("esptool 日志未写完整")
            except OSError as exc:
                self._close(exc)

    def tool_start(self, message):
        if self.active:
            self.event("TOOL", message)
            stamp = datetime.now().isoformat(timespec="milliseconds")
            self.tool_bytes(f"\n--- {stamp} +{elapsed_text(self.elapsed_ms)}  {message} ---\n".encode())

    def mark(self):
        if self.active:
            self.marks += 1
            self.event("MARK", f"标记 #{self.marks}  监听数据块 {self.count}  累计 {self.size} B")

    def receive(self, data, port, baud):
        # One entry per OS read, before decoding. A UART read is not a protocol frame.
        if not self.active or not data:
            return
        now = time.monotonic_ns()
        stamp = datetime.now().isoformat(timespec="milliseconds")
        us = (now - self._start) // 1000
        text = data.decode("utf-8", "replace")
        row = dict(seq=self.count + 1, time=stamp, elapsed_us=us,
                   delta_us=None if self._previous is None else (now-self._previous)//1000,
                   source="monitor", port=port, baud=baud, direction="RX",
                   length=len(data), hex=data.hex(), text=text)
        try:
            self._packets.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")
            self.count += 1
            self.size += len(data)
            self._previous = now
            # Escape control bytes and embedded newlines without losing the original hex.
            readable = json.dumps(text, ensure_ascii=False)[1:-1]
            self._line(stamp, us//1000, f"RX #{self.count} {len(data)} B", readable)
        except OSError as exc:
            self._close(exc)

    def stop(self, reason="手动停止"):
        if self.active:
            self.event("STOP", f"{reason}  监听数据块 {self.count}  累计 {self.size} B  标记 {self.marks}")
            self._close()
