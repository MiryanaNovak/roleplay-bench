"""RPBench roleplay experiment ledger and OpenRouter runner."""
import argparse
import hashlib
import json
from pathlib import Path
import sqlite3
import sys
from contextlib import closing
import yaml
import runner
import reports
import judge
import modules


class Loader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        data = super().construct_mapping(node, deep)
        if len(data) != len(node.value) or any(type(k) is not str for k in data):
            raise ValueError("Use unique string keys (quote YAML booleans and numbers)")
        return data


def load(path):
    return yaml.load(Path(path).read_text(encoding="utf8"), Loader)


def canonical(obj):
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, allow_nan=False,
                      separators=(",", ":"))


def snapshot(db, kind, value):
    body = canonical(value)
    key = hashlib.sha256((kind + "\n" + body).encode()).hexdigest()
    db.execute("INSERT INTO snapshot VALUES(?,?,?) ON CONFLICT(id) DO NOTHING",
               (key, kind, body))
    return key


def connect(path):
    db = sqlite3.connect(path, timeout=10)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    db.execute("PRAGMA recursive_triggers=ON")
    db.execute("PRAGMA synchronous=FULL")
    version = db.execute("PRAGMA user_version").fetchone()[0]
    if version not in (0, 1, 2, 3):
        raise ValueError("Unsupported database version")
    if version == 0:
        if db.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone():
            raise ValueError("Unrecognized database")
        db.execute("PRAGMA journal_mode=WAL")
        schema = Path(__file__).with_name("schema.sql").read_text()
        for table in ("snapshot", "plan", "sample", "target", "attempt", "grade"):
            for action in ("UPDATE", "DELETE"):
                schema += f"""CREATE TRIGGER IF NOT EXISTS protect_{table}_{action}
                BEFORE {action} ON {table} BEGIN SELECT RAISE(ABORT,'immutable'); END;"""
        db.executescript("BEGIN IMMEDIATE;"+schema+"PRAGMA user_version=1; COMMIT;")
    if version < 2:
        if version == 1:
            require(db.execute("SELECT count(*) FROM sqlite_master WHERE type='table' AND name IN ('snapshot','plan','sample','target','attempt','grade')").fetchone()[0]==6, "Unrecognized v1 database")
            from uuid import uuid4
            save = str(path)+".v1-"+uuid4().hex+".bak"
            backup(db, save)
            print("Pre-upgrade backup:", save, file=sys.stderr)
        sql = Path(__file__).with_name("worker.sql").read_text()
        for table in ("dispatch","receipt"):
            for action in ("UPDATE","DELETE"):
                sql += f"""CREATE TRIGGER IF NOT EXISTS protect_{table}_{action}
                BEFORE {action} ON {table} BEGIN SELECT RAISE(ABORT,'immutable'); END;"""
        db.executescript("BEGIN IMMEDIATE;"+sql+"PRAGMA user_version=2; COMMIT;")
    if version < 3:
        if version == 2:
            from uuid import uuid4
            save = str(path)+".v2-"+uuid4().hex+".bak"
            backup(db,save)
            print("Pre-upgrade backup:",save,file=sys.stderr)
        sql = Path(__file__).with_name("judge.sql").read_text()
        for table in ("review_job","review_reply"):
            for action in ("UPDATE","DELETE"):
                sql += f"""CREATE TRIGGER IF NOT EXISTS protect_{table}_{action}
                BEFORE {action} ON {table} BEGIN SELECT RAISE(ABORT,'immutable'); END;"""
        db.executescript("BEGIN IMMEDIATE;"+sql+"PRAGMA user_version=3; COMMIT;")
    return db


def require(test, message):
    if not test:
        raise ValueError(message)


