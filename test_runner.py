import os
import json
import tempfile
import threading
import unittest
from contextlib import redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import StringIO
from pathlib import Path
from unittest.mock import patch
import bench
import runner

OK = b'{"id":"abc","provider":"mock","usage":{"cost":0.002},"choices":[{"message":{"content":"Friday"},"finish_reason":"stop"}]}'


class Mock(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def do_POST(self):
        self.server.calls.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
        status,body = self.server.reply
        self.send_response(status)
        self.end_headers()
        self.wfile.write(body)


class RunnerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = str(Path(tmp.name)/"test.db")
        self.db = bench.connect(self.path)
        self.addCleanup(self.db.close)
        bench.plan(self.db,bench.load("examples/openrouter.yaml"))
        server = self.server = ThreadingHTTPServer(("127.0.0.1",0),Mock)
        server.calls = []
        server.reply = (200,OK)
        threading.Thread(target=server.serve_forever,args=(0.01,),daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        for ctx in (patch.object(runner,"URL",f"http://127.0.0.1:{server.server_port}/"),
                    patch.dict(os.environ,OPENROUTER_API_KEY="secret-test-value",no_proxy="127.0.0.1")):
            ctx.start()
            self.addCleanup(ctx.stop)

    def cli(self,cmd):
        with patch("sys.argv",["bench","--db",self.path]+cmd.split()), redirect_stdout(StringIO()) as out:
            try:
                bench.main()
            except SystemExit as exc:
                self.assertEqual(exc.code,2)
                self.assertIn('"stop":',out.getvalue())
        return out.getvalue()

    def live(self,args=""):
        return self.cli("generate openrouter-pilot --execute --budget 1 --reserve 0.01 "+args)

    def test_preview_and_routing(self):
        self.cli("generate openrouter-pilot --show-request")
        self.assertFalse(self.server.calls)
        body = json.loads(runner.build({"user":"test"},{"model":"x/y","system":"Test","provider":"demo","quantization":"fp8","max_tokens":5}))
        self.assertEqual(body["provider"]["only"],["demo"])
        self.assertEqual(body["provider"]["quantizations"],["fp8"])

    def test_parallel_resume(self):
        self.live("--concurrency 3")
        self.live()
        self.assertEqual(len(self.server.calls),8)
        self.assertNotIn("rubric",str(self.server.calls))
        h = bench.history(self.db,1)
        self.assertEqual(h["attempts"][0]["raw"],OK)
        self.assertNotIn("secret-test-value",str(h))
        self.assertEqual(json.loads(self.cli("spend openrouter-pilot"))["reported_usd"],"0.016")
        self.assertEqual(bench.check(self.db),"ok")

    def test_budget_across_restart(self):
        for _ in range(2):
            self.live("--budget 0.012 --concurrency 4")
        self.assertEqual(len(self.server.calls),2)

    def test_interruption(self):
        runner.claim(self.db,"openrouter-pilot",1,None,"{}",runner.Decimal("0.01"))
        self.assertIn("pending",self.cli("status openrouter-pilot"))
        with self.assertRaises(ValueError):
            bench.record(self.db,1,"result",b"x")
        self.cli("recover")
        self.cli("recover")
        self.assertEqual(len(bench.history(self.db,1)["attempts"]),1)
        self.assertIn('"eligible": 7',self.cli("generate openrouter-pilot"))
        self.live("--retry-unknown 1")
        self.assertEqual(len(self.server.calls),1)

    def test_error(self):
        self.server.reply = (429,b"rate limited")
        self.live()
        self.assertIn("error",self.cli("status openrouter-pilot"))
        self.server.reply = (200,OK)
        self.live("--retry-errors --limit 1")
        self.assertEqual(len(bench.history(self.db,1)["attempts"]),2)

    def test_malformed(self):
        self.server.reply = (200,b"broken")
        self.live()
        self.assertEqual(len(self.server.calls),1)
        self.assertEqual(bench.history(self.db,1)["attempts"][0]["state"],"unknown")

    def test_truncated(self):
        self.server.reply = (200,b'{"choices":[{"message":{"content":""},"finish_reason":"length"}]}')
        self.live()
        self.assertEqual(len(self.server.calls),1)
        self.assertEqual(bench.history(self.db,1)["attempts"][0]["state"],"result")

    def test_worker_lock(self):
        with runner.exclusive(self.db), self.assertRaises(ValueError):
            runner.run(self.db,type("Args",(),{"cmd":"recover"}))
