"""Storage and timing contracts independent of the UI or a physical UART."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from esp_capture import SerialCapture, elapsed_text


class CaptureTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.rec = SerialCapture()
        self.addCleanup(self.rec.stop)

    def test_autosave_time_binary_reassembly_and_tool_stream(self):
        r = self.rec
        data = [b"\x00\xff\x1b[0m\r", b"\n\xe4", b"\xb8\xad"]
        with patch("esp_capture.time.monotonic_ns", return_value=5000000000) as clock:
            r.start(self.root, "COM20", 115200, "C5")
            for chunk in data:
                clock.return_value += 15250000
                r.receive(chunk, "COM20", 115200)
            r.tool_start("flash-id")
            r.tool_bytes(b"TRACE +0.001 Read 2 bytes: 4546\n")
            r.event("FLASH", "check 1%")
            r.mark()
            packets = (r.folder / "packets.jsonl").read_text(encoding="utf8").splitlines()
            rows = [json.loads(line) for line in packets]
            self.assertEqual([row["seq"] for row in rows], [1, 2, 3])
            self.assertEqual([row["elapsed_us"] for row in rows], [15250, 30500, 45750])
            self.assertEqual([row["delta_us"] for row in rows], [None, 15250, 15250])
            self.assertEqual(b"".join(bytes.fromhex(row["hex"]) for row in rows), b"".join(data))
            self.assertIn("TRACE +", (r.folder / "esptool.log").read_text(encoding="utf8"))
            self.assertIn("[MARK]", (r.folder / "timeline.log").read_text(encoding="utf8"))
            r.stop()
            clock.return_value += 6000000000
            self.assertEqual(r.elapsed_ms, 45)
            self.assertEqual(elapsed_text(3661123), "01:01:01.123")
            self.assertFalse(r.active)

    def test_creation_error_and_write_failure_do_not_break_monitor(self):
        r = self.rec
        non_directory = self.root / "file"
        non_directory.touch()
        r.start(non_directory, "COM20", 115200, "C5")
        self.assertFalse(r.active)
        self.assertTrue(r.error)
        r.start(self.root, "COM20", 115200, "C5")
        self.assertTrue(r.active)
        with patch.object(r._packets, "write", side_effect=OSError("disk full")):
            r.receive(b"test", "COM20", 115200)
        self.assertFalse(r.active)
        self.assertIn("disk full", r.error)
        self.assertTrue(r._timeline.closed and r._packets.closed and r._tool.closed)
        r.stop()
        r.start(self.root, "COM20", 115200, "C5")
        self.assertTrue(r.active)
        self.assertFalse(r.error)