def plan(db, m):
    name = m["name"]
    count = m["repetitions"]
    pool = m.get("pool", "shared")
    require(type(count) is int and count > 0, "Invalid repetitions")
    require(all(isinstance(x,str) and x.strip() for x in (name,pool)), "Invalid name or pool")
    require(set(m) <= {"name","pool","repetitions","scenarios","configs","pairs"},
            "Unexpected plan field")
    scenes, configs = m["scenarios"], m["configs"]
    pairs = m.get("pairs", [[s,c] for s in scenes for c in configs])
    require(pairs and all(isinstance(p,list) and len(p)==2 for p in pairs), "Invalid pairs")
    with db:
        manifest = snapshot(db,"manifest",m)
        old = db.execute("SELECT manifest FROM plan WHERE name=?", (name,)).fetchone()
        if old:
            require(old[0] == manifest, "Frozen plan changed. Give the revision a new name.")
            return name
        db.execute("INSERT INTO plan(name,manifest) VALUES(?,?)",(name,manifest))
        for s,c in pairs:
            scene = scenes[s]
            require(set(scene)=={"input","rubric"}, "Expected input and rubric")
            for part in (scene["input"],scene["rubric"],configs[c]):
                require(isinstance(part,dict) and part, "Empty or invalid definition")
            for rule in scene["rubric"].values():
                require(rule["category"] and rule["criterion"], "Incomplete rubric")
            sid = snapshot(db,"scenario",scene["input"])
            cid = snapshot(db,"config",configs[c])
            rid = snapshot(db,"rubric",scene["rubric"])
            for rep in range(1,count+1):
                key = (sid,cid,pool,rep)
                db.execute("""INSERT INTO sample(scenario,config,pool,rep)
                           VALUES(?,?,?,?) ON CONFLICT DO NOTHING""",key)
                slot = db.execute("""SELECT id FROM sample WHERE
                    (scenario,config,pool,rep)=(?,?,?,?)""",key).fetchone()[0]
                db.execute("INSERT INTO target VALUES(?,?,?,?,?)",(name,s,c,slot,rid))
    return name


def record(db, slot, state, raw):
    with db:
        db.execute("BEGIN IMMEDIATE")
        require(not db.execute("SELECT 1 FROM pending_send WHERE sample=?", (slot,)).fetchone(), "Pending dispatch. Stop worker and recover first.")
        require(not db.execute("SELECT 1 FROM attempt WHERE sample=? AND state='result'",
                               (slot,)).fetchone(), "Already completed. Use another repetition.")
        return db.execute("INSERT INTO attempt(sample,state,raw) VALUES(?,?,?)",
                          (slot,state,raw)).lastrowid


def grade(db, name, slot, evaluator, raw):
    row = db.execute("""SELECT a.id,t.rubric,s.body FROM target t
        JOIN attempt a ON a.sample=t.sample JOIN snapshot s ON s.id=t.rubric
        WHERE t.plan=? AND t.sample=? AND a.state='result'""",(name,slot)).fetchone()
    require(row,"No completed sample in this plan")
    marks = yaml.load(raw, Loader)["marks"]
    require(set(marks)==set(json.loads(row["body"])), "Assertion IDs must match rubric")
    require(all(x in ("pass","fail","inconclusive") for x in marks.values()),"Invalid mark")
    require(isinstance(evaluator,dict) and evaluator.get("id"),"Missing evaluator id")
    with db:
        eid = snapshot(db,"evaluator",evaluator)
        return db.execute("INSERT INTO grade(result,rubric,evaluator,raw) VALUES(?,?,?,?)",
                          (row["id"],row["rubric"],eid,raw)).lastrowid


def coverage(db,name,evaluator=None):
    rows = db.execute("""SELECT t.sample,t.scene,t.variant,s.rep,
        CASE WHEN EXISTS(SELECT 1 FROM pending_send WHERE sample=t.sample) THEN 'pending' ELSE coalesce(a.state,'missing') END AS state,a.id AS attempt,
        (SELECT count(*) FROM grade g JOIN snapshot e ON e.id=g.evaluator
         WHERE g.result=a.id AND g.rubric=t.rubric AND (? IS NULL OR e.body=?)) AS grades
        FROM target t JOIN sample s ON s.id=t.sample
        LEFT JOIN attempt a ON a.id=(SELECT max(id) FROM attempt WHERE sample=t.sample)
        WHERE t.plan=? ORDER BY t.scene,t.variant,s.rep""",
        (evaluator,evaluator,name)).fetchall()
    require(rows,"Unknown plan")
    return [dict(r) for r in rows]


