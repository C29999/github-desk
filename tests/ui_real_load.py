# -*- coding: utf-8 -*-
"""手动检查：从 MainWindow 打开真实 BOSS 职位页并截图（不登录、不投递）。"""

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

from PyQt5.QtCore import QTimer
from PyQt5.QtWidgets import QApplication

from github_manager import MainWindow, STYLE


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

    def report():
        print("url:", page.url_edit.text())
        print("title:", page._view.title())
        page._page.runJavaScript(
            "Boolean(window.__bossDesktopAgent && window.__bossDesktopAgent.isReady())",
            0,
            on_agent,
        )

    def on_agent(value):
        print("agent-ready:", value)
        pixmap = app.primaryScreen().grabWindow(window.winId())
        path = ROOT / "ui-real.png"
        pixmap.save(str(path), "PNG")
        print("saved", path)
        window.close()
        app.quit()

    QTimer.singleShot(12000, report)
    return app.exec_()


if __name__ == "__main__":
    raise SystemExit(main())
