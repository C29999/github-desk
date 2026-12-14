# -*- coding: utf-8 -*-
"""BOSS 投递页面：嵌入 BOSS 直聘、注入桌面版助手、在 Python 侧调用模型。

设计要点：
- QWebEngineProfile 使用固定磁盘目录，登录状态跨重启保留。
- 助手脚本通过 QWebEngineScript 注入；脚本自身做单例与路由切换保护。
- 模型的 HTTP 请求由 Python 的 QNetworkAccessManager 发出，API Key 只存在
  本机 QSettings，不进入网页 localStorage，也不写日志。
- 每次运行有独立 run token；停止后即使旧模型响应返回，也会被丢弃，JS 在
  点击「立即沟通」前还会再检查一次运行令牌。
"""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from typing import Optional

from PyQt5.QtCore import (
    QObject,
    QSettings,
    QSize,
    QStandardPaths,
    Qt,
    QTimer,
    QUrl,
    pyqtSignal,
    pyqtSlot,
)
from PyQt5.QtGui import QColor, QFont
from PyQt5.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest
from PyQt5.QtWebChannel import QWebChannel
from PyQt5.QtWebEngineWidgets import (
    QWebEnginePage,
    QWebEngineProfile,
    QWebEngineScript,
    QWebEngineSettings,
    QWebEngineView,
)
from PyQt5.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from boss_rules import (
    DAILY_MIN,
    MONTHLY_MIN,
    SYSTEM_PROMPT,
    build_prompt,
    judge_locally,
    load_prompt,
    needs_direction_review,
    parse_verdict,
    salary_to_dict,
)


PROJECT_DIR = Path(__file__).resolve().parent
AGENT_FILE = PROJECT_DIR / "assets" / "boss_agent.js"
DEFAULT_URL = "https://www.zhipin.com/web/geek/jobs?city=100010000&query=%E5%B5%8C%E5%85%A5%E5%BC%8F"
CHAT_URL = "https://www.zhipin.com/web/geek/chat"

BOSS_STYLE = """
QWidget#bossPage { background: #f4f7fc; }
QLabel#bossTitle { font-size: 26px; font-weight: 700; color: #182d4c; }
QLabel#bossSub { color: #7e8ca2; font-size: 12px; }
QLabel#bossChip { color: #50719c; background: #e8eef9; border-radius: 6px; padding: 5px 10px; font-size: 11px; font-weight: 600; }
QLabel#bossChip[state="ready"] { color: #1f7a5c; background: #e2f5ed; }
QLabel#bossChip[state="running"] { color: #ffffff; background: #3974ed; }
QLabel#bossChip[state="error"] { color: #a63a4a; background: #fbe7ea; }
QLabel#bossHint { color: #8d9bb0; font-size: 11px; }
QLabel#bossStats { color: #3a5275; font-size: 12px; font-weight: 600; }
QFrame#bossCard { background: #ffffff; border: 1px solid #e0e7f1; border-radius: 10px; }
QPushButton#bossPrimary { background: #3974ed; border-color: #3974ed; color: white; font-weight: 600; padding: 9px 18px; }
QPushButton#bossPrimary:hover { background: #2c65d7; }
QPushButton#bossPrimary:disabled { background: #a3b9e4; border-color: #a3b9e4; }
QPushButton#bossDanger { color: #c23b4e; font-weight: 600; padding: 9px 16px; }
QPushButton#bossDanger:disabled { color: #c9b3b8; }
QPushButton#bossTool { padding: 7px 11px; }
QLineEdit#bossUrl { background: #f7f9fd; border: 1px solid #dce4f0; padding: 7px 10px; }
QTableWidget#bossResults { background: white; border: 1px solid #e0e7f1; border-radius: 8px; gridline-color: #eef2f8; outline: 0; }
QTableWidget#bossResults::item { padding: 5px; }
QHeaderView::section { background: #f7f9fd; color: #6d7f99; border: none; border-bottom: 1px solid #e5ebf4; padding: 6px; font-size: 11px; font-weight: 600; }
QPlainTextEdit#bossLog { background: #fbfcfe; border: 1px solid #e0e7f1; border-radius: 8px; font-family: Consolas, "Microsoft YaHei UI"; font-size: 11px; }
"""


