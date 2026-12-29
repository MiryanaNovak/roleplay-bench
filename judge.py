"""Blind, versioned assessment of saved replies."""
from collections import Counter, defaultdict
from decimal import Decimal
import json
import os
import yaml
import runner
import reports

MARKS = ("pass", "fail", "inconclusive")


def arguments(commands):
    for name in ("scores", "evaluate"):
        cmd = commands.add_parser(name)
        cmd.add_argument("name")
        cmd.add_argument("--evaluator", required=True)
        if name == "scores":
            cmd.add_argument("--details", action="store_true")
            continue
        for flag in ("execute", "show-request", "regrade"):
            cmd.add_argument("--"+flag, action="store_true")
        cmd.add_argument("--retry", type=int, metavar="SAMPLE",
                         help="Retry only this failed/uncertain judgement, potentially billed twice")
        cmd.add_argument("--limit", type=int)
        cmd.add_argument("--concurrency", type=int, default=1)
        cmd.add_argument("--timeout", type=int, default=120)
        cmd.add_argument("--budget")
        cmd.add_argument("--reserve")
    commands.add_parser("recover-grades")


def strict(fields):
    return dict(type="object", properties=fields, required=list(fields), additionalProperties=False)


def request(ev, scene, config, answer, rubric):
    context = dict(scenario=scene, roleplay_instructions=config.get("system",""),
                   response=answer, rubric=rubric)
    cfg = {k:v for k,v in ev.items() if k!="id"}
    payload = json.loads(runner.build({"user":json.dumps(context, ensure_ascii=False)},cfg))
    item = strict({"verdict":{"type":"string","enum":list(MARKS)}, "evidence":{"type":"string"}})
    schema = strict({key:item for key in rubric})
    payload["response_format"] = {"type":"json_schema","json_schema":{
        "name":"assessment","strict":True,"schema":schema}}
    return json.dumps(payload,ensure_ascii=False,sort_keys=True)


def unique(pairs):
    if len(dict(pairs)) != len(pairs):
        raise ValueError("Duplicate key")
    return dict(pairs)


def validate(raw, rubric):
    reply = reports.parse(raw)
    if reply["outcome"]!="complete":
        raise ValueError(reply["outcome"])
    obj = json.loads(reply["content"],object_pairs_hook=unique)
    if not isinstance(obj,dict) or set(obj)!=set(rubric):
        raise ValueError("Wrong assertion IDs")
    marks, evidence = {}, {}
    for key,item in obj.items():
        if not isinstance(item,dict) or set(item)!={"verdict","evidence"}:
            raise ValueError("Invalid assertion structure")
        if item["verdict"] not in MARKS or not isinstance(item["evidence"],str) or not item["evidence"].strip():
            raise ValueError("Invalid verdict or evidence")
        marks[key],evidence[key] = item["verdict"],item["evidence"]
    return json.dumps({"marks":marks,"evidence":evidence}).encode()


def spend(db,name):
    known = held = Decimal(0)
    for cost,reserve in db.execute("""SELECT p.cost_usd,j.reserve_usd FROM review_job j
            LEFT JOIN review_reply p ON p.job=j.id WHERE j.plan=?""",(name,)):
        if cost is None:
            held += Decimal(reserve)
        else:
            known += Decimal(cost)
    return known,held


def finish(db,job,response):
    status,raw,seconds,note = response
    state,cost = runner.classify(status,raw,note)
    row = db.execute("""SELECT j.result,j.rubric,j.evaluator,r.body FROM review_job j
            JOIN snapshot r ON r.id=j.rubric WHERE j.id=?""",(job,)).fetchone()
    grade = None
    with db:
        if state=="result":
            try:
                normalized = validate(raw,json.loads(row[3]))
            except (TypeError,ValueError,RecursionError) as exc:
                state,note = "invalid",str(exc)
            else:
                grade = db.execute("""INSERT INTO grade(result,rubric,evaluator,raw)
                                  VALUES(?,?,?,?)""",(*row[:3],normalized)).lastrowid
        db.execute("""INSERT INTO review_reply(job,grade,state,raw,http_status,seconds,cost_usd,note)
                   VALUES(?,?,?,?,?,?,?,?)""",(job,grade,state,raw,status,seconds,
                   str(cost) if cost is not None else None,note))
    return state,cost


def recover(db):
    with runner.exclusive(db):
        jobs = list(db.execute("SELECT id FROM review_job EXCEPT SELECT job FROM review_reply"))
        for job, in jobs:
            finish(db,job,(None,b"",None,"Interrupted grading request"))
        return {"unknown_evaluations":len(jobs)}


def samples(db,name,ev):
    if not db.execute("SELECT 1 FROM plan WHERE name=?",(name,)).fetchone():
        raise ValueError("Unknown plan")
    query = """SELECT t.sample,t.variant,t.scene,t.rubric,r.body AS criteria,
        i.body AS scene_data,c.body AS cfg,a.id AS result,a.raw AS reply,
        g.id AS gid,g.raw AS assessment,j.id AS job,p.state AS outcome
        FROM target t JOIN sample s ON s.id=t.sample JOIN snapshot r ON r.id=t.rubric
        JOIN snapshot i ON i.id=s.scenario JOIN snapshot c ON c.id=s.config
        LEFT JOIN attempt a ON a.sample=t.sample AND a.state='result'
        LEFT JOIN snapshot e ON e.id=?
        LEFT JOIN grade g ON g.id=(SELECT max(id) FROM grade WHERE result=a.id
            AND rubric=t.rubric AND evaluator=e.id)
        LEFT JOIN review_job j ON j.id=(SELECT max(id) FROM review_job WHERE result=a.id
            AND rubric=t.rubric AND evaluator=e.id)
        LEFT JOIN review_reply p ON p.job=j.id
        WHERE t.plan=? ORDER BY t.sample"""
    yield from db.execute(query,(ev,name))


