# -*- coding: utf-8 -*-
"""手动 UI 冒烟：从 MainWindow 正常入口打开 BOSS 页，并用测试页截图。

运行：
    $env:QTWEBENGINE_CHROMIUM_FLAGS="--disable-gpu --no-sandbox"
    python tests/ui_smoke.py
"""

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ.setdefault(
    "QTWEBENGINE_CHROMIUM_FLAGS",
    "--disable-gpu --no-sandbox --disable-software-rasterizer",
)
os.environ.setdefault("QT_OPENGL", "software")

from PyQt5.QtCore import QEventLoop, QTimer, QUrl
from PyQt5.QtWidgets import QApplication

from boss_delivery import BossSettings
from boss_rules import judge_locally, salary_to_dict
from github_manager import MainWindow, STYLE


MOCK = (Path(__file__).resolve().parent / "boss_mock.html").as_uri()
OUT = ROOT / "ui-smoke.png"


class FakeModel:
    def judge(self, payload, run_id, request_id, callback):
        local = judge_locally(
            payload.get("title", ""),
            payload.get("salary", ""),
            payload.get("description", ""),
        )
        callback(
            run_id,
            request_id,
            {
                "match": bool(local["match"]),
                "reason": local["reason"],
                "source": "ui-smoke",
                "salary": salary_to_dict(local["salary"]),
            },
        )

    def abort(self):
        pass


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("GitHub Desk")
    app.setStyle("Fusion")
    app.setStyleSheet(STYLE)
    window = MainWindow(auto_connect=False)
    window.resize(1500, 920)
    window.show()
    window.show_boss_page()

    page = window.boss_page
    if page is None:
        print("BOSS page unavailable")
        return 1
    page.settings = BossSettings(
        backend={
            "api_url": "https://example.invalid/v1/chat/completions",
            "model": "ui-smoke",
            "api_key": "ui-smoke-key",
            "max_jobs": 20,
            "interval_ms": 0,
            "prompt": "标题 {jobTitle}\n详情 {jobDescription}",
        }
    )
    page.model = FakeModel()
    page.test_mode = True
    page._update_config_hint()

    loop = QEventLoop()

    def on_load(_ok):
        if "boss_mock" in page.url_edit.text():
            loop.quit()

    page._view.loadFinished.connect(on_load)
    page._page.load(QUrl(MOCK))
    QTimer.singleShot(8000, loop.quit)
    loop.exec_()
    QTimer.singleShot(900, app.quit)
    app.exec_()

    page._page.runJavaScript(
        "localStorage.removeItem('bossDesktopContacted');"
        "window.__clicks=0; window.__clickedJobs=[];"
    )
    QTimer.singleShot(300, page.start_delivery)
    QTimer.singleShot(7000, app.quit)
    app.exec_()

    screen = app.primaryScreen()
    pixmap = screen.grabWindow(window.winId())
    pixmap.save(str(OUT), "PNG")
    print("saved", OUT, pixmap.width(), pixmap.height())
    window.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
