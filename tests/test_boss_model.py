# -*- coding: utf-8 -*-
"""验证 Python 侧真实异步 HTTP 请求、Key 请求头和 abort。"""

import json
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from PyQt5.QtCore import QEventLoop, QTimer
from PyQt5.QtWidgets import QApplication

from boss_delivery import BossSettings, ModelClient


class _Handler(BaseHTTPRequestHandler):
    seen = []
    delay = 0.0

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0") or 0)
        body = self.rfile.read(length)
        self.seen.append(
            {
                "path": self.path,
                "auth": self.headers.get("Authorization", ""),
                "body": body.decode("utf-8", "replace"),
            }
        )
        if self.delay:
            time.sleep(self.delay)
        payload = json.dumps(
            {
                "choices": [
                    {
                        "message": {
                            "content": '{"match": true, "reason": "本地 mock 通过"}'
                        }
                    }
                ]
            }
        ).encode("utf-8")
        try:
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        self.close_connection = True

    def log_message(self, *_args):
        pass


class ModelClientTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.port = cls.server.server_address[1]

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        _Handler.seen.clear()
        _Handler.delay = 0.0
        self.settings = BossSettings(
            backend={
                "api_url": f"http://127.0.0.1:{self.port}/v1/chat/completions",
                "model": "mock-model",
                "api_key": "local-test-key",
                "prompt": "标题 {jobTitle}\n详情 {jobDescription}",
            }
        )
        self.client = ModelClient(self.settings)

    def test_async_request_sends_key_and_card_salary_to_prompt(self):
        result = {}
        loop = QEventLoop()

        def callback(run_id, request_id, verdict):
            result["verdict"] = verdict
            loop.quit()

        self.client.judge(
            {
                "title": "电子硬件工程师",
                "salary": "4-8K",
                "description": "智能设备原理图设计",
            },
            7,
            "req-1",
            callback,
        )
        QTimer.singleShot(5000, loop.quit)
        loop.exec_()

        self.assertTrue(result.get("verdict", {}).get("match"), result)
        self.assertEqual(result["verdict"]["reason"], "本地 mock 通过")
        self.assertTrue(_Handler.seen)
        request = _Handler.seen[-1]
        self.assertEqual(request["auth"], "Bearer local-test-key")
        self.assertIn("职位卡片薪资：4-8K", request["body"])
        self.assertIn("电子硬件工程师", request["body"])

    def test_explicit_matches_and_low_salaries_never_require_model(self):
        for key in ("local-test-key", ""):
            self.settings.set("api_key", key)
            for salary, expected in [("8-13K", True), ("3-6K", False), ("面议", False)]:
                got = []
                self.client.judge(
                    {"title": "PCB嵌入式开发工程师", "salary": salary},
                    3, "req-local", lambda _, __, verdict: got.append(verdict),
                )
                self.assertEqual(got[0]["match"], expected)
                self.assertEqual(got[0]["source"], "rules")
        self.assertFalse(_Handler.seen)

    def test_abort_does_not_invoke_callback(self):
        _Handler.delay = 1.2
        called = {"value": False}
        loop = QEventLoop()

        def callback(_run_id, _request_id, _verdict):
            called["value"] = True

        self.client.judge(
            {
                "title": "电子硬件工程师",
                "salary": "4-8K",
                "description": "智能设备原理图设计",
            },
            8,
            "req-2",
            callback,
        )
        QTimer.singleShot(100, self.client.abort)
        QTimer.singleShot(1600, loop.quit)
        loop.exec_()
        self.assertFalse(called["value"])


if __name__ == "__main__":
    unittest.main()
