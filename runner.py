"""One local scheduler per database. Only HTTP calls run in threads."""
import json
import os
import time
import urllib.request
import urllib.error
from http.client import IncompleteRead
from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
from decimal import Decimal, InvalidOperation

URL = "https://openrouter.ai/api/v1/chat/completions"


def arguments(commands):
    gen = commands.add_parser("generate", help="Preview requests or explicitly execute them")
    gen.add_argument("name")
    gen.add_argument("--execute", action="store_true", help="Send paid requests")
    gen.add_argument("--budget", help="Cumulative USD scheduling threshold for this plan")
    gen.add_argument("--reserve", help="Conservative USD allowance per pending request")
    gen.add_argument("--concurrency", type=int, default=1)
    gen.add_argument("--limit", type=int)
    gen.add_argument("--timeout", type=int, default=120)
    gen.add_argument("--show-request", action="store_true")
    gen.add_argument("--retry-errors", action="store_true")
    gen.add_argument("--retry-unknown", type=int, metavar="SAMPLE",
                     help="Only retry this uncertain sample. May incur a second charge.")
    commands.add_parser("recover", help="Mark interrupted dispatches unknown across this database")
    commands.add_parser("spend").add_argument("name")


def money(value):
    try:
        n = Decimal(str(value))
    except InvalidOperation:
        return None
    return n if n.is_finite() and n >= 0 else None


def build(scene, cfg):
    allowed = {"model","system","provider","quantization","temperature","top_p",
               "max_tokens","reasoning","seed","top_k","min_p","frequency_penalty",
               "presence_penalty","repetition_penalty","max_price"}
    if set(cfg)-allowed:
        raise ValueError(f"Unknown settings: {sorted(set(cfg)-allowed)}")
    if set(scene)-{"user","history","memory","state","persona","lore","character"}:
        raise ValueError("Unsupported input field. See README.")
    model = cfg["model"]
    if not isinstance(model,str) or "/" not in model or model=="openrouter/auto":
        raise ValueError("Use an explicit OpenRouter model. See examples/openrouter.yaml")
    if type(cfg.get("max_tokens")) is not int or cfg["max_tokens"] < 1:
        raise ValueError("Set a positive max_tokens")
    parts = [cfg["system"]]
    if not isinstance(parts[0],str) or not parts[0].strip():
        raise ValueError("Missing system prompt")
    for key in ("character","persona","lore","memory","state"):
        if key in scene:
            value = scene[key]
            if not isinstance(value,str):
                value = json.dumps(value,ensure_ascii=False,sort_keys=True)
            parts.append(key.capitalize()+": "+value)
    messages = [dict(role="system",content="\n\n".join(parts))]
    for m in scene.get("history",[]):
        if not isinstance(m,dict) or set(m)!={"role","content"} or m["role"] not in ("assistant","user") or not isinstance(m["content"],str):
            raise ValueError("Invalid history message")
        messages.append(m)
    if not isinstance(scene["user"],str):
        raise ValueError("Expected text in user")
    messages.append(dict(role="user",content=scene["user"]))
    route = {"require_parameters":True,"allow_fallbacks":False}
    for key, field in (("provider","only"),("quantization","quantizations")):
        if key in cfg:
            if not isinstance(cfg[key],str) or not cfg[key].strip():
                raise ValueError(f"Expected a single {key}")
            route[field] = [cfg[key]]
    if "max_price" in cfg:
        route["max_price"] = cfg["max_price"]
    payload = {k:v for k,v in cfg.items() if k not in ("system","provider","quantization","max_price")}
    payload.update(messages=messages,provider=route,stream=False)
    return json.dumps(payload,ensure_ascii=False,sort_keys=True,allow_nan=False)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        return None


def send(body,key,timeout):
    start = time.monotonic()
    status, raw, note = None, b"", None
    try:
        req = urllib.request.Request(URL, data=body.encode(), headers={
            "Content-Type":"application/json","Authorization":"Bearer "+key})
        try:
            response = urllib.request.build_opener(NoRedirect).open(req, timeout=timeout)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            status = response.code
            raw = response.read()
    except IncompleteRead as exc:
        raw, note = exc.partial, "IncompleteRead"
    except Exception as exc:
        note = type(exc).__name__
    return status, raw, time.monotonic()-start, note


def classify(status, raw, note):
    try:
        obj = json.loads(raw,parse_float=Decimal)
    except (ValueError,RecursionError):
        obj = {}
    if not isinstance(obj,dict):
        obj = {}
    usage = obj.get("usage")
    cost = money(usage.get("cost")) if isinstance(usage,dict) else None
    if note or status is None:
        return "unknown",cost
    if 400 <= status < 500 and status not in (408,499):
        return "error",cost
    choices = obj.get("choices")
    if status==200 and not obj.get("error") and isinstance(choices,list) and choices:
        first = choices[0]
        if isinstance(first,dict) and not first.get("error") and first.get("finish_reason")!="error" and isinstance(first.get("message"),dict):
            return "result",cost
    return "unknown",cost


def finish(db, job, response):
    status,raw,seconds,note = response
    state,cost = classify(status,raw,note)
    with db:
        cursor = db.execute("""INSERT INTO attempt(sample,state,raw)
            SELECT sample,?,? FROM pending_send WHERE id=?""",(state,raw,job))
        if cursor.rowcount != 1:
            raise ValueError("Dispatch already resolved")
        db.execute("INSERT INTO receipt VALUES(?,?,?,?,?,?)",
                   (job,cursor.lastrowid,status,seconds,str(cost) if cost is not None else None,note))
    return state,cost


