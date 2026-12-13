import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import app
from PyQt5.QtCore import Qt


class RecentSessionsTest(unittest.TestCase):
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
                self.assertEqual(window.rank_sort.currentIndex(), 1)
                window.rank_sort.setCurrentIndex(2)
                assert_order([largest, newest, fullest, missing])
                self.assertEqual(window.monitor_sort.currentIndex(), 2)
                self.assertEqual(window.current_path, newest)
                self.assertEqual(window.ranking.item(1, 3).text(), "30.0%")
                window._on_scan_done([])
                assert_order([])
                self.assertIsNone(window.current_path)
            finally:
                window.close()
