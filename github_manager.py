# -*- coding: utf-8 -*-
"""GitHub desktop manager: repositories, real commit graphs, and Issues.

Run: python github_manager.py
Dependencies: PyQt5, requests
"""

import json
import os
import sys
import webbrowser

import requests
from PyQt5.QtCore import Qt, QThread, QTimer, QSize, QRectF, pyqtSignal
from PyQt5.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen
from PyQt5.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QLineEdit, QPushButton, QLabel, QMessageBox, QDialog, QFormLayout,
    QCheckBox, QTextEdit, QDialogButtonBox, QTabWidget, QComboBox,
    QListWidget, QListWidgetItem, QSplitter, QMenu, QInputDialog,
    QStyledItemDelegate, QStyle, QFrame, QSizePolicy,
)

from commit_graph import HistoryWidget, label
from git_history import API, GithubClient
from repo_visibility import (VISIBILITY_NAMES, VisibilityDialog, visibility_of,
                             visibility_block_reason, visibility_error_hint)

STYLE = """
QWidget { font-family: "Microsoft YaHei UI", "Segoe UI"; font-size: 13px; color: #23334d; }
QMainWindow, QDialog { background: #f4f7fc; }
QWidget#workspace { background: #f4f7fc; }
QWidget#sidebar { background: #12223c; }
QLabel { background: transparent; }
QLabel#brand { font-size: 22px; font-weight: 700; color: #f5f8ff; }
QLabel#sidebarSub { color: #8396b4; font-size: 11px; }
QLabel#account { color: #c9d7ed; font-size: 13px; }
QLabel#accountState { color: #72d1be; font-size: 11px; }
QLabel#title { font-size: 27px; font-weight: 700; color: #182d4c; }
QLabel#eyebrow { color: #8b99ae; font-size: 11px; font-weight: 600; }
QLabel#muted { color: #7e8ca2; font-size: 12px; }
QLabel#fine { color: #8d9bb0; font-size: 11px; }
QLabel#chip { color: #50719c; background: #e8eef9; border-radius: 5px; padding: 4px 9px; font-size: 11px; }
QLabel#detailTitle { color: #284d86; font-size: 22px; font-family: "Consolas"; font-weight: 600; }
QLabel#mono { color: #667c9a; font-family: "Consolas"; font-size: 12px; }
QLabel#emptyMark { color: #80a9f2; font-size: 26px; padding: 12px; }
QLabel#emptyTitle { color: #3a5275; font-size: 20px; font-weight: 600; padding: 8px; }
QWidget#detailCard, QStackedWidget#graphCard { background: #ffffff; border-radius: 10px; }
QLineEdit, QComboBox { border: 1px solid #dce4f0; border-radius: 7px; padding: 8px 10px; background: #ffffff; selection-background-color: #c7dcff; }
QLineEdit:focus, QComboBox:focus { border-color: #719dea; }
QComboBox::drop-down { border: none; width: 23px; }
QComboBox QAbstractItemView { background: white; selection-background-color: #eaf1ff; selection-color: #23334d; }
QLineEdit#repoSearch { background: #1b304f; color: #e2ebf9; border: 1px solid #2b405f; padding: 10px; }
QPushButton { background: white; color: #4b6386; border: 1px solid #dce4f0; border-radius: 7px; padding: 8px 13px; font-weight: 500; }
QPushButton:hover { background: #eef4ff; border-color: #aec8ef; }
QPushButton:pressed { background: #e0ebff; }
QPushButton:disabled { color: #a7b2c4; background: #f3f5f9; border-color: #e7ecf3; }
QPushButton#primary { background: #3974ed; border-color: #3974ed; color: white; }
QPushButton#primary:hover { background: #2c65d7; }
QPushButton#primary:disabled { background: #a3b9e4; border-color: #a3b9e4; }
QPushButton#sideButton { background: #1b304f; border-color: #2b405f; color: #c4d2e8; padding: 7px 9px; }
QPushButton#sideButton:hover { background: #294568; }
QPushButton#danger { color: #ca5364; }
QListWidget { background: white; border: 1px solid #e0e7f1; border-radius: 8px; padding: 4px; outline: 0; }
QListWidget::item { border-radius: 6px; padding: 9px; }
QListWidget::item:selected { background: #e9f1ff; color: #263f63; }
QListWidget#repos { background: transparent; border: none; padding: 0; }
QTextEdit { background: white; border: 1px solid #e0e7f1; border-radius: 8px; padding: 12px; selection-background-color: #c7dcff; }
QTextEdit#commitMessage { background: #f7f9fd; border: none; padding: 8px; font-size: 12px; }
QTabWidget::pane { border: none; }
QTabBar::tab { color: #8b98ac; padding: 12px 4px; margin-right: 28px; border-bottom: 2px solid transparent; }
QTabBar::tab:selected { color: #316bdb; border-bottom: 2px solid #3974ed; font-weight: 600; }
QTabBar::tab:hover { color: #3974ed; }
QSplitter::handle { background: #f4f7fc; width: 10px; }
QStatusBar { background: #edf2f9; color: #8494ab; font-size: 11px; border-top: 1px solid #e2e9f3; }
QScrollArea { border: none; background: transparent; }
QScrollBar:vertical { background: #f3f6fb; width: 9px; margin: 0; }
QScrollBar::handle:vertical { background: #cdd7e7; border-radius: 4px; min-height: 30px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: none; }
QScrollBar:horizontal { background: #f3f6fb; height: 9px; margin: 0; }
QScrollBar::handle:horizontal { background: #cdd7e7; border-radius: 4px; min-width: 30px; }
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width: 0; }
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal { background: none; }
QMenu { background: white; border: 1px solid #dce4f0; padding: 5px; }
QMenu::item { padding: 8px 22px; }
QMenu::item:selected { background: #edf3ff; }
QCheckBox { spacing: 7px; }
QDialogButtonBox QPushButton { min-width: 72px; }
"""

