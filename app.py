#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""春之雪工具库。

七个页面：
  会话监控  —— 当前会话的 token 消耗、输出速率、上下文占用（含会话排行）
  模型统计  —— 按模型聚合全部历史会话的 token 用量
  技能库    —— 本地 skills 一览
  BOSS 投递 —— 内嵌 BOSS 直聘，按嵌入式方向和薪资筛选后发起沟通
  GitHub    —— 内嵌仓库管理与提交分支图（复用 github_manager）
  学习通    —— 内嵌超星学习通，扫码登录后浏览课程、作业与考试
  串口上位机 —— ESP32-P4/C5 日志、下载模式识别与 C5 固件烧录
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from collections import deque
from datetime import datetime, timedelta
from pathlib import Path

from PyQt5.QtCore import (
    QEasingCurve,
    QPoint,
    QPointF,
    QPropertyAnimation,
    QRectF,
    QSize,
    Qt,
    QThread,
    QTimer,
    QUrl,
    QVariantAnimation,
    pyqtProperty,
    pyqtSignal,
)
from PyQt5.QtGui import (
    QColor,
    QDesktopServices,
    QFont,
    QKeySequence,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
)
from PyQt5.QtWidgets import (
    QAbstractItemView,
    QAbstractScrollArea,
    QApplication,
    QButtonGroup,
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListView,
    QMainWindow,
    QPushButton,
    QScrollArea,
    QShortcut,
    QSizePolicy,
    QSplitter,
    QStackedWidget,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

try:
    from boss_delivery import BossDeliveryPage
    BOSS_IMPORT_ERROR = ""
except Exception as exc:  # PyQtWebEngine 缺失时保留其他页面可用
    BossDeliveryPage = None
    BOSS_IMPORT_ERROR = str(exc)

try:
    from chaoxing_page import ChaoxingPage
    CHAOXING_IMPORT_ERROR = ""
except Exception as exc:  # PyQtWebEngine 缺失时保留其他页面可用
    ChaoxingPage = None
    CHAOXING_IMPORT_ERROR = str(exc)

APP_DIR = Path(__file__).resolve().parent
GITHUB_DIR = APP_DIR / "github"
if GITHUB_DIR.exists():
    sys.path.insert(0, str(GITHUB_DIR))

USER_HOME = Path(os.environ.get("USERPROFILE") or Path.home())
CODEX_HOME = Path(os.environ.get("CODEX_HOME") or (USER_HOME / ".codex"))
SESSIONS_DIR = CODEX_HOME / "sessions"
MODELS_JSON = CODEX_HOME / "wetoken-models.json"
SKILLS_DIR = CODEX_HOME / "skills"

ACCENT = "#007d73"
GREEN = "#15a05f"
AMBER = "#d98600"
RED = "#d93a45"
DIM = "#566d75"
INK = "#152f36"

PALETTE = ["#007d73", "#486ca3", "#ce844e", "#9671ad", "#79a538",
           "#56ccf2", "#9b51e0", "#6fcf97", "#c084fc", "#0ea5a5"]


# ---------------------------------------------------------------------------
# 工具函数
# ---------------------------------------------------------------------------

def fmt_int(value) -> str:
    try:
        return f"{int(value):,}"
    except (TypeError, ValueError):
        return "—"


def fmt_short(value) -> str:
    try:
        value = float(value)
    except (TypeError, ValueError):
        return "—"
    if value >= 1e8:
        return f"{value / 1e8:.2f} 亿"
    if value >= 1e4:
        return f"{value / 1e4:.1f} 万"
    return f"{value:,.0f}"


def parse_ts(raw):
    if not raw:
        return None
    try:
        return datetime.fromisoformat(str(raw).replace("Z", "+00:00")).astimezone()
    except ValueError:
        return None


def fmt_duration(seconds: float) -> str:
    seconds = max(0, int(seconds))
    hours, rem = divmod(seconds, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours} 小时 {minutes} 分"
    if minutes:
        return f"{minutes} 分 {secs} 秒"
    return f"{secs} 秒"


def elide(text: str, limit: int) -> str:
    text = re.sub(r"\s+", " ", text or "").strip()
    return text if len(text) <= limit else text[: limit - 1] + "…"


# ---------------------------------------------------------------------------
# 会话解析
# ---------------------------------------------------------------------------

class SessionData:
    """单个会话日志的增量解析器。"""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.events: list[dict] = []
        self.version = 0
        self.reset()

    def reset(self) -> None:
        self.session_id = ""
        self.cwd = ""
        self.model = ""
        self.effort = ""
        self.window = None
        self.turns = 0
        self.total = {}
        self.last = {}
        self.started = None
        self.snippet = ""
        self.last_ts = None
        self._prev_output = None
        self._prev_ts = None
        self.version += 1

    def feed_lines(self, lines) -> bool:
        changed = False
        for raw in lines:
            raw = raw.strip()
            if not raw:
                continue
            try:
                obj = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if self._handle(obj):
                changed = True
        if changed:
            self.version += 1
        return changed

    def _handle(self, obj: dict) -> bool:
        kind = obj.get("type")
        payload = obj.get("payload") or {}
        ts = parse_ts(obj.get("timestamp"))

        if kind == "session_meta":
            self.session_id = payload.get("session_id") or payload.get("id") or ""
            self.cwd = payload.get("cwd") or ""
            self.started = parse_ts(payload.get("timestamp")) or ts
            return True

        if kind == "turn_context":
            if payload.get("model"):
                self.model = payload["model"]
            if payload.get("effort"):
                self.effort = payload["effort"]
            return True

        if kind == "response_item" and not self.snippet:
            if payload.get("type") == "message" and payload.get("role") == "user":
                text = _extract_user_text(payload)
                if text:
                    self.snippet = text
                    return True

        if kind == "event_msg":
            etype = payload.get("type")
            if etype == "user_message" and not self.snippet:
                text = (payload.get("message") or "").strip()
                if text:
                    self.snippet = elide(text, 160)
                    return True
            if etype == "task_started":
                self.turns += 1
                self.started = self.started or ts
                if payload.get("model_context_window"):
                    self.window = int(payload["model_context_window"])
                return True
            if etype == "token_count":
                return self._token_count(payload, ts)
        return False

    def _token_count(self, payload: dict, ts) -> bool:
        info = payload.get("info") or {}
        total = info.get("total_token_usage") or {}
        last = info.get("last_token_usage") or {}
        window = info.get("model_context_window")
        if window:
            self.window = int(window)
        if not total and not last:
            return False

        rate = None
        if self._prev_output is not None and self._prev_ts and ts:
            delta = int(total.get("output_tokens", 0)) - self._prev_output
            dt = (ts - self._prev_ts).total_seconds()
            if delta > 0 and dt > 0.05:
                rate = delta / dt

        self.total = total or self.total
        self.last = last or self.last
        self.last_ts = ts or self.last_ts
        self._prev_output = int(total.get("output_tokens", 0))
        self._prev_ts = ts

        self.events.append({
            "ts": ts,
            "input": int(last.get("input_tokens", 0)),
            "cached": int(last.get("cached_input_tokens", 0)),
            "output": int(last.get("output_tokens", 0)),
            "total_in": int(total.get("input_tokens", 0)),
            "total_out": int(total.get("output_tokens", 0)),
            "total": int(total.get("total_tokens", 0)),
            "rate": rate,
        })
        return True

    @property
    def context_used(self) -> int:
        return int(self.events[-1]["input"]) if self.events else 0

    @property
    def context_pct(self) -> float:
        return min(100.0, self.context_used * 100.0 / self.window) if self.window else 0.0

    @property
    def cached_ratio(self) -> float:
        tin = int(self.total.get("input_tokens", 0))
        return int(self.total.get("cached_input_tokens", 0)) / tin if tin else 0.0

    @property
    def avg_rate(self) -> float:
        rates = [e["rate"] for e in self.events if e["rate"]]
        return sum(rates) / len(rates) if rates else 0.0

    @property
    def last_rate(self):
        for event in reversed(self.events):
            if event["rate"]:
                return event["rate"]
        return None

    @property
    def elapsed(self) -> float:
        if self.started and self.last_ts:
            return (self.last_ts - self.started).total_seconds()
        return 0.0


def list_sessions() -> list[Path]:
    if not SESSIONS_DIR.exists():
        return []
    return sorted(SESSIONS_DIR.rglob("*.jsonl"))


def _extract_user_text(payload: dict) -> str:
    for chunk in payload.get("content") or []:
        if chunk.get("type") != "input_text":
            continue
        text = (chunk.get("text") or "").strip()
        if not text or text.startswith("<") or text.startswith("# AGENTS"):
            continue
        if text.startswith(("# Files ", "# Referenced chats")):
            # Prefer the user's request to the attachment metadata in desktop messages.
            parts = re.split(r"(?im)^#+\s*(?:my request(?: for codex)?|我的请求)\s*[:：]?\s*$", text)
            if len(parts) > 1 and parts[-1].strip():
                text = parts[-1].strip()
            else:
                text = re.sub(r"^#[^\n]*\n?", "", text).strip()
        text = re.sub(r"\[([^\]]+)\]\(https?://[^)]+\)", r"\1", text).lstrip("# ").strip()
        if text:
            return elide(text, 160)
    return ""





def load_model_windows() -> dict:
    windows = {}
    if MODELS_JSON.exists():
        try:
            data = json.loads(MODELS_JSON.read_text(encoding="utf-8"))
            for model in data.get("models", []):
                slug, ctx = model.get("slug"), model.get("context_window")
                if slug and ctx:
                    windows[slug] = int(ctx)
        except (OSError, ValueError):
            pass
    return windows


def scan_skills() -> list:
    found = []
    if not SKILLS_DIR.exists():
        return found
    for skill_md in SKILLS_DIR.rglob("SKILL.md"):
        name, desc = skill_md.parent.name, ""
        try:
            head = skill_md.read_text(encoding="utf-8", errors="replace")[:2000]
            match = re.search(r"^---\s*$(.*?)^---\s*$", head, re.S | re.M)
            body = match.group(1) if match else head
            m = re.search(r"^name:\s*(.+)$", body, re.M)
            if m:
                name = m.group(1).strip().strip("'\"")
            d = re.search(r"^description:\s*(.+)$", body, re.M)
            if d:
                desc = d.group(1).strip().strip("'\"")
        except OSError:
            pass
        found.append({"name": name, "desc": desc, "path": skill_md.parent})
    found.sort(key=lambda s: s["name"].lower())
    return found


def scan_summary(path: Path, cache: dict | None = None) -> dict | None:
    """扫描单个会话文件，得到模型、总量和请求数等汇总信息。"""
    try:
        stat = path.stat()
    except OSError:
        return None
    key = str(path)
    if cache is not None:
        hit = cache.get(key)
        if hit and hit[0] == stat.st_mtime and hit[1] == stat.st_size:
            return dict(hit[2])

    model, cwd, snippet = "", "", ""
    started = last_active = context_used = None
    requests = 0
    total = None
    window = None

    try:
        with path.open("rb") as fh:
            for raw in fh:
                try:
                    obj = json.loads(raw)
                except (ValueError, UnicodeError):
                    continue
                kind = obj.get("type")
                payload = obj.get("payload") or {}
                event = payload.get("type")
                if kind == "session_meta":
                    cwd = payload.get("cwd") or ""
                    started = parse_ts(payload.get("timestamp") or obj.get("timestamp"))
                    continue
                if kind == "turn_context":
                    model = payload.get("model") or model
                elif kind == "response_item":
                    if event == "message" and payload.get("role") == "user" and not snippet:
                        snippet = _extract_user_text(payload)
                    if event == "message" and payload.get("role") not in ("user", "assistant"):
                        continue
                elif kind == "event_msg" and event in (
                    "user_message", "agent_message", "task_started", "task_complete",
                    "turn_started", "turn_complete", "turn_aborted", "token_count"
                ):
                    if payload.get("model_context_window"):
                        window = int(payload["model_context_window"])
                else:
                    continue
                ts = parse_ts(obj.get("timestamp"))
                if ts and (last_active is None or ts > last_active):
                    last_active = ts
                if kind == "event_msg" and event == "token_count":
                    info = payload.get("info") or {}
                    usage = info.get("total_token_usage") or {}
                    last = info.get("last_token_usage") or {}
                    if last.get("input_tokens") is not None:
                        context_used = int(last["input_tokens"])
                    if usage:
                        total = usage
                        requests += 1
                    if info.get("model_context_window"):
                        window = int(info["model_context_window"])
    except OSError:
        return None

    summary = {
        "path": path,
        "model": model,
        "cwd": cwd,
        "snippet": snippet,
        "started": started,
        "last_active": last_active,
        "context_used": context_used,
        "requests": requests,
        "input": int((total or {}).get("input_tokens", 0)),
        "output": int((total or {}).get("output_tokens", 0)),
        "cached": int((total or {}).get("cached_input_tokens", 0)),
        "total": int((total or {}).get("total_tokens", 0)),
        "window": window,
    }
    if cache is not None:
        cache[key] = (stat.st_mtime, stat.st_size, dict(summary))
    return summary


def scan_all(paths, cache: dict, progress=None, cancelled=None) -> list:
    results = []
    total = len(paths)
    for index, path in enumerate(paths, 1):
        if cancelled and cancelled():
            break
        summary = scan_summary(path, cache)
        if summary:
            results.append(summary)
        if progress and index % 5 == 0:
            progress(index, total)
    if progress:
        progress(total, total)
    return results


def session_thread_id(path: Path) -> str:
    """取 session_meta 里的 Codex thread id，用于 codex://threads/<id> 深链。"""
    try:
        with Path(path).open("rb") as fh:
            for raw in fh:
                try:
                    obj = json.loads(raw)
                except (ValueError, UnicodeError):
                    continue
                if obj.get("type") == "session_meta":
                    payload = obj.get("payload") or {}
                    return str(payload.get("session_id") or payload.get("id") or "")
    except OSError:
        return ""
    return ""


class UsageScanner(QThread):
    done = pyqtSignal(object)
    progress = pyqtSignal(int, int)

    def __init__(self, cache: dict, parent=None):
        super().__init__(parent)
        self.cache = cache

    def run(self):
        try:
            results = scan_all(list_sessions(), self.cache, self.progress.emit, self.isInterruptionRequested)
            if not self.isInterruptionRequested():
                self.done.emit(results)
        except Exception:
            self.done.emit([])


class SessionReader(QThread):
    """Read a consistent prefix; the live tail resumes at the same byte offset."""

    def __init__(self, path, parent):
        super().__init__(parent)
        self.data = SessionData(path)
        self.offset = 0
        self.partial = b""
        self.error = ""

    def run(self):
        try:
            with self.data.path.open("rb") as stream:
                size = os.fstat(stream.fileno()).st_size
                while self.offset < size and not self.isInterruptionRequested():
                    block = stream.read(min(256 * 1024, size - self.offset))
                    if not block:
                        break
                    self.offset += len(block)
                    lines = (self.partial + block).split(b"\n")
                    self.partial = lines.pop()
                    self.data.feed_lines(line.decode("utf-8", errors="replace") for line in lines)
        except (OSError, ValueError) as exc:
            self.error = str(exc)


# ---------------------------------------------------------------------------
# 组件
# ---------------------------------------------------------------------------

class SessionMenuItem(QStyledItemDelegate):
    def sizeHint(self, option, index):
        return QSize(280, 52)

    def paint(self, painter, option, index):
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        rect = option.rect.adjusted(4, 2, -4, -2)
        painter.setClipRect(rect)
        active = option.state & (QStyle.State_Selected | QStyle.State_MouseOver)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor("#e4f2ed") if active else QColor("#ffffff"))
        painter.drawRoundedRect(rect, 6, 6)
        title, detail = index.data(Qt.UserRole + 1)
        box = rect.adjusted(12, 3, -12, -3)
        font = option.font
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(QColor(INK))
        painter.drawText(box.adjusted(0, 0, 0, -18), Qt.AlignLeft | Qt.AlignVCenter,
                         painter.fontMetrics().elidedText(title, Qt.ElideRight, box.width()))
        font.setBold(False)
        font.setPixelSize(12)
        painter.setFont(font)
        painter.setPen(QColor(DIM))
        painter.drawText(box.adjusted(0, 20, 0, 0), Qt.AlignLeft | Qt.AlignVCenter,
                         painter.fontMetrics().elidedText(detail, Qt.ElideRight, box.width()))
        painter.restore()


