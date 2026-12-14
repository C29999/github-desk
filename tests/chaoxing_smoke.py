"""Windows 下运行 python tests/chaoxing_smoke.py。只用内存网页和本地模拟模型。"""
import json
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app
from boss_delivery import BossSettings
from chaoxing_chat import STUDY_PROMPT, SUMMARY_REQUEST
from PyQt5.QtCore import QSettings, QTemporaryDir, QTimer, Qt, QUrl
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication

HTML = """
<h2>信号与系统 · 模拟作业</h2>
<div class="questionLi"><h3 class="mark_name">1. (单选题) 1 + 1 等于多少？</h3>
<div class="stem_answer">
<div class="answerBg" role="radio" onclick="this.classList.add('selected')"><span>A</span><span class="answer_p">2</span></div>
<div class="answerBg" role="radio"><span>B</span><span class="answer_p">3</span></div></div></div>
<div class="questionLi"><h3 class="mark_name">2. (多选题) 选择偶数</h3>
<label><input type="checkbox">2</label><label><input type="checkbox">3</label><label><input type="checkbox">4</label></div>
<div class="questionLi"><h3 class="mark_name">3. (简答题) 解释采样定理</h3><textarea></textarea></div>
<div class="questionLi"><h3 class="mark_name">4. (填空题) 已有答案</h3><input type="text" value="保留"></div>
<div class="questionLi"><h3 class="mark_name">5. (计算题) 见图<img></h3></div>
<button onclick="window.submitted=true">提交作业</button>
"""


class Mock(BaseHTTPRequestHandler):
    requests = []
    messages = []

    def do_POST(self):
        data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        messages = data["messages"]
        self.messages.append(messages)
        if "JSON 对象" in messages[0]["content"]:
            item = json.loads(messages[1]["content"])
            self.requests.append(item)
            answer = {"单选": "A", "多选": "AC", "简答": "模拟答案", "填空": "覆盖"}[item["kind"]]
            content = "bad" if data["model"] == "invalid" else json.dumps({"answer": answer, "explanation": "模拟解析"})
        elif len(messages) > 2:
            content = "例如，信号的最高频率为 3 kHz 时，通常会选择高于 6 kHz 的采样频率。"
        else:
            content = "采样定理说明带限信号的采样频率与最高频率之间的关系。\n复习时注意区分采样频率和采样周期。"
        if data["model"] == "empty":
            content = ""
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps({"choices": [{"message": {"content": content}}]}).encode())


def wait(check):
    until = time.monotonic() + 6
    while not check():
        assert time.monotonic() < until, "等待超时"
        QTest.qWait(30)


def js(page, code):
    result = []
    page.runJavaScript(code, result.append)
    wait(lambda: result)
    return result[0]


