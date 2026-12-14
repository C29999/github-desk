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

from boss_delivery import DEFAULT_URL, BossDeliveryPage, BossSettings, ModelClient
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
            # 记录可投岗位，模拟异步判定完成前的延迟。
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
        self.page._target = 0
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

    def run_delivery(self, timeout=20000, target=None):
        loop = QEventLoop()
        self.page.deliveryFinished.connect(loop.quit)
        self.page.start_delivery(target)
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

    def install_filter_mock(self, change=True):
        ready = self.js("""
          window.refreshes = 0;
          window.wrongClear = 0;
          document.body.insertAdjacentHTML('afterbegin',
            '<a class="clear-search-btn" ka="clear_history_word_click" onclick="wrongClear++">清空</a>' +
            '<div class="filter-condition"><div class="filter-condition-inner">' +
            '<a class="clear-search-btn" ka="empty-filter">清空</a></div></div>');
          const list = document.querySelector('#jobs');
          const first = list.children[0], next = list.children[3];
          list.innerHTML = '';
          list.appendChild(first);
          document.querySelector('[ka="empty-filter"]').onclick = () => {
            window.refreshes++;
            if (%s) {
              list.innerHTML = '';
              setTimeout(() => {list.appendChild(first); list.appendChild(next);}, 350);
            }
          };
          list.children.length === 1 && !!document.querySelector(\'[ka="empty-filter"]\').onclick;
        """ % ("true" if change else "false"))
        self.assertTrue(ready)

    def test_duplicate_refresh_restores_nationwide_before_contact(self):
        self.assertIn("city=100010000", DEFAULT_URL)
        self.install_filter_mock()
        self.js("""
          localStorage.setItem('bossDesktopContacted', '["1001"]');
          const stale = next.cloneNode(true);
          stale.dataset.jobid = 'stale';
          stale.querySelector('.op-btn-chat').onclick = () => window.__clickedJobs.push('stale');
          list.appendChild(stale);
          const filters = document.querySelector('.filter-condition');
          filters.insertAdjacentHTML('afterbegin','<span class="cur-city-label">全国</span>');
          const city = filters.querySelector('.cur-city-label');
          document.querySelector('[ka="empty-filter"]').onclick = () => {
            window.refreshes++;
            city.textContent = '成都';
          };
          city.onclick = () => {
            const dialog = document.createElement('div');
            dialog.className = 'dialog-wrap city-select-dialog';
            dialog.innerHTML = '<ul class="city-list-hot"><li>北京</li><li>全国</li></ul>';
            document.body.appendChild(dialog);
            dialog.querySelector('li:last-child').onclick = () => {
              city.textContent = '全国';
              dialog.remove();
              setTimeout(() => { list.innerHTML=''; list.appendChild(first); list.appendChild(next); }, 300);
            };
          };
        """)
        self.run_delivery(target=1)
        self.assertEqual(self.js("[refreshes, wrongClear, city.innerText]"), [1, 0, "全国"])
        self.assertEqual(self.js("window.__clickedJobs"), ["2002"], self.page.log_text.toPlainText())
        self.assertEqual(self.page._stats, {"greeted": 1, "skipped": 1, "failed": 0})
        self.assertIn("遇到重复岗位", self.page.log_text.toPlainText())

    def test_duplicate_card_refreshes_before_remaining_jobs(self):
        self.install_filter_mock()
        self.js("""
          first.querySelector('.op-btn-chat').textContent='继续沟通';
          list.appendChild(next);
          next.querySelector('.op-btn-chat').addEventListener('click', () => {
            window.countAtClick = window.refreshes;
          });
        """)
        self.run_delivery(target=1)
        self.assertEqual(self.js("window.countAtClick"), 1)
        self.assertEqual(self.js("window.__clickedJobs"), ["2002"])

    def test_repeated_id_refreshes_before_remaining_jobs(self):
        self.install_filter_mock()
        self.js("""
          list.appendChild(first.cloneNode(true));
          list.appendChild(next);
        """)
        self.run_delivery(target=2)
        self.assertEqual(self.js("window.refreshes"), 1)
        self.assertEqual(self.js("window.__clickedJobs"), ["1001", "2002"])
        self.assertEqual(len(self.rows()), 2)

    def test_detail_duplicate_refreshes_immediately_and_stop_cancels(self):
        self.install_filter_mock()
        self.js("""
          list.appendChild(next);
          const chat = document.createElement('button');
          chat.className='btn-startchat';
          chat.textContent='继续沟通';
          document.querySelector('#detail').appendChild(chat);
        """)
        self.page.start_delivery(2)
        for _ in range(80):
            if self.js("refreshes"):
                break
            QTest.qWait(50)
        self.assertEqual(self.js("refreshes"), 1)
        self.assertEqual(len(self.rows()), 1)
        self.page.stop_delivery("重复换批时停止")
        QTest.qWait(1800)
        self.assertEqual(self.js("window.__clickedJobs"), [])
        self.assertEqual(self.page._stats["greeted"], 0)

    def test_filter_refresh_preserves_target_and_deduplicates(self):
        self.install_filter_mock()
        self.run_delivery(target=2)
        self.assertEqual(self.js("window.__clickedJobs"), ["1001", "2002"], self.page.log_text.toPlainText())
        self.assertEqual(self.js("[refreshes, wrongClear]"), [1, 0])
        self.assertEqual(self.page._stats, {"greeted": 2, "skipped": 0, "failed": 0})
        self.assertEqual(len(self.rows()), 2)
        self.assertIn("已沟通 2/2", self.page.stats_label.text())
        self.assertIn("已达到投递目标", self.page.log_text.toPlainText())

    def test_same_jobs_after_filter_refresh_end_once(self):
        self.install_filter_mock(change=False)
        self.run_delivery(target=2)
        self.assertEqual(self.js("[refreshes, wrongClear]"), [1, 0])
        self.assertEqual(self.js("window.__clickedJobs"), ["1001"])
        self.assertFalse(self.page._running)
        self.assertIn("刷新后未发现新岗位", self.page.log_text.toPlainText())

    def test_stop_while_waiting_for_filter_refresh(self):
        self.install_filter_mock()
        self.page.start_delivery(2)
        for _ in range(100):
            if self.js("refreshes"):
                break
            QTest.qWait(50)
        self.assertEqual(self.js("refreshes"), 1)
        self.page.stop_delivery("换批时停止")
        QTest.qWait(2000)
        self.assertEqual(self.js("window.__clickedJobs"), ["1001"])
        self.assertEqual(len(self.rows()), 1)

    def test_target_dialog_counts_success_and_clear_preserves_history(self):
        self.page.start_button.click()
        prompt = self.page._target_dialog
        self.assertEqual(prompt.intValue(), 20)
        self.assertEqual((prompt.intMinimum(), prompt.intMaximum()), (1, 50))
        self.assertFalse(self.page._running)
        self.page.request_delivery()
        self.assertIs(self.page._target_dialog, prompt)
        prompt.setIntValue(1)
        prompt.accept()
        self.assertFalse(self.page.clear_button.isEnabled())
        for _ in range(100):
            if not self.page._running:
                break
            QTest.qWait(50)
        self.assertEqual(self.js("window.__clickedJobs"), ["1001"])
        self.assertEqual(len(self.rows()), 1)
        self.assertIn("已沟通 1/1", self.page.stats_label.text())
        self.assertIn("已达到投递目标", self.page.log_text.toPlainText())

        self.js("document.querySelector('#boss-desktop-panel .primary').click()")
        QTest.qWait(200)
        self.assertIsNotNone(self.page._target_dialog)
        self.page._target_dialog.reject()
        self.assertEqual(len(self.rows()), 1)
        self.assertFalse(self.page._running)

        self.page.clear_button.click()
        self.assertEqual(self.rows(), [])
        self.assertEqual(self.page.log_text.toPlainText(), "")
        self.assertEqual(self.page.stats_label.text(), "已沟通 0 · 已跳过 0 · 失败 0")
        state = self.js("window.__bossDesktopAgent.getState()")
        self.assertEqual(state["logs"], [])
        self.assertEqual(state["results"], [])
        self.assertEqual(state["stats"]["greeted"], 0)
        self.assertEqual(self.js("JSON.parse(localStorage.getItem('bossDesktopContacted'))"), ["1001"])

        # 模拟刷新后按钮仍显示“立即沟通”，本地去重继续生效。
        self.js("document.querySelector('.op-btn-chat').textContent='立即沟通'")
        self.page.start_button.click()
        self.page._target_dialog.setIntValue(1)
        self.page._target_dialog.accept()
        for _ in range(140):
            if not self.page._running:
                break
            QTest.qWait(50)
        self.assertEqual(self.js("window.__clickedJobs"), ["1001", "2002"])
        self.assertEqual(self.page._stats, {"greeted": 1, "skipped": 3, "failed": 0})
        self.assertEqual(len(self.rows()), 4)
        self.assertTrue(self.page.clear_button.isEnabled())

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
        self.assertIn("已检查完当前列表，未达到目标", self.page.log_text.toPlainText())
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

    def test_font_digits_detail_only_button_and_second_run(self):
        # 复现 BOSS 岗位标题和薪资在同一行、按钮只在右侧详情的布局。
        self.js("""
          const jobs = document.querySelectorAll('li.job-card-box');
          const data = [
            ['嵌入式软件', '30-35K·14薪'],
            ['PCB嵌入式开发工程师', '8-13K'],
            ['MCU硬件测试', '150-250元/天'],
            ['电子硬件工程师', '200-210元/天'],
            ['嵌入式硬件', '3-6K'],
            ['嵌入式硬件', '6-9K'],
            ['嵌入式硬件', '7-10K']
          ];
          function encodeSalary(s) {
            return s.replace(/[0-9]/g, d => String.fromCharCode(0xe031 + Number(d)));
          }
          const pane = document.querySelector('#detail');
          pane.removeAttribute('data-jobid');
          pane.innerHTML = '<div class="job-detail-header"><span class="job-name"></span>' +
            '<span class="job-salary"></span><div class="job-detail-op">' +
            '<a class="op-btn op-btn-chat">立即沟通</a></div></div>' +
            '<div class="job-detail-body"><p class="desc"></p></div><a class="more-job-btn"></a>';
          jobs.forEach((old, i) => {
            const card = old.cloneNode(false);
            old.replaceWith(card);
            card.removeAttribute('data-jobid');
            card.innerHTML = '<div class="job-title"><a class="job-name" href="/job_detail/id' +
              i + '.html">' + data[i][0] + '</a><span class="job-salary">' +
              encodeSalary(data[i][1]) + '</span></div>';
            card.onclick = () => {
              pane.querySelector('.job-name').textContent = data[i][0];
              pane.querySelector('.job-salary').textContent = encodeSalary(data[i][1]);
              pane.querySelector('.more-job-btn').href = '/job_detail/id' + i + '.html';
              pane.querySelector('.desc').textContent = i === 3 ? '基于STM32进行板卡设计' : '';
              const btn = pane.querySelector('.op-btn-chat');
              btn.textContent = i === 6 ? '继续沟通' : '立即沟通';
              btn.onclick = () => { window.__clickedJobs.push(i); btn.textContent = '继续沟通'; };
            };
          });
        """)
        self.page.model = ModelClient(BossSettings(backend={"api_key": ""}))
        self.run_delivery()
        self.assertEqual(self.js("window.__clickedJobs"), [0, 1, 3, 5], self.rows())
        self.assertEqual(self.rows()[0]["title"], "嵌入式软件")
        self.assertEqual(self.rows()[0]["salary"], "30-35K·14薪")
        self.assertEqual(self.rows()[2]["salary"], "150-250元/天")
        self.assertIn("已沟通过", self.rows()[-1]["decision"])
        self.js("document.querySelectorAll('.job-salary')[2].textContent = '210-280元/天'")
        self.run_delivery()
        self.assertEqual(self.js("window.__clickedJobs"), [0, 1, 3, 5, 2])
        self.assertIn("本地记录已沟通过", self.page.log_text.toPlainText())
        self.assertIn("已发起沟通", self.rows()[9]["result"])

    def install_receipt_mock(self, mode):
        self.js("""
          window.mode = '%s';
          window.stays = 0;
          window.continues = 0;
          // 故意在最前面放置隐藏的旧弹窗。
          document.body.insertAdjacentHTML('afterbegin',
            '<div class="dialog-wrap" hidden><h3>已向BOSS发送消息</h3></div>');
          document.querySelectorAll('.job-card-box').forEach((card, i) => {
            if (i !== 0 && i !== 3) { card.remove(); return; }
            const orig = card.querySelector('.op-btn-chat');
            const button = orig.cloneNode(true);
            orig.replaceWith(button);
            button.onclick = event => {
              event.preventDefault();
              event.stopPropagation();
              window.__clickedJobs.push(card.dataset.jobid);
              if (window.mode === 'normal' && i === 3) button.innerText = '继续沟通';
              setTimeout(() => {
                const modal = document.createElement('div');
                modal.className = 'zp-start-chat-greet-dialog';
                modal.innerHTML = '<div class="zp-start-chat-greet-header"><h3>已向BOSS发送消息</h3></div>' +
                  '<div class="zp-start-chat-greet-footer"><a class="zp-start-chat-greet-btn">留在此页</a>' +
                  '<a class="zp-start-chat-greet-btn zp-start-chat-greet-btn-primary">继续沟通</a></div>';
                modal.querySelector('a').onclick = () => {
                  window.stays++;
                  if (window.mode === 'normal') setTimeout(() => modal.remove(), 120);
                };
                modal.querySelector('a:last-child').onclick = () => window.continues++;
                document.body.appendChild(modal);
              }, 250);
            };
          });
        """ % mode)

    def test_sent_receipt_stays_on_list_and_counts_once(self):
        self.install_receipt_mock("normal")
        self.run_delivery()
        self.assertEqual(self.js("window.__clickedJobs"), ["1001", "2002"])
        self.assertEqual(self.js("[window.stays, window.continues]"), [2, 0])
        self.assertEqual(self.page._stats, {"greeted": 2, "skipped": 0, "failed": 0})
        self.assertEqual([row["result"] for row in self.rows()], ["已发起沟通"] * 2)
        self.run_delivery()
        self.assertEqual(self.js("window.__clickedJobs"), ["1001", "2002"])

    def test_stuck_success_dialog_stops_next_job_and_is_not_reused(self):
        self.install_receipt_mock("stuck")
        self.run_delivery()
        self.assertEqual(self.page._stats["greeted"], 1)
        self.assertIn("弹窗未关闭", self.page.log_text.toPlainText())
        self.run_delivery()
        self.assertEqual(self.page._stats["greeted"], 0)
        self.assertEqual(self.js("window.__clickedJobs"), ["1001"])
        self.assertEqual(self.js("[window.stays, window.continues]"), [1, 0])

    def test_unrelated_popup_does_not_confirm_send(self):
        self.install_receipt_mock("blocked")
        self.js("""
          const trigger = document.querySelector('.op-btn-chat');
          trigger.onclick = e => {
            e.preventDefault();
            e.stopPropagation();
            window.__clickedJobs.push('1001');
            document.body.insertAdjacentHTML('beforeend',
              '<div class="dialog-wrap"><h3>请先确认</h3><p>已发送验证码</p>' +
              '<button onclick="window.stays++">留在此页</button></div>');
          };
        """)
        self.run_delivery()
        self.assertEqual(self.js("window.__clickedJobs"), ["1001"])
        self.assertEqual(self.js("window.stays"), 0)
        self.assertEqual(self.page._stats["greeted"], 0)
        self.assertEqual(self.rows()[0]["result"], "结果未知")

    def test_detail_changes_during_judgment(self):
        self.page.model = FakeModel(delay_ms=600)
        self.js("""
          document.querySelectorAll('.job-card-box:not(:first-child),.job-card-footer').forEach(e=>e.remove());
          const btn = document.createElement('button');
          btn.className = 'btn-startchat';
          btn.innerText = '立即沟通';
          btn.onclick = () => {window.__clicks++; btn.innerText = '继续沟通';};
          document.querySelector('#detail').appendChild(btn);
        """)
        self.page.start_delivery()
        for _ in range(60):
            if self.page.model.calls:
                break
            QTest.qWait(50)
        self.assertTrue(self.page.model.calls)
        self.js("showDetail('2002')")
        QTest.qWait(1100)
        self.assertEqual(self.js("window.__clicks"), 0)
        self.assertIn("详情未与本岗位关联", self.rows()[0]["decision"])

    def test_stop_after_pass_before_click(self):
        self.page.start_delivery()
        for _ in range(200):
            if "✅ 通过" in self.page.log_text.toPlainText():
                break
            QTest.qWait(10)
        self.assertIn("✅ 通过", self.page.log_text.toPlainText())
        self.page.stop_delivery("通过后停止")
        QTest.qWait(400)
        self.assertEqual(self.js("window.__clicks"), 0)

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
