"""Interactive, read-only commit graph for the GitHub desktop manager."""

import math
import webbrowser

from PyQt5.QtCore import Qt, QRectF, QPointF, pyqtSignal
from PyQt5.QtGui import QColor, QFont, QFontMetrics, QPainter, QPainterPath, QPen
from PyQt5.QtWidgets import (
    QApplication, QComboBox, QFrame, QGraphicsItem, QGraphicsScene,
    QGraphicsView, QHBoxLayout, QLabel, QLineEdit, QPushButton, QScrollArea,
    QSizePolicy, QSplitter, QStackedWidget, QTextEdit, QVBoxLayout, QWidget,
)

from git_history import author_name, commit_parents, fetch_history, format_commit_time

COLORS = ("#3974ed", "#16a394", "#9564dc", "#e39a37", "#d75e87", "#35a2c4")
ROW_HEIGHT = 66
HEADER_HEIGHT = 38


def label(text="", name=None, wrap=False):
    widget = QLabel(text)
    widget.setTextFormat(Qt.PlainText)
    if name:
        widget.setObjectName(name)
    widget.setWordWrap(wrap)
    return widget


class GraphCanvas(QGraphicsItem):
    """Paint only the visible rows; all edges come from actual parent SHAs."""

    def __init__(self, graph, width=740):
        super().__init__()
        self.setFlag(QGraphicsItem.ItemUsesExtendedStyleOption)
        self.graph = graph
        self.rows = graph["ordered"]
        self.selected = -1
        self.matches = set()
        self.graph_width = max(88, 40 + graph["lane_count"] * 24)
        self.width = max(width, self.graph_width + 470)
        self.height = HEADER_HEIGHT + ROW_HEIGHT * len(self.rows) + 52
        self.paths = []
        for edge in graph["edges"]:
            child = graph["positions"][edge["child"]]
            target = graph["positions"].get(edge["parent"])
            x1, y1 = self.point(child["lane"], child["row"])
            x2 = self.point(edge["lane"], 0)[0]
            y2 = self.point(target["lane"], target["row"])[1] if target else self.height - 28
            path = QPainterPath(QPointF(x1, y1))
            if x1 == x2:
                path.lineTo(x2, y2)
            else:
                # A short curve joins the parent's reserved vertical lane.
                bend = min(ROW_HEIGHT * .65, (y2 - y1) * .65)
                path.cubicTo(x1, y1 + bend, x2, y1 + bend * .3, x2, y1 + bend)
                path.lineTo(x2, y2)
            self.paths.append((path, edge["lane"], edge["missing"]))

    def point(self, lane, row):
        return 32 + lane * 24, HEADER_HEIGHT + row * ROW_HEIGHT + ROW_HEIGHT / 2

    def boundingRect(self):
        return QRectF(0, 0, self.width, self.height)

    def set_width(self, width):
        width = max(width, self.graph_width + 470)
        if width != self.width:
            self.prepareGeometryChange()
            self.width = width
            self.update()

    def paint(self, painter, option, widget=None):
        painter.setRenderHint(QPainter.Antialiasing)
        exposed = option.exposedRect
        first = max(0, math.floor((exposed.top() - HEADER_HEIGHT) / ROW_HEIGHT))
        last = min(len(self.rows), math.ceil((exposed.bottom() - HEADER_HEIGHT) / ROW_HEIGHT))
        message_x = self.graph_width + 8
        date_x = self.width - 230
        sha_x = self.width - 82
        body_font = QFont("Microsoft YaHei UI", 10)
        small_font = QFont("Microsoft YaHei UI", 9)
        mono_font = QFont("Consolas", 10)
        for row in range(first, last):
            top = HEADER_HEIGHT + row * ROW_HEIGHT
            color = "#eaf1ff" if row == self.selected else "#ffffff"
            if row in self.matches and row != self.selected:
                color = "#fff8e6"
            painter.fillRect(QRectF(0, top, self.width, ROW_HEIGHT), QColor(color))
            if row == self.selected:
                painter.fillRect(QRectF(0, top, 3, ROW_HEIGHT), QColor("#3974ed"))
            painter.setPen(QColor("#f0f3f8"))
            painter.drawLine(QPointF(self.graph_width, top + ROW_HEIGHT),
                             QPointF(self.width, top + ROW_HEIGHT))

        painter.fillRect(QRectF(0, 0, self.width, HEADER_HEIGHT), QColor("#f6f8fc"))
        painter.setFont(small_font)
        painter.setPen(QColor("#8591a4"))
        for x, text in [(20, "分支线路"), (message_x, "提交 / 作者"),
                        (date_x, "提交时间 · UTC+8"), (sha_x, "SHA")]:
            painter.drawText(QPointF(x, 24), text)

        painter.save()
        painter.setBrush(Qt.NoBrush)
        painter.setClipRect(QRectF(10, HEADER_HEIGHT, self.graph_width - 16,
                                  self.height - HEADER_HEIGHT))
        for path, lane, missing in self.paths:
            if not path.boundingRect().adjusted(-3, -3, 3, 3).intersects(exposed):
                continue
            pen = QPen(QColor(COLORS[lane % len(COLORS)]), 2.4)
            pen.setCapStyle(Qt.RoundCap)
            if missing:
                pen.setStyle(Qt.DashLine)
            painter.setPen(pen)
            painter.drawPath(path)
        painter.restore()

        for row in range(first, last):
            commit = self.rows[row]
            sha = commit["sha"]
            position = self.graph["positions"][sha]
            x, y = self.point(position["lane"], row)
            color = QColor(COLORS[position["lane"] % len(COLORS)])
            merge = len(commit_parents(commit)) > 1
            painter.setPen(QPen(QColor("#ffffff"), 2))
            painter.setBrush(color)
            painter.drawEllipse(QPointF(x, y), 6.5 if merge else 5.5, 6.5 if merge else 5.5)
            if merge:
                painter.setPen(Qt.NoPen)
                painter.setBrush(QColor("white"))
                painter.drawEllipse(QPointF(x, y), 2.5, 2.5)

            top = HEADER_HEIGHT + row * ROW_HEIGHT
            text_x = message_x
            branches = self.graph["labels"].get(sha, [])
            if branches:
                badge = branches[0] + (f" +{len(branches)-1}" if len(branches) > 1 else "")
                painter.setFont(small_font)
                badge = QFontMetrics(small_font).elidedText(badge, Qt.ElideRight, 112)
                badge_width = QFontMetrics(small_font).horizontalAdvance(badge) + 18
                painter.setPen(Qt.NoPen)
                tint = QColor(color)
                tint.setAlpha(23)
                painter.setBrush(tint)
                painter.drawRoundedRect(QRectF(text_x, top + 11, badge_width, 23), 5, 5)
                painter.setPen(color)
                painter.drawText(QRectF(text_x, top + 11, badge_width, 23), Qt.AlignCenter, badge)
                text_x += badge_width + 8

            painter.setFont(body_font)
            painter.setPen(QColor("#23334d"))
            subject = (commit.get("commit", {}).get("message") or "(无提交说明)").splitlines()[0]
            painter.drawText(QRectF(text_x, top + 8, max(0, date_x - text_x - 14), 28),
                             Qt.AlignVCenter, QFontMetrics(body_font).elidedText(
                                 subject, Qt.ElideRight, max(0, int(date_x - text_x - 14))))
            painter.setFont(small_font)
            painter.setPen(QColor("#8a96a8"))
            secondary = author_name(commit) + ("  ·  合并提交" if merge else "")
            painter.drawText(QRectF(message_x, top + 35, date_x - message_x - 14, 20),
                             Qt.AlignVCenter, QFontMetrics(small_font).elidedText(
                                 secondary, Qt.ElideRight, int(date_x - message_x - 14)))
            painter.setPen(QColor("#6b7a90"))
            painter.drawText(QRectF(date_x, top, 146, ROW_HEIGHT), Qt.AlignVCenter,
                             format_commit_time(commit))
            painter.setFont(mono_font)
            painter.setPen(QColor("#70829b"))
            painter.drawText(QRectF(sha_x, top, 76, ROW_HEIGHT), Qt.AlignVCenter, sha[:7])

        footer = HEADER_HEIGHT + len(self.rows) * ROW_HEIGHT
        painter.setFont(small_font)
        painter.setPen(QColor("#98a3b4"))
        missing = any(edge["missing"] for edge in self.graph["edges"])
        painter.drawText(QRectF(message_x, footer, self.width - message_x, 44), Qt.AlignVCenter,
                         "虚线继续连接尚未加载的父提交" if missing else "已到当前已加载历史的末尾")


