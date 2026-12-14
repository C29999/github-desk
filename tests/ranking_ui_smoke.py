# -*- coding: utf-8 -*-
"""手动 UI 冒烟：表头双击排序 + 行双击生成 Codex 深链。"""

import os
import sys
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ.setdefault(
    "QTWEBENGINE_CHROMIUM_FLAGS",
    "--disable-gpu --no-sandbox --disable-software-rasterizer",
)
os.environ.setdefault("QT_OPENGL", "software")

from PyQt5.QtCore import QPoint, Qt
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication

import app


def main():
    qt = QApplication.instance() or QApplication([])
    window = app.MainWindow()
    window.show()
    window.activateWindow()
    window.refresh_usage_sync()
    QTest.qWait(600)
    table = window.ranking
    if table.rowCount() < 2:
        print("not enough sessions")
        return 1

    def order():
        return [table.item(row, 0).data(Qt.UserRole) for row in range(table.rowCount())]

    before = order()
    header = table.horizontalHeader()
    x = header.sectionViewportPosition(3) + header.sectionSize(3) // 2
    for _ in range(2):
        QTest.mouseDClick(header.viewport(), Qt.LeftButton, pos=QPoint(x, header.height() // 2))
        QTest.qWait(350)
    after = order()
    print("sort_toggled:", before != after, "order_desc:", window.rank_desc)

    opened = []
    with patch.object(app.QDesktopServices, "openUrl", side_effect=lambda url: opened.append(url.toString()) or True):
        table.cellDoubleClicked.emit(0, 0)
        QTest.qWait(300)
    print("deep_link:", opened[0] if opened else "none")
    print("status:", window.status.text())
    out = ROOT / "ranking-ui-smoke.png"
    QApplication.primaryScreen().grabWindow(window.winId()).save(str(out), "PNG")
    print("saved", out)
    window.close()
    QTest.qWait(200)
    return 0 if before != after and opened and opened[0].startswith("codex://threads/") else 2


if __name__ == "__main__":
    raise SystemExit(main())