MCP_CONFIG = os.path.expanduser(r"~/.workbuddy/mcp.json")
LOCAL_TOKEN_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "github_token.txt")


def load_saved_token():
    """Use the existing local credential sources without storing another copy."""
    try:
        with open(LOCAL_TOKEN_FILE, encoding="utf-8") as file:
            token = file.read().strip()
        if token:
            return token
    except (OSError, UnicodeError):
        pass
    try:
        with open(MCP_CONFIG, encoding="utf-8") as file:
            config = json.load(file)
        auth = config.get("mcpServers", {}).get("github", {}).get("headers", {}).get("Authorization", "")
        if auth.startswith("Bearer "):
            return auth[7:].strip()
    except (OSError, ValueError, AttributeError):
        pass
    return None


class TaskWorker(QThread):
    done = pyqtSignal(object, object)

    def __init__(self, operation, parent=None):
        super().__init__(parent)
        self.operation = operation

    def run(self):
        try:
            if self.isInterruptionRequested():
                return
            result = self.operation(self.isInterruptionRequested)
            if not self.isInterruptionRequested():
                self.done.emit(result, None)
        except InterruptedError:
            pass
        except Exception as exc:
            if not self.isInterruptionRequested():
                self.done.emit(None, str(exc))


class RepoDialog(QDialog):
    def __init__(self, parent=None, repo=None):
        super().__init__(parent)
        self.editing = repo is not None
        self.setWindowTitle("编辑仓库" if repo else "新建仓库")
        self.setMinimumWidth(440)
        layout = QFormLayout(self)
        layout.setContentsMargins(24, 24, 24, 24)
        layout.setSpacing(16)
        self.name_edit = QLineEdit()
        self.desc_edit = QTextEdit()
        self.desc_edit.setMaximumHeight(100)
        self.private_check = QCheckBox("私有仓库")
        self.auto_init = QCheckBox("初始化 README")
        if repo:
            self.name_edit.setText(repo["name"])
            self.name_edit.setReadOnly(True)
            self.desc_edit.setPlainText(repo.get("description") or "")
            self.private_check.setChecked(repo["private"])
            self.auto_init.setVisible(False)
        else:
            self.auto_init.setChecked(True)
        layout.addRow("名称", self.name_edit)
        layout.addRow("描述", self.desc_edit)
        if self.editing:
            self.private_check.hide()
            layout.addRow("可见性", label(VISIBILITY_NAMES[visibility_of(repo)] + "（通过顶部“可见性”按钮修改）", "muted"))
        else:
            layout.addRow("", self.private_check)
        layout.addRow("", self.auto_init)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addRow(buttons)

    def get_data(self):
        if self.editing:
            return {"description": self.desc_edit.toPlainText().strip()}
        return {"name": self.name_edit.text().strip(), "description": self.desc_edit.toPlainText().strip(),
                "private": self.private_check.isChecked(), "auto_init": self.auto_init.isChecked()}