class CommitGraphView(QGraphicsView):
    selected = pyqtSignal(object)
    opened = pyqtSignal(object)

    def __init__(self):
        super().__init__()
        self.setScene(QGraphicsScene(self))
        self.setFrameShape(QFrame.NoFrame)
        self.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        self.setBackgroundBrush(QColor("#ffffff"))
        self.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMouseTracking(True)
        self.setAccessibleName("提交分支线路图，方向键选择提交，回车在 GitHub 打开")
        self.verticalScrollBar().setSingleStep(ROW_HEIGHT)
        self.canvas = None
        self.search_text = ""

    def clear(self):
        self.canvas = None
        self.scene().clear()

    def set_graph(self, graph, preserve=False):
        old_sha = self.current_commit().get("sha") if preserve and self.current_commit() else None
        old_scroll = self.verticalScrollBar().value() if preserve else 0
        self.clear()
        self.canvas = GraphCanvas(graph, self.viewport().width())
        self.scene().addItem(self.canvas)
        self.setSceneRect(self.canvas.boundingRect())
        row = graph["positions"].get(old_sha, {}).get("row", 0)
        if self.canvas.rows:
            self.select_row(row, ensure=False)
        self.verticalScrollBar().setValue(old_scroll)
        self.find_matches(self.search_text, jump=False)

    def current_commit(self):
        if self.canvas and 0 <= self.canvas.selected < len(self.canvas.rows):
            return self.canvas.rows[self.canvas.selected]
        return None

    def select_row(self, row, ensure=True):
        if not self.canvas or not 0 <= row < len(self.canvas.rows):
            return
        self.canvas.selected = row
        self.canvas.update()
        if ensure:
            self.ensureVisible(QRectF(0, HEADER_HEIGHT + row * ROW_HEIGHT,
                                      min(self.viewport().width(), self.canvas.width), ROW_HEIGHT), 0, 14)
        commit = self.canvas.rows[row]
        self.setAccessibleDescription(f"{commit['sha'][:7]} {commit['commit']['message']}")
        self.selected.emit(commit)

    def select_sha(self, sha):
        if self.canvas and sha in self.canvas.graph["positions"]:
            self.select_row(self.canvas.graph["positions"][sha]["row"])
            return True
        return False

    def find_matches(self, text, jump=True):
        self.search_text = text.strip().casefold()
        if not self.canvas:
            return 0
        self.canvas.matches = {i for i, commit in enumerate(self.canvas.rows)
                               if self.search_text and self.search_text in (
                                   commit["sha"] + " " + commit["commit"].get("message", "") + " "
                                   + author_name(commit) + " " + " ".join(
                                       self.canvas.graph["labels"].get(commit["sha"], []))).casefold()}
        self.canvas.update()
        if self.canvas.matches and jump:
            self.select_row(min(self.canvas.matches))
        return len(self.canvas.matches)

    def next_match(self):
        if self.canvas and self.canvas.matches:
            rows = sorted(self.canvas.matches)
            self.select_row(next((row for row in rows if row > self.canvas.selected), rows[0]))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.canvas:
            self.canvas.set_width(self.viewport().width())
            self.setSceneRect(self.canvas.boundingRect())

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            point = self.mapToScene(event.pos())
            self.select_row(math.floor((point.y() - HEADER_HEIGHT) / ROW_HEIGHT), ensure=False)
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event):
        point = self.mapToScene(event.pos())
        row = math.floor((point.y() - HEADER_HEIGHT) / ROW_HEIGHT)
        if self.canvas and 0 <= row < len(self.canvas.rows):
            self.opened.emit(self.canvas.rows[row])
        super().mouseDoubleClickEvent(event)

    def mouseMoveEvent(self, event):
        point = self.mapToScene(event.pos())
        row = math.floor((point.y() - HEADER_HEIGHT) / ROW_HEIGHT)
        if self.canvas and 0 <= row < len(self.canvas.rows):
            commit = self.canvas.rows[row]
            branches = self.canvas.graph["labels"].get(commit["sha"], [])
            self.setToolTip(("分支: " + ", ".join(branches) + "\n" if branches else "")
                            + commit["commit"].get("message", "") + "\n" + commit["sha"])
        else:
            self.setToolTip("")
        super().mouseMoveEvent(event)

    def keyPressEvent(self, event):
        if self.canvas and self.canvas.rows:
            row = self.canvas.selected
            changes = {Qt.Key_Up: row - 1, Qt.Key_Down: row + 1, Qt.Key_Home: 0,
                       Qt.Key_End: len(self.canvas.rows) - 1}
            if event.key() in changes:
                self.select_row(max(0, min(len(self.canvas.rows) - 1, changes[event.key()])))
                return
            if event.key() in (Qt.Key_Return, Qt.Key_Enter) and self.current_commit():
                self.opened.emit(self.current_commit())
                return
        super().keyPressEvent(event)