def main():
    qt = QApplication(sys.argv)
    qt.setApplicationName("CXStudySmoke")
    server = ThreadingHTTPServer(("127.0.0.1", 0), Mock)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    app.MainWindow._start_scan = lambda self: None
    window = app.MainWindow()
    window.setAttribute(Qt.WA_DontShowOnScreen)
    window.show()
    cx = window.chaoxing_page
    panel = cx.assistant
    temp = QTemporaryDir()
    panel.preferences = QSettings(temp.filePath("study.ini"), QSettings.IniFormat)
    panel.boss.settings = BossSettings(backend=dict(
        api_url=f"http://127.0.0.1:{server.server_port}/", api_key="dummy", model="mock", prompt="投递专用规则"))
    cx.home_url = "about:blank"
    try:
        window.nav_buttons["chaoxing"].click()
        page = cx._page
        wait(lambda: cx.chip.text() == "已加载")
        base = QUrl("https://mooc1.chaoxing.com/mock")
        page.setHtml(HTML, base)
        wait(lambda: len(panel.rows) == 5)
        assert window.windowTitle() == "春之雪工具库"
        assert window.nav_buttons["monitor"].y() < window.nav_buttons["chaoxing"].y()
        def edit_prompt():
            dialog = qt.activeModalWidget()
            dialog.prompt.appendPlainText("学习专用规则")
            dialog.accept()

        QTimer.singleShot(50, edit_prompt)
        panel.config.click()
        assert panel.study_prompt() == STUDY_PROMPT + "\n学习专用规则"
        assert panel.boss.settings.prompt == "投递专用规则"
        assert not Mock.requests
        assert panel.rows[0]["options"] == ["A. 2", "B. 3"]
        panel.batch.click()
        wait(lambda: not panel.queue)
        assert len(Mock.requests) == 4, panel.hint.text()
        assert panel.answer.toPlainText() == "A"
        assert not js(page, "document.querySelector('.selected') !== null")
        panel.items.setCurrentRow(2)
        panel.answer.setPlainText("手动修改")
        panel.mode_group.button(1).click()
        chat = panel.chat
        chat.current.click()
        assert "采样定理" in chat.editor.toPlainText()
        assert "手动修改" in chat.editor.toPlainText()
        chat.editor.setPlainText("请解释采样定理。")
        chat.send.click()
        wait(lambda: len(chat.history) == 1)
        chat.editor.setPlainText("能举个具体例子吗？")
        chat.send.click()
        wait(lambda: len(chat.history) == 2)
        assert [m["role"] for m in Mock.messages[-1]] == ["system", "user", "assistant", "user"]
        assert all("学习专用规则" in m[0]["content"] and "投递专用规则" not in m[0]["content"]
                   for m in Mock.messages)
        assert "JSON 对象" not in Mock.messages[-1][0]["content"]
        if len(sys.argv) > 1:
            QTest.qWait(250)
            window.grab().save(sys.argv[1])
        chat.clear_button.click()
        assert not chat.history and not chat.transcript.toPlainText()
        chat.summary.click()
        wait(lambda: SUMMARY_REQUEST in chat.editor.toPlainText())
        assert "解释采样定理" in chat.editor.toPlainText()
        assert "手动修改" not in chat.editor.toPlainText()
        assert len(Mock.messages) == 6
        chat.send.click()
        wait(lambda: len(chat.history) == 1)
        assert len(Mock.messages[-1]) == 2
        chat.editor.setPlainText("这次停止")
        chat.send.click()
        chat.stop.click()
        assert not panel.chat_reply and "这次停止" in chat.editor.toPlainText()
        panel.boss.settings.set("model", "empty")
        chat.send.click()
        wait(lambda: not panel.chat_reply)
        assert "未返回" in chat.status.text() and len(chat.history) == 1
        panel.boss.settings.set("model", "mock")
        chat.clear_button.click()
        panel.mode_group.button(0).click()
        panel.fill_all.click()
        wait(lambda: "尝试填入" in panel.hint.text())
        assert js(page, "document.querySelector('textarea').value") == "手动修改"
        assert js(page, "document.querySelectorAll('input:checked').length") == 2
        assert js(page, "document.querySelectorAll('.selected').length") == 1
        assert js(page, "document.querySelector('input[type=text]').value") == "保留"
        assert not js(page, "window.submitted")
        panel.fill_all.click()
        QTest.qWait(100)
        assert "填入 0" in panel.hint.text()
        panel.single.click()
        panel.stop.click()
        QTest.qWait(100)
        assert panel.reply is None and not panel.queue
        assert panel.answer.toPlainText() == "手动修改"
        panel.boss.settings.set("model", "invalid")
        panel.single.click()
        wait(lambda: not panel.queue)
        assert "格式异常" in panel.hint.text()
        assert panel.answer.toPlainText() == "手动修改"
        js(page, "document.querySelector('h3').textContent='新题'")
        panel.fill_all.click()
        wait(lambda: "变化" in panel.hint.text() or not panel.drafts)
        page.setHtml("<li><h3>模拟作业</h3>未提交 截止 12-18 23:59</li>", base)
        wait(lambda: len(panel.rows) == 1)
        assert "12-18" in panel.rows[0]["details"]
        page.setHtml("""
            <table><tr><th>课程名称</th><th>考试名称</th><th>考试时间</th><th>作答状态</th></tr>
            <tr><td>信号与系统</td><td>期末考试</td><td>12-18 12:00 至 12-18 14:00</td>
            <td>未参加</td></tr></table>""", base)
        wait(lambda: panel.rows and panel.rows[0]["stem"] == "期末考试")
        assert panel.rows[0]["details"] == "信号与系统 · 未参加 · 截止 12-18 14:00"
        page.setHtml('<div class="questionLi"><h3>1. (填空题) 数值</h3>'
                     '<input type="text"><input type="text"></div>', base)
        wait(lambda: panel.rows and panel.rows[0]["kind"] == "填空")
        assert not panel.drafts
        panel.answer.setPlainText("甲\n乙")
        panel.fill_one.click()
        wait(lambda: "填入 1" in panel.hint.text())
        assert js(page, "Array.from(document.querySelectorAll('input'), el => el.value)") == ["甲", "乙"]
        panel.mode_group.button(1).click()
        page.setHtml("<article>课文内容<span>选中片段</span></article>", base)
        wait(lambda: not panel.rows and cx.chip.text() == "已加载")
        chat.summary.click()
        wait(lambda: "课文内容" in chat.editor.toPlainText())
        chat.editor.clear()
        js(page, "getSelection().selectAllChildren(document.querySelector('span'))")
        chat.selection.click()
        wait(lambda: chat.editor.toPlainText() == "选中片段")
        chat.summary.click()
        assert chat.editor.toPlainText() == SUMMARY_REQUEST + "\n\n选中片段"
        page.setHtml(HTML, QUrl("https://example.invalid/"))
        QTest.qWait(300)
        assert not panel.rows
        print("Chaoxing smoke OK")
    finally:
        window.close()
        qt.processEvents()
        server.shutdown()


if __name__ == "__main__":
    main()