class SessionPicker(QComboBox):
    popupClosed = pyqtSignal()

    def __init__(self):
        super().__init__()
        self.setObjectName("sessionPicker")
        view = QListView()
        view.setMouseTracking(True)
        view.setUniformItemSizes(True)
        view.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.setView(view)
        self.setItemDelegate(SessionMenuItem(view))
        self.setMaxVisibleItems(6)
        self.setMinimumHeight(38)
        self.setCursor(Qt.PointingHandCursor)
        self.turn = QVariantAnimation(self)
        self.turn.setStartValue(0.0)
        self.turn.setEndValue(180.0)
        self.turn.setDuration(150)
        self.turn.setEasingCurve(QEasingCurve.OutCubic)
        self.turn.valueChanged.connect(lambda _: self.update())
        self.slide = QPropertyAnimation(self)
        self.slide.setPropertyName(b"pos")
        self.slide.setDuration(150)
        self.slide.setEasingCurve(QEasingCurve.OutCubic)

    def showPopup(self):
        if not self.count():
            return
        super().showPopup()
        self.turn.setDirection(QVariantAnimation.Forward)
        self.turn.start()
        popup = self.view().window()
        if popup.windowType() == Qt.Popup:
            end = popup.pos()
            offset = -5 if end.y() >= self.mapToGlobal(QPoint()).y() else 5
            self.slide.stop()
            self.slide.setTargetObject(popup)
            self.slide.setStartValue(end + QPoint(0, offset))
            self.slide.setEndValue(end)
            self.slide.start()

    def hidePopup(self):
        self.slide.stop()
        super().hidePopup()
        self.turn.setDirection(QVariantAnimation.Backward)
        self.turn.start()
        self.popupClosed.emit()

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.translate(self.width() - 17, self.height() / 2)
        painter.rotate(self.turn.currentValue() or 0)
        painter.setPen(QPen(QColor(ACCENT), 1.8, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        path = QPainterPath(QPointF(-4, -2))
        path.lineTo(0, 2)
        path.lineTo(4, -2)
        painter.drawPath(path)


class Card(QFrame):
    def __init__(self, title: str, value: str = "—", sub: str = "", bar: bool = False):
        super().__init__()
        self.setObjectName("card")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 15, 18, 15)
        layout.setSpacing(5)
        self.title = QLabel(title)
        self.title.setObjectName("cardTitle")
        self.value = QLabel(value)
        self.value.setObjectName("cardValue")
        self.sub = QLabel(sub)
        self.sub.setObjectName("cardSub")
        layout.addWidget(self.title)
        layout.addWidget(self.value)
        self.bar = ContextBar() if bar else None
        if self.bar:
            self.bar.setFixedHeight(6)
            layout.addWidget(self.bar)
        layout.addWidget(self.sub)

    def set(self, value: str, sub: str = "") -> None:
        self.value.setText(value)
        self.sub.setText(sub)


class ContextBar(QWidget):
    def __init__(self):
        super().__init__()
        self.pct = 0.0
        self.setMinimumWidth(120)

    def set_pct(self, pct: float) -> None:
        self.pct = max(0.0, min(100.0, pct))
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        rect = QRectF(0, 0, self.width(), self.height())
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor("#e8ecf5"))
        painter.drawRoundedRect(rect, 3, 3)
        if self.pct > 0:
            fill = QRectF(rect)
            fill.setWidth(rect.width() * self.pct / 100.0)
            color = GREEN if self.pct < 60 else AMBER if self.pct < 85 else RED
            painter.setBrush(QColor(color))
            painter.drawRoundedRect(fill, 3, 3)


