# -*- coding: utf-8 -*-
"""BOSS 页面的 Qt WebEngine 集成验收。

默认跳过，避免普通 unittest discover 在 offscreen 模式下创建 WebEngine。

运行：
    $env:BOSS_WEBENGINE_TESTS="1"
    $env:QTWEBENGINE_CHROMIUM_FLAGS="--disable-gpu --no-sandbox"
    python -m unittest tests.test_boss_delivery -v
"""

import os
import unittest
from pathlib import Path

os.environ.setdefault(
    "QTWEBENGINE_CHROMIUM_FLAGS",
    "--disable-gpu --no-sandbox --disable-software-rasterizer",
)
os.environ.setdefault("QT_OPENGL", "software")

from PyQt5.QtCore import QEventLoop, QTimer, QUrl
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication

from boss_delivery import BossDeliveryPage, BossSettings
from boss_rules import judge_locally, salary_to_dict


RUN_WEBENGINE = os.environ.get("BOSS_WEBENGINE_TESTS") == "1"
MOCK = Path(__file__).resolve().parent / "boss_mock.html"
EMPTY_DETAIL = Path(__file__).resolve().parent / "boss_empty_detail.html"


class FakeModel:
    def __init__(self, delay_ms=0):
        self.delay_ms = delay_ms
        self.calls = []
        self.aborted = False

    def judge(self, payload, run_id, request_id, callback):
        local = judge_locally(
            payload.get("title", ""),
            payload.get("salary", ""),
            payload.get("description", ""),
        )
        if local["match"]:
            # ModelClient 会先用确定性规则挡掉薪资/方向不通过的岗位；
            # FakeModel 只在“真的会请求模型”的情况下记录调用。
            self.calls.append(dict(payload))
        verdict = {
            "match": bool(local["match"]),
            "reason": local["reason"],
            "source": "fake-model",
            "salary": salary_to_dict(local["salary"]),
        }
        if self.delay_ms:
            QTimer.singleShot(self.delay_ms, lambda: callback(run_id, request_id, verdict))
        else:
            callback(run_id, request_id, verdict)

    def abort(self):
        self.aborted = True


