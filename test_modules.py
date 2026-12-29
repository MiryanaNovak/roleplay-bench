import shutil
import tempfile
import unittest
from pathlib import Path
import bench
import modules


class Modules(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for folder in ("experiments","configurations","scenarios","prompts"):
            shutil.copytree(folder,self.root/folder)
        self.pilot = self.root/"experiments/modular-pilot.yaml"
        self.db = bench.connect(":memory:")
        self.addCleanup(self.db.close)

    def resolve(self, path=None):
        return modules.resolve(path or self.pilot,bench.load)

    def test_existing_results_and_grades(self):
        original = bench.load("examples/openrouter.yaml")
        self.assertEqual(self.resolve(),dict(original,name="modular-pilot"))
        bench.plan(self.db,original)
        for n in range(1,9):
            bench.record(self.db,n,"result",b'{"content":"Friday"}')
        bench.grade(self.db,"openrouter-pilot",1,{"id":"test"},Path("examples/grade.yaml").read_bytes())
        bench.plan(self.db,self.resolve())
        rows = bench.coverage(self.db,"modular-pilot")
        self.assertEqual([r["sample"] for r in rows],list(range(1,9)))
        self.assertEqual(rows[0]["grades"],1)
        self.assertTrue(all(r["state"]=="result" for r in rows))

    def test_prompt_revision(self):
        bench.plan(self.db,self.resolve())
        (self.root/"prompts/baseline.txt").write_text("New instruction")
        with self.assertRaisesRegex(ValueError,"Frozen"):
            bench.plan(self.db,self.resolve())
        bench.plan(self.db,dict(self.resolve(),name="changed"))
        rows = bench.coverage(self.db,"changed")
        self.assertTrue(all((r["sample"]>8)==(r["variant"]=="baseline") for r in rows))
        self.assertEqual(bench.history(self.db,1)["config"]["system"],"Continue the scene.")

    def test_cross_product(self):
        (self.root/"scenarios/knowledge/new.yml").write_text(
            "input: {user: test}\nrubric: {a: {category: knowledge, criterion: test}}")
        (self.root/"configurations/models/second.yaml").write_text("model: test/model\nmax_tokens: 100")
        path = self.root/"experiments/prompt-comparison.yaml"
        path.write_text(path.read_text().replace("models/kimi.yaml","models/*.yaml"))
        obj = self.resolve(path)
        self.assertEqual(len(obj["configs"]),4)
        self.assertIn("second__reminder",obj["configs"])
        bench.plan(self.db,obj)
        self.assertEqual(len(bench.coverage(self.db,obj["name"])),24)

    def test_overlap_and_pairs(self):
        self.pilot.write_text(self.pilot.read_text().replace("scenario_files:","scenario_files:\n  - ../scenarios/**/*.yaml")+
                              "pairs: [[appointment, reminder]]\n")
        bench.plan(self.db,self.resolve())
        self.assertEqual(len(bench.coverage(self.db,"modular-pilot")),2)

    def test_inline_compatibility(self):
        for file in ("examples/openrouter.yaml","examples/pilot.yaml"):
            self.assertEqual(self.resolve(file),bench.load(file))

    def test_missing_selector(self):
        self.pilot.write_text(self.pilot.read_text().replace("baseline.yaml","missing*.yaml"))
        with self.assertRaisesRegex(ValueError,"No matching"):
            self.resolve()

    def test_duplicate(self):
        self.pilot.write_text(self.pilot.read_text()+"configs: {baseline: {model: test}}\n")
        with self.assertRaisesRegex(ValueError,"Duplicate"):
            self.resolve()

    def test_text_inputs(self):
        path = self.root/"scenarios/knowledge/private_thought.yaml"
        (path.parent/"persona.txt").write_text("Chiw\n")
        path.write_text(path.read_text().replace("input:","input:\n  persona_file: persona.txt"))
        self.assertEqual(self.resolve()["scenarios"]["private_thought"]["input"]["persona"],"Chiw")

    def test_symlink_outside(self):
        p = self.root/"prompts/baseline.txt"
        p.unlink()
        with tempfile.NamedTemporaryFile(suffix=".txt") as other:
            p.symlink_to(other.name)
            with self.assertRaisesRegex(ValueError,"within"):
                self.resolve()