def evaluator_id(canonical,ev):
    import hashlib
    if not isinstance(ev,dict) or not ev.get("id"):
        raise ValueError("Evaluator needs an id")
    return hashlib.sha256(("evaluator\n"+canonical(ev)).encode()).hexdigest()


def evaluate(db,a,ev,canonical,snapshot):
    if not 1<=a.concurrency<=32 or a.timeout<=0 or (a.limit is not None and a.limit<=0):
        raise ValueError("Invalid concurrency, timeout or limit")
    if a.retry is not None and a.regrade:
        raise ValueError("Choose --retry or --regrade")
    eid = evaluator_id(canonical,ev)
    queue, skipped = [],Counter()
    for row in samples(db,a.name,eid):
        slot = row["sample"]
        if a.retry is not None and slot!=a.retry:
            continue
        if row["result"] is None:
            skipped["no_result"]+=1
            continue
        info = reports.parse(row["reply"])
        if info["outcome"]!="complete":
            skipped[info["outcome"]]+=1
            continue
        if row["job"] and row["outcome"] is None:
            skipped["pending"]+=1
            continue
        failed = row["outcome"] in ("unknown","invalid","error")
        if failed != (a.retry is not None):
            skipped[row["outcome"] if failed else "nothing_to_retry"]+=1
            continue
        if row["gid"] and not (a.regrade or failed):
            skipped["graded"]+=1
            continue
        body = request(ev,json.loads(row["scene_data"]),json.loads(row["cfg"]),
                       info["content"],json.loads(row["criteria"]))
        queue.append((slot,(row["result"],row["rubric"],row["gid"],row["job"]),body))
        if a.show_request:
            print(slot,body)
        if len(queue)==a.limit:
            break
    known,held = spend(db,a.name)
    if not a.execute or not queue:
        return dict(preview=not a.execute,eligible=len(queue),sent=0,skipped=dict(skipped),
                    reported_usd=str(known),reserved_usd=str(held))
    key = os.getenv("OPENROUTER_API_KEY","").strip()
    budget,reserve = runner.money(a.budget),runner.money(a.reserve)
    if not key or not budget or not reserve or reserve>budget:
        raise ValueError("Execution requires OPENROUTER_API_KEY and positive --budget >= --reserve")

    def claim(db,name,slot,prev,body,allowance):
        result,rubric,gid,job = prev
        with db:
            db.execute("BEGIN IMMEDIATE")
            snapshot(db,"evaluator",ev)
            for table,expected in (("grade",gid),("review_job",job)):
                latest = db.execute(f"SELECT max(id) FROM {table} WHERE result=? AND rubric=? AND evaluator=?",
                                    (result,rubric,eid)).fetchone()[0]
                if latest!=expected:
                    return None
            return db.execute("""INSERT INTO review_job(plan,result,rubric,evaluator,request,reserve_usd)
                        VALUES(?,?,?,?,?,?)""",(name,result,rubric,eid,body,str(allowance))).lastrowid

    with runner.exclusive(db):
        if db.execute("SELECT id FROM review_job EXCEPT SELECT job FROM review_reply LIMIT 1").fetchone():
            raise ValueError("Run recover-grades before continuing")
        return runner.schedule(db,a,queue,key,budget,reserve,spend=spend,claim=claim,finish=finish)


def scores(db,a,ev,canonical,loader):
    counts = defaultdict(Counter)
    details, issues = [],[]
    graded = eligible = total = 0
    for row in samples(db,a.name,evaluator_id(canonical,ev)):
        total += 1
        outcome = reports.parse(row["reply"])["outcome"] if row["result"] else "no_result"
        if outcome!="complete":
            issues.append([row["sample"],outcome])
            continue
        eligible += 1
        if row["job"] and row["outcome"]!="result":
            issues.append([row["sample"],row["outcome"] or "pending"])
        elif not row["gid"]:
            issues.append([row["sample"],"ungraded"])
        grade = yaml.load(row["assessment"],Loader=loader) if row["gid"] else {}
        graded += bool(grade)
        for k,rule in json.loads(row["criteria"]).items():
            verdict = grade.get("marks",{}).get(k,"ungraded")
            counts[row["variant"],rule["category"]][verdict]+=1
            if a.details:
                evidence = grade.get("evidence",{})
                text = evidence.get(k,"") if isinstance(evidence,dict) else ""
                details.append(f"#{row['sample']} {row['scene']} / {k} [{verdict}] {text}")
    data = []
    for (variant,category),c in sorted(counts.items()):
        n = c["pass"]+c["fail"]
        rate = f"{100*c['pass']/n:.1f}%" if n else "-"
        data.append([variant,category,*(c[k] for k in MARKS),c["ungraded"],rate])
    known,held = spend(db,a.name)
    lines = [f"{total} planned | {eligible} complete | {graded} graded | {total-eligible} excluded",
             reports.table(["Config","Category","Pass","Fail","Inconcl.","Ungraded","Pass %"],data),
             "Pass % uses decisive assertions only. Latest valid grade per result.",
             f"Plan grading spend (all judges): ${known:f} reported, ${held:f} reserved"]
    if issues:
        lines.append(reports.table(["Sample","Status"],issues))
    return "\n".join(lines+details)