@unittest.skipUnless(
    RUN_WEBENGINE,
    "设置 BOSS_WEBENGINE_TESTS=1 后运行 WebEngine 集成测试",
)
class BossDeliveryWebEngineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        backend = {
            "api_url": "https://example.invalid/v1/chat/completions",
            "model": "fake-model",
            "api_key": "test-key-should-be-masked",
            "max_jobs": 20,
            "interval_ms": 0,
            "prompt": "标题 {jobTitle}\n详情 {jobDescription}",
        }
        cls.settings = BossSettings(backend=backend)
        cls.page = BossDeliveryPage(
            settings=cls.settings,
            model_client=FakeModel(),
            initial_url=MOCK.as_uri(),
        )
        cls.page.test_mode = True
        cls.page.resize(1280, 860)
        cls.page.show()
        cls.page.activate()
        cls.wait_loaded()

    @classmethod
    def tearDownClass(cls):
        cls.page.shutdown()
        cls.page.close()
        cls.page.deleteLater()
        QTest.qWait(300)

    @classmethod
    def wait_loaded(cls, timeout=10000, load=False, reload=False, target=MOCK):
        loop = QEventLoop()
        finished = {"ok": False}

        def done(ok):
            finished["ok"] = ok
            loop.quit()

        cls.page._view.loadFinished.connect(done)
        if load:
            cls.page._page.load(QUrl.fromLocalFile(str(target)))
        elif reload:
            cls.page._view.reload()
        QTimer.singleShot(timeout, loop.quit)
        loop.exec_()
        try:
            cls.page._view.loadFinished.disconnect(done)
        except TypeError:
            pass
        QTest.qWait(900)
        return finished["ok"]

    def setUp(self):
        self.page.model = FakeModel()
        self.page._running = False
        self.page._run_token = 0
        self.page._stats = {"greeted": 0, "skipped": 0, "failed": 0}
        self.page._update_stats()
        self.page._update_controls()
        self.page.result_table.setRowCount(0)
        self.page.log_text.clear()
        self.wait_loaded(load=True)
        self.page._page.runJavaScript(
            "localStorage.removeItem('bossDesktopContacted');"
            "window.__clicks=0; window.__clickedJobs=[];"
        )
        QTest.qWait(150)

    def run_delivery(self, timeout=20000):
        loop = QEventLoop()
        self.page.deliveryFinished.connect(loop.quit)
        self.page.start_delivery()
        QTimer.singleShot(timeout, loop.quit)
        loop.exec_()
        try:
            self.page.deliveryFinished.disconnect(loop.quit)
        except TypeError:
            pass
        QTest.qWait(400)

    def js(self, script):
        result = {}
        loop = QEventLoop()

        def done(value):
            result["value"] = value
            loop.quit()

        self.page._page.runJavaScript(script, 0, done)
        QTimer.singleShot(3000, loop.quit)
        loop.exec_()
        return result.get("value")

    def rows(self):
        table = self.page.result_table
        out = []
        for row in range(table.rowCount()):
            out.append(
                {
                    "title": table.item(row, 0).text() if table.item(row, 0) else "",
                    "salary": table.item(row, 1).text() if table.item(row, 1) else "",
                    "decision": table.item(row, 2).text() if table.item(row, 2) else "",
                    "result": table.item(row, 3).text() if table.item(row, 3) else "",
                }
            )
        return out

    def test_acceptance_salary_direction_same_name_and_no_real_message(self):
        self.page.start_delivery()
        self.page.start_delivery()  # 第二次必须被忽略
        loop = QEventLoop()
        self.page.deliveryFinished.connect(loop.quit)
        QTimer.singleShot(20000, loop.quit)
        loop.exec_()
        QTest.qWait(500)

        clicks = self.js("window.__clicks")
        clicked_jobs = self.js("window.__clickedJobs")
        self.assertEqual(clicks, 2)
        self.assertEqual(clicked_jobs, ["1001", "2002"])
        self.assertEqual(self.js("document.querySelectorAll('#boss-desktop-panel').length"), 1)
        self.assertIn("忽略重复启动", self.page.log_text.toPlainText())

        rows = self.rows()
        self.assertEqual(len(rows), 7, rows)
        by_salary = {row["salary"]: row for row in rows}
        self.assertIn("通过", by_salary["4-8K"]["decision"])
        self.assertIn("已发起沟通", by_salary["4-8K"]["result"])
        self.assertIn("跳过", by_salary["150-250 元/天"]["decision"])
        self.assertIn("150", by_salary["150-250 元/天"]["decision"])
        self.assertIn("跳过", by_salary["3-6K"]["decision"])
        self.assertTrue(
            "3,000" in by_salary["3-6K"]["decision"] or "3000" in by_salary["3-6K"]["decision"]
        )
        self.assertIn("通过", by_salary["6-9K"]["decision"])
        self.assertIn("已发起沟通", by_salary["6-9K"]["result"])
        self.assertIn("面议", by_salary["薪资面议"]["decision"])
        self.assertIn("已沟通过", by_salary["7-10K"]["decision"])

        titles = [call["title"] for call in self.page.model.calls]
        self.assertEqual(titles, ["嵌入式软件工程师", "嵌入式开发工程师"])
        salaries = [call["salary"] for call in self.page.model.calls]
        self.assertEqual(salaries, ["4-8K", "6-9K"])

        log = self.page.log_text.toPlainText()
        self.assertIn("卡片薪资 4-8K", log)
        self.assertIn("卡片薪资 6-9K", log)
        self.assertNotIn("test-key-should-be-masked", log)

    def test_stop_during_model_judgement_prevents_click(self):
        delayed = FakeModel(delay_ms=1200)
        self.page.model = delayed
        self.page.start_delivery()
        deadline = 3000
        while not delayed.calls and deadline > 0:
            QTest.qWait(50)
            deadline -= 50
        self.assertTrue(delayed.calls, "模型判定没有开始")
        self.page.stop_delivery("测试停止")
        QTest.qWait(1700)

        self.assertEqual(self.js("window.__clicks"), 0)
        rows = self.rows()
        stopped = [row for row in rows if "已停止" in row["decision"]]
        self.assertTrue(stopped, rows)
        self.assertIn("未沟通", stopped[0]["result"])
        self.assertIn("丢弃", self.page.log_text.toPlainText())

    def test_key_is_masked_in_logs(self):
        self.page._log("Authorization: Bearer " + self.settings.api_key)
        self.assertNotIn(self.settings.api_key, self.page.log_text.toPlainText())
        self.assertIn("***", self.page.log_text.toPlainText())

    def test_empty_detail_still_judges_when_card_facts_exist(self):
        self.wait_loaded(load=True, target=EMPTY_DETAIL)
        self.page._page.runJavaScript(
            "localStorage.removeItem('bossDesktopContacted'); window.__clicks=0;"
        )
        QTest.qWait(150)
        self.run_delivery(timeout=10000)
        self.assertEqual(self.js("window.__clicks"), 1)
        rows = self.rows()
        self.assertEqual(len(rows), 1, rows)
        self.assertIn("通过", rows[0]["decision"])
        self.assertEqual(rows[0]["salary"], "5-7K")
        self.assertEqual(len(self.page.model.calls), 1)
        self.assertEqual(self.page.model.calls[0]["salary"], "5-7K")

    def test_reload_keeps_one_panel_and_reconnects_agent(self):
        self.wait_loaded(reload=True)
        QTest.qWait(800)
        self.assertEqual(self.js("document.querySelectorAll('#boss-desktop-panel').length"), 1)
        self.assertTrue(self.js("Boolean(window.__bossDesktopAgent && window.__bossDesktopAgent.isReady())"))


if __name__ == "__main__":
    unittest.main()
