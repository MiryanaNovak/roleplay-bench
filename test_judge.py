import json
import unittest
import bench
import test_runner
from test_reports import reply

EV = " --evaluator evaluators/judge.yaml"
PRE = "evaluate openrouter-pilot"+EV
LIVE = PRE+" --execute --budget 1 --reserve 0.02"
SCORES = "scores openrouter-pilot"+EV


def decision(mark="pass"):
    return reply(json.dumps({k:dict(verdict=mark,evidence="Friday confirmed")
                             for k in ("date","late")}),cost=0.005)


class Judge(unittest.TestCase):
    cli = test_runner.RunnerTests.cli

    def setUp(self):
        test_runner.RunnerTests.setUp(self)
        bench.record(self.db,1,"result",reply("It is tomorrow.",reasoning="PRIVATE_CONTENT"))
        bench.record(self.db,5,"result",reply(None,"length",1021,1024))
        self.server.reply = (200,decision())

    def test_blind(self):
        data = json.loads(self.cli(PRE))
        self.assertEqual(data["eligible"],1)
        self.assertEqual(data["skipped"]["reasoning_exhausted"],1)
        self.assertFalse(self.server.calls)
        self.cli(LIVE)
        self.assertEqual(len(self.server.calls),1)
        messages = str(self.server.calls[0]["messages"])
        for word in ("PRIVATE_CONTENT","Moonshot","moonshotai","provider","usage","baseline"):
            self.assertNotIn(word,messages)
        self.assertIn("It is tomorrow.",messages)
        self.assertIn("Friday confirmed",self.cli(SCORES+" --details"))

    def test_regrade(self):
        self.cli(LIVE)
        self.cli(LIVE)
        self.assertEqual(len(self.server.calls),1)
        self.server.reply = (200,decision("fail"))
        self.cli(LIVE+" --regrade")
        self.assertEqual(len(bench.history(self.db,1)["grades"]),2)
        out = self.cli(SCORES)
        self.assertIn("0.0%",out)
        self.assertNotIn("100.0%",out)
        self.assertIn("1 graded",out)

    def test_invalid_and_retry(self):
        self.server.reply = (200,reply("{}"))
        self.cli(LIVE)
        self.cli(LIVE)
        self.assertEqual(len(self.server.calls),1)
        self.assertFalse(bench.history(self.db,1)["grades"])
        self.assertIn("invalid",self.cli(SCORES))
        self.server.reply = (200,decision("inconclusive"))
        self.cli(LIVE+" --retry 1")
        self.assertEqual(len(bench.history(self.db,1)["evaluations"]),2)
        self.assertIn("1 graded",self.cli(SCORES))

    def test_budget_and_parallel(self):
        for slot in (2,3,4):
            bench.record(self.db,slot,"result",reply("Friday"))
        self.cli(LIVE+" --concurrency 3 --budget 0.025")
        self.assertEqual(len(self.server.calls),2)
        self.cli(LIVE+" --concurrency 3")
        self.assertEqual(len(self.server.calls),4)
        self.assertIn("4 graded",self.cli(SCORES))
        self.assertEqual(json.loads(self.cli("spend openrouter-pilot"))["reported_usd"],"0")

    def test_resolve(self):
        self.cli(LIVE)
        with self.db:
            self.db.execute("""INSERT INTO review_job(plan,result,rubric,evaluator,request,reserve_usd)
                        SELECT plan,result,rubric,evaluator,request,reserve_usd FROM review_job""")
        self.assertIn("pending",self.cli(SCORES))
        self.cli("recover-grades")
        self.assertIn("unknown",self.cli(SCORES))
        self.assertIn("1 graded",self.cli(SCORES))
        self.cli(LIVE)
        self.assertEqual(len(self.server.calls),1)