def check(db):
    require(db.execute("PRAGMA integrity_check").fetchone()[0]=="ok","Integrity failure")
    require(not db.execute("PRAGMA foreign_key_check").fetchone(),"Broken references")
    for key,kind,body in db.execute("SELECT * FROM snapshot"):
        require(hashlib.sha256((kind+"\n"+body).encode()).hexdigest()==key,"Bad snapshot")
    return "ok"


def backup(db,path):
    with Path(path).open("xb"):
        pass
    with closing(sqlite3.connect(path)) as copy:
        db.backup(copy)
        return check(copy)


def history(db, slot):
    data = {}
    for kind in ("scenario","config"):
        row = db.execute(f"SELECT body FROM snapshot JOIN sample ON snapshot.id=sample.{kind} WHERE sample.id=?",(slot,)).fetchone()
        require(row,"Unknown sample")
        data[kind] = json.loads(row[0])
    data["plans"] = [dict(r) for r in db.execute("""SELECT plan,scene,variant,rep,pool,body AS rubric
        FROM target JOIN sample ON sample.id=target.sample JOIN snapshot ON snapshot.id=target.rubric
        WHERE sample=?""",(slot,))]
    data["attempts"] = [dict(r) for r in db.execute("SELECT * FROM attempt WHERE sample=? ORDER BY id",(slot,))]
    data["grades"] = [dict(r) for r in db.execute("""SELECT g.*,e.body AS reviewer,r.body AS criteria
        FROM grade g JOIN snapshot e ON g.evaluator=e.id JOIN snapshot r ON g.rubric=r.id
        JOIN attempt a ON g.result=a.id WHERE a.sample=? ORDER BY g.id""",(slot,))]
    data["evaluations"] = [dict(r) for r in db.execute("""SELECT j.*,p.grade,p.state,p.raw,p.http_status,
        p.seconds,p.cost_usd,p.note FROM review_job j JOIN attempt a ON a.id=j.result
        LEFT JOIN review_reply p ON p.job=j.id WHERE a.sample=? ORDER BY j.id""",(slot,))]
    data["requests"] = [dict(r) for r in db.execute("""SELECT d.*,r.attempt,r.http_status,r.seconds,r.cost_usd,r.note
        FROM dispatch d LEFT JOIN receipt r ON d.id=r.dispatch WHERE d.sample=? ORDER BY d.id""",(slot,))]
    return data


def status_table(rows):
    headers = ("Sample", "Scene", "Config", "Rep", "State", "Attempt", "Grades")
    data = [(str(r["sample"]), r["scene"], r["variant"], str(r["rep"]),
             r["state"], "-" if r["attempt"] is None else str(r["attempt"]),
             str(r["grades"])) for r in rows]
    if not data:
        return "No matching samples."
    widths = [max(map(len, col)) for col in zip(headers, *data)]

    def line(values):
        return " | ".join(value.rjust(width) if i in (0, 3, 5, 6) else value.ljust(width)
                          for i, (value, width) in enumerate(zip(values, widths)))

    divider = "-+-".join("-" * width for width in widths)
    return "\n".join([line(headers), divider, *map(line, data)])


def matrix(rows):
    cells = {}
    for row in rows:
        counts = cells.setdefault((row["scene"],row["variant"]),[0,0,0])
        counts[0] += bool(row["grades"])
        counts[1] += row["state"] == "result"
        counts[2] += 1
    variants = sorted({v for _,v in cells})
    lines = [["scenario",*variants]]
    for scene in sorted({s for s,_ in cells}):
        lines.append([scene,*["/".join(map(str,cells.get((scene,v),()))) or "-"
                              for v in variants]])
    widths = [max(map(len,col)) for col in zip(*lines)]
    return "\n".join("  ".join(x.ljust(w) for x,w in zip(line,widths)) for line in lines)


