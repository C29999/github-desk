# -*- coding: utf-8 -*-
"""学习通页面：把原来的独立扫码登录浏览器并入春之雪工具库。

设计要点：
- QWebEngineProfile 使用固定磁盘目录，扫码登录后 Cookie 跨重启保留。
- 网页在首次进入「学习通」页时才初始化，避免拖慢控制台启动。
- 页面只保留浏览所需的最小工具条，外观沿用控制台的青绿配色。
"""

from __future__ import annotations

from pathlib import Path

from PyQt5.QtCore import QStandardPaths, Qt, QUrl, pyqtSignal
from PyQt5.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

try:
    from PyQt5.QtWebEngineWidgets import (
        QWebEnginePage,
        QWebEngineProfile,
        QWebEngineSettings,
        QWebEngineView,
    )
    WEBENGINE_ERROR = ""
except Exception as exc:  # PyQtWebEngine 缺失时由控制台显示安装提示
    QWebEnginePage = None
    QWebEngineProfile = None
    QWebEngineSettings = None
    QWebEngineView = None
    WEBENGINE_ERROR = str(exc)


HOME_URL = "https://i.chaoxing.com/"
WORK_URL = "https://mooc1-api.chaoxing.com/mooc-ans/mooc2/work/all-task"
EXAM_URL = "https://mooc1-api.chaoxing.com/exam-ans/exam/test/examcode/examlist"

CHAOXING_STYLE = """
QWidget#cxPage { background: transparent; }
QFrame#cxCard { background: #ffffff; border: 1px solid #d6e2df; border-radius: 11px; }
QLineEdit#cxUrl { background: #f7fbfa; border: 1px solid #cddbd8; padding: 7px 10px; }
QPushButton#cxTool { padding: 6px 11px; }
QPushButton#cxPrimary { background: #154f48; border-color: #154f48; color: white; font-weight: 600; padding: 7px 15px; }
QPushButton#cxPrimary:hover { background: #1d635b; border-color: #1d635b; }
QLabel#cxChip { color: #276654; background: #e2f4e9; border-radius: 9px; padding: 4px 10px; font-size: 11px; font-weight: 600; }
QLabel#cxChip[state="busy"] { color: #7a5510; background: #fdf3dc; }
QLabel#cxChip[state="error"] { color: #9c2f38; background: #fbe7e9; }
QLabel#cxHint { color: #566d70; font-size: 12px; }
#cxTranscript { background: #f8fbfa; border: 1px solid #d6e2df; border-radius: 8px; padding: 9px; font-size: 14px; }
#cxCard QListWidget, #cxCard QPlainTextEdit { background: #f8fbfa; border: 1px solid #d6e2df; border-radius: 7px; padding: 5px; font-size: 13px; }
#cxCard QListWidget::item { padding: 6px; }
#cxCard QListWidget::item:selected { background: #def1ea; color: #163b35; border-radius: 5px; }
#cxPage QPushButton:disabled { color: #8ca59f; background: #f4f7f6; border-color: #dde9e5; }
#cxPage QPushButton:checked { color: #154f48; background: #def1ea; }
"""


if QWebEnginePage is not None:

    class ChaoxingWebPage(QWebEnginePage):
        """让 target=_blank 的链接继续在当前窗口打开。"""

        def acceptNavigationRequest(self, url, nav_type, is_main_frame):
            return True

        def createWindow(self, _window_type):
            return self

else:
    ChaoxingWebPage = None