class RepoDelegate(QStyledItemDelegate):
    def sizeHint(self, option, index):
        return QSize(240, 68)

    def paint(self, painter, option, index):
        repo = index.data(Qt.UserRole)
        if not repo:
            return
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        rect = QRectF(option.rect).adjusted(0, 3, -2, -3)
        selected = bool(option.state & QStyle.State_Selected)
        hovered = bool(option.state & QStyle.State_MouseOver)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor("#294b79" if selected else "#1c3454" if hovered else "#12223c"))
        painter.drawRoundedRect(rect, 8, 8)
        if selected:
            painter.setBrush(QColor("#7daaff"))
            painter.drawRoundedRect(QRectF(rect.left(), rect.top() + 14, 3, rect.height() - 28), 1, 1)
        name_font = QFont("Segoe UI", 10)
        name_font.setBold(selected)
        painter.setFont(name_font)
        painter.setPen(QColor("#f3f7ff" if selected else "#cedaeb"))
        painter.drawText(QRectF(rect.left() + 14, rect.top() + 9, rect.width() - 24, 22),
                         Qt.AlignVCenter, QFontMetrics(name_font).elidedText(repo["name"], Qt.ElideRight, int(rect.width() - 24)))
        small = QFont("Microsoft YaHei UI", 8)
        painter.setFont(small)
        painter.setPen(QColor("#8fa7ca"))
        owner = repo["full_name"].split("/")[0]
        meta = f"{owner}  ·  {repo.get('language') or '—'}  ·  {VISIBILITY_NAMES[visibility_of(repo)]}"
        painter.drawText(QRectF(rect.left() + 14, rect.top() + 33, rect.width() - 24, 20),
                         Qt.AlignVCenter, QFontMetrics(small).elidedText(meta, Qt.ElideRight, int(rect.width() - 24)))
        painter.restore()


class IssueWidget(QWidget):
    def __init__(self, main):
        super().__init__()
        self.main = main
        self.repo = None
        self.generation = 0
        self.loaded = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 16, 0, 0)
        top = QHBoxLayout()
        self.state_combo = QComboBox()
        for caption, value in [("打开的 Issues", "open"), ("已关闭", "closed"), ("全部", "all")]:
            self.state_combo.addItem(caption, value)
        self.state_combo.currentIndexChanged.connect(lambda: self.load())
        top.addWidget(self.state_combo)
        for text, action in [("新建 Issue", self.new_issue), ("关闭选中 Issue", self.close_issue), ("刷新", self.load)]:
            button = QPushButton(text)
            button.clicked.connect(action)
            top.addWidget(button)
        top.addStretch()
        layout.addLayout(top)
        self.info = label("选择仓库后查看 Issues。", "muted")
        layout.addWidget(self.info)
        self.list = QListWidget()
        self.list.itemDoubleClicked.connect(self.open_issue)
        layout.addWidget(self.list)

    def set_repo(self, full_name):
        self.generation += 1
        self.repo = full_name
        self.loaded = False
        self.list.clear()
        self.info.setText("打开此页时加载 Issues。" if full_name else "选择仓库后查看 Issues。")

    def load(self):
        if not self.repo:
            return
        self.generation += 1
        generation = self.generation
        self.loaded = True
        self.list.clear()
        self.info.setText("正在加载 Issues…")
        self.main.api("GET", f"{API}/repos/{self.repo}/issues",
                      params={"state": self.state_combo.currentData(), "per_page": 100},
                      callback=lambda data, err: self._loaded(generation, data, err))

    def _loaded(self, generation, data, err):
        if generation != self.generation:
            return
        self.list.clear()
        if err:
            self.loaded = False
            self.info.setText(f"加载失败: {err}")
            return
        issues = [issue for issue in data if "pull_request" not in issue]
        self.info.setText(f"显示 {len(issues)} 个 Issues · 双击在 GitHub 打开" + (" · 仅显示首批 100 条结果" if len(data) == 100 else ""))
        if not issues:
            self.info.setText("当前范围没有 Issues。")
        for issue in issues:
            item = QListWidgetItem(f"#{issue['number']}   [{'打开' if issue['state'] == 'open' else '已关闭'}]   {issue['title']}")
            item.setData(Qt.UserRole, issue)
            self.list.addItem(item)

    def current_issue(self):
        item = self.list.currentItem()
        return item.data(Qt.UserRole) if item else None

    def _action_done(self, repo, data, err, message):
        self.main.on_action_result(data, err, message, self.load if self.repo == repo else None)

    def new_issue(self):
        if not self.repo:
            return
        repo = self.repo
        title, ok = QInputDialog.getText(self, "新建 Issue", "标题:")
        if not ok or not title.strip():
            return
        body, ok = QInputDialog.getMultiLineText(self, "新建 Issue", "内容(可空):")
        if ok:
            self.main.api("POST", f"{API}/repos/{repo}/issues", json_data={"title": title.strip(), "body": body},
                          callback=lambda d, e: self._action_done(repo, d, e, "Issue 已创建"))

    def close_issue(self):
        issue = self.current_issue()
        if not issue or issue["state"] != "open":
            return
        repo = self.repo
        if QMessageBox.question(self, "确认", f"关闭 {repo} 的 Issue #{issue['number']}？") != QMessageBox.Yes:
            return
        self.main.api("PATCH", f"{API}/repos/{repo}/issues/{issue['number']}", json_data={"state": "closed"},
                      callback=lambda d, e: self._action_done(repo, d, e, "Issue 已关闭"))

    @staticmethod
    def open_issue(item):
        issue = item.data(Qt.UserRole)
        if issue and issue.get("html_url", "").startswith("https://github.com/"):
            webbrowser.open(issue["html_url"])


