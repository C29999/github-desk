# -*- coding: utf-8 -*-
"""主窗口级冒烟：从 app.MainWindow 切到 BOSS 页，跑模拟岗位并截图。"""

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
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication

import app
from boss_delivery import BossSettings
from boss_rules import judge_locally, salary_to_dict


MOCK = (Path(__file__).resolve().parent / "boss_mock.html").as_uri()
OUT = ROOT / "boss-app-smoke.png"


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
                "source": "app-smoke",
                "salary": salary_to_dict(local["salary"]),
            },
        )

    def abort(self):
        pass


def js(page, script):
    result = {}
    loop = QEventLoop()

    def done(value):
        result["value"] = value
        loop.quit()

    page._page.runJavaScript(script, 0, done)
    QTimer.singleShot(3000, loop.quit)
    loop.exec_()
    return result.get("value")


def main():
    qt = QApplication.instance() or QApplication([])
    window = app.MainWindow()
    window.show()
    window.activateWindow()
    QTest.qWait(300)

    index = [key for key, _ in app.MainWindow.NAV].index("boss")
    window.switch_page(index)
    page = window.boss_page
    if page is None:
        print("BOSS page unavailable")
        return 1

    page.settings = BossSettings(
        backend={
            "api_url": "https://example.invalid/v1/chat/completions",
            "model": "app-smoke",
            "api_key": "app-smoke-key",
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
    QTest.qWait(900)
    js(page, "localStorage.removeItem('bossDesktopContacted');"
             "window.__clicks=0; window.__clickedJobs=[];")

    finished = QEventLoop()
    page.deliveryFinished.connect(finished.quit)
    page.start_delivery()
    QTimer.singleShot(15000, finished.quit)
    finished.exec_()
    QTest.qWait(600)

    clicks = js(page, "window.__clicks")
    jobs = js(page, "window.__clickedJobs")
    print("clicks:", clicks, "jobs:", jobs)
    print("status:", window.status.text())
    print("rows:", page.result_table.rowCount())
    pixmap = QApplication.primaryScreen().grabWindow(window.winId())
    pixmap.save(str(OUT), "PNG")
    print("saved", OUT)

    window.close()
    QTest.qWait(300)
    return 0 if clicks == 2 and jobs == ["1001", "2002"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