def main():
    env = Path(__file__).resolve().with_name(".env")
    if env.is_file():
        try:
            from dotenv import load_dotenv
        except ImportError:
            pass
        else:
            load_dotenv(env, override=False)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default="bench.sqlite")
    commands = parser.add_subparsers(dest="cmd", required=True)
    for spec in ("plan file","resolve file","plans","manifest name","status name","matrix name","history slot","inspect slot","stats name",
                 "record slot file","grade name slot evaluator file","backup file","check"):
        cmd,*fields = spec.split()
        sub = commands.add_parser(cmd)
        for field in fields:
            sub.add_argument(field,type=int if field=="slot" else str)
        if cmd=="record":
            sub.add_argument("--state",choices=["result","error","unknown"],default="result")
        if cmd in ("status","matrix"):
            sub.add_argument("--evaluator")
        if cmd=="status":
            sub.add_argument("--filter",choices=["missing","pending","ungraded","error","unknown"])
    runner.arguments(commands)
    judge.arguments(commands)
    a = parser.parse_args()
    try:
        if a.cmd in ("plan","resolve"):
            resolved = modules.resolve(a.file,load)
            if a.cmd=="resolve":
                with closing(connect(":memory:")) as preview:
                    plan(preview,resolved)
                print(json.dumps(resolved,ensure_ascii=False,indent=2))
                return
        require(a.cmd=="plan" or Path(a.db).is_file(),"Database missing. Import a plan first.")
        with closing(connect(a.db)) as db:
            match a.cmd:
                case "evaluate" | "scores":
                    ev = load(a.evaluator)
                    if a.cmd=="scores":
                        db.execute("BEGIN")
                        print(judge.scores(db,a,ev,canonical,Loader))
                        return
                    out = judge.evaluate(db,a,ev,canonical,snapshot)
                case "recover-grades":
                    out = judge.recover(db)
                case "generate" | "recover" | "spend":
                    out = runner.run(db,a)
                case "plan": out = plan(db,resolved)
                case "plans": out = [dict(r) for r in db.execute("SELECT * FROM plan")]
                case "manifest":
                    row = db.execute("SELECT body FROM plan JOIN snapshot ON manifest=id WHERE name=?",(a.name,)).fetchone()
                    require(row,"Unknown plan")
                    out = json.loads(row[0])
                case "record": out = record(db,a.slot,a.state,Path(a.file).read_bytes())
                case "inspect" | "stats":
                    db.execute("BEGIN")
                    print(reports.inspect(db,a.slot) if a.cmd=="inspect"
                          else reports.stats(db,coverage(db,a.name)))
                    return
                case "history": out = history(db,a.slot)
                case "grade": out = grade(db,a.name,a.slot,load(a.evaluator),Path(a.file).read_bytes())
                case "backup": out = backup(db,a.file)
                case "check": out = check(db)
                case "status" | "matrix":
                    ev = canonical(load(a.evaluator)) if a.evaluator else None
                    rows = coverage(db,a.name,ev)
                    if a.cmd=="matrix":
                        print("graded/completed/planned   (- = outside plan)")
                        print(matrix(rows))
                        return
                    visible = []
                    for r in rows:
                        if not a.filter or r["state"]==a.filter or (
                            a.filter=="ungraded" and r["state"]=="result" and not r["grades"]):
                            visible.append(r)
                    print(status_table(visible))
                    print(len(rows),"planned,",sum(r["state"]=="result" for r in rows),
                          "completed,",sum(bool(r["grades"]) for r in rows),"graded")
                    return
            print(json.dumps(out,indent=2,ensure_ascii=False,default=lambda b:b.decode("utf8","replace")))
            if a.cmd in ("generate","evaluate") and out.get("stop"):
                raise SystemExit(2)
    except (ValueError,TypeError,KeyError,OSError,sqlite3.Error,yaml.YAMLError) as exc:
        parser.error(str(exc))


if __name__=="__main__":
    main()