def spend(db,name):
    known = held = Decimal(0)
    for cost,reserve in db.execute("""SELECT r.cost_usd,d.reserve_usd FROM dispatch d
            LEFT JOIN receipt r ON r.dispatch=d.id WHERE d.plan=?""",(name,)):
        if cost is None:
            held += Decimal(reserve)
        else:
            known += Decimal(cost)
    return known,held


@contextmanager
def exclusive(db):
    import fcntl
    path = db.execute("PRAGMA database_list").fetchone()[2]
    with open(path,"rb") as file:
        try:
            fcntl.flock(file,fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("Another scheduler is running")
        yield


def claim(db,name,slot,previous,body,reserve):
    with db:
        db.execute("BEGIN IMMEDIATE")
        last = db.execute("SELECT max(id) FROM attempt WHERE sample=?",(slot,)).fetchone()[0]
        if last != previous or db.execute("SELECT 1 FROM pending_send WHERE sample=?",(slot,)).fetchone():
            return None
        return db.execute("""INSERT INTO dispatch(plan,sample,request,reserve_usd)
            VALUES(?,?,?,?)""",(name,slot,body,str(reserve))).lastrowid


def run(db,a):
    if a.cmd=="recover":
        with exclusive(db):
            jobs = list(db.execute("SELECT id FROM pending_send"))
            for row in jobs:
                finish(db,row[0],(None,b"",None,"Interrupted. Check provider before retry."))
            return {"marked_unknown":len(jobs)}
    if not db.execute("SELECT 1 FROM plan WHERE name=?",(a.name,)).fetchone():
        raise ValueError("Unknown plan")
    known,held = spend(db,a.name)
    if a.cmd=="spend":
        return {"reported_usd":str(known),"reserved_usd":str(held)}
    if not 1<=a.concurrency<=32 or a.timeout<=0 or (a.limit is not None and a.limit<=0):
        raise ValueError("Use concurrency 1-32 and positive timeout and limit")
    queue = []
    for row in db.execute("""SELECT t.sample, a.id, a.state, i.body, c.body FROM target t
        JOIN sample s ON s.id=t.sample JOIN snapshot i ON i.id=s.scenario
        JOIN snapshot c ON c.id=s.config
        LEFT JOIN attempt a ON a.id=(SELECT max(id) FROM attempt WHERE sample=t.sample)
        WHERE t.plan=? AND NOT EXISTS(SELECT 1 FROM pending_send WHERE sample=t.sample)
        ORDER BY t.sample""",(a.name,)):
        slot,previous,state,scene,config = row
        if a.retry_unknown is not None:
            if slot!=a.retry_unknown or state!="unknown":
                continue
        elif state is not None and not (state=="error" and a.retry_errors):
            continue
        body = build(json.loads(scene),json.loads(config))
        queue.append((slot,previous,body))
        if a.show_request:
            print(slot,body)
        if len(queue)==a.limit:
            break
    pending = db.execute("SELECT count(*) FROM pending_send").fetchone()[0]
    if pending and a.execute:
        raise ValueError("Pending dispatches. If no worker is running use recover first.")
    if not a.execute or not queue:
        return {"pending_in_database":pending,"eligible":len(queue),"sent":0,"preview":not a.execute,
                "reported_usd":str(known),"reserved_usd":str(held)}
    key = os.getenv("OPENROUTER_API_KEY","").strip()
    budget,reserve = money(a.budget),money(a.reserve)
    if not key or not budget or not reserve or reserve>budget:
        raise ValueError("Execution needs OPENROUTER_API_KEY and positive --budget >= --reserve")
    with exclusive(db):
        if db.execute("SELECT 1 FROM pending_send").fetchone():
            raise ValueError("Run recover to classify interrupted requests first")
        return schedule(db,a,queue,key,budget,reserve)


def schedule(db,a,queue,key,budget,reserve, *, spend=spend, claim=claim, finish=finish):
    known,held = spend(db,a.name)
    sent = 0
    active = {}
    stop = None
    with ThreadPoolExecutor(a.concurrency) as pool:
        while active or (not stop and sent<len(queue)):
            while not stop and sent<len(queue) and len(active)<a.concurrency:
                if known+held+reserve > budget:
                    break
                slot,prev,body = queue[sent]
                job = claim(db,a.name,slot,prev,body,reserve)
                if job is None:
                    stop = "Sample changed. Refresh plan status."
                    break
                held += reserve
                sent += 1
                active[pool.submit(send,body,key,a.timeout)] = (slot,job)
            if not active:
                stop = stop or "Budget threshold reached"
                break
            try:
                done,_ = wait(active,return_when=FIRST_COMPLETED)
            except KeyboardInterrupt:
                stop = "Interrupted. Draining outstanding requests."
                print(stop,flush=True)
                continue
            for future in done:
                slot,job = active.pop(future)
                response = future.result()
                state,cost = finish(db,job,response)
                if cost is not None:
                    held -= reserve
                    known += cost
                print(f"sample {slot}: {state}, HTTP {response[0]}, USD {cost}",flush=True)
                if state!="result" or cost is None or cost>reserve:
                    stop = "Inspect history. Failed, uncertain, unpriced or over-reserve request."
    return {"sent":sent,"reported_usd":str(known),"reserved_usd":str(held),"stop":stop}