class ChaoxingPage(QWidget):
    """控制台内的学习通浏览页。"""

    statusChanged = pyqtSignal(str)
    titleChanged = pyqtSignal(str)

    def __init__(self, parent=None, home_url: str = HOME_URL, boss=None):
        super().__init__(parent)
        self.setObjectName("cxPage")
        self.setStyleSheet(CHAOXING_STYLE)
        self.home_url = home_url
        self._view = None
        self._profile = None
        self._page = None
        self._loaded = False
        self.assistant = None
        if QWebEngineView is not None:
            from chaoxing_assistant import StudyPanel
            self.assistant = StudyPanel(boss, self)
        self._build_ui()

    # ---------------- UI ----------------

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(10)

        bar = QHBoxLayout()
        bar.setSpacing(6)

        self.back_button = self._tool_button("←", "后退", self.go_back)
        self.forward_button = self._tool_button("→", "前进", self.go_forward)
        self.reload_button = self._tool_button("⟳", "刷新", self.reload)
        self.home_button = self._tool_button("首页", "返回学习通首页", self.go_home)
        for button in (self.back_button, self.forward_button, self.reload_button):
            button.setFixedWidth(36)
        bar.addWidget(self.back_button)
        bar.addWidget(self.forward_button)
        bar.addWidget(self.reload_button)
        bar.addWidget(self.home_button)
        for name, url in (("我的作业", WORK_URL), ("我的考试", EXAM_URL)):
            bar.addWidget(self._tool_button(name, name, lambda _, target=url: self.load_url(target)))

        self.url_edit = QLineEdit()
        self.url_edit.setObjectName("cxUrl")
        self.url_edit.setPlaceholderText("输入学习通网址后回车，例如 https://i.chaoxing.com/")
        self.url_edit.setClearButtonEnabled(True)
        self.url_edit.returnPressed.connect(self.navigate_from_bar)
        bar.addWidget(self.url_edit, 1)

        self.go_button = QPushButton("打开")
        self.go_button.setObjectName("cxPrimary")
        self.go_button.clicked.connect(self.navigate_from_bar)
        bar.addWidget(self.go_button)

        self.chip = QLabel("未加载")
        self.chip.setObjectName("cxChip")
        self.chip.setAlignment(Qt.AlignCenter)
        bar.addWidget(self.chip)
        root.addLayout(bar)

        card = QFrame()
        card.setObjectName("cxCard")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(8, 8, 8, 8)
        card_layout.setSpacing(0)
        self.web_host = QWidget()
        self.web_layout = QVBoxLayout(self.web_host)
        self.web_layout.setContentsMargins(0, 0, 0, 0)
        self.placeholder = QLabel(
            "进入本页后加载学习通首页。首次使用请用学习通 App 扫码登录，登录状态会保存在本机。"
            if QWebEngineView is not None
            else "未检测到 PyQtWebEngine，无法加载学习通网页。\n\n"
                 "请安装：python -m pip install \"PyQtWebEngine>=5.15,<6\"\n\n"
                 f"错误信息：{WEBENGINE_ERROR or '未知错误'}"
        )
        self.placeholder.setObjectName("cxHint")
        self.placeholder.setAlignment(Qt.AlignCenter)
        self.placeholder.setWordWrap(True)
        self.placeholder.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.web_layout.addWidget(self.placeholder, 1)
        card_layout.addWidget(self.web_host, 1)
        split = QSplitter(Qt.Horizontal)
        split.setChildrenCollapsible(False)
        split.setHandleWidth(10)
        split.addWidget(card)
        if self.assistant:
            split.addWidget(self.assistant)
            split.setSizes([1020, 390])
            split.setStretchFactor(0, 1)
            toggle = self._tool_button("学习助手", "展开或收起侧栏", self.assistant.setVisible)
            toggle.setCheckable(True)
            toggle.setChecked(True)
            bar.addWidget(toggle)
        root.addWidget(split, 1)

        self._set_engine_ready(False)

    def _tool_button(self, text: str, tip: str, slot) -> QPushButton:
        button = QPushButton(text)
        button.setObjectName("cxTool")
        button.setToolTip(tip)
        button.setCursor(Qt.PointingHandCursor)
        button.clicked.connect(slot)
        return button

    def _set_engine_ready(self, ready: bool):
        for button in (
            self.back_button,
            self.forward_button,
            self.reload_button,
            self.home_button,
            self.go_button,
        ):
            button.setEnabled(ready)
        self.url_edit.setEnabled(ready)
        self._update_history_buttons()

    def _set_chip(self, text: str, state: str = ""):
        self.chip.setText(text)
        self.chip.setProperty("state", state)
        self.chip.style().unpolish(self.chip)
        self.chip.style().polish(self.chip)

    def _update_history_buttons(self):
        if self._view is None:
            self.back_button.setEnabled(False)
            self.forward_button.setEnabled(False)
            return
        history = self._view.history()
        self.back_button.setEnabled(history.canGoBack())
        self.forward_button.setEnabled(history.canGoForward())

    # ---------------- WebEngine ----------------

    def activate(self):
        """首次进入页面时再创建 WebEngine，之后只切换焦点。"""
        if not self._ensure_engine():
            return
        if not self._loaded:
            self._loaded = True
            self.load_url(self.home_url)
        self._view.setFocus()

    def _ensure_engine(self) -> bool:
        if self._view is not None:
            return True
        if QWebEngineView is None:
            self._set_chip("组件不可用", "error")
            self.statusChanged.emit("学习通 · PyQtWebEngine 未安装")
            return False
        try:
            storage = self._profile_dir()
            self._profile = QWebEngineProfile("chaoxing", self)
            self._profile.setPersistentStoragePath(str(storage / "profile"))
            self._profile.setCachePath(str(storage / "cache"))
            self._profile.setPersistentCookiesPolicy(
                QWebEngineProfile.ForcePersistentCookies
            )
            self._profile.setHttpCacheType(QWebEngineProfile.DiskHttpCache)

            self._view = QWebEngineView(self.web_host)
            self._page = ChaoxingWebPage(self._profile, self._view)
            self._view.setPage(self._page)
            self.assistant.attach(self._page)
            self._configure_settings(self._view.settings())

            self._view.urlChanged.connect(self._on_url_changed)
            self._view.titleChanged.connect(self.titleChanged.emit)
            self._view.loadStarted.connect(self._on_load_started)
            self._view.loadProgress.connect(self._on_load_progress)
            self._view.loadFinished.connect(self._on_load_finished)
            self._page.fullScreenRequested.connect(self._on_fullscreen)

            self.placeholder.hide()
            self.web_layout.addWidget(self._view, 1)
            self._set_engine_ready(True)
            self._set_chip("待进入", "")
            self.statusChanged.emit("学习通 · 登录状态目录：" + str(storage))
            return True
        except Exception as exc:  # noqa: BLE001
            self.placeholder.setText(f"学习通网页组件初始化失败：{exc}")
            self._set_chip("初始化失败", "error")
            self.statusChanged.emit(f"学习通 · 初始化失败：{exc}")
            return False

    @staticmethod
    def _configure_settings(settings):
        for name in (
            "JavascriptEnabled",
            "JavascriptCanOpenWindows",
            "AutoLoadImages",
            "WebGLEnabled",
            "SpatialNavigationEnabled",
            "LocalStorageEnabled",
            "FullScreenSupportEnabled",
        ):
            attribute = getattr(QWebEngineSettings, name, None)
            if attribute is not None:
                settings.setAttribute(attribute, True)
        autoplay = getattr(QWebEngineSettings, "PlaybackRequiresUserGesture", None)
        if autoplay is not None:
            settings.setAttribute(autoplay, False)

    def _profile_dir(self) -> Path:
        base = QStandardPaths.writableLocation(QStandardPaths.AppDataLocation)
        if not base:
            base = str(Path.home() / ".codex-console")
        target = Path(base) / "chaoxing"
        target.mkdir(parents=True, exist_ok=True)
        return target

    # ---------------- 导航 ----------------

    def navigate_from_bar(self):
        text = self.url_edit.text().strip()
        if not text:
            return
        if not text.startswith(("http://", "https://")):
            text = "https://" + text
        self.load_url(text)

    def load_url(self, url: str):
        if self._view is None:
            return
        self._view.load(QUrl(url))

    def go_back(self):
        if self._view is not None:
            self._view.back()

    def go_forward(self):
        if self._view is not None:
            self._view.forward()

    def reload(self):
        if self._view is not None:
            self._view.reload()

    def go_home(self):
        self.load_url(self.home_url)

    # ---------------- 回调 ----------------

    def _on_url_changed(self, url: QUrl):
        self.url_edit.setText(url.toString())
        self._update_history_buttons()

    def _on_load_started(self):
        self._set_chip("加载中…", "busy")
        self.statusChanged.emit("学习通 · 页面加载中…")

    def _on_load_progress(self, value: int):
        if value < 100:
            self._set_chip(f"加载中 {value}%", "busy")

    def _on_load_finished(self, ok: bool):
        self._update_history_buttons()
        if ok:
            self._set_chip("已加载", "")
            self.statusChanged.emit("学习通 · 页面已加载")
        else:
            self._set_chip("加载失败", "error")
            self.statusChanged.emit("学习通 · 页面加载失败，可尝试刷新")

    def _on_fullscreen(self, request):
        request.accept()
        window = self.window()
        if request.toggleOn():
            window.showFullScreen()
        else:
            window.showNormal()

    def shutdown(self):
        if self.assistant:
            self.assistant.timer.stop()
            self.assistant.stop_chat()
            self.assistant.reset()
        if self._view is not None:
            try:
                self._view.stop()
            except Exception:
                pass
