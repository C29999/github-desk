# -*- coding: utf-8 -*-

import json
import os
import tempfile
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QApplication

import app


APP = QApplication.instance() or QApplication([])


def summary(path, minutes, total, context_used, window=100):
    now = datetime.now().astimezone()
    return {
        "path": Path(path),
        "model": "demo",
        "cwd": "C:/demo",
        "snippet": Path(path).stem,
        "started": now - timedelta(minutes=minutes + 5),
        "last_active": now - timedelta(minutes=minutes),
        "context_used": context_used,
        "requests": 1,
        "input": context_used,
        "output": 1,
        "cached": 0,
        "total": total,
        "window": window,
    }


class SessionActionTests(unittest.TestCase):
    def setUp(self):
        self.window = app.MainWindow()
        self.window._last_scan = time.time()  # stop the constructor's scheduled scan
        self.window.summaries = [
            summary("a.jsonl", 1, 100, 10),
            summary("b.jsonl", 2, 300, 50),
            summary("c.jsonl", 3, 200, 20),
        ]
        self.window._refresh_sessions()

    def tearDown(self):
        self.window.close()
        self.window.deleteLater()
        APP.processEvents()

    def paths(self):
        table = self.window.ranking
        return [table.item(row, 0).data(Qt.UserRole) for row in range(table.rowCount())]

    def test_header_double_click_toggles_sort_direction(self):
        self.window._sort_by_header(3)  # Token 用量，默认降序
        self.assertEqual(self.paths(), ["b.jsonl", "c.jsonl", "a.jsonl"])
        self.assertTrue(self.window.rank_desc)
        self.window._sort_by_header(3)  # 再双击切回升序
        self.assertFalse(self.window.rank_desc)
        self.assertEqual(self.paths(), ["a.jsonl", "c.jsonl", "b.jsonl"])

    def test_context_and_recent_headers_sort(self):
        self.window._sort_by_header(2)  # 上下文占用降序
        self.assertEqual(self.paths(), ["b.jsonl", "c.jsonl", "a.jsonl"])
        self.window._sort_by_header(2)  # 升序
        self.assertEqual(self.paths(), ["a.jsonl", "c.jsonl", "b.jsonl"])
        self.window._sort_by_header(1)  # 最近使用降序
        self.assertEqual(self.paths(), ["a.jsonl", "b.jsonl", "c.jsonl"])

    def test_session_thread_id_and_deep_link(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "demo.jsonl"
            path.write_text(
                json.dumps({"type": "session_meta", "payload": {"id": "thread-123"}}) + "\n",
                encoding="utf-8",
            )
            self.assertEqual(app.session_thread_id(path), "thread-123")
            with patch.object(app.QDesktopServices, "openUrl", return_value=True) as opened:
                self.window._open_codex_thread(path)
            opened.assert_called_once()
            self.assertEqual(
                opened.call_args[0][0].toString(), "codex://threads/thread-123"
            )
            self.assertIn("已在 Codex 中打开", self.window.status.text())

    def test_row_double_click_delegates_to_open_thread(self):
        with patch.object(self.window, "_open_codex_thread") as open_thread:
            self.window.ranking.cellDoubleClicked.emit(0, 0)
        open_thread.assert_called_once()

    def test_header_double_click_is_connected(self):
        self.window._change_order("last_active")
        self.window.ranking.horizontalHeader().sectionDoubleClicked.emit(2)
        self.assertEqual(self.window.session_order, "context")


if __name__ == "__main__":
    unittest.main()