class HistoryWidget(QWidget):
    def __init__(self, main):
        super().__init__()
        self.main = main
        self.repo = None
        self.snapshot = None
        self.worker = None
        self.generation = 0
        self.current = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 14, 0, 0)
        layout.setSpacing(12)
        toolbar = QHBoxLayout()
        toolbar.addWidget(label("分支", "muted"))
        self.branch_combo = QComboBox()
        self.branch_combo.setMinimumWidth(180)
        self.branch_combo.setMaximumWidth(270)
        self.branch_combo.addItem("全部分支", None)
        self.branch_combo.currentIndexChanged.connect(self._branch_changed)
        toolbar.addWidget(self.branch_combo)
        self.search = QLineEdit()
        self.search.setPlaceholderText("查找已加载提交 / 作者 / SHA")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._search)
        self.search.returnPressed.connect(self._next_match)
        toolbar.addWidget(self.search, 1)
        self.refresh_button = QPushButton("刷新历史")
        self.refresh_button.clicked.connect(lambda: self.load_history())
        toolbar.addWidget(self.refresh_button)
        layout.addLayout(toolbar)

        self.summary = label("选择左侧仓库，查看提交的分叉与合并。", "muted")
        layout.addWidget(self.summary)
        split = QSplitter(Qt.Horizontal)
        split.setChildrenCollapsible(False)
        self.stack = QStackedWidget()
        self.stack.setObjectName("graphCard")
        self.graph = CommitGraphView()
        self.graph.selected.connect(self._selected)
        self.graph.opened.connect(self._open_commit)
        self.stack.addWidget(self.graph)
        empty = QWidget()
        empty_layout = QVBoxLayout(empty)
        empty_layout.addStretch()
        mark = label("● ── ● ── ●", "emptyMark")
        mark.setAlignment(Qt.AlignCenter)
        empty_layout.addWidget(mark)
        self.empty_title = label("提交历史，从这里开始", "emptyTitle")
        self.empty_title.setAlignment(Qt.AlignCenter)
        empty_layout.addWidget(self.empty_title)
        self.empty_body = label("连接 GitHub 后，从左侧选择一个仓库。", "muted", True)
        self.empty_body.setAlignment(Qt.AlignCenter)
        empty_layout.addWidget(self.empty_body)
        empty_layout.addStretch()
        self.stack.addWidget(empty)
        self.stack.setCurrentIndex(1)
        self.stack.setMinimumWidth(400)
        split.addWidget(self.stack)

        details_scroll = QScrollArea()
        details_scroll.setWidgetResizable(True)
        details_scroll.setFrameShape(QFrame.NoFrame)
        details_scroll.setMinimumWidth(236)
        details_scroll.setMaximumWidth(400)
        details = QWidget()
        details.setObjectName("detailCard")
        details_scroll.setWidget(details)
        dl = QVBoxLayout(details)
        dl.setContentsMargins(18, 18, 18, 18)
        dl.setSpacing(8)
        dl.addWidget(label("COMMIT DETAILS", "eyebrow"))
        self.commit_title = label("选择一次提交", "detailTitle", True)
        dl.addWidget(self.commit_title)
        self.commit_kind = label("实心圆为提交 · 空心圆为合并", "muted", True)
        dl.addWidget(self.commit_kind)
        self.message = QTextEdit()
        self.message.setReadOnly(True)
        self.message.setObjectName("commitMessage")
        self.message.setFixedHeight(76)
        self.message.setPlaceholderText("完整的提交说明会显示在这里。")
        dl.addWidget(self.message)
        self.fields = {}
        for key, caption in [("author", "作者"), ("time", "提交时间 · UTC+8"), ("sha", "完整 SHA")]:
            dl.addWidget(label(caption, "eyebrow"))
            value = label("—", "mono" if key == "sha" else None, True)
            value.setTextInteractionFlags(Qt.TextSelectableByMouse)
            dl.addWidget(value)
            self.fields[key] = value
        actions = QHBoxLayout()
        self.copy_button = QPushButton("复制 SHA")
        self.copy_button.clicked.connect(self._copy_sha)
        self.open_button = QPushButton("GitHub ↗")
        self.open_button.clicked.connect(lambda: self._open_commit(self.current))
        actions.addWidget(self.copy_button)
        actions.addWidget(self.open_button)
        dl.addLayout(actions)
        dl.addWidget(label("父提交", "eyebrow"))
        self.parent_box = QVBoxLayout()
        dl.addLayout(self.parent_box)
        dl.addStretch()
        dl.addWidget(label("时间来自 Git 提交记录。线路按父子关系排列，最新提交通常在上方。", "fine", True))
        split.addWidget(details_scroll)
        split.setStretchFactor(0, 1)
        split.setStretchFactor(1, 0)
        split.setSizes([850, 280])
        layout.addWidget(split, 1)

        bottom = QHBoxLayout()
        self.notice = label("实线 = 已加载关系    虚线 = 更早的父提交尚未加载", "fine", True)
        bottom.addWidget(self.notice, 1)
        self.more_button = QPushButton("加载更早提交")
        self.more_button.clicked.connect(lambda: self.load_history(more=True))
        bottom.addWidget(self.more_button)
        layout.addLayout(bottom)
        self._clear_details()
        self._buttons(False)

    def cancel(self):
        self.generation += 1
        if self.worker:
            self.worker.requestInterruption()
            self.worker = None

    def set_repo(self, repo):
        self.cancel()
        self.repo = repo
        self.snapshot = None
        self.graph.clear()
        self._clear_details()
        self.branch_combo.blockSignals(True)
        self.branch_combo.clear()
        self.branch_combo.addItem("全部分支", None)
        self.branch_combo.blockSignals(False)
        self.search.clear()
        self._buttons(False)
        if repo:
            self.load_history()
        else:
            self.summary.setText("选择左侧仓库，查看提交的分叉与合并。")
            self._empty("提交历史，从这里开始", "连接 GitHub 后，从左侧选择一个仓库。")

    def _buttons(self, loading):
        self.refresh_button.setEnabled(bool(self.repo) and not loading)
        self.more_button.setEnabled(bool(self.snapshot and self.snapshot["next_pages"]) and not loading)
        self.more_button.setText("加载中…" if loading else "加载更早提交")
        self.branch_combo.setEnabled(bool(self.repo))

    def _empty(self, title, body):
        self.empty_title.setText(title)
        self.empty_body.setText(body)
        self.stack.setCurrentIndex(1)

    def _branch_changed(self):
        if not self.repo:
            return
        self.snapshot = None
        self.graph.clear()
        self._clear_details()
        self.load_history()

    def load_history(self, more=False):
        if not self.repo or (more and not self.snapshot):
            return
        self.cancel()
        generation = self.generation
        repo = dict(self.repo)
        selected = self.branch_combo.currentData()
        previous = self.snapshot if more else None
        token = self.main.token
        self._buttons(True)
        self.summary.setText("正在读取真实提交关系…" if not more else "正在加载更早的提交…")
        if not self.snapshot:
            self._empty("正在绘制提交线路", "正在读取分支和提交记录，请稍候。")

        def operation(cancelled):
            from git_history import GithubClient
            client = GithubClient(token, cancelled)
            try:
                return fetch_history(client, repo["full_name"], repo["default_branch"], selected, previous)
            finally:
                client.close()

        self.worker = self.main.run_job(operation, lambda data, err: self._loaded(generation, data, err, more))

    def _loaded(self, generation, data, err, more):
        if generation != self.generation:
            return
        self.worker = None
        if err:
            if self.snapshot:
                self.summary.setText("加载失败，仍显示上次成功读取的历史。")
                self.notice.setText(str(err) + " · 可刷新或重试加载")
            else:
                self.summary.setText("历史加载失败")
                self._empty("暂时无法读取提交", str(err) + "\n可点击「刷新历史」重试。")
            self._buttons(False)
            return
        self.snapshot = data
        self.branch_combo.blockSignals(True)
        self.branch_combo.clear()
        self.branch_combo.addItem(f"全部分支 ({len(data['branches'])})", None)
        for branch in sorted(data["branches"], key=lambda b: (b["name"] != self.repo["default_branch"], b["name"])):
            name = branch["name"]
            self.branch_combo.addItem(name + ("  ·  默认" if name == self.repo["default_branch"] else ""), name)
        self.branch_combo.setCurrentIndex(max(0, self.branch_combo.findData(data["selected_branch"])))
        self.branch_combo.blockSignals(False)
        if data["commits"]:
            self.stack.setCurrentIndex(0)
            self.graph.set_graph(data["graph"], preserve=more)
        else:
            self.graph.clear()
            self._clear_details()
            self._empty("这个仓库还没有提交", "创建第一个提交后，这里就会出现分支线路。")
        merges = sum(len(commit_parents(c)) > 1 for c in data["commits"])
        scope = data["selected_branch"] or "全部分支"
        self.summary.setText(f"已加载 {len(data['commits'])} 次提交  ·  {merges} 次合并  ·  {scope}")
        missing = sum(edge["missing"] for edge in data["graph"]["edges"])
        hint = ("还有更早的记录，点击右侧继续加载。" if data["next_pages"] else "当前范围的历史已全部加载。")
        if missing:
            hint += f" {missing} 条虚线指向尚未加载的父提交。"
        if len(data["branches"]) == 1:
            hint += " 此仓库当前只有 1 个分支。"
        self.notice.setText(hint)
        self._buttons(False)
        if self.search.text():
            self._search(self.search.text(), jump=False)

    def _search(self, text, jump=True):
        count = self.graph.find_matches(text, jump)
        if text.strip():
            self.search.setToolTip(f"已加载记录中找到 {count} 项；回车跳到下一项。线路保持完整。")
            self.summary.setText(f"已加载记录中找到 {count} 项  ·  回车跳到下一项  ·  线路保持完整")
        elif self.snapshot:
            self.summary.setText(f"已加载 {len(self.snapshot['commits'])} 次提交  ·  "
                                 + (self.snapshot["selected_branch"] or "全部分支"))

    def _next_match(self):
        self.graph.next_match()

    def _clear_parents(self):
        while self.parent_box.count():
            item = self.parent_box.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

    def _clear_details(self):
        self.current = None
        self.commit_title.setText("选择一次提交")
        self.commit_kind.setText("实心圆为提交 · 空心圆为合并")
        self.message.clear()
        for field in self.fields.values():
            field.setText("—")
        self._clear_parents()
        self.copy_button.setEnabled(False)
        self.open_button.setEnabled(False)

    def _selected(self, commit):
        self.current = commit
        self.commit_title.setText(commit["sha"][:7])
        parents = commit_parents(commit)
        branches = self.snapshot["graph"]["labels"].get(commit["sha"], []) if self.snapshot else []
        self.commit_kind.setText(("合并提交" if len(parents) > 1 else "初始提交" if not parents else "普通提交")
                                 + ("  ·  " + ", ".join(branches) if branches else ""))
        self.message.setPlainText(commit["commit"].get("message", ""))
        lines = commit["commit"].get("message", "").count("\n") + 1
        self.message.setFixedHeight(min(130, max(68, lines * 18 + 24)))
        self.fields["author"].setText(author_name(commit))
        self.fields["time"].setText(format_commit_time(commit))
        # Zero-width break opportunities make a 40-character SHA wrap naturally.
        self.fields["sha"].setText("\u200b".join(commit["sha"][i:i+8] for i in range(0, len(commit["sha"]), 8)))
        self.fields["sha"].setToolTip(commit["sha"])
        self.copy_button.setEnabled(True)
        self.open_button.setEnabled(bool(commit.get("html_url")))
        self._clear_parents()
        if not parents:
            self.parent_box.addWidget(label("无父提交（起点）", "muted"))
        for sha in parents:
            loaded = self.snapshot and sha in self.snapshot["graph"]["positions"]
            button = QPushButton(sha[:10] + ("  跳转 ↗" if loaded else "  尚未加载"))
            button.setToolTip(sha)
            button.setEnabled(bool(loaded))
            button.clicked.connect(lambda checked=False, target=sha: self.graph.select_sha(target))
            self.parent_box.addWidget(button)

    def _copy_sha(self):
        if self.current:
            QApplication.clipboard().setText(self.current["sha"])
            self.main.statusBar().showMessage("已复制完整提交 SHA", 3000)

    @staticmethod
    def _open_commit(commit):
        if commit and commit.get("html_url", "").startswith("https://github.com/"):
            webbrowser.open(commit["html_url"])