class ShareBar(QWidget):
    def __init__(self, value: float = 0.0, color: str = ACCENT):
        super().__init__()
        self.value = max(0.0, min(100.0, value))
        self.color = color
        self.setMinimumHeight(8)

    def set_value(self, value: float) -> None:
        self.value = max(0.0, min(100.0, value))
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        rect = QRectF(0, (self.height() - 6) / 2, self.width(), 6)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor("#e9edf5"))
        painter.drawRoundedRect(rect, 3, 3)
        if self.value > 0:
            fill = QRectF(rect)
            fill.setWidth(rect.width() * self.value / 100.0)
            painter.setBrush(QColor(self.color))
            painter.drawRoundedRect(fill, 3, 3)


class RateChart(QWidget):
    def __init__(self):
        super().__init__()
        self.points = deque(maxlen=240)
        self.setMinimumHeight(180)

    def reset(self) -> None:
        self.points.clear()
        self.update()

    def set_events(self, events) -> None:
        self.points.clear()
        for event in events[-240:]:
            if event["rate"]:
                self.points.append((event["ts"], float(event["rate"])))
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.fillRect(self.rect(), QColor("#ffffff"))

        left, right, top, bottom = 54, 16, 14, 26
        plot = QRectF(left, top, max(1, self.width() - left - right),
                      max(1, self.height() - top - bottom))

        painter.setPen(QPen(QColor("#eef1f7"), 1))
        for i in range(5):
            y = plot.top() + plot.height() * i / 4.0
            painter.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))

        if len(self.points) < 2:
            painter.setPen(QColor(DIM))
            painter.setFont(QFont("Microsoft YaHei UI", 9))
            painter.drawText(self.rect(), Qt.AlignCenter, "等待 Token 数据…")
            return

        values = [v for _, v in self.points]
        hi = max(values) or 1.0
        hi *= 1.15
        painter.setFont(QFont("Segoe UI", 8))
        for i in range(5):
            y = plot.top() + plot.height() * i / 4.0
            painter.setPen(QColor(DIM))
            painter.drawText(QRectF(4, y - 8, left - 10, 16),
                             Qt.AlignRight | Qt.AlignVCenter, f"{hi * (1 - i / 4.0):.0f}")

        count = len(self.points)
        step = plot.width() / max(1, count - 1)
        coords = []
        for i, (_, value) in enumerate(self.points):
            x = plot.left() + i * step
            y = plot.bottom() - (value / hi) * plot.height()
            coords.append(QPointF(x, y))

        path = QPainterPath(QPointF(coords[0].x(), plot.bottom()))
        for point in coords:
            path.lineTo(point)
        path.lineTo(coords[-1].x(), plot.bottom())
        path.closeSubpath()
        gradient = QLinearGradient(0, plot.top(), 0, plot.bottom())
        gradient.setColorAt(0.0, QColor(0, 125, 115, 74))
        gradient.setColorAt(1.0, QColor(0, 125, 115, 0))
        painter.setPen(Qt.NoPen)
        painter.setBrush(gradient)
        painter.drawPath(path)

        line = QPainterPath(coords[0])
        for point in coords[1:]:
            line.lineTo(point)
        painter.setPen(QPen(QColor(ACCENT), 2))
        painter.setBrush(Qt.NoBrush)
        painter.drawPath(line)

        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(ACCENT))
        painter.drawEllipse(coords[-1], 3.5, 3.5)

        painter.setPen(QColor(DIM))
        painter.setFont(QFont("Segoe UI", 8))
        if self.points[0][0]:
            painter.drawText(QRectF(plot.left(), plot.bottom() + 6, 90, 16), Qt.AlignLeft,
                             self.points[0][0].strftime("%H:%M:%S"))
        if self.points[-1][0]:
            painter.drawText(QRectF(plot.right() - 90, plot.bottom() + 6, 90, 16), Qt.AlignRight,
                             self.points[-1][0].strftime("%H:%M:%S"))
        painter.setPen(QColor(INK))
        painter.drawText(QRectF(plot.right() - 130, plot.top() - 4, 130, 16), Qt.AlignRight,
                         f"{values[-1]:.1f} Token/秒")


class DonutChart(QWidget):
    def __init__(self):
        super().__init__()
        self.items = []
        self._progress = 1.0
        self.placeholder = "统计中…"
        self.setMinimumHeight(240)

    def set_items(self, items, animate: bool = True) -> None:
        self.items = items
        self.placeholder = "暂无数据" if not items else ""
        if animate:
            anim = QPropertyAnimation(self, b"progress", self)
            anim.setDuration(700)
            anim.setStartValue(0.0)
            anim.setEndValue(1.0)
            anim.setEasingCurve(QEasingCurve.OutCubic)
            anim.start(QPropertyAnimation.DeleteWhenStopped)
            self._anim = anim
        else:
            self._progress = 1.0
        self.update()

    @pyqtProperty(float)
    def progress(self):
        return self._progress

    @progress.setter
    def progress(self, value):
        self._progress = value
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        total = sum(v for _, v, _ in self.items)
        size = min(self.width(), self.height()) - 40
        rect = QRectF((self.width() - size) / 2, (self.height() - size) / 2, size, size)
        inner = rect.adjusted(28, 28, -28, -28)

        if not self.items or total <= 0:
            painter.setPen(QPen(QColor("#e8ecf5"), 24))
            painter.drawArc(rect, 0, 360 * 16)
            painter.setPen(QColor(DIM))
            painter.setFont(QFont("Microsoft YaHei UI", 10))
            painter.drawText(self.rect(), Qt.AlignCenter, self.placeholder or "暂无数据")
            return

        start = 90 * 16
        for _, value, color in self.items:
            span = -int(360 * 16 * (value / total) * self._progress)
            pen = QPen(QColor(color), 26)
            pen.setCapStyle(Qt.FlatCap)
            painter.setPen(pen)
            painter.drawArc(inner, start, span)
            start += span

        painter.setPen(QColor(INK))
        painter.setFont(QFont("Microsoft YaHei UI", 15, QFont.Bold))
        painter.drawText(rect, Qt.AlignCenter, fmt_short(total))
        painter.setFont(QFont("Microsoft YaHei UI", 8))
        painter.setPen(QColor(DIM))
        painter.drawText(QRectF(rect.left(), rect.center().y() + 18, rect.width(), 16),
                         Qt.AlignHCenter, "累计 Token")


class RankingDetail(QStyledItemDelegate):
    """Draw the session subtitle or its relative usage inside a native table cell."""

    def paint(self, painter, option, index):
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        text = opt.text
        opt.text = ""
        opt.widget.style().drawControl(QStyle.CE_ItemViewItem, opt, painter, opt.widget)
        painter.save()
        box = opt.rect.adjusted(10, 6, -12, -6)
        painter.setClipRect(box)
        title_column = index.column() == 1
        align = Qt.AlignLeft if title_column else Qt.AlignRight
        font = opt.font
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(QColor(INK))
        title = painter.fontMetrics().elidedText(text, Qt.ElideRight, box.width())
        painter.drawText(box.adjusted(0, 0, 0, -15), align | Qt.AlignVCenter, title)
        detail = index.data(Qt.UserRole)
        if title_column:
            font.setBold(False)
            font.setPixelSize(12)
            painter.setFont(font)
            painter.setPen(QColor(DIM))
            subtitle = painter.fontMetrics().elidedText(detail, Qt.ElideMiddle, box.width())
            painter.drawText(box.adjusted(0, 19, 0, 0), align | Qt.AlignVCenter, subtitle)
        else:
            width = min(120, box.width())
            track = QRectF(box.right() - width, box.center().y() + 9, width, 4)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor("#e0ebe8"))
            painter.drawRoundedRect(track, 2, 2)
            track.setWidth(width * detail)
            painter.setBrush(QColor(ACCENT))
            painter.drawRoundedRect(track, 2, 2)
        painter.restore()


class SkillCard(QFrame):
    def __init__(self, skill: dict):
        super().__init__()
        self.setObjectName("skillCard")
        self.setCursor(Qt.PointingHandCursor)
        self.path = skill["path"]
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(6)
        name = QLabel(skill["name"])
        name.setObjectName("skillName")
        desc = QLabel(elide(skill["desc"] or "（无描述）", 120))
        desc.setObjectName("skillDesc")
        desc.setWordWrap(True)
        path = QLabel(str(skill["path"]))
        path.setObjectName("skillPath")
        path.setWordWrap(False)
        layout.addWidget(name)
        layout.addWidget(desc, 1)
        layout.addWidget(path)

    def mouseDoubleClickEvent(self, event):
        try:
            os.startfile(str(self.path))
        except OSError:
            pass


# ---------------------------------------------------------------------------
# 主窗口
# ---------------------------------------------------------------------------