class BossSettings:
    """本机配置。API Key 只写入 QSettings，不进入网页存储。"""

    DEFAULTS = {
        "api_url": "https://wetoken.shop/v1/chat/completions",
        "model": "gpt-6.2-astra",
        "api_key": "",
        "max_jobs": 10,
        "interval_ms": 2500,
        "prompt": "",
    }

    def __init__(self, backend=None, defaults: Optional[dict] = None):
        self.backend = backend if backend is not None else QSettings("GitHubDesk", "BossDelivery")
        self.defaults = dict(self.DEFAULTS)
        if defaults:
            self.defaults.update(defaults)
        if not self._value("prompt", ""):
            self.set("prompt", load_prompt())
        if not self._value("api_key", ""):
            env_key = os.environ.get("BOSS_API_KEY", "").strip()
            if env_key:
                self.set("api_key", env_key)

    def _value(self, key, default=None):
        fallback = self.defaults.get(key, default)
        try:
            if isinstance(self.backend, dict):
                return self.backend.get(key, fallback)
            return self.backend.value(key, fallback)
        except Exception:
            return fallback

    def get(self, key, default=None):
        return self._value(key, default)

    def set(self, key, value):
        try:
            if isinstance(self.backend, dict):
                self.backend[key] = value
            else:
                self.backend.setValue(key, value)
                self.backend.sync()
        except Exception:
            pass

    def save(self, **values):
        for key, value in values.items():
            self.set(key, value)

    @property
    def api_url(self):
        return str(self.get("api_url", self.DEFAULTS["api_url"]) or "").strip()

    @property
    def model(self):
        return str(self.get("model", self.DEFAULTS["model"]) or "").strip()

    @property
    def api_key(self):
        try:
            if not isinstance(self.backend, dict):
                self.backend.sync()
        except Exception:
            pass
        return str(self.get("api_key", "") or "").strip()

    @property
    def max_jobs(self):
        try:
            return max(1, min(50, int(self.get("max_jobs", 10))))
        except (TypeError, ValueError):
            return 10

    @property
    def interval_ms(self):
        try:
            return max(0, min(20000, int(self.get("interval_ms", 2500))))
        except (TypeError, ValueError):
            return 2500

    @property
    def prompt(self):
        return str(self.get("prompt", "") or load_prompt())


def _extract_content(data: dict) -> str:
    if not isinstance(data, dict):
        return ""
    choices = data.get("choices")
    if not isinstance(choices, list) or not choices:
        inner = data.get("data")
        if isinstance(inner, dict):
            choices = inner.get("choices")
    if isinstance(choices, list) and choices:
        first = choices[0] or {}
        message = first.get("message") or {}
        content = message.get("content")
        if content is None:
            content = first.get("text")
        if content is not None:
            if isinstance(content, (dict, list)):
                return json.dumps(content, ensure_ascii=False)
            return str(content)
    for key in ("content", "output", "result", "answer"):
        value = data.get(key)
        if isinstance(value, str) and value.strip():
            return value
        if isinstance(value, (dict, list)):
            return json.dumps(value, ensure_ascii=False)
    return ""


class ModelClient(QObject):
    """OpenAI 兼容接口的异步客户端；请求可 abort，回调带 run token。"""

    def __init__(self, settings: BossSettings, parent=None):
        super().__init__(parent)
        self.settings = settings
        self.manager = QNetworkAccessManager(self)
        self._reply: Optional[QNetworkReply] = None

    def judge(self, payload: dict, run_id: int, request_id: str, callback):
        title = str(payload.get("title") or "")
        salary_text = str(payload.get("salary") or "")
        description = str(payload.get("description") or "")

        local = judge_locally(title, salary_text, description)
        review = (
            local["salary"].ok
            and not local["match"]
            and needs_direction_review(title, description)
        )
        api_key = self.settings.api_key if review else ""
        if not api_key:
            callback(
                run_id,
                request_id,
                {
                    "match": local["match"],
                    "reason": local["reason"],
                    "source": "rules",
                    "salary": salary_to_dict(local["salary"]),
                },
            )
            return

        url = self.settings.api_url
        if not re.match(r"^https?://", url, re.I):
            callback(
                run_id,
                request_id,
                {
                    "match": False,
                    "reason": "API 地址必须以 http:// 或 https:// 开头",
                    "source": "config",
                    "salary": salary_to_dict(local["salary"]),
                },
            )
            return

        prompt_description = (
            f"职位卡片薪资：{salary_text}\n{description}" if salary_text else description
        )
        prompt = build_prompt(self.settings.prompt, title, prompt_description)
        body = {
            "model": self.settings.model,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": prompt},
            ],
            "temperature": 0.2,
            "top_p": 0.8,
            "max_tokens": 800,
            "stream": False,
        }
        request = QNetworkRequest(QUrl(url))
        request.setHeader(QNetworkRequest.ContentTypeHeader, "application/json")
        request.setRawHeader(b"Authorization", ("Bearer " + api_key).encode("utf-8"))
        request.setTransferTimeout(30000)
        reply = self.manager.post(request, json.dumps(body, ensure_ascii=False).encode("utf-8"))
        self._reply = reply
        reply.finished.connect(lambda: self._finished(reply, run_id, request_id, callback, local))

    def _finished(self, reply, run_id, request_id, callback, local):
        if reply is not self._reply:
            reply.deleteLater()
            return
        self._reply = None
        status = reply.attribute(QNetworkRequest.HttpStatusCodeAttribute)
        error = reply.error()
        raw = bytes(reply.readAll()).decode("utf-8", "replace")
        reply.deleteLater()

        if error == QNetworkReply.OperationCanceledError:
            return
        try:
            data = json.loads(raw) if raw.strip() else {}
        except ValueError:
            data = {}

        if error != QNetworkReply.NoError and not status:
            message = self._mask(str(error))
            self._fail(callback, run_id, request_id, local, f"网络请求失败：{message}")
            return
        if status and (int(status) < 200 or int(status) >= 300):
            detail = ""
            if isinstance(data, dict):
                err = data.get("error")
                if isinstance(err, dict):
                    detail = str(err.get("message") or "")
                detail = detail or str(data.get("message") or "")
            detail = self._mask(detail)[:180]
            self._fail(
                callback,
                run_id,
                request_id,
                local,
                f"HTTP {int(status)}" + (f"：{detail}" if detail else ""),
            )
            return
        if isinstance(data, dict) and data.get("code") not in (None, 0, "0"):
            self._fail(
                callback,
                run_id,
                request_id,
                local,
                "接口返回错误：" + self._mask(str(data.get("message") or data.get("code")))[:180],
            )
            return

        content = _extract_content(data)
        if not content:
            self._fail(
                callback,
                run_id,
                request_id,
                local,
                "接口返回格式无法识别：" + self._mask(raw)[:160],
            )
            return
        match, reason = parse_verdict(content)
        callback(
            run_id,
            request_id,
            {
                "match": match,
                "reason": reason,
                "source": "ai",
                "model": self.settings.model,
                "salary": salary_to_dict(local["salary"]),
            },
        )

    def _fail(self, callback, run_id, request_id, local, reason):
        callback(
            run_id,
            request_id,
            {
                "match": False,
                "reason": self._mask(reason),
                "source": "ai",
                "salary": salary_to_dict(local["salary"]),
            },
        )

    def _mask(self, text: object) -> str:
        value = str(text or "")
        key = self.settings.api_key
        if key:
            value = value.replace(key, "***")
        value = re.sub(r"Bearer\s+[^\s\"']+", "Bearer ***", value, flags=re.I)
        value = re.sub(r"\bsk-[A-Za-z0-9_\-]{6,}", "sk-***", value)
        return value

    def abort(self):
        reply = self._reply
        self._reply = None
        if reply is not None:
            try:
                reply.abort()
            except Exception:
                pass
            reply.deleteLater()


