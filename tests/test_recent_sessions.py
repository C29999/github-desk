import json
import os
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import app
from PyQt5.QtCore import Qt
from PyQt5.QtTest import QTest


class RecentSessionsTest(unittest.TestCase):
    def wait_loaded(self, window, qt, timeout=3.0):
        deadline = time.time() + timeout
        while window.session is None and time.time() < deadline:
            qt.processEvents()
            time.sleep(0.01)
        self.assertIsNotNone(window.session)

    def test_selecting_and_opening_sessions(self):
        qt = app.QApplication.instance() or app.QApplication([])
        self.qt = qt  # Keep QApplication alive until the window cleanup has run.
        with tempfile.TemporaryDirectory() as tmp, patch.object(app, "SESSIONS_DIR", Path(tmp)):
            for name in ("alpha", "beta"):
                entry = {"timestamp": datetime.now(timezone.utc).isoformat(), "type": "turn_context",
                         "payload": {"model": name}}
                (Path(tmp) / (name + ".jsonl")).write_text(json.dumps(entry) + "\n", encoding="utf-8")
            window = app.MainWindow()
            self.addCleanup(window.close)
            window.refresh_usage_sync()
            window.show()
            window.activateWindow()
            qt.processEvents()
            table = window.ranking
            self.assertIs(window.stack.currentWidget(), window.page_monitor)
            pos = table.visualItemRect(table.item(1, 1)).center()
            QTest.mouseClick(table.viewport(), Qt.LeftButton, pos=pos)
            chosen = Path(table.item(1, 0).data(Qt.UserRole))
            self.assertIs(window.stack.currentWidget(), window.page_monitor)
            self.assertEqual(window.current_path, chosen)
            self.wait_loaded(window, qt)
            self.assertEqual(window.session.path, chosen)

            first = Path(table.item(0, 0).data(Qt.UserRole))
            table.setCurrentCell(0, 0)
            table.setFocus()
            QTest.keyClick(table, Qt.Key_Return)
            self.assertEqual(window.current_path, first)
            window.session = None
            self.wait_loaded(window, qt)
            self.assertEqual(window.session.path, first)

            pos = table.visualItemRect(table.item(1, 1)).center()
            QTest.mouseDClick(table.viewport(), Qt.LeftButton, pos=pos)
            self.assertIs(window.stack.currentWidget(), window.page_monitor)
            self.assertEqual(window.current_path, chosen)
            picker = window.session_combo
            picker.showPopup()
            QTest.qWait(170)
            self.assertTrue(picker.view().isVisible())
            window._refresh_sessions()
            self.assertTrue(window._refresh_after_popup)
            QTest.keyClick(picker.view(), Qt.Key_Escape)
            qt.processEvents()
            self.assertFalse(window._refresh_after_popup)
            for i in (1, 0, 1):
                picker.setCurrentIndex(i)
            for _ in range(200):
                QTest.qWait(5)
                if window.session is not None:
                    break
            self.assertEqual(window.session.path, chosen)
            self.assertEqual(window.session_title.text(), chosen.stem)

    def test_recent_activity_and_shared_order(self):
        qt = app.QApplication.instance() or app.QApplication([])
        now = datetime.now(timezone.utc)
        with tempfile.TemporaryDirectory() as tmp, patch.object(app, "SESSIONS_DIR", Path(tmp)):
            def log(name, hours, used, limit, total):
                old = (now - timedelta(days=10)).isoformat()
                active = (now - timedelta(hours=hours)).isoformat()
                rows = [
                    (old, "session_meta", {"timestamp": old}),
                    (old, "turn_context", {"model": "demo"}),
                    (active, "event_msg", {"type": "user_message"}),
                ]
                if used is not None:
                    rows.append((active, "event_msg", {"type": "token_count", "info": {
                        "last_token_usage": {"input_tokens": used},
                        "model_context_window": limit,
                        "total_token_usage": {"total_tokens": total},
                    }}))
                path = Path(tmp) / (name + ".jsonl")
                path.write_text("".join(json.dumps(dict(timestamp=t, type=k, payload=p)) + "\n"
                                        for t, k, p in rows), encoding="utf-8")
                return path

            newest = log("newest", 1, 30, 100, 200)
            fullest = log("fullest", 2, 20, 25, 70)
            largest = log("largest", 71.9, 40, 100, 500)
            missing = log("missing", 3, None, None, 0)
            log("expired", 72.1, 99, 100, 1000)
            window = app.MainWindow()
            try:
                window.refresh_usage_sync()
                qt.processEvents()
                def assert_order(paths):
                    self.assertEqual([window.session_combo.itemData(i) for i in range(window.session_combo.count())],
                                     [str(p) for p in paths])
                    self.assertEqual([window.ranking.item(i, 0).data(Qt.UserRole) for i in range(window.ranking.rowCount())],
                                     [str(p) for p in paths])
                assert_order([newest, fullest, missing, largest])
                window.monitor_sort.setCurrentIndex(1)
                assert_order([fullest, largest, newest, missing])
                window.monitor_sort.setCurrentIndex(2)
                assert_order([largest, newest, fullest, missing])
                self.assertEqual(window.monitor_sort.currentIndex(), 2)
                self.assertEqual(window.current_path, newest)
                self.assertEqual(window.ranking.item(1, 2).text(), "30.0%")
                window._on_scan_done([])
                assert_order([])
                self.assertIsNone(window.current_path)
            finally:
                window.close()