class MainWindow(QMainWindow):
    NAV = [
        ("monitor", "会话监控"),
        ("models", "模型统计"),
        ("skills", "技能库"),
        ("boss", "BOSS 投递"),
        ("github", "GitHub 仓库"),
        ("chaoxing", "学习通"),
        ("esp", "串口上位机"),
    ]

    def __init__(self, watch: Path | None = None):
        super().__init__()
        self.setWindowTitle("春之雪工具库")
        self.setMinimumSize(1024, 660)
        area = QApplication.primaryScreen().availableGeometry()
        self.resize(min(1500, area.width() - 32), min(900, area.height() - 52))

        self.session: SessionData | None = None
        self.current_path: Path | None = None
        self.offset = 0
        self.buffer = b""
        self.windows = load_model_windows()
        self.summaries: list = []
        self.cache: dict = {}
        self._scan_thread = None
        self._readers = set()
        self._active_reader = None
        self._refresh_after_popup = False
        self._last_scan = 0.0
        self._built_version = -1
        self._tick = 0
        self.session_order = "last_active"
        self.rank_desc = True
        self.explicit_watch = watch.resolve() if watch and watch.is_file() else None
        self.gh_window = None
        self.gh_widget = None
        self.boss_page = None
        self.chaoxing_page = None

        self._build_ui()
        self._apply_style()
        if self.explicit_watch:
            self._load(self.explicit_watch)
        QTimer.singleShot(0, lambda: self._start_scan() if not self._last_scan else None)

        self.timer = QTimer(self)
        self.timer.timeout.connect(self._on_tick)
        self.timer.start(600)

    # ---- 构建 ------------------------------------------------------------

    def _build_ui(self) -> None:
        central = QWidget()
        central.setObjectName("root")
        root = QHBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        sidebar = QFrame()
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(208)
        side = QVBoxLayout(sidebar)
        side.setContentsMargins(14, 18, 14, 14)
        side.setSpacing(6)

        brand_row = QHBoxLayout()
        brand_row.setSpacing(8)
        mark = QLabel("›_")
        mark.setObjectName("brandMark")
        mark.setAlignment(Qt.AlignCenter)
        mark.setFixedSize(34, 34)
        brand_row.addWidget(mark)
        brand = QLabel("春之雪工具库")
        brand.setObjectName("brand")
        brand_row.addWidget(brand, 1)
        side.addLayout(brand_row)
        side.addSpacing(18)

        self.nav_group = QButtonGroup(self)
        self.nav_group.setExclusive(True)
        self.nav_buttons = {}
        for index, (key, text) in enumerate(self.NAV):
            button = QPushButton(text)
            button.setObjectName("nav")
            button.setCheckable(True)
            button.setCursor(Qt.PointingHandCursor)
            button.setMinimumHeight(38)
            button.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            self.nav_group.addButton(button, index)
            self.nav_buttons[key] = button
            side.addWidget(button)
        side.addStretch(1)

        self.live = QLabel("●  实时刷新")
        self.live.setObjectName("live")
        side.addWidget(self.live, 0, Qt.AlignLeft)
        root.addWidget(sidebar)

        main = QWidget()
        main.setObjectName("main")
        column = QVBoxLayout(main)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)

        self.stack = QStackedWidget()
        column.addWidget(self.stack, 1)

        self.page_monitor = self._build_monitor_page()
        self.page_models = self._build_models_page()
        self.page_skills = self._build_skills_page()
        self.page_boss = self._build_boss_page()
        self.page_github = self._build_github_page()
        self.page_chaoxing = self._build_chaoxing_page()
        self.page_esp = self._build_esp_page()
        for page in (self.page_monitor, self.page_models, self.page_skills,
                     self.page_boss, self.page_github, self.page_chaoxing, self.page_esp):
            self.stack.addWidget(page)

        bottom = QFrame()
        bottom.setObjectName("statusbar")
        status = QHBoxLayout(bottom)
        status.setContentsMargins(22, 6, 22, 6)
        self.status = QLabel("就绪")
        self.status.setObjectName("status")
        status.addWidget(self.status, 1)
        hint = QLabel("本机工作区")
        hint.setObjectName("status")
        status.addWidget(hint)
        column.addWidget(bottom)
        root.addWidget(main, 1)

        self.setCentralWidget(central)
        self.nav_group.buttonClicked[int].connect(self.switch_page)
        self.nav_buttons["monitor"].setChecked(True)
        self.stack.setCurrentIndex(0)

    def _page_shell(self, title_text: str, subtitle_text: str):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(26, 18, 26, 16)
        layout.setSpacing(14)
        header = QHBoxLayout()
        titles = QVBoxLayout()
        titles.setSpacing(2)
        title = QLabel(title_text)
        title.setObjectName("pageTitle")
        subtitle = QLabel(subtitle_text)
        subtitle.setObjectName("pageSub")
        titles.addWidget(title)
        titles.addWidget(subtitle)
        header.addLayout(titles)
        header.addStretch(1)
        layout.addLayout(header)
        return page, layout, subtitle

    def _build_monitor_page(self):
        page, layout, _ = self._page_shell(
            "会话监控", "近三天活动会话 · 选中左侧会话查看 Token 与速率明细")
        header = QHBoxLayout()
        titles = QVBoxLayout()
        titles.setSpacing(2)
        self.session_title = QLabel("未连接会话")
        self.session_title.setObjectName("sessionTitle")
        self.session_sub = QLabel("请选择会话")
        self.session_sub.setObjectName("sessionSub")
        self.session_sub.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        titles.addWidget(self.session_title)
        titles.addWidget(self.session_sub)
        header.addLayout(titles, 1)
        header.addWidget(QLabel("近三天"))
        self.monitor_sort = self._sort_selector()
        header.addWidget(self.monitor_sort)
        self.session_combo = SessionPicker()
        self.session_combo.setMinimumWidth(280)
        self.session_combo.setMaximumWidth(500)
        self.session_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.session_combo.setPlaceholderText("正在读取会话…")
        self.session_combo.setAccessibleName("近三天使用过的会话")
        self.session_combo.currentIndexChanged.connect(self._combo_changed)
        self.session_combo.popupClosed.connect(self._popup_closed, Qt.QueuedConnection)
        header.addWidget(self.session_combo, 1)
        layout.addLayout(header)

        self.cards_grid = QGridLayout()
        self.cards_grid.setHorizontalSpacing(12)
        self.cards_grid.setVerticalSpacing(10)
        self.card_total = Card("累计消耗", "—", "输入 — · 输出 —")
        self.card_total.setObjectName("leadCard")
        self.card_ctx = Card("上下文占用", "—", "— / —", bar=True)
        self.card_rate = Card("输出速率", "—", "均值 — · 缓存命中 —")
        self.card_turn = Card("会话规模", "—", "— 轮 · — 次请求")
        self.cards = [self.card_total, self.card_ctx, self.card_rate, self.card_turn]
        for index, card in enumerate(self.cards):
            self.cards_grid.addWidget(card, 0, index)
        layout.addLayout(self.cards_grid)

        chart_card = QFrame()
        chart_card.setObjectName("card")
        chart_layout = QVBoxLayout(chart_card)
        chart_layout.setContentsMargins(16, 12, 16, 10)
        chart_layout.setSpacing(4)
        chart_title = QLabel("输出速率走势（Token/秒）")
        chart_title.setObjectName("cardTitle")
        chart_layout.addWidget(chart_title)
        self.chart = RateChart()
        chart_layout.addWidget(self.chart)

        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(
            ["时间", "输入 Token", "缓存命中", "输出 Token", "上下文占比", "速率"])
        self.table.verticalHeader().setVisible(False)
        self.table.setShowGrid(False)
        self.table.setAlternatingRowColors(True)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSizeAdjustPolicy(QAbstractScrollArea.AdjustIgnored)
        header_view = self.table.horizontalHeader()
        header_view.setSectionResizeMode(QHeaderView.Stretch)
        for col in range(6):
            self.table.horizontalHeaderItem(col).setTextAlignment(
                (Qt.AlignRight if col else Qt.AlignLeft) | Qt.AlignVCenter)
        side = QFrame()
        side.setObjectName("card")
        side.setMinimumWidth(360)
        side_layout = QVBoxLayout(side)
        side_layout.setContentsMargins(14, 12, 14, 12)
        side_layout.setSpacing(8)
        tools = QHBoxLayout()
        self.rank_count = QLabel("会话列表")
        self.rank_count.setObjectName("sectionTitle")
        tools.addWidget(self.rank_count)
        tools.addStretch(1)
        self.rank_search = QLineEdit()
        self.rank_search.setPlaceholderText("搜索会话、模型或目录")
        self.rank_search.setAccessibleName("搜索会话、模型或目录")
        self.rank_search.setFixedWidth(190)
        self.rank_search.setClearButtonEnabled(True)
        self.rank_search.textChanged.connect(self._filter_ranking)
        tools.addWidget(self.rank_search)
        side_layout.addLayout(tools)

        self.ranking = QTableWidget(0, 4)
        self.ranking.setObjectName("rankTable")
        self.ranking.setHorizontalHeaderLabels(
            ["排名", "会话 / 最近使用", "上下文占用", "Token 用量"])
        self.ranking.setShowGrid(False)
        self.ranking.setWordWrap(False)
        self.ranking.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.ranking.setSelectionMode(QAbstractItemView.SingleSelection)
        self.ranking.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.ranking.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.ranking.verticalHeader().hide()
        self.ranking.verticalHeader().setDefaultSectionSize(58)
        rank_header = self.ranking.horizontalHeader()
        rank_header.setSectionResizeMode(QHeaderView.Fixed)
        rank_header.setSectionResizeMode(1, QHeaderView.Stretch)
        for col, width in [(0, 44), (2, 92), (3, 126)]:
            self.ranking.setColumnWidth(col, width)
        for col, align in enumerate([Qt.AlignCenter, Qt.AlignLeft, Qt.AlignRight, Qt.AlignRight]):
            self.ranking.horizontalHeaderItem(col).setTextAlignment(align | Qt.AlignVCenter)
        for col in (1, 2, 3):
            self.ranking.horizontalHeaderItem(col).setToolTip("双击表头切换升序 / 降序")
        for col in (1, 3):
            self.ranking.setItemDelegateForColumn(col, RankingDetail(self.ranking))
        rank_header.setSortIndicatorShown(True)
        rank_header.setSortIndicator(1, Qt.DescendingOrder)
        rank_header.sectionDoubleClicked.connect(self._sort_by_header)
        self.ranking.cellClicked.connect(self._visit_ranked_session)
        self.ranking.cellDoubleClicked.connect(self._open_codex_thread_for_row)
        self.ranking.setToolTip("单击查看 Token 统计；双击打开对应的 Codex 对话")
        for key in (Qt.Key_Return, Qt.Key_Enter):
            shortcut = QShortcut(QKeySequence(key), self.ranking, context=Qt.WidgetShortcut)
            shortcut.activated.connect(
                lambda: self._visit_ranked_session(self.ranking.currentRow(), 0))
        side_layout.addWidget(self.ranking, 1)

        self.rank_empty = QLabel("正在读取会话…")
        self.rank_empty.setAlignment(Qt.AlignCenter)
        self.rank_empty.setObjectName("placeholder")
        side_layout.addWidget(self.rank_empty, 1)
        self.rank_summary = QLabel("")
        self.rank_summary.setObjectName("rankSummary")
        side_layout.addWidget(self.rank_summary)
        self.ranking.hide()

        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(12)
        right_layout.addWidget(chart_card, 2)
        right_layout.addWidget(self.table, 3)

        self.splitter = QSplitter(Qt.Horizontal)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.addWidget(side)
        self.splitter.addWidget(right)
        self.splitter.setStretchFactor(0, 0)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.setSizes([430, 1010])
        layout.addWidget(self.splitter, 1)
        self._arrange_cards()
        return page

    def _build_models_page(self):
        page, layout, subtitle = self._page_shell(
            "模型统计", "按模型聚合全部历史会话的 Token 用量")
        self.models_sub = subtitle
        controls = QHBoxLayout()
        self.range_group = QButtonGroup(self)
        for index, text in enumerate(["全部", "近 7 天", "今天"]):
            button = QPushButton(text)
            button.setObjectName("range")
            button.setCheckable(True)
            button.setCursor(Qt.PointingHandCursor)
            self.range_group.addButton(button, index)
            controls.addWidget(button)
        self.range_group.button(0).setChecked(True)
        self.range_group.buttonClicked[int].connect(lambda _: self._rebuild_models())
        controls.addStretch(1)
        self.scan_button = QPushButton("重新统计")
        self.scan_button.clicked.connect(lambda: self._start_scan(force=True))
        controls.addWidget(self.scan_button)
        layout.addLayout(controls)

        body = QHBoxLayout()
        body.setSpacing(14)
        donut_card = QFrame()
        donut_card.setObjectName("card")
        donut_card.setMinimumWidth(260)
        donut_card.setMaximumWidth(400)
        donut_layout = QVBoxLayout(donut_card)
        donut_layout.setContentsMargins(18, 16, 18, 16)
        donut_layout.setSpacing(6)
        donut_title = QLabel("Token 占比")
        donut_title.setObjectName("cardTitle")
        donut_layout.addWidget(donut_title)
        self.donut = DonutChart()
        donut_layout.addWidget(self.donut, 1)
        self.legend = QVBoxLayout()
        self.legend.setSpacing(4)
        donut_layout.addLayout(self.legend)
        body.addWidget(donut_card, 1)

        table_card = QFrame()
        table_card.setObjectName("card")
        table_layout = QVBoxLayout(table_card)
        table_layout.setContentsMargins(16, 14, 16, 14)
        table_title = QLabel("各模型明细")
        table_title.setObjectName("cardTitle")
        table_layout.addWidget(table_title)
        self.model_table = QTableWidget(0, 7)
        self.model_table.setHorizontalHeaderLabels(
            ["模型", "会话", "请求", "输入", "输出", "合计", "占比"])
        self.model_table.verticalHeader().setVisible(False)
        self.model_table.setShowGrid(False)
        self.model_table.setAlternatingRowColors(True)
        self.model_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.model_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        head = self.model_table.horizontalHeader()
        head.setSectionResizeMode(0, QHeaderView.Stretch)
        for col in range(1, 6):
            head.setSectionResizeMode(col, QHeaderView.ResizeToContents)
        head.setSectionResizeMode(6, QHeaderView.Fixed)
        self.model_table.setColumnWidth(6, 140)
        table_layout.addWidget(self.model_table)
        body.addWidget(table_card, 3)
        layout.addLayout(body, 1)
        return page

    def _build_skills_page(self):
        page, layout, subtitle = self._page_shell("技能库", "本机 Codex skills 一览")
        self.skills_sub = subtitle
        self.skills_scroll = QScrollArea()
        self.skills_scroll.setWidgetResizable(True)
        self.skills_scroll.setFrameShape(QFrame.NoFrame)
        host = QWidget()
        host.setObjectName("skillHost")
        self.skills_grid = QGridLayout(host)
        self.skills_grid.setContentsMargins(0, 0, 8, 0)
        self.skills_grid.setSpacing(12)
        self.skills_scroll.setWidget(host)
        layout.addWidget(self.skills_scroll, 1)
        self.skill_host = host
        self._fill_skills()
        return page

    def _build_boss_page(self):
        if BossDeliveryPage is None:
            page, layout, _ = self._page_shell(
                "BOSS 投递", "Qt WebEngine 未加载，网页投递组件不可用")
            detail = QLabel(
                "请安装与 PyQt5 匹配的 PyQtWebEngine：\n"
                "python -m pip install \"PyQtWebEngine>=5.15,<6\"\n\n"
                f"错误信息：{BOSS_IMPORT_ERROR or '未知错误'}"
            )
            detail.setObjectName("placeholder")
            detail.setWordWrap(True)
            detail.setTextInteractionFlags(Qt.TextSelectableByMouse)
            layout.addWidget(detail)
            layout.addStretch(1)
            return page
        self.boss_page = BossDeliveryPage()
        self.boss_page.agentReady.connect(self._on_boss_agent_ready)
        self.boss_page.deliveryFinished.connect(self._on_boss_delivery_finished)
        return self.boss_page

    def _build_github_page(self):
        page, layout, _ = self._page_shell(
            "GitHub 仓库", "仓库管理、提交分支图与 Issues")
        self.github_layout = layout
        self.gh_placeholder = QLabel("首次进入时加载 GitHub 模块…")
        self.gh_placeholder.setObjectName("placeholder")
        self.gh_placeholder.setAlignment(Qt.AlignCenter)
        layout.addWidget(self.gh_placeholder, 1)
        return page

    def _build_esp_page(self):
        try:
            from esp_page import EspPage
        except ImportError as exc:
            self.esp_page = None
            page, layout, _ = self._page_shell("串口上位机", "请检查 PyQt5 串口组件或重新安装项目依赖。")
            layout.addWidget(QLabel(str(exc)))
            layout.addStretch(1)
            return page
        self.esp_page = EspPage()
        self.esp_page.statusChanged.connect(self._esp_status)
        return self.esp_page

    def _esp_status(self, message):
        if self.stack.currentWidget() is self.page_esp:
            self.status.setText(message)

    def _build_chaoxing_page(self):
        page, layout, _ = self._page_shell(
            "学习通", "打开作业或考试查看题目，切换到「学习对话」提问或整理复习资料。")
        if ChaoxingPage is None:
            detail = QLabel(
                "学习通网页组件不可用，请安装与 PyQt5 匹配的 PyQtWebEngine：\n"
                "python -m pip install \"PyQtWebEngine>=5.15,<6\"\n\n"
                f"错误信息：{CHAOXING_IMPORT_ERROR or '未知错误'}"
            )
            detail.setObjectName("placeholder")
            detail.setWordWrap(True)
            detail.setTextInteractionFlags(Qt.TextSelectableByMouse)
            layout.addWidget(detail)
            layout.addStretch(1)
            return page
        self.chaoxing_page = ChaoxingPage(boss=self.boss_page)
        self.chaoxing_page.statusChanged.connect(self._on_chaoxing_status)
        layout.addWidget(self.chaoxing_page, 1)
        return page

    # ---- 样式 ------------------------------------------------------------

    def _apply_style(self) -> None:
        self.setStyleSheet("""
            QWidget { font-family: 'Microsoft YaHei UI', 'Segoe UI'; font-size: 14px; color: #213b42; }
            #root { background: #f2f6f5; }
            #sidebar, #statusbar { background: white; }
            #sidebar { border-right: 1px solid #d5e2df; }
            #statusbar { border-top: 1px solid #d5e2df; }
            #brandMark { background: #0e504c; color: #bbf3d9; border-radius: 8px;
                         font: bold 21px 'Consolas'; }
            #brand { font-size: 19px; font-weight: 700; color: #133c39; }
            QPushButton { color: #345651; background: white; border: 1px solid #cdded9;
                          border-radius: 7px; padding: 7px 13px; }
            QPushButton:hover { background: #edf6f3; border-color: #8cb9ad; }
            QPushButton:focus, QComboBox:focus, QLineEdit:focus { border-color: #007d73; }
            QPushButton#nav { background: transparent; color: #46615e; border: 1px solid transparent;
                              border-radius: 8px; padding: 9px 14px; text-align: left; }
            QPushButton#nav:hover, QPushButton#range:hover { background: #e8f3ef; }
            QPushButton#nav:checked, QPushButton#range:checked {
                background: #154f48; color: white; border-color: #154f48; font-weight: 600; }
            #live { color: #276654; background: #e2f4e9; border-radius: 10px; padding: 4px 11px; font-size: 12px; }
            #pageTitle { font-size: 25px; font-weight: 700; color: #132f33; }
            #pageSub, #sessionSub, #skillDesc { color: #536c70; font-size: 13px; }
            #sessionTitle, #sectionTitle, #skillName { font-size: 16px; font-weight: 600; color: #1a393d; }
            #card, #skillCard { background: white; border: 1px solid #d6e2df; border-radius: 11px; }
            #leadCard { background: #15534d; border: 1px solid #15534d; border-radius: 11px; }
            #cardTitle { color: #42615d; font-size: 13px; font-weight: 600; }
            #cardValue { color: #183a39; font-size: 25px; font-weight: 700; }
            #cardValue[narrow="true"] { font-size: 18px; }
            #cardSub, #skillPath, #placeholder, #status { color: #566d70; font-size: 12px; }
            #rankSummary { color: #566d70; font-size: 12px; }
            #leadCard QLabel { background: transparent; }
            #leadCard #cardValue { color: white; }
            #leadCard #cardTitle, #leadCard #cardSub { color: #d0efe6; }
            QComboBox, QLineEdit { background: white; border: 1px solid #cddbd8; border-radius: 7px;
                                   padding: 6px 10px; selection-background-color: #c2e8dd; selection-color: #123c36; }
            QComboBox QAbstractItemView { background: white; border: 1px solid #cddbd8;
                                          selection-background-color: #d6eee7; selection-color: #163a36; }
            QComboBox#sessionPicker { background: #ffffff; padding: 5px 28px 5px 12px;
                                      border: 1px solid #a9c9be; border-radius: 8px; }
            QComboBox#sessionPicker:hover, QComboBox#sessionPicker:on,
            QComboBox#sessionPicker:focus { border-color: #007d73; background: #f3fbf7; }
            QComboBox#sessionPicker::drop-down { width: 24px; border: none; }
            QComboBox#sessionPicker::down-arrow { image: none; }
            QTableWidget { background: white; alternate-background-color: #f8faf9; border: 1px solid #d6e2df;
                           border-radius: 8px; font-size: 13px; selection-color: #173d37; selection-background-color: #def1ea; }
            QTableWidget#rankTable { border: 0px; }
            QHeaderView::section { background: #edf4f1; color: #3f6059; border: 0px; padding: 8px 10px;
                                   font-size: 12px; font-weight: 600; }
            QTableWidget::item { padding: 3px 8px; }
            QTableWidget#rankTable::item { border-bottom: 1px solid #e6efeb; }
            QTableWidget::item:hover { background: #eef7f3; }
            QTableWidget::item:selected { background: #def1ea; color: #163b35; }
            #skillCard:hover { border-color: #80af9f; }
            QScrollArea, #skillHost { background: transparent; border: 0px; }
            QScrollBar:vertical { background: #eff4f2; width: 9px; margin: 0; }
            QScrollBar::handle:vertical { background: #b8cbc3; border-radius: 4px; min-height: 30px; }
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
            QScrollBar:horizontal { background: #eff4f2; height: 9px; }
            QScrollBar::handle:horizontal { background: #b8cbc3; border-radius: 4px; }
            QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width: 0; }
        """)

    # ---- 页面切换 ---------------------------------------------------------

    def switch_page(self, index: int) -> None:
        self.stack.setCurrentIndex(index)
        self.nav_buttons[self.NAV[index][0]].setChecked(True)
        key = self.NAV[index][0]
        self.status.setText(self.NAV[index][1])
        if key == "models" and time.time() - self._last_scan > 30:
            self._start_scan()
        if key == "esp" and self.esp_page is not None:
            self.status.setText("P4 / C5 需手动接线切换  ·  仅可烧录 C5  ·  切换页面继续监听")
            self.status.setToolTip("")
        if key == "github":
            self._ensure_github()
        if key == "boss" and self.boss_page is not None:
            self.boss_page.activate()
        if key == "chaoxing" and self.chaoxing_page is not None:
            self.chaoxing_page.activate()
            self.status.setText("学习通 · " + self.chaoxing_page.chip.text())

    def _on_chaoxing_status(self, text: str) -> None:
        if self.stack.currentWidget() is self.page_chaoxing:
            self.status.setText(text)

    def _on_boss_agent_ready(self, ready: bool) -> None:
        if self.stack.currentWidget() is self.page_boss:
            self.status.setText(
                "BOSS 投递 · 助手已注入（请在职位列表页开始）" if ready
                else "BOSS 投递 · 等待助手注入"
            )

    def _on_boss_delivery_finished(self, data) -> None:
        if self.stack.currentWidget() is not self.page_boss:
            return
        stats = data.get("stats") if isinstance(data, dict) else None
        if isinstance(stats, dict):
            self.status.setText(
                f"BOSS 投递结束 · 沟通 {stats.get('greeted', 0)} · "
                f"跳过 {stats.get('skipped', 0)} · 失败 {stats.get('failed', 0)}"
            )

    def _ensure_github(self) -> None:
        if self.gh_widget is not None:
            return
        try:
            import github_manager
            self.gh_window = github_manager.MainWindow()
            widget = self.gh_window.takeCentralWidget()
            if widget is None:
                raise RuntimeError("GitHub 模块未提供界面")
            widget.setParent(self.page_github)
            widget.setStyleSheet(github_manager.STYLE)
            self.github_layout.addWidget(widget, 1)
            self.gh_widget = widget
            self.gh_placeholder.hide()
        except Exception as exc:  # noqa: BLE001
            self.gh_placeholder.setText(f"GitHub 模块加载失败：{exc}")

    # ---- 会话数据 ---------------------------------------------------------

    def _sort_selector(self) -> QComboBox:
        box = QComboBox()
        box.setAccessibleName("会话排序")
        for label, key in [("最近使用时间", "last_active"), ("上下文占用率", "context"), ("累计 Token 用量", "total")]:
            box.addItem(label, key)
        box.currentIndexChanged.connect(lambda idx: self._change_order(box.itemData(idx)))
        return box

    def _change_order(self, order: str) -> None:
        if not order:
            return
        self.session_order = order
        self.rank_desc = True
        self.monitor_sort.blockSignals(True)
        self.monitor_sort.setCurrentIndex(self.monitor_sort.findData(order))
        self.monitor_sort.blockSignals(False)
        self._sync_sort_indicator()
        self._refresh_sessions()

    def _sort_by_header(self, section: int) -> None:
        order = {1: "last_active", 2: "context", 3: "total"}.get(section)
        if not order:
            return
        if self.session_order == order:
            self.rank_desc = not self.rank_desc
        else:
            self.session_order = order
            self.rank_desc = True
        self.monitor_sort.blockSignals(True)
        self.monitor_sort.setCurrentIndex(self.monitor_sort.findData(order))
        self.monitor_sort.blockSignals(False)
        self._sync_sort_indicator()
        self._refresh_sessions()

    def _sync_sort_indicator(self) -> None:
        section = {"last_active": 1, "context": 2, "total": 3}.get(self.session_order, 1)
        header = self.ranking.horizontalHeader()
        header.setSortIndicatorShown(True)
        header.setSortIndicator(
            section, Qt.DescendingOrder if self.rank_desc else Qt.AscendingOrder
        )

    def _popup_closed(self) -> None:
        if self._refresh_after_popup:
            self._refresh_sessions()

    def _refresh_sessions(self) -> None:
        if self.session_combo.view().isVisible():
            self._refresh_after_popup = True
            return
        self._refresh_after_popup = False
        now = datetime.now().astimezone()
        cutoff = now - timedelta(hours=72)
        recent = [s for s in self.summaries if s["last_active"] and cutoff <= s["last_active"] <= now]
        for s in recent:
            window = s["window"] or self.windows.get(s["model"])
            s["context"] = s["context_used"] / window if window and s["context_used"] is not None else None
        def sort_key(summary):
            value = summary[self.session_order]
            return (value is not None, value, summary["last_active"], str(summary["path"]))
        recent.sort(key=sort_key, reverse=self.rank_desc)
        box = self.session_combo
        box.blockSignals(True)
        box.clear()
        for s in recent:
            stamp = s["last_active"].strftime("%m-%d %H:%M")
            title = s["snippet"] or Path(s["cwd"]).name or "未命名会话"
            context = "—" if s["context"] is None else f"{s['context']:.1%}"
            metric = {"context": f" · {context}", "total": f" · {fmt_short(s['total'])} Token"}.get(self.session_order, "")
            box.addItem(f"{stamp}{metric} · {elide(title, 34)}", str(s["path"]))
            box.setItemData(box.count()-1, (title, f"{stamp}  ·  {s['model'] or '未知模型'}  ·  上下文 {context}  ·  {fmt_short(s['total'])} Token"), Qt.UserRole + 1)
            box.setItemData(box.count()-1, f"{title}\n最近使用 {stamp} · 上下文 {context} · 累计 {fmt_int(s['total'])} Token", Qt.ToolTipRole)
        target = box.findData(str(self.current_path))
        if target < 0 and recent and not self.explicit_watch:
            target = 0
        box.setCurrentIndex(target)
        box.setPlaceholderText("手动指定的会话" if self.explicit_watch else "近三天没有活动会话")
        box.blockSignals(False)
        if target >= 0 and Path(box.currentData()) != self.current_path:
            self._load(Path(box.currentData()))
        elif target < 0 and not self.explicit_watch:
            self._cancel_read()
            self.session = self.current_path = None
            self.session_title.setText("近三天没有活动会话")
            self.session_sub.clear()
            if self.stack.currentWidget() is not self.page_esp:
                self.status.setText("等待会话活动")
            for card in (self.card_total, self.card_ctx, self.card_rate, self.card_turn):
                card.set("—")
            self.card_ctx.bar.set_pct(0)
            self.chart.reset()
            self.table.setRowCount(0)
        self._rebuild_ranking(recent)

    def _combo_changed(self, index: int) -> None:
        path = self.session_combo.itemData(index)
        if path and str(path) != str(self.current_path):
            self.explicit_watch = None
            self._load(Path(path))

    def _load(self, path: Path) -> None:
        self._cancel_read()
        self.current_path = path
        self.session = None
        self.offset = 0
        self.buffer = b""
        self._built_version = -1
        self.chart.reset()
        self.table.setRowCount(0)
        for card in (self.card_total, self.card_ctx, self.card_rate, self.card_turn):
            card.set("—")
        self.card_ctx.bar.set_pct(0)
        self.session_combo.blockSignals(True)
        index = self.session_combo.findData(str(path))
        self.session_combo.setCurrentIndex(index)
        self.session_combo.blockSignals(False)
        for row in range(self.ranking.rowCount()):
            if self.ranking.item(row, 0).data(Qt.UserRole) == str(path):
                self.ranking.blockSignals(True)
                self.ranking.selectRow(row)
                self.ranking.blockSignals(False)
                break
        self.session_title.setText(
            elide(self.session_combo.currentText() or path.stem, 60) if index >= 0 else path.stem)
        self.session_sub.setText("正在读取会话…")
        if self.stack.currentWidget() is not self.page_esp:
            self.status.setText("正在加载监控明细…")
        reader = SessionReader(path, self)
        self._active_reader = reader
        self._readers.add(reader)
        reader.finished.connect(self._read_finished)
        reader.start()

    def _cancel_read(self):
        if self._active_reader is not None:
            self._active_reader.requestInterruption()
            self._active_reader = None

    def _read_finished(self):
        reader = self.sender()
        if reader is self._active_reader:
            self._active_reader = None
            if reader.error:
                self.session_title.setText("无法读取会话")
                if self.stack.currentWidget() is not self.page_esp:
                    self.status.setText(reader.error)
            else:
                self.session = reader.data
                self.offset = reader.offset
                self.buffer = reader.partial
                self._render_monitor()
        self._readers.discard(reader)
        reader.deleteLater()

    def _tail(self) -> None:
        if not self.session or not self.current_path:
            return
        try:
            size = self.current_path.stat().st_size
        except OSError:
            return
        if size < self.offset:
            self._load(self.current_path)
            return
        if size == self.offset:
            return
        try:
            with self.current_path.open("rb") as fh:
                fh.seek(self.offset)
                chunk = fh.read(size - self.offset)
        except OSError:
            return
        self.offset = size
        parts = (self.buffer + chunk).split(b"\n")
        self.buffer = parts.pop()
        self.session.feed_lines([part.decode("utf-8", errors="replace") for part in parts])

    def _render_monitor(self) -> None:
        session = self.session
        if not session or session.version == self._built_version:
            return
        self._built_version = session.version

        window = session.window or self.windows.get(session.model) or 0
        model = session.model or "未知模型"
        effort = f" · {session.effort}" if session.effort else ""
        title = session.snippet or Path(self.current_path).stem
        self.session_title.setText(elide(title, 60))
        self.session_title.setToolTip(f"{title}\n{self.current_path}")
        detail = " · ".join(filter(None, [model + effort, session.cwd]))
        self.session_sub.setText(elide(detail, 96))
        self.session_sub.setToolTip(detail)

        total = session.total
        tin = int(total.get("input_tokens", 0))
        tout = int(total.get("output_tokens", 0))
        self.card_total.set(fmt_int(total.get("total_tokens", 0)) + " Token",
                            f"输入 {fmt_int(tin)} · 输出 {fmt_int(tout)}")

        pct = session.context_pct
        self.card_ctx.set(f"{pct:.1f}%",
                          f"{fmt_int(session.context_used)} / {fmt_int(window) if window else '—'}")
        if self.card_ctx.bar:
            self.card_ctx.bar.set_pct(pct)

        last_rate = session.last_rate
        self.card_rate.set(
            f"{last_rate:.1f} Token/秒" if last_rate else "— Token/秒",
            f"均值 {session.avg_rate:.1f} · 缓存命中 {session.cached_ratio * 100:.0f}%")
        self.card_turn.set(fmt_duration(session.elapsed),
                           f"{session.turns} 轮对话 · {len(session.events)} 次请求")

        self.chart.set_events(session.events)

        rows = session.events[-200:]
        self.table.setUpdatesEnabled(False)
        self.table.setRowCount(len(rows))
        for r, event in enumerate(rows):
            ts = event["ts"]
            values = [
                ts.strftime("%H:%M:%S") if ts else "—",
                fmt_int(event["input"]),
                fmt_int(event["cached"]),
                fmt_int(event["output"]),
                f"{event['input'] * 100.0 / window:.1f}%" if window else "—",
                f"{event['rate']:.1f}" if event["rate"] else "—",
            ]
            for c, value in enumerate(values):
                item = QTableWidgetItem(value)
                if c >= 1:
                    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                self.table.setItem(r, c, item)
        self.table.setUpdatesEnabled(True)
        self.table.scrollToBottom()

        stamp = session.last_ts.strftime("%H:%M:%S") if session.last_ts else "—"
        if self.stack.currentWidget() not in (self.page_boss, self.page_chaoxing, self.page_esp):
            self.status.setText(f"监控采样  {len(session.events)}   ·   最近采样  {stamp}")
            self.status.setToolTip(str(self.current_path))

    # ---- 聚合统计 ---------------------------------------------------------

    def _start_scan(self, force: bool = False) -> None:
        if self._scan_thread and self._scan_thread.isRunning():
            return
        self._last_scan = time.time()
        if force:
            self.cache.clear()
        self.scan_button.setEnabled(False)
        self.models_sub.setText("正在统计会话日志…")
        self._scan_thread = UsageScanner(self.cache, self)
        self._scan_thread.progress.connect(
            lambda done, total: self.models_sub.setText(f"正在统计 {done}/{total} 个会话…"))
        self._scan_thread.done.connect(self._on_scan_done)
        self._scan_thread.start()

    def _on_scan_done(self, summaries) -> None:
        self.summaries = summaries or []
        self.scan_button.setEnabled(True)
        self._last_scan = time.time()
        self.models_sub.setText(f"按模型聚合 · 已统计 {len(self.summaries)} 个会话")
        self._rebuild_models()
        self._refresh_sessions()

    def refresh_usage_sync(self) -> None:
        self._on_scan_done(scan_all(list_sessions(), self.cache))

    def _cutoff(self):
        mode = self.range_group.checkedId()
        now = datetime.now().astimezone()
        if mode == 1:
            return now - timedelta(days=7)
        if mode == 2:
            return now.replace(hour=0, minute=0, second=0, microsecond=0)
        return None

    def _aggregate(self):
        cutoff = self._cutoff()
        buckets = {}
        for summary in self.summaries:
            if not summary:
                continue
            started = summary["started"]
            if cutoff and (not started or started < cutoff):
                continue
            name = summary["model"] or "未知模型"
            bucket = buckets.setdefault(name, {
                "model": name, "sessions": 0, "requests": 0,
                "input": 0, "output": 0, "total": 0,
            })
            bucket["sessions"] += 1
            bucket["requests"] += summary["requests"]
            bucket["input"] += summary["input"]
            bucket["output"] += summary["output"]
            bucket["total"] += summary["total"]
        rows = sorted(buckets.values(), key=lambda b: b["total"], reverse=True)
        grand = sum(b["total"] for b in rows) or 1
        for row in rows:
            row["share"] = row["total"] * 100.0 / grand
        return rows

    def _rebuild_models(self) -> None:
        rows = self._aggregate()
        items = []
        for index, row in enumerate(rows[:7]):
            items.append((row["model"], row["total"], PALETTE[index % len(PALETTE)]))
        if len(rows) > 7:
            rest = sum(r["total"] for r in rows[7:])
            items.append(("其他模型", rest, "#c3cadd"))
        self.donut.set_items(items, animate=True) if rows else self.donut.set_items([])

        while self.legend.count():
            child = self.legend.takeAt(0)
            widget = child.widget()
            if widget:
                widget.deleteLater()
        legend_rows = rows[:7]
        if len(rows) > 7:
            legend_rows = rows[:7] + [{
                "model": "其他模型",
                "total": sum(r["total"] for r in rows[7:]),
                "share": sum(r["share"] for r in rows[7:]),
            }]
        for index, row in enumerate(legend_rows):
            holder = QWidget()
            line = QHBoxLayout(holder)
            line.setContentsMargins(0, 0, 0, 0)
            line.setSpacing(8)
            dot = QLabel()
            dot.setFixedSize(9, 9)
            color = PALETTE[index % len(PALETTE)] if index < 7 else "#c3cadd"
            dot.setStyleSheet(f"background: {color}; border-radius: 4px;")
            name = QLabel(elide(row["model"], 26))
            name.setStyleSheet("font-size: 11px; color: #45516b;")
            value = QLabel(f"{fmt_short(row['total'])} · {row['share']:.1f}%")
            value.setStyleSheet("font-size: 11px; color: #8a93a8;")
            line.addWidget(dot)
            line.addWidget(name, 1)
            line.addWidget(value)
            self.legend.addWidget(holder)

        self.model_table.setUpdatesEnabled(False)
        self.model_table.setRowCount(len(rows))
        for r, row in enumerate(rows):
            cells = [
                row["model"],
                str(row["sessions"]),
                fmt_int(row["requests"]),
                fmt_int(row["input"]),
                fmt_int(row["output"]),
                fmt_int(row["total"]),
            ]
            for c, value in enumerate(cells):
                item = QTableWidgetItem(value)
                if c >= 1:
                    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                self.model_table.setItem(r, c, item)
            holder = QWidget()
            line = QHBoxLayout(holder)
            line.setContentsMargins(6, 4, 6, 4)
            bar = ShareBar(row["share"], PALETTE[r % len(PALETTE)])
            line.addWidget(bar)
            label_pct = QLabel(f"{row['share']:.1f}%")
            label_pct.setStyleSheet("font-size: 11px; color: #8a93a8;")
            label_pct.setFixedWidth(42)
            label_pct.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            line.addWidget(label_pct)
            self.model_table.setCellWidget(r, 6, holder)
        self.model_table.setUpdatesEnabled(True)

    def _rebuild_ranking(self, ranked: list) -> None:
        top = max((s["total"] for s in ranked), default=0)
        total = sum(s["total"] for s in ranked)
        if ranked:
            self.rank_summary.setText(
                f"{len(ranked)} 个会话 · 累计 {fmt_short(total)} Token · 最高 {fmt_short(top)}")
        else:
            self.rank_summary.setText("")
        selected = self.ranking.selectionModel().selectedRows()
        selected_path = selected[0].data(Qt.UserRole) if selected else None
        self.ranking.setUpdatesEnabled(False)
        self.ranking.setRowCount(len(ranked))
        for row, summary in enumerate(ranked):
            project = Path(summary["cwd"]).name if summary["cwd"] else ""
            date = summary["last_active"]
            subtitle = "   ·   ".join(filter(None, [date.strftime("%m-%d %H:%M"), project, f"{summary['requests']} 次请求"]))
            name = summary["snippet"] or project or "未命名会话"
            items = [QTableWidgetItem(v) for v in (
                str(row + 1), name,
                f"{summary['context']:.1%}" if summary["context"] is not None else "—",
                fmt_int(summary["total"]))]
            items[0].setTextAlignment(Qt.AlignCenter)
            items[0].setForeground(QColor(ACCENT if row < 3 else DIM))
            items[0].setData(Qt.UserRole, str(summary["path"]))
            items[1].setData(Qt.UserRole, subtitle)
            items[1].setToolTip(
                f"{name}\n{summary['cwd'] or ''}\n{summary['model'] or '未知模型'}")
            items[2].setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            items[2].setToolTip(
                f"最近输入 {fmt_int(summary['context_used'])} / "
                f"窗口 {fmt_int(summary['window'] or self.windows.get(summary['model']))} Token")
            items[3].setData(Qt.UserRole, summary["total"] / top if top else 0)
            for column, item in enumerate(items):
                self.ranking.setItem(row, column, item)
        self._filter_ranking(self.rank_search.text())
        if selected_path:
            index = next((r for r, s in enumerate(ranked) if str(s["path"]) == selected_path), -1)
            if index >= 0 and not self.ranking.isRowHidden(index):
                if self.ranking.currentRow() != index:
                    self.ranking.setCurrentCell(index, 0)
            else:
                self.ranking.setCurrentCell(-1, -1)
        self.ranking.setUpdatesEnabled(True)

    def _filter_ranking(self, text: str) -> None:
        needle = text.strip().casefold()
        count = self.ranking.rowCount()
        matches = 0
        for row in range(count):
            haystack = self.ranking.item(row, 1).toolTip().casefold()
            visible = needle in haystack
            self.ranking.setRowHidden(row, not visible)
            matches += int(visible)
        self.rank_count.setText(f"会话列表   {matches} / {count}" if needle else f"会话列表   {count}")
        self.ranking.setVisible(matches > 0)
        self.rank_empty.setVisible(matches == 0)
        self.rank_empty.setText("没有匹配的会话，试试模型名或工作目录。" if count else "近三天没有活动会话")

    def _visit_ranked_session(self, row: int, column: int) -> None:
        if 0 <= row < self.ranking.rowCount() and not self.ranking.isRowHidden(row):
            path = Path(self.ranking.item(row, 0).data(Qt.UserRole))
            if path != self.current_path:
                self._open_session(path)

    def _open_codex_thread_for_row(self, row: int, column: int = 0) -> None:
        if not (0 <= row < self.ranking.rowCount()) or self.ranking.isRowHidden(row):
            return
        item = self.ranking.item(row, 0)
        if item is not None:
            self._open_codex_thread(Path(item.data(Qt.UserRole)))

    def _open_codex_thread(self, path: Path) -> None:
        thread_id = session_thread_id(path)
        if not thread_id:
            self.status.setText("该会话没有 Codex thread id，已改为加载统计")
            self._open_session(path)
            return
        url = QUrl(f"codex://threads/{thread_id}")
        if not QDesktopServices.openUrl(url):
            try:
                os.startfile(url.toString())
            except (OSError, AttributeError):
                self.status.setText("无法调用 Codex 深链；请确认 Codex 桌面端已安装")
                return
        self.status.setText("已在 Codex 中打开会话：" + elide(path.stem, 48))

    def _fill_skills(self) -> None:
        while self.skills_grid.count():
            child = self.skills_grid.takeAt(0)
            widget = child.widget()
            if widget:
                widget.deleteLater()
        skills = scan_skills()
        for index, skill in enumerate(skills):
            self.skills_grid.addWidget(SkillCard(skill), index // 2, index % 2)
        self.skills_grid.setRowStretch(len(skills) // 2 + 1, 1)
        self.skills_sub.setText(f"共 {len(skills)} 个技能 · 双击卡片打开所在目录")

    def _open_session(self, path: Path) -> None:
        self.explicit_watch = None
        if self.stack.currentIndex() != 0:
            self.nav_buttons["monitor"].setChecked(True)
            self.switch_page(0)
        self._load(Path(path))

    # ---- 定时刷新 ---------------------------------------------------------

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._arrange_cards()

    def _arrange_cards(self):
        grid = getattr(self, "cards_grid", None)
        splitter = getattr(self, "splitter", None)
        if grid is None or splitter is None:
            return
        wide = self.width() >= 1180
        if getattr(self, "_wide_layout", None) == wide:
            return
        self._wide_layout = wide
        for index, card in enumerate(self.cards):
            row, column = 0, index
            position = grid.getItemPosition(grid.indexOf(card))
            if position[0] != row or position[1] != column:
                grid.addWidget(card, row, column)
            card.setFixedHeight(120 if wide else 96)
            margins = (18, 15, 18, 15) if wide else (14, 10, 14, 10)
            card.layout().setContentsMargins(*margins)
            card.value.setProperty("narrow", not wide)
            card.value.style().unpolish(card.value)
            card.value.style().polish(card.value)
        splitter.setSizes([430, 1010] if wide else [356, 620])
        self.ranking.setColumnHidden(0, not wide)
        self.ranking.setColumnHidden(2, not wide)
        self.ranking.setColumnWidth(3, 126 if wide else 112)
        self.chart.setMinimumHeight(180 if wide else 150)
        self.table.setMinimumHeight(170 if wide else 140)
        self._built_version = -1
        self._render_monitor()

    def _on_tick(self) -> None:
        self._tick += 1
        if self.session:
            self._tail()
            self._render_monitor()
        if self._tick % 30 == 0:
            self._start_scan()

    def closeEvent(self, event):
        if self.esp_page is not None and self.esp_page.installing:
            event.ignore()
            self.switch_page([k for k, _ in self.NAV].index("esp"))
            self.status.setText("正在处理 C5 固件，请保持供电，待操作结束再关闭窗口。")
            return
        if self.esp_page is not None:
            self.esp_page.shutdown()
        if self.boss_page is not None:
            self.boss_page.shutdown()
        if self.chaoxing_page is not None:
            self.chaoxing_page.shutdown()
        self._cancel_read()
        for reader in self._readers:
            reader.requestInterruption()
            reader.wait()
        if self._scan_thread and self._scan_thread.isRunning():
            self._scan_thread.requestInterruption()
            self._scan_thread.wait()
        if self.gh_window is not None:
            try:
                for worker in list(self.gh_window._workers):
                    worker.requestInterruption()
            except Exception:
                pass
        event.accept()


def main() -> int:
    parser = argparse.ArgumentParser(description="春之雪工具库")
    parser.add_argument("--session", type=Path, default=None)
    parser.add_argument("--page", default="monitor",
                        choices=[key for key, _ in MainWindow.NAV])
    parser.add_argument("--esp-target", choices=["P4", "C5"], default="P4")
    parser.add_argument("--listen", help="仅在串口上位机页监听明确指定的端口，如 COM21")
    parser.add_argument("--shot", type=Path, default=None, help="渲染截图后退出")
    parser.add_argument("--delay", type=int, default=1400, help="截图前的等待毫秒数")
    args = parser.parse_args()

    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)

    app = QApplication(sys.argv)
    app.setApplicationName("Codex Console")
    app.setOrganizationName("C29999")
    app.setStyle("Fusion")
    window = MainWindow(watch=args.session)
    window.show()

    index = [key for key, _ in MainWindow.NAV].index(args.page)
    if args.shot:
        window.refresh_usage_sync()
        window._last_scan = time.time()
    if index:
        window.nav_buttons[args.page].setChecked(True)
        window.switch_page(index)
    if args.page == "esp" and args.esp_target == "C5" and window.esp_page is not None:
        window.esp_page.group.buttons()[1].click()
    if args.page == "esp" and args.listen and not args.shot and window.esp_page is not None:
        window.esp_page.start_port(args.listen)

    if args.shot:
        def capture():
            window.grab().save(str(args.shot))
            print(f"saved {args.shot}")
            app.quit()
        QTimer.singleShot(args.delay, capture)

    return app.exec_()


if __name__ == "__main__":
    raise SystemExit(main())