class BossBridge(QObject):
    """QWebChannel 对象：JS 只拿得到配置摘要，拿不到 API Key。"""

    verdictReady = pyqtSignal(str, str, str)
    logMessage = pyqtSignal(str)
    jobResultMessage = pyqtSignal(str)
    stateMessage = pyqtSignal(str)
    startRequested = pyqtSignal()
    stopRequested = pyqtSignal()
    judgeRequested = pyqtSignal(str, str, str)

    @pyqtSlot(str, str, str)
    def requestJudge(self, request_id, run_id, payload_json):
        self.judgeRequested.emit(str(request_id), str(run_id), str(payload_json))

    @pyqtSlot(str)
    def log(self, text):
        self.logMessage.emit(str(text))

    @pyqtSlot(str)
    def jobResult(self, json_text):
        self.jobResultMessage.emit(str(json_text))

    @pyqtSlot(str)
    def stateChanged(self, json_text):
        self.stateMessage.emit(str(json_text))

    @pyqtSlot()
    def requestStart(self):
        self.startRequested.emit()

    @pyqtSlot()
    def requestStop(self):
        self.stopRequested.emit()


class BossDeliveryPage(QWidget):
    deliveryFinished = pyqtSignal(dict)
    agentReady = pyqtSignal(bool)

    def __init__(
        self,
        parent=None,
        settings: Optional[BossSettings] = None,
        model_client: Optional[object] = None,
        initial_url: str = DEFAULT_URL,
    ):
        super().__init__(parent)
        self.setObjectName("bossPage")
        self.setStyleSheet(BOSS_STYLE)
        self.settings = settings or BossSettings()
        self.model = model_client or ModelClient(self.settings, self)
        self.initial_url = initial_url
        self._view: Optional[QWebEngineView] = None
        self._profile: Optional[QWebEngineProfile] = None
        self._page: Optional[QWebEnginePage] = None
        self._channel: Optional[QWebChannel] = None
        self._bridge: Optional[BossBridge] = None
        self._running = False
        self._run_token = 0
        self._target = 0
        self._target_dialog = None
        self._loaded_initially = False
        self.test_mode = False
        self._pending_start_attempts = 0
        self._stats = {"greeted": 0, "skipped": 0, "failed": 0}
        self._build_ui()

    # ---------------- UI ----------------

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(26, 24, 26, 18)
        root.setSpacing(12)

        header = QHBoxLayout()
        title_box = QVBoxLayout()
        title_box.setSpacing(3)
        title_box.addWidget(self._label("BOSS 投递", "bossTitle"))
        title_box.addWidget(
            self._label(
                "全国嵌入式软硬件均投，日薪 ≥ 200 元或月薪 ≥ 4000 元。方向不明确时用模型复核。",
                "bossSub",
            )
        )
        header.addLayout(title_box, 1)
        self.chip = self._label("网页未初始化", "bossChip")
        header.addWidget(self.chip, 0, Qt.AlignVCenter)
        self.start_button = QPushButton("开始投递")
        self.start_button.setObjectName("bossPrimary")
        self.start_button.clicked.connect(self.request_delivery)
        header.addWidget(self.start_button)
        self.stop_button = QPushButton("停止")
        self.stop_button.setObjectName("bossDanger")
        self.stop_button.setEnabled(False)
        self.stop_button.clicked.connect(lambda: self.stop_delivery("用户点击停止"))
        header.addWidget(self.stop_button)
        root.addLayout(header)

        tools = QHBoxLayout()
        self.open_button = QPushButton("打开 BOSS 职位页")
        self.open_button.setObjectName("bossTool")
        self.open_button.clicked.connect(self.open_jobs)
        tools.addWidget(self.open_button)
        self.chat_button = QPushButton("打开 BOSS 消息")
        self.chat_button.setObjectName("bossTool")
        self.chat_button.clicked.connect(self.open_chat)
        tools.addWidget(self.chat_button)
        self.refresh_button = QPushButton("刷新网页")
        self.refresh_button.setObjectName("bossTool")
        self.refresh_button.clicked.connect(self.reload_page)
        tools.addWidget(self.refresh_button)
        self.settings_button = QPushButton("投递设置")
        self.settings_button.setObjectName("bossTool")
        self.settings_button.clicked.connect(self.open_settings)
        tools.addWidget(self.settings_button)
        tools.addSpacing(10)
        self.config_hint = self._label("", "bossHint")
        self.config_hint.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        tools.addWidget(self.config_hint, 1)
        root.addLayout(tools)

        self.body_splitter = QSplitter(Qt.Vertical)
        self.body_splitter.setChildrenCollapsible(False)

        browser_card = QFrame()
        browser_card.setObjectName("bossCard")
        browser_layout = QVBoxLayout(browser_card)
        browser_layout.setContentsMargins(10, 10, 10, 10)
        browser_layout.setSpacing(8)

        nav = QHBoxLayout()
        nav.setSpacing(6)
        self.back_button = QPushButton("←")
        self.back_button.setFixedWidth(34)
        self.back_button.clicked.connect(lambda: self._view and self._view.back())
        nav.addWidget(self.back_button)
        self.forward_button = QPushButton("→")
        self.forward_button.setFixedWidth(34)
        self.forward_button.clicked.connect(lambda: self._view and self._view.forward())
        nav.addWidget(self.forward_button)
        reload_button = QPushButton("⟳")
        reload_button.setFixedWidth(34)
        reload_button.clicked.connect(self.reload_page)
        nav.addWidget(reload_button)
        self.url_edit = QLineEdit(DEFAULT_URL)
        self.url_edit.setObjectName("bossUrl")
        self.url_edit.setClearButtonEnabled(True)
        self.url_edit.returnPressed.connect(self._navigate_from_bar)
        nav.addWidget(self.url_edit, 1)
        go_button = QPushButton("打开")
        go_button.clicked.connect(self._navigate_from_bar)
        nav.addWidget(go_button)
        browser_layout.addLayout(nav)

        self.web_host = QWidget()
        self.web_host.setMinimumHeight(300)
        self.web_layout = QVBoxLayout(self.web_host)
        self.web_layout.setContentsMargins(0, 0, 0, 0)
        self.web_placeholder = self._label(
            "网页组件会在打开本页时初始化。首次请在此窗口登录 BOSS，登录状态会保存在本机。",
            "bossHint",
        )
        self.web_placeholder.setAlignment(Qt.AlignCenter)
        self.web_placeholder.setWordWrap(True)
        self.web_layout.addWidget(self.web_placeholder, 1)
        browser_layout.addWidget(self.web_host, 1)
        self.body_splitter.addWidget(browser_card)

        dock = QFrame()
        dock.setObjectName("bossCard")
        dock_layout = QVBoxLayout(dock)
        dock_layout.setContentsMargins(10, 8, 10, 10)
        dock_layout.setSpacing(7)
        stats_row = QHBoxLayout()
        self.stats_label = self._label("已沟通 0 · 已跳过 0 · 失败 0", "bossStats")
        stats_row.addWidget(self.stats_label)
        stats_row.addStretch()
        self.clear_button = QPushButton("清空")
        self.clear_button.setObjectName("bossTool")
        self.clear_button.setToolTip("清空表格、日志和计数，保留已沟通记录以免重复投递")
        self.clear_button.clicked.connect(self.clear_logs)
        stats_row.addWidget(self.clear_button)
        dock_layout.addLayout(stats_row)
        log_split = QSplitter(Qt.Horizontal)
        self.result_table = QTableWidget(0, 4)
        self.result_table.setObjectName("bossResults")
        self.result_table.setHorizontalHeaderLabels(["岗位", "卡片薪资", "判定理由", "沟通结果"])
        self.result_table.verticalHeader().setVisible(False)
        self.result_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.result_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.result_table.setAlternatingRowColors(False)
        header_view = self.result_table.horizontalHeader()
        header_view.setSectionResizeMode(0, QHeaderView.Stretch)
        header_view.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        header_view.setSectionResizeMode(2, QHeaderView.Stretch)
        header_view.setSectionResizeMode(3, QHeaderView.ResizeToContents)
        log_split.addWidget(self.result_table)
        self.log_text = QPlainTextEdit()
        self.log_text.setObjectName("bossLog")
        self.log_text.setReadOnly(True)
        self.log_text.setMaximumBlockCount(3000)
        log_split.addWidget(self.log_text)
        log_split.setSizes([720, 360])
        log_split.setStretchFactor(0, 3)
        log_split.setStretchFactor(1, 2)
        dock_layout.addWidget(log_split, 1)
        self.body_splitter.addWidget(dock)
        self.body_splitter.setSizes([560, 240])
        self.body_splitter.setStretchFactor(0, 4)
        self.body_splitter.setStretchFactor(1, 1)
        root.addWidget(self.body_splitter, 1)

        self._update_config_hint()
        self._update_controls()
        if self.settings.api_key:
            self._log("页面已就绪。API Key 已保存在本机，登录 BOSS 后即可开始投递。")
        else:
            self._log("页面已就绪。未配置 Key，仅按本地规则筛选嵌入式软硬件岗位。")

    @staticmethod
    def _label(text, object_name="", word_wrap=False):
        label = QLabel(text)
        if object_name:
            label.setObjectName(object_name)
        label.setWordWrap(word_wrap)
        return label

    def _update_config_hint(self):
        key_state = "Key 已保存（本机）" if self.settings.api_key else "Key 未配置"
        model = self.settings.model or "未设置模型"
        self.config_hint.setText(f"API：{self.settings.api_url}   ·   模型：{model}   ·   {key_state}")

    def _set_chip(self, text, state=""):
        self.chip.setText(text)
        self.chip.setProperty("state", state)
        self.chip.style().unpolish(self.chip)
        self.chip.style().polish(self.chip)

    def _update_controls(self):
        running = self._running
        self.start_button.setEnabled(not running and self._target_dialog is None)
        self.clear_button.setEnabled(not running and self._target_dialog is None)
        self.stop_button.setEnabled(running)
        self.start_button.setText("投递中…" if running else "开始投递")
        if running:
            self._set_chip("运行中", "running")
        elif self._view is None:
            self._set_chip("网页未初始化")
        else:
            self._set_chip("助手已注入", "ready")

    def _update_stats(self):
        goal = f"/{self._target}" if self._target else ""
        self.stats_label.setText(
            f"已沟通 {self._stats.get('greeted', 0)}{goal} · "
            f"已跳过 {self._stats.get('skipped', 0)} · "
            f"失败 {self._stats.get('failed', 0)}"
        )

    # ---------------- WebEngine ----------------

    def activate(self):
        if not self._ensure_engine():
            return
        if not self._loaded_initially:
            self._loaded_initially = True
            self._load_url(self.initial_url)
        self._view.setFocus()

    def _profile_dir(self) -> Path:
        base = QStandardPaths.writableLocation(QStandardPaths.AppDataLocation)
        if not base:
            base = str(Path.home() / ".github-desk")
        target = Path(base) / "boss-delivery"
        target.mkdir(parents=True, exist_ok=True)
        return target

    def _ensure_engine(self) -> bool:
        if self._view is not None:
            return True
        try:
            storage = self._profile_dir()
            self._profile = QWebEngineProfile("boss-delivery", self)
            self._profile.setPersistentStoragePath(str(storage / "profile"))
            self._profile.setCachePath(str(storage / "cache"))
            self._profile.setPersistentCookiesPolicy(QWebEngineProfile.ForcePersistentCookies)
            self._profile.setHttpCacheType(QWebEngineProfile.DiskHttpCache)

            self._view = QWebEngineView(self.web_host)
            self._page = QWebEnginePage(self._profile, self._view)
            self._view.setPage(self._page)
            self._channel = QWebChannel(self._page)
            self._bridge = BossBridge()
            self._bridge.judgeRequested.connect(self.handle_judge)
            self._bridge.logMessage.connect(self._log_from_js)
            self._bridge.jobResultMessage.connect(self._on_job_result)
            self._bridge.stateMessage.connect(self._on_js_state)
            self._bridge.startRequested.connect(self.request_delivery)
            self._bridge.stopRequested.connect(lambda: self.stop_delivery("页面面板停止"))
            self._channel.registerObject("boss", self._bridge)
            self._page.setWebChannel(self._channel)

            settings = self._page.settings()
            settings.setAttribute(QWebEngineSettings.JavascriptEnabled, True)
            settings.setAttribute(QWebEngineSettings.JavascriptCanOpenWindows, True)
            settings.setAttribute(QWebEngineSettings.LocalStorageEnabled, True)
            settings.setAttribute(QWebEngineSettings.PluginsEnabled, True)
            settings.setAttribute(QWebEngineSettings.FullScreenSupportEnabled, True)
            settings.setAttribute(QWebEngineSettings.AutoLoadImages, True)
            settings.setAttribute(QWebEngineSettings.PlaybackRequiresUserGesture, False)

            self._view.urlChanged.connect(self._on_url_changed)
            self._view.loadStarted.connect(self._on_load_started)
            self._view.loadFinished.connect(self._on_load_finished)
            self._view.titleChanged.connect(self._on_title_changed)

            if not self._install_scripts():
                self._log("助手脚本缺失，网页仍可登录，但无法投递。")
            self.web_placeholder.hide()
            self.web_layout.addWidget(self._view, 1)
            self._update_controls()
            self._log("网页组件已初始化，登录状态目录：" + str(storage))
            return True
        except Exception as exc:
            self._view = None
            self._log("网页组件初始化失败：" + self._mask(str(exc)))
            QMessageBox.warning(
                self,
                "网页组件不可用",
                "无法初始化 Qt WebEngine。\n\n"
                "请确认已安装 PyQtWebEngine（PyQt5 对应版本）：\n"
                "python -m pip install \"PyQtWebEngine>=5.15,<6\"",
            )
            return False

    def _install_scripts(self) -> bool:
        if self._profile is None:
            return False
        qwebchannel = self._read_resource(":/qtwebchannel/qwebchannel.js")
        if not qwebchannel:
            self._log("缺少 qwebchannel.js 资源，JS 与 Python 无法通信。")
            return False
        if not AGENT_FILE.exists():
            self._log("缺少 assets/boss_agent.js。")
            return False
        agent = AGENT_FILE.read_text(encoding="utf-8")
        config = self._js_config()
        bootstrap = (
            "window.__BOSS_DESKTOP_CONFIG__ = "
            + json.dumps(config, ensure_ascii=False)
            + ";\n"
        )
        self._add_script("qtwebchannel", qwebchannel, QWebEngineScript.DocumentCreation)
        self._add_script("boss-desktop-config", bootstrap, QWebEngineScript.DocumentReady)
        self._add_script("boss-desktop-agent", agent, QWebEngineScript.DocumentReady)
        return True

    @staticmethod
    def _read_resource(path: str) -> str:
        from PyQt5.QtCore import QFile, QIODevice

        file = QFile(path)
        if not file.exists() or not file.open(QIODevice.ReadOnly):
            return ""
        try:
            return bytes(file.readAll()).decode("utf-8")
        finally:
            file.close()

    def _add_script(self, name, source, point):
        script = QWebEngineScript()
        script.setName(name)
        script.setSourceCode(source)
        script.setInjectionPoint(point)
        script.setWorldId(QWebEngineScript.MainWorld)
        script.setRunsOnSubFrames(False)
        self._profile.scripts().insert(script)

    def _js_config(self) -> dict:
        return {
            "targetJobs": self._target or self.settings.max_jobs,
            "interval": self.settings.interval_ms,
            "minDaily": DAILY_MIN,
            "minMonthly": MONTHLY_MIN,
            "hasKey": bool(self.settings.api_key),
            "model": self.settings.model,
            "apiUrl": self.settings.api_url,
            "testMode": bool(self.test_mode),
        }

    def _navigate_from_bar(self):
        text = self.url_edit.text().strip()
        if not text:
            return
        if "://" not in text:
            text = "https://" + text
        self._load_url(text)

    def _load_url(self, text: str):
        if not self._ensure_engine():
            return
        url = QUrl.fromUserInput(text)
        if not url.isValid() or url.scheme() not in ("http", "https", "file"):
            self._log("无法打开地址：" + text)
            return
        self._page.load(url)

    def open_jobs(self):
        self._load_url(DEFAULT_URL)

    def open_chat(self):
        self._load_url(CHAT_URL)

    def reload_page(self):
        if self._view is not None:
            self._view.reload()

    def _on_url_changed(self, url: QUrl):
        self.url_edit.blockSignals(True)
        self.url_edit.setText(url.toString())
        self.url_edit.blockSignals(False)

    def _on_load_started(self):
        if self._target_dialog is not None:
            self._target_dialog.reject()
        if self._running:
            self.stop_delivery("网页重新加载")
        self._set_chip("网页加载中…")

    def _on_load_finished(self, ok):
        if ok:
            self._set_chip("助手已注入", "ready")
            self._log("网页加载完成：" + self._short_url(self.url_edit.text()))
            QTimer.singleShot(500, self._probe_agent)
        else:
            self._set_chip("网页加载失败", "error")
            self._log("网页加载失败，请检查网络或登录状态。")

    def _on_title_changed(self, title):
        if title:
            self.setWindowTitle("BOSS 投递 · " + title)

    def _probe_agent(self):
        if self._page is None:
            return
        self._page.runJavaScript(
            "Boolean(window.__bossDesktopAgent && window.__bossDesktopAgent.isReady && window.__bossDesktopAgent.isReady())",
            0,
            self._on_agent_probe,
        )

    def _on_agent_probe(self, ready):
        self.agentReady.emit(bool(ready))
        if ready:
            self._set_chip("助手已注入", "ready")
        elif self.url_edit.text().startswith("http"):
            self._set_chip("等待助手注入", "")

    # ---------------- 任务控制 ----------------

    def request_delivery(self):
        """桌面和网页共用同一个数量弹窗，取消不改变上一轮结果。"""
        if self._running or self._target_dialog is not None:
            return
        dialog = QInputDialog(self)
        dialog.setWindowTitle("本次投递目标")
        dialog.setInputMode(QInputDialog.IntInput)
        dialog.setIntRange(1, 50)
        dialog.setIntValue(self.settings.max_jobs)
        dialog.setLabelText(
            "目标投递数量（1–50）\n只计成功沟通，跳过和失败不占名额。\n"
            "搜索范围为全国。遇到重复岗位或列表用完时，点「清空」刷新，其他筛选可能重置。\n"
            "达到目标或刷新后没有新岗位时停止。"
        )
        dialog.setOkButtonText("开始投递")
        dialog.setCancelButtonText("取消")
        self._target_dialog = dialog
        self._update_controls()

        def finish(result):
            self._target_dialog = None
            target = dialog.intValue()
            dialog.deleteLater()
            self._update_controls()
            if result == QDialog.Accepted:
                self.start_delivery(target)

        dialog.finished.connect(finish)
        dialog.open()

    def start_delivery(self, target=None):
        if not self._ensure_engine():
            return
        if self._running:
            self._log("任务已在运行，忽略重复启动。")
            return
        self._update_config_hint()
        if not self.settings.api_key:
            self._log("未配置 Key，本次仅使用本地规则，跳过方向不明确的岗位。")
        self._target = self.settings.max_jobs if target is None else target
        self._run_token += 1
        self._running = True
        self._stats = {"greeted": 0, "skipped": 0, "failed": 0}
        self._update_stats()
        self._update_controls()
        self._log(f"开始投递（任务 {self._run_token}），目标成功沟通 {self._target} 个岗位。")
        self._pending_start_attempts = 0
        self._start_js()

    def _start_js(self):
        if not self._running or self._page is None:
            return
        config = json.dumps(self._js_config(), ensure_ascii=False)
        script = f"""
        (function () {{
          if (!window.__bossDesktopAgent) return "missing";
          window.__bossDesktopAgent.updateConfig({config});
          window.__bossDesktopAgent.start({self._run_token});
          return "started";
        }})()
        """
        self._page.runJavaScript(script, 0, self._on_start_js)

    def _on_start_js(self, result):
        if result == "started":
            QTimer.singleShot(3500, self._check_started)
            return
        self._pending_start_attempts += 1
        if self._pending_start_attempts >= 12:
            self._running = False
            self._update_controls()
            self._log("助手尚未注入：请打开 BOSS 职位列表页，等待页面加载完成后重试。")
            return
        QTimer.singleShot(300, self._start_js)

    def _check_started(self):
        if not self._running or self._page is None:
            return
        self._page.runJavaScript(
            "Boolean(window.__bossDesktopAgent && window.__bossDesktopAgent.isRunning())",
            0,
            self._on_started_check,
        )

    def _on_started_check(self, running):
        if not self._running or running:
            return
        self._running = False
        self._update_controls()
        self._log(
            "助手没有启动：请确认当前是 BOSS 职位列表页，且桌面桥接已连接。"
        )

    def stop_delivery(self, reason="用户停止"):
        was_running = self._running
        self._run_token += 1
        self._running = False
        try:
            self.model.abort()
        except Exception:
            pass
        if self._page is not None and was_running:
            self._page.runJavaScript(
                f"window.__bossDesktopAgent && window.__bossDesktopAgent.stop({json.dumps(reason, ensure_ascii=False)});"
            )
        if was_running:
            self._log("已停止：未完成的模型判定会被丢弃，不会再点击“立即沟通”。")
            self.deliveryFinished.emit({"running": False, "stopped": True, "reason": reason})
        self._update_controls()

    def _on_js_state(self, json_text):
        try:
            data = json.loads(json_text)
        except (ValueError, TypeError):
            return
        if str(data.get("runId")) != str(self._run_token):
            return
        running = bool(data.get("running"))
        stats = data.get("stats")
        if isinstance(stats, dict):
            self._stats = {
                "greeted": int(stats.get("greeted", 0) or 0),
                "skipped": int(stats.get("skipped", 0) or 0),
                "failed": int(stats.get("failed", 0) or 0),
            }
            self._update_stats()
        if not running and self._running:
            self._running = False
            self._update_controls()
            self.deliveryFinished.emit(data)

    def handle_judge(self, request_id, run_id, payload_json):
        try:
            run = int(run_id)
        except (TypeError, ValueError):
            run = -1
        if not self._running or run != self._run_token:
            self._emit_verdict(
                request_id,
                str(run_id),
                {"match": False, "cancelled": True, "reason": "任务已停止"},
            )
            return
        try:
            payload = json.loads(payload_json)
        except (ValueError, TypeError):
            payload = {}
        self.model.judge(payload, run, request_id, self._model_done)

    def _model_done(self, run_id, request_id, verdict):
        if not self._running or run_id != self._run_token:
            return
        self._emit_verdict(request_id, str(run_id), verdict)

    def _emit_verdict(self, request_id, run_id, verdict):
        if self._bridge is None:
            return
        clean = dict(verdict or {})
        salary = clean.get("salary")
        if hasattr(salary, "__dict__"):
            clean["salary"] = salary_to_dict(salary)
        self._bridge.verdictReady.emit(
            str(request_id), str(run_id), json.dumps(clean, ensure_ascii=False, default=str)
        )

    # ---------------- 日志 / 结果 ----------------

    def _log(self, text):
        value = self._mask(text)
        stamp = time.strftime("%H:%M:%S")
        self.log_text.appendPlainText(f"[{stamp}] {value}")
        bar = self.log_text.verticalScrollBar()
        bar.setValue(bar.maximum())

    @staticmethod
    def _short_url(value: str, limit: int = 140) -> str:
        value = str(value or "")
        return value if len(value) <= limit else value[: limit - 1] + "…"

    def _log_from_js(self, text):
        self._log(text)

    def _on_job_result(self, json_text):
        try:
            data = json.loads(json_text)
        except (ValueError, TypeError):
            return
        title = self._mask(data.get("title") or "未知岗位")
        salary = self._mask(data.get("salary") or "未读到")
        decision = str(data.get("decision") or "")
        reason = self._mask(data.get("reason") or "")
        result = str(data.get("result") or "")
        row = self.result_table.rowCount()
        self.result_table.insertRow(row)
        values = [title, salary, (decision + " · " + reason).strip(" ·"), result]
        colors = {
            "通过": QColor("#1f7a5c"),
            "跳过": QColor("#9a6a1b"),
            "失败": QColor("#a63a4a"),
            "已停止": QColor("#6d7f99"),
        }
        color = colors.get(decision)
        for column, value in enumerate(values):
            item = QTableWidgetItem(value)
            item.setToolTip(value)
            if color is not None and column in (2, 3):
                item.setForeground(color)
            self.result_table.setItem(row, column, item)
        self.result_table.scrollToBottom()

    def clear_logs(self):
        if self._running:
            return
        self.log_text.clear()
        self.result_table.setRowCount(0)
        self._target = 0
        self._stats = {"greeted": 0, "skipped": 0, "failed": 0}
        self._update_stats()
        if self._page is not None:
            self._page.runJavaScript(
                "window.__bossDesktopAgent && window.__bossDesktopAgent.clearResults()"
            )

    def _mask(self, text) -> str:
        value = str(text or "")
        key = self.settings.api_key
        if key:
            value = value.replace(key, "***")
        value = re.sub(r"Bearer\s+[^\s\"']+", "Bearer ***", value, flags=re.I)
        value = re.sub(r"\bsk-[A-Za-z0-9_\-]{6,}", "sk-***", value)
        return value

    # ---------------- 设置 ----------------

    def open_settings(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("BOSS 投递设置")
        dialog.setMinimumWidth(620)
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(22, 20, 22, 18)
        layout.setSpacing(12)
        layout.addWidget(self._label("模型与筛选规则", "emptyTitle"))
        layout.addWidget(
            self._label(
                "Key 只写入本机 QSettings，不会放进网页或日志；留空表示保持原值。",
                "muted",
                True,
            )
        )
        form = QFormLayout()
        form.setSpacing(9)
        url_edit = QLineEdit(self.settings.api_url)
        url_edit.setPlaceholderText("https://…/v1/chat/completions")
        form.addRow("API 地址", url_edit)
        model_edit = QLineEdit(self.settings.model)
        model_edit.setPlaceholderText("deepseek-chat / gpt-6.2-astra …")
        form.addRow("模型", model_edit)
        key_edit = QLineEdit()
        key_edit.setEchoMode(QLineEdit.Password)
        key_edit.setPlaceholderText("已保存；留空保持不变" if self.settings.api_key else "输入 API Key")
        form.addRow("API Key", key_edit)
        clear_key = QCheckBox("清除已保存的 Key")
        clear_key.setEnabled(bool(self.settings.api_key))
        form.addRow("", clear_key)
        max_jobs = QSpinBox()
        max_jobs.setRange(1, 50)
        max_jobs.setValue(self.settings.max_jobs)
        form.addRow("默认投递目标", max_jobs)
        interval = QSpinBox()
        interval.setRange(800, 20000)
        interval.setSingleStep(100)
        interval.setSuffix(" ms")
        interval.setValue(self.settings.interval_ms)
        form.addRow("岗位间隔", interval)
        layout.addLayout(form)
        layout.addWidget(self._label("方向不明确时的模型复核提示词（{jobTitle} / {jobDescription}）", "muted"))
        prompt_edit = QPlainTextEdit(self.settings.prompt)
        prompt_edit.setMinimumHeight(220)
        prompt_edit.setFont(QFont("Consolas", 10))
        layout.addWidget(prompt_edit, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Save).setText("保存")
        buttons.button(QDialogButtonBox.Cancel).setText("取消")
        restore = QPushButton("恢复默认提示词")
        buttons.addButton(restore, QDialogButtonBox.ResetRole)
        restore.clicked.connect(lambda: prompt_edit.setPlainText(load_prompt()))
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)

        if dialog.exec_() != QDialog.Accepted:
            return
        api_url = url_edit.text().strip()
        if api_url and not re.match(r"^https?://", api_url, re.I):
            QMessageBox.warning(self, "地址无效", "API 地址必须以 http:// 或 https:// 开头。")
            return
        new_key = ""
        if clear_key.isChecked():
            new_key = ""
        elif key_edit.text().strip():
            new_key = key_edit.text().strip()
        else:
            new_key = self.settings.api_key
        self.settings.save(
            api_url=api_url,
            model=model_edit.text().strip(),
            api_key=new_key,
            max_jobs=max_jobs.value(),
            interval_ms=interval.value(),
            prompt=prompt_edit.toPlainText().strip(),
        )
        self._update_config_hint()
        self._log("投递设置已保存（Key 仅保存在本机）。")
        if self._page is not None:
            self._page.runJavaScript(
                f"window.__bossDesktopAgent && window.__bossDesktopAgent.updateConfig({json.dumps(self._js_config(), ensure_ascii=False)});"
            )

    def shutdown(self):
        if self._running:
            self.stop_delivery("窗口关闭")
        try:
            self.model.abort()
        except Exception:
            pass
        if self._view is not None:
            self._view.stop()

    def sizeHint(self):
        return QSize(1180, 760)
