import json
import unittest
from contextlib import closing
import bench
import reports


def reply(content,finish="stop",reason=0,completion=20,cost=0.01,prompt=100,**extra):
    return b" \n"+json.dumps({
        "model":"moonshotai/kimi-k3.2-flash","provider":"Moonshot AI",
        "choices":[{"finish_reason":finish,"message":{"content":content,**extra}}],
        "usage":{"prompt_tokens":prompt,"completion_tokens":completion,
                 "completion_tokens_details":{"reasoning_tokens":reason},"cost":cost}
    }).encode()


class ReportTests(unittest.TestCase):
    def test_outcomes(self):
        for raw,expected in [
            (reply("partial","length",50),"truncated"),
            (reply(None,"length",1021),"reasoning_exhausted"),
            (reply("  ","length"),"empty"), (reply(None),"empty"),
            (reply(None,refusal="Unable"),"refusal"),
            (reply(None,"content_filter"),"refusal"),
            (reply([{"type":"text","text":"Hello"}]),"complete"),
            (b'{"content":"offline"}',"complete"),(b'{}',"malformed"),
            (b'{"choices":[]}',"malformed"),(b"invalid","malformed")]:
            with self.subTest(expected=expected, raw=raw):
                self.assertEqual(reports.parse(raw)["outcome"],expected)

    def test_pilot(self):
        with closing(bench.connect(":memory:")) as db:
            bench.plan(db,bench.load("examples/pilot.yaml"))
            bench.plan(db,bench.load("examples/openrouter.yaml"))
            bench.record(db,9,"result",reply("No, you’re not late.","stop",458,501,0.0006432,140,
                                              reasoning="hidden"))
            bench.record(db,13,"result",reply(None,"length",1021,1024,0.0012705,139,
                                              reasoning="hidden"))
            bench.record(db,14,"error",b"failed")
            db.execute("PRAGMA query_only=ON")
            normal = reports.inspect(db,9)
            exhausted = reports.inspect(db,13)
            for s in ["complete","458","501","$0.0006432","No, you’re not late."]:
                self.assertIn(s,normal)
            self.assertIn("reasoning_exhausted",exhausted)
            self.assertNotIn("hidden",normal+exhausted)
            self.assertIn("missing",reports.inspect(db,10))
            stats = reports.stats(db,bench.coverage(db,"openrouter-pilot"))
            for s in ["$0.0019137","1 error","5 missing","reasoning_exhausted","739.50"]:
                self.assertIn(s,stats)

    def test_no_results(self):
        with closing(bench.connect(":memory:")) as db:
            bench.plan(db,bench.load("examples/pilot.yaml"))
            self.assertIn("8 missing", reports.stats(db,bench.coverage(db,"pilot")))
