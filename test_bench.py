import unittest
import tempfile
import sqlite3
import subprocess
import sys
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import bench as b


class Ledger(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)/"db"
        self.db = b.connect(self.path)
        self.addCleanup(self.db.close)
        self.m = b.load("examples/pilot.yaml")
        b.plan(self.db,self.m)
        self.ev = b.load("examples/reviewer.yaml")
        self.raw = Path("examples/grade.yaml").read_bytes()

    def test_resume_and_reuse(self):
        b.record(self.db,1,"result",b"reply")
        self.db.close()
        with closing(b.connect(self.path)) as db:
            b.plan(db,self.m)
            self.m.update(name="more",repetitions=3)
            b.plan(db,self.m)
            rows = b.coverage(db,"more")
            self.assertEqual(len(rows),12)
            self.assertEqual(rows[0]["state"],"result")
            self.m.update(name="fresh",pool="independent")
            b.plan(db,self.m)
            self.assertTrue(all(r["state"]=="missing" for r in b.coverage(db,"fresh")))

    def test_regrade(self):
        b.record(self.db,1,"result",b"reply")
        for raw in (self.raw,self.raw.replace(b"pass",b"fail")):
            b.grade(self.db,"pilot",1,self.ev,raw)
        self.assertEqual(b.coverage(self.db,"pilot")[0]["grades"],2)
        self.assertEqual(b.coverage(self.db,"pilot",'{"id":"other"}')[0]["grades"],0)
        self.m["scenarios"]["appointment"]["rubric"]["date"]["criterion"]="Friday required"
        self.m["name"]="revised"
        b.plan(self.db,self.m)
        row = b.coverage(self.db,"revised")[0]
        self.assertEqual((row["state"],row["grades"]),("result",0))
        b.grade(self.db,"revised",1,self.ev,self.raw)
        self.assertEqual(len(b.history(self.db,1)["grades"]),3)

    def test_edit(self):
        self.m["configs"]["baseline"]["system"]="changed"
        with self.assertRaises(ValueError):
            b.plan(self.db,self.m)
        self.m["name"]="new"
        b.plan(self.db,self.m)
        self.assertNotEqual(b.coverage(self.db,"new")[0]["sample"],1)
        self.assertEqual(b.history(self.db,1)["config"]["system"],"Continue the scene.")

    def test_atomic_import(self):
        self.m.update(name="bad",pairs=[["appointment","baseline"],["invalid","baseline"]])
        with self.assertRaises(KeyError):
            b.plan(self.db,self.m)
        self.assertEqual(self.db.execute("select count(*) from plan").fetchone()[0],1)

    def test_attempts(self):
        for state in ("unknown","error","result"):
            b.record(self.db,1,state,b"raw")
        with self.assertRaises(ValueError):
            b.record(self.db,1,"result",b"duplicate")
        self.assertEqual(len(b.history(self.db,1)["attempts"]),3)
        with self.assertRaises(sqlite3.IntegrityError):
            with self.db:
                self.db.execute("DELETE FROM attempt")

    def test_race(self):
        def write(i):
            with closing(b.connect(self.path)) as db:
                try:
                    b.record(db,1,"result",str(i).encode())
                    return True
                except ValueError:
                    return False
        with ThreadPoolExecutor(4) as pool:
            self.assertEqual(sum(pool.map(write,range(8))),1)

    def test_backup(self):
        b.record(self.db,1,"result",b"raw bytes\xff")
        b.grade(self.db,"pilot",1,self.ev,self.raw)
        target = self.path.with_suffix(".copy")
        b.backup(self.db,target)
        with closing(b.connect(target)) as copy:
            self.assertEqual(b.history(copy,1),b.history(self.db,1))
        with self.assertRaises(FileExistsError):
            b.backup(self.db,target)

    def test_killed_writer(self):
        subprocess.run([sys.executable,"-c","""import os,sys,bench
db=bench.connect(sys.argv[1])
bench.record(db,1,'result',b'committed')
db.execute("INSERT INTO attempt(sample,state,raw) VALUES(2,'result',x'00')")
os._exit(0)""",str(self.path)],check=True)
        self.assertEqual([r["state"] for r in b.coverage(self.db,"pilot")[:2]],["result","missing"])

    def test_bad_grade(self):
        b.record(self.db,1,"result",b"")
        with self.assertRaises(ValueError):
            b.grade(self.db,"pilot",1,self.ev,b"marks: {wrong: pass}")
        self.assertEqual(b.coverage(self.db,"pilot")[0]["grades"],0)
