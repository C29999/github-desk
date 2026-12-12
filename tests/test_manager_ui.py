import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import unittest
from unittest.mock import Mock, patch

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QFontDatabase
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication, QStatusBar

from commit_graph import HistoryWidget
from git_history import layout_history
from github_manager import MainWindow, STYLE
from test_git_history import sample, branch


APP = QApplication.instance() or QApplication([])
if os.name == "nt" and not QFontDatabase().families():
    # The Windows offscreen plugin does not discover system fonts automatically.
    for filename in ("msyh.ttc", "msyhbd.ttc", "segoeui.ttf", "seguisb.ttf", "consola.ttf"):
        QFontDatabase.addApplicationFont(os.path.join(os.environ["WINDIR"], "Fonts", filename))
APP.setStyle("Fusion")
APP.setStyleSheet(STYLE)


def repo(name="project"):
    return {"id": name, "name": name, "full_name": "owner/" + name, "default_branch": "main",
            "private": False, "html_url": "https://github.com/owner/" + name}


def snapshot():
    commits = sample()
    branches = [branch("main", "f" * 40), branch("feature/graph", "g" * 40)]
    return {"commits": commits, "branches": branches, "refs": {"main": "f" * 40},
            "next_pages": {}, "selected_branch": None,
            "graph": layout_history(commits, branches, "main")}


class DeferredMain:
    token = "test-only"

    def __init__(self):
        self.callbacks = []
        self.bar = QStatusBar()

    def run_job(self, operation, callback):
        self.callbacks.append(callback)
        return Mock()

    def statusBar(self):
        return self.bar


class HistoryUITests(unittest.TestCase):
    def setUp(self):
        self.main = DeferredMain()
        self.widget = HistoryWidget(self.main)
        self.widget.resize(1100, 650)
        self.widget.show()
        APP.processEvents()

    def tearDown(self):
        self.widget.close()
        self.widget.deleteLater()
        APP.processEvents()

    def load(self):
        self.widget.set_repo(repo())
        data = snapshot()
        self.main.callbacks[-1](data, None)
        APP.processEvents()
        return data

    def test_rapid_repo_switch_discards_late_result(self):
        self.widget.set_repo(repo("old"))
        old_callback = self.main.callbacks[-1]
        self.widget.set_repo(repo("new"))
        old_callback(snapshot(), None)
        self.assertIsNone(self.widget.snapshot)
        self.assertEqual(self.widget.repo["name"], "new")
        self.main.callbacks[-1](snapshot(), None)
        self.assertIsNotNone(self.widget.snapshot)

    def test_branch_switch_discards_previous_result(self):
        self.load()
        self.widget.load_history()
        old_callback = self.main.callbacks[-1]
        self.widget.branch_combo.setCurrentIndex(2)
        old_callback(snapshot(), None)
        self.assertIsNone(self.widget.snapshot)

    def test_merge_selection_parent_navigation_search_and_keyboard(self):
        self.load()
        self.assertTrue(self.widget.graph.select_sha("e" * 40))
        self.assertEqual(self.widget.parent_box.count(), 2)
        self.assertIn("合并", self.widget.commit_kind.text())
        self.widget.parent_box.itemAt(0).widget().click()
        self.assertEqual(self.widget.current["sha"], "b" * 40)
        self.widget.search.setText("Initial")
        self.assertEqual(self.widget.current["sha"], "a" * 40)
        self.assertEqual(len(self.widget.graph.canvas.rows), 7)  # search preserves topology
        QTest.keyClick(self.widget.graph, Qt.Key_Home)
        self.assertEqual(self.widget.current["sha"], "f" * 40)
        with patch("commit_graph.webbrowser.open") as opened:
            QTest.keyClick(self.widget.graph, Qt.Key_Return)
            opened.assert_called_once_with(self.widget.current["html_url"])

    def test_pagination_error_keeps_graph_and_retry(self):
        data = self.load()
        data["next_pages"] = {"main": 2}
        self.widget.load_history(more=True)
        self.main.callbacks[-1](None, "HTTP 500: transient")
        self.assertIs(self.widget.snapshot, data)
        self.assertEqual(len(self.widget.graph.canvas.rows), 7)
        self.assertTrue(self.widget.more_button.isEnabled())

    def test_clear_repository_removes_sensitive_old_data(self):
        self.load()
        self.widget.set_repo(None)
        self.assertIsNone(self.widget.current)
        self.assertIsNone(self.widget.graph.canvas)
        self.assertFalse(self.widget.copy_button.isEnabled())

    def test_render_and_resize(self):
        self.load()
        for width in (850, 1100, 1400):
            self.widget.resize(width, 650)
            APP.processEvents()
            self.assertFalse(self.widget.grab().isNull())
            self.assertGreaterEqual(self.widget.graph.canvas.width, self.widget.graph.canvas.graph_width + 470)


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.window = MainWindow(auto_connect=False)
        self.window.run_job = Mock(return_value=Mock())

    def tearDown(self):
        self.window.close()
        self.window.deleteLater()
        APP.processEvents()

    def test_filter_refresh_keeps_selection_and_does_not_reload_history(self):
        self.window.repos = [repo("one"), repo("two")]
        self.window.fill_list()
        self.window.repo_list.setCurrentRow(1)
        requests = self.window.run_job.call_count
        self.window.fill_list()
        self.assertEqual(self.window.current_repo()["name"], "two")
        self.assertEqual(self.window.run_job.call_count, requests)
        self.window.search_edit.setText("no-match")
        self.assertIsNone(self.window.current_repo())
        self.assertIsNone(self.window.history.repo)

    def test_issues_ignore_late_response_for_old_repo(self):
        issue_widget = self.window.issue_widget
        issue_widget.set_repo("owner/one")
        old = issue_widget.generation
        issue_widget.set_repo("owner/two")
        issue_widget._loaded(old, [{"number": 12, "state": "open", "title": "Old data"}], None)
        self.assertEqual(issue_widget.list.count(), 0)

    def test_account_guard_drops_old_callbacks(self):
        from github_manager import TaskWorker
        # Actual signal delivery from a worker, while the account changes.
        del self.window.run_job
        received = []
        worker = self.window.run_job(lambda cancelled: {"old": True}, lambda d, e: received.append(d))
        self.window._account_generation += 1
        worker.wait(2000)
        APP.processEvents()
        self.assertEqual(received, [])


if __name__ == "__main__":
    unittest.main()