class MainWindow(QMainWindow):
    def __init__(self, auto_connect=True):
        super().__init__()
        self.setWindowTitle("GitHub 仓库管理工具 · 提交分支图")
        self.resize(1440, 880)
        self.setMinimumSize(1080, 650)
        self.token = ""
        self.user = None
        self.repos = []
        self.selected_repo = None
        self._workers = []
        self._account_generation = 0
        self._repos_generation = 0
        self._closing = False
        self._repo_worker = None
        self._pending_repo_name = None
        self._visibility_pending = set()
        self._visibility_uncertain = set()

        central = QWidget()
        self.setCentralWidget(central)
        root = QHBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        sidebar = QWidget()
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(264)
        side = QVBoxLayout(sidebar)
        side.setContentsMargins(18, 26, 16, 20)
        side.setSpacing(14)
        side.addWidget(label("GitHub Desk", "brand"))
        side.addWidget(label("REPOSITORIES & HISTORY", "sidebarSub"))
        side.addSpacing(12)
        self.search_edit = QLineEdit()
        self.search_edit.setObjectName("repoSearch")
        self.search_edit.setPlaceholderText("搜索仓库…")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.textChanged.connect(self.fill_list)
        side.addWidget(self.search_edit)
        row = QHBoxLayout()
        self.repo_count = label("仓库  /  0", "sidebarSub")
        row.addWidget(self.repo_count, 1)
        refresh = QPushButton("刷新")
        refresh.setObjectName("sideButton")
        refresh.clicked.connect(self.load_repos)
        row.addWidget(refresh)
        add = QPushButton("＋ 新建")
        add.setObjectName("sideButton")
        add.clicked.connect(self.create_repo)
        row.addWidget(add)
        side.addLayout(row)
        self.repo_list = QListWidget()
        self.repo_list.setObjectName("repos")
        self.repo_list.setItemDelegate(RepoDelegate(self.repo_list))
        self.repo_list.setMouseTracking(True)
        self.repo_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.repo_list.currentItemChanged.connect(self.on_repo_selected)
        self.repo_list.itemDoubleClicked.connect(lambda: self.open_repo())
        side.addWidget(self.repo_list, 1)
        self.user_label = label("未连接 GitHub", "account")
        self.account_state = label("读取本地凭据后可自动连接", "sidebarSub", True)
        side.addWidget(self.user_label)
        side.addWidget(self.account_state)
        settings = QPushButton("连接设置")
        settings.setObjectName("sideButton")
        settings.clicked.connect(self.connection_dialog)
        side.addWidget(settings)
        root.addWidget(sidebar)

        workspace = QWidget()
        workspace.setObjectName("workspace")
        content = QVBoxLayout(workspace)
        content.setContentsMargins(26, 25, 26, 18)
        content.setSpacing(12)
        heading = QHBoxLayout()
        heading.addWidget(label("WORKSPACE  /  GITHUB", "eyebrow"), 1)
        self.open_button = QPushButton("在 GitHub 打开 ↗")
        self.open_button.clicked.connect(self.open_repo)
        heading.addWidget(self.open_button)
        self.visibility_button = QPushButton("可见性")
        self.visibility_button.clicked.connect(self.change_visibility)
        self.visibility_button.setEnabled(False)
        heading.addWidget(self.visibility_button)
        self.actions_button = QPushButton("仓库操作")
        menu = QMenu(self.actions_button)
        self.edit_action = menu.addAction("编辑仓库", self.edit_repo)
        self.visibility_action = menu.addAction("切换公开 / 私有…", self.change_visibility)
        self.visibility_action.setEnabled(False)
        menu.addSeparator()
        self.delete_action = menu.addAction("删除仓库…", self.delete_repo)
        self.actions_button.setMenu(menu)
        heading.addWidget(self.actions_button)
        content.addLayout(heading)
        self.repo_title = label("你的代码，每一步都看得见", "title")
        self.repo_title.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        content.addWidget(self.repo_title)
        self.repo_description = label("在左侧选择仓库，沿着线路查看提交、分叉与合并。", "muted")
        self.repo_description.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        content.addWidget(self.repo_description)
        chips = QHBoxLayout()
        self.chips = []
        for _ in range(4):
            chip = label("", "chip")
            chip.hide()
            chips.addWidget(chip)
            self.chips.append(chip)
        chips.addStretch()
        content.addLayout(chips)
        self.tabs = QTabWidget()
        self.history = HistoryWidget(self)
        self.tabs.addTab(self.history, "提交分支图")
        self.detail_text = QTextEdit()
        self.detail_text.setReadOnly(True)
        self.tabs.addTab(self.detail_text, "仓库详情")
        self.issue_widget = IssueWidget(self)
        self.tabs.addTab(self.issue_widget, "Issues")
        self.tabs.currentChanged.connect(self._tab_changed)
        content.addWidget(self.tabs, 1)
        root.addWidget(workspace, 1)
        self.open_button.setEnabled(False)
        self.actions_button.setEnabled(False)
        self.statusBar().showMessage("准备就绪 · 分支图中的时间使用 UTC+8")
        if auto_connect:
            saved = load_saved_token()
            if saved:
                self.token = saved
                QTimer.singleShot(150, self.connect_github)

    def run_job(self, operation, callback):
        generation = self._account_generation
        worker = TaskWorker(operation, self)
        worker.done.connect(lambda data, err: callback(data, err)
                            if not self._closing and generation == self._account_generation else None)
        worker.finished.connect(lambda: self._worker_finished(worker))
        self._workers.append(worker)
        worker.start()
        return worker

    def _worker_finished(self, worker):
        if worker in self._workers:
            self._workers.remove(worker)
        worker.deleteLater()
        if self._closing and not self._workers:
            QTimer.singleShot(0, self.close)

    def api(self, method, url, json_data=None, params=None, callback=None):
        token = self.token
        def operation(cancelled):
            if method == "GET":
                client = GithubClient(token, cancelled)
                try:
                    return client.get_page(url.removeprefix(API), params)[0]
                finally:
                    client.close()
            if cancelled():
                raise InterruptedError()
            response = requests.request(method, url, headers={
                "Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28"},
                json=json_data, params=params, timeout=(8, 20))
            if cancelled():
                raise InterruptedError()
            if response.status_code == 204:
                return {"ok": True}
            try:
                data = response.json()
            except ValueError:
                raise ValueError(f"HTTP {response.status_code}: GitHub 返回了无效响应")
            if not response.ok:
                raise ValueError(f"HTTP {response.status_code}: {data.get('message', '请求失败')}")
            return data
        return self.run_job(operation, callback or (lambda data, err: None))

    def on_action_result(self, data, err, message, refresh=None):
        if err:
            QMessageBox.warning(self, "操作失败", str(err))
        else:
            self.statusBar().showMessage(message, 5000)
            if refresh:
                refresh()

    def connection_dialog(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("连接 GitHub")
        dialog.setMinimumWidth(480)
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(24, 24, 24, 24)
        layout.addWidget(label("GitHub 连接", "emptyTitle"))
        layout.addWidget(label("留空使用现有本地凭据；输入的新 Token 仅在本次运行中使用。", "muted", True))
        token_input = QLineEdit()
        token_input.setEchoMode(QLineEdit.Password)
        token_input.setPlaceholderText("Personal Access Token")
        layout.addWidget(token_input)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("连接")
        buttons.button(QDialogButtonBox.Cancel).setText("取消")
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        if dialog.exec_() == QDialog.Accepted:
            token = token_input.text().strip() or self.token or load_saved_token()
            if not token:
                QMessageBox.information(self, "未找到凭据", "请输入 Token 或配置本地凭据。")
                return
            self.token = token
            self.connect_github()

    def connect_github(self):
        if not self.token:
            return
        self._account_generation += 1
        self._visibility_pending.clear()
        self._visibility_uncertain.clear()
        for worker in self._workers:
            worker.requestInterruption()
        self.history.cancel()
        self._repo_worker = None
        self.user = None
        self.repos = []
        self.fill_list()
        self.user_label.setText("正在连接…")
        self.account_state.setText("正在验证 GitHub 账户")
        self.api("GET", API + "/user", callback=self._on_user)

    def _on_user(self, data, err):
        if err:
            self.user_label.setText("连接失败")
            self.account_state.setText("请在连接设置中检查凭据")
            self.statusBar().showMessage(str(err))
            self.history._empty("暂时无法连接 GitHub", str(err))
            return
        self.user = data
        self.user_label.setText("●  " + data["login"])
        self.account_state.setText("已连接 · GitHub API")
        self.account_state.setObjectName("accountState")
        self.account_state.style().unpolish(self.account_state)
        self.account_state.style().polish(self.account_state)
        self.load_repos()

    def load_repos(self):
        if not self.user:
            return
        self._repos_generation += 1
        generation = self._repos_generation
        if self._repo_worker and self._repo_worker in self._workers:
            self._repo_worker.requestInterruption()
        token = self.token
        self.statusBar().showMessage("正在刷新仓库列表…")
        def operation(cancelled):
            client = GithubClient(token, cancelled)
            repos = {}
            page = 1
            try:
                while True:
                    batch, more = client.get_page("/user/repos", {"per_page": 100, "sort": "updated", "page": page})
                    repos.update({repo["id"]: repo for repo in batch})
                    if not more:
                        return list(repos.values())
                    page += 1
            finally:
                client.close()
        self._repo_worker = self.run_job(operation, lambda data, err: self._on_repos(generation, data, err))

    def _on_repos(self, generation, data, err):
        if generation != self._repos_generation:
            return
        self._repo_worker = None
        if err:
            self.statusBar().showMessage("仓库列表加载失败: " + str(err))
            return
        self.repos = data
        self._visibility_uncertain.difference_update(repo["id"] for repo in data)
        self.fill_list()
        self.statusBar().showMessage(f"已连接 · {len(data)} 个仓库 · 分支图显示 Git 提交时间（UTC+8）")

    def fill_list(self):
        previous = self.selected_repo["full_name"] if self.selected_repo else None
        desired = self._pending_repo_name or previous
        keyword = self.search_edit.text().strip().casefold()
        rows = [repo for repo in self.repos if keyword in repo["full_name"].casefold()]
        self.repo_list.blockSignals(True)
        self.repo_list.clear()
        selected = 0
        for index, repo in enumerate(rows):
            item = QListWidgetItem(repo["full_name"])
            item.setData(Qt.UserRole, repo)
            item.setToolTip(repo["full_name"])
            self.repo_list.addItem(item)
            if repo["full_name"] == desired:
                selected = index
        if rows:
            self.repo_list.setCurrentRow(selected)
        self.repo_list.blockSignals(False)
        self.repo_count.setText(f"仓库  /  {len(rows)}" + (f" / {len(self.repos)}" if keyword else ""))
        self.on_repo_selected()
        self._pending_repo_name = None

    def current_repo(self):
        return self.selected_repo

    def on_repo_selected(self, *args):
        item = self.repo_list.currentItem()
        repo = item.data(Qt.UserRole) if item else None
        previous_name = self.selected_repo["full_name"] if self.selected_repo else None
        changed = (repo["full_name"] if repo else None) != previous_name
        self.selected_repo = repo
        self.open_button.setEnabled(bool(repo))
        self.actions_button.setEnabled(bool(repo))
        self._update_visibility_controls()
        if not repo:
            self.repo_title.setText("你的代码，每一步都看得见")
            self.repo_description.setText("在左侧选择仓库，沿着线路查看提交、分叉与合并。")
            self.detail_text.clear()
            for chip in self.chips:
                chip.hide()
            if changed:
                self.history.set_repo(None)
                self.issue_widget.set_repo(None)
            return
        self.repo_title.setText(repo["name"])
        self.repo_title.setToolTip(repo["full_name"])
        desc = repo["full_name"] + "   /   " + (repo.get("description") or "暂无仓库描述")
        self.repo_description.setText(desc.replace("\n", " "))
        self.repo_description.setToolTip(desc)
        chip_texts = [VISIBILITY_NAMES[visibility_of(repo)] + "仓库", repo.get("language") or "未标注语言",
                      "默认分支 / " + repo.get("default_branch", "main"), f"★ {repo.get('stargazers_count', 0)}   ·   Fork {repo.get('forks_count', 0)}"]
        for chip, text in zip(self.chips, chip_texts):
            chip.setText(text)
            chip.show()
        self.detail_text.setPlainText(
            f"名称: {repo['full_name']}\n\n描述: {repo.get('description') or '(无)'}\n\n"
            f"可见性: {VISIBILITY_NAMES[visibility_of(repo)]}\n"
            f"主页: {repo.get('homepage') or '(无)'}\n默认分支: {repo['default_branch']}\n"
            f"创建时间: {repo.get('created_at', '')}\n更新时间: {repo.get('updated_at', '')}\n"
            f"大小: {repo.get('size', 0)} KB\n开放 Issues / PR 数: {repo.get('open_issues_count', 0)}\n\n"
            f"URL: {repo['html_url']}\n")
        if changed:
            self.history.set_repo(repo)
            self.issue_widget.set_repo(repo["full_name"])
            self._tab_changed(self.tabs.currentIndex())
        else:
            self.history.repo = repo

    def _tab_changed(self, index):
        if index == 2 and self.issue_widget.repo and not self.issue_widget.loaded:
            self.issue_widget.load()

    def _update_visibility_controls(self):
        repo = self.current_repo()
        reason = "请先选择仓库"
        text = "可见性"
        if repo:
            text = "可见性：" + VISIBILITY_NAMES[visibility_of(repo)]
            reason = visibility_block_reason(repo)
            if repo["id"] in self._visibility_pending:
                reason = "正在核对或更新此仓库的可见性"
                text = "可见性：处理中…"
            elif repo["id"] in self._visibility_uncertain:
                reason = "上次请求结果尚未确认，请先刷新仓库列表"
                text = "可见性：待核对"
        self.visibility_button.setText(text)
        self.visibility_button.setEnabled(bool(repo) and not reason)
        self.visibility_action.setEnabled(bool(repo) and not reason)
        self.visibility_button.setToolTip(reason or "更改此仓库的公开 / 私有状态")
        self.visibility_action.setToolTip(reason)

    def _invalidate_repo_list_request(self):
        # A list request started before this update must not restore stale metadata.
        self._repos_generation += 1
        if self._repo_worker and self._repo_worker in self._workers:
            self._repo_worker.requestInterruption()
        self._repo_worker = None

    def _apply_repo_update(self, data):
        self._invalidate_repo_list_request()
        self.repos = [dict(repo, **data) if repo["id"] == data["id"] else repo for repo in self.repos]
        self.fill_list()

    @staticmethod
    def _valid_visibility_response(data, repo):
        return (isinstance(data, dict) and data.get("id") == repo["id"]
                and isinstance(data.get("full_name"), str) and bool(data["full_name"])
                and isinstance(data.get("private"), bool))

    def change_visibility(self):
        repo = self.current_repo()
        if not repo or repo["id"] in self._visibility_pending or repo["id"] in self._visibility_uncertain:
            return
        reason = visibility_block_reason(repo)
        if reason:
            QMessageBox.information(self, "无法切换", reason)
            return
        repo = dict(repo)
        self._visibility_pending.add(repo["id"])
        self._update_visibility_controls()
        self.statusBar().showMessage("正在核对 " + repo["full_name"] + " 的可见性…")
        self.api("GET", f"{API}/repos/{repo['full_name']}",
                 callback=lambda d, e: self._visibility_ready(repo, d, e))

    def _visibility_ready(self, requested, data, err):
        selected = self.current_repo()
        if not selected or selected["id"] != requested["id"]:
            self._visibility_pending.discard(requested["id"])
            self._update_visibility_controls()
            return
        if err or not self._valid_visibility_response(data, requested):
            self._visibility_pending.discard(requested["id"])
            self._update_visibility_controls()
            QMessageBox.warning(self, "无法读取当前状态", visibility_error_hint(err or "仓库身份或可见性信息不完整，请刷新后重试"))
            return
        self._apply_repo_update(data)
        reason = visibility_block_reason(data)
        if reason:
            self._visibility_pending.discard(requested["id"])
            self._update_visibility_controls()
            QMessageBox.information(self, "无法切换", reason)
            return
        generation = self._account_generation
        dialog = VisibilityDialog(self, data)
        accepted = dialog.exec_() == QDialog.Accepted
        target = dialog.target_visibility()
        dialog.deleteLater()
        if (not accepted or target == visibility_of(data) or generation != self._account_generation):
            self._visibility_pending.discard(requested["id"])
            self._update_visibility_controls()
            return
        self.statusBar().showMessage("正在将 " + data["full_name"] + " 切换为" + VISIBILITY_NAMES[target] + "…")
        self.api("PATCH", f"{API}/repos/{data['full_name']}", json_data={"private": target == "private"},
                 callback=lambda d, e: self._visibility_written(data, target, d, e))

    def _visibility_written(self, repo, target, result, write_error):
        # Read back even after a timeout: the server may already have applied the write.
        self.statusBar().showMessage("正在核对 GitHub 上的实际可见性…")
        self.api("GET", f"{API}/repos/{repo['full_name']}",
                 callback=lambda d, e: self._visibility_verified(repo, target, result, write_error, d, e))

    def _visibility_verified(self, repo, target, written, write_error, actual, read_error):
        self._visibility_pending.discard(repo["id"])
        confirmed = actual if not read_error and self._valid_visibility_response(actual, repo) else None
        # A successful PATCH response also confirms the state if the follow-up read fails.
        if confirmed is None and not write_error and self._valid_visibility_response(written, repo):
            confirmed = written
        if confirmed is None:
            self._invalidate_repo_list_request()
            self._visibility_uncertain.add(repo["id"])
            self._update_visibility_controls()
            QMessageBox.warning(self, "切换结果待核对",
                "尚未确认请求是否已生效，当前保留上次记录。请刷新仓库列表核对后再操作。\n\n"
                + visibility_error_hint(write_error or read_error))
            return
        self._visibility_uncertain.discard(repo["id"])
        self._apply_repo_update(confirmed)
        actual_name = VISIBILITY_NAMES[visibility_of(confirmed)]
        if visibility_of(confirmed) == target:
            self.statusBar().showMessage(f"已确认 {repo['full_name']} 当前为{actual_name}仓库", 10000)
        else:
            QMessageBox.warning(self, "可见性未切换", f"{repo['full_name']} 当前仍为{actual_name}。\n\n"
                                + visibility_error_hint(write_error))

    def create_repo(self):
        if not self.user:
            self.connection_dialog()
            return
        dialog = RepoDialog(self)
        if dialog.exec_() != QDialog.Accepted:
            return
        data = dialog.get_data()
        if not data["name"]:
            QMessageBox.warning(self, "提示", "仓库名不能为空")
            return
        def completed(result, err):
            if not err:
                self.search_edit.clear()
                self._pending_repo_name = result["full_name"]
            self.on_action_result(result, err, "仓库已创建", self.load_repos)
        self.api("POST", API + "/user/repos", json_data=data, callback=completed)

    def edit_repo(self):
        repo = self.current_repo()
        if not repo:
            return
        dialog = RepoDialog(self, repo=repo)
        if dialog.exec_() == QDialog.Accepted:
            data = dialog.get_data()
            data.pop("auto_init", None)
            self.api("PATCH", f"{API}/repos/{repo['full_name']}", json_data=data,
                      callback=lambda d, e: self.on_action_result(d, e, "仓库信息已更新", self.load_repos))

    def delete_repo(self):
        repo = self.current_repo()
        if not repo:
            return
        result = QMessageBox.warning(self, "删除仓库",
            f"确定永久删除 {repo['full_name']}？\n仓库内容、Issues 和相关数据无法恢复。",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if result == QMessageBox.Yes:
            self.api("DELETE", f"{API}/repos/{repo['full_name']}",
                      callback=lambda d, e: self.on_action_result(d, e, "仓库已删除", self.load_repos))

    def open_repo(self):
        repo = self.current_repo()
        if repo and repo.get("html_url", "").startswith("https://github.com/"):
            webbrowser.open(repo["html_url"])

    def closeEvent(self, event):
        if self._workers:
            self._closing = True
            self.history.cancel()
            for worker in self._workers:
                worker.requestInterruption()
            self.setEnabled(False)
            self.statusBar().showMessage("正在结束后台请求，完成后自动关闭…")
            event.ignore()
        else:
            event.accept()


if __name__ == "__main__":
    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)
    app = QApplication(sys.argv)
    app.setApplicationName("GitHub Desk")
    app.setStyle("Fusion")
    app.setStyleSheet(STYLE)
    window = MainWindow()
    window.show()
    sys.exit(app.exec_())
