"""Read-only interpretation of RPBench's saved responses."""
from collections import Counter
from decimal import Decimal
import json
from runner import money

OUTCOMES = ("complete", "truncated", "reasoning_exhausted", "empty", "refusal", "malformed")


def mapping(obj):
    return obj if isinstance(obj, dict) else {}


def tokens(n):
    return n if type(n) is int and n >= 0 else None


def parse(raw):
    try:
        obj = mapping(json.loads(raw, parse_float=Decimal))
    except (ValueError, TypeError, RecursionError):
        obj = {}
    usage = mapping(obj.get("usage"))
    details = mapping(usage.get("completion_tokens_details"))
    choices = obj.get("choices")
    choice = mapping(choices[0]) if isinstance(choices, list) and choices else {}
    msg = mapping(choice.get("message")) if "choices" in obj else obj
    finish = choice.get("finish_reason") or choice.get("native_finish_reason")
    content = msg.get("content")
    if isinstance(content, list):
        content = "\n".join(p["text"] for p in content if isinstance(p, dict)
                            and p.get("type") in ("text","output_text")
                            and isinstance(p.get("text"), str)) or (None if not content else False)
    reason = tokens(details.get("reasoning_tokens"))
    refusal = msg.get("refusal")
    visible = content if isinstance(content, str) else ""
    if obj.get("error") or choice.get("error") or finish == "error":
        outcome = "malformed"
    elif refusal or finish == "content_filter":
        outcome = "refusal"
        if not visible.strip() and isinstance(refusal, str):
            visible = refusal
    elif "content" not in msg or (content is not None and not isinstance(content, str)):
        outcome = "malformed"
    elif visible.strip():
        outcome = "truncated" if finish == "length" else "complete"
    elif finish == "length" and (reason or msg.get("reasoning") or msg.get("reasoning_details")):
        outcome = "reasoning_exhausted"
    else:
        outcome = "empty"
    return dict(outcome=outcome, content=visible, finish=finish, model=obj.get("model"),
                provider=obj.get("provider"), prompt=tokens(usage.get("prompt_tokens")),
                completion=tokens(usage.get("completion_tokens")), reasoning=reason,
                cost=money(usage.get("cost")))


def result(db, attempt):
    row = db.execute("""SELECT a.raw,r.seconds,r.cost_usd FROM attempt a
                      LEFT JOIN receipt r ON a.id=r.attempt WHERE a.id=?""",(attempt,)).fetchone()
    info = parse(row["raw"])
    info["seconds"] = row["seconds"]
    if row["cost_usd"] is not None:
        info["cost"] = money(row["cost_usd"])
    return info


def fmt(value):
    return "-" if value is None else str(value)


def usd(value):
    return "-" if value is None else "$"+format(value,"f")


def inspect(db, slot):
    row = db.execute("""SELECT i.body,c.body,s.rep,a.id,a.state,
        EXISTS(SELECT 1 FROM pending_send WHERE sample=s.id)
        FROM sample s JOIN snapshot i ON i.id=s.scenario JOIN snapshot c ON c.id=s.config
        LEFT JOIN attempt a ON a.id=(SELECT max(id) FROM attempt WHERE sample=s.id)
        WHERE s.id=?""",(slot,)).fetchone()
    if not row:
        raise ValueError("Unknown sample")
    scene, config, rep, attempt, state, pending = row
    state = "pending" if pending else state or "missing"
    lines = [f"Sample {slot}   |   repetition {rep}   |   {state}"]
    for plan, name, variant in db.execute("SELECT plan,scene,variant FROM target WHERE sample=? ORDER BY plan",(slot,)):
        lines.append(f"{plan} / {name} / {variant}")
    info = result(db,attempt) if state=="result" else {}
    fields = [("Model",info.get("model") or json.loads(config).get("model"))]
    if info:
        fields.extend([("Provider",info["provider"]), ("Outcome",info["outcome"]),
                       ("Finish reason",info["finish"]), ("Input tokens",info["prompt"]),
                       ("Completion tokens",info["completion"]), ("Reasoning tokens",info["reasoning"]),
                       ("Duration",None if info["seconds"] is None else f"{info['seconds']:.2f}s"),
                       ("Cost",usd(info["cost"]))])
    lines.extend(f"{label:19}{fmt(value)}" for label,value in fields)
    lines.extend(["","USER",json.loads(scene).get("user","-"),"","RESPONSE",
                  info.get("content","").strip() or "[No visible response]"])
    return "\n".join(map(str,lines))


def table(headers, rows):
    data = [headers]+[list(map(str,row)) for row in rows]
    widths = [max(map(len,col)) for col in zip(*data)]
    lines = [" | ".join(x.rjust(w) if i else x.ljust(w) for i,(x,w) in enumerate(zip(row,widths)))
             for row in data]
    lines.insert(1,"-+-".join("-"*w for w in widths))
    return "\n".join(lines)


def stats(db, rows):
    groups = {}
    issues = []
    for row in rows:
        group = groups.setdefault(row["variant"],[])
        if row["state"]!="result":
            continue
        info = result(db,row["attempt"])
        info.pop("content")
        group.append(info)
        if info["outcome"]!="complete":
            issues.append((row["sample"],row["scene"],row["variant"],info["outcome"]))
    all_results = [item for group in groups.values() for item in group]
    states = Counter(r["state"] for r in rows)
    lines = [f"{len(rows)} planned   |   "+ "   |   ".join(f"{n} {s}" for s,n in sorted(states.items()))]
    counts, metrics = [], []
    for name, items in [*sorted(groups.items()),("TOTAL",all_results)]:
        outcomes = Counter(item["outcome"] for item in items)
        def mean(key):
            values = [i[key] for i in items if i[key] is not None]
            return f"{sum(values)/len(values):.2f}" if values else "-"
        prices = [i["cost"] for i in items if i["cost"] is not None]
        price = usd(sum(prices)) if prices else "-"
        counts.append([name,len(items),*(outcomes[k] for k in OUTCOMES)])
        metrics.append([name,mean("prompt"),mean("completion"),mean("reasoning"),mean("seconds"),
                        price,f"{len(prices)}/{len(items)}"])
    lines += ["",table(["Config","Results","Complete","Trunc","Exhaust","Empty","Refusal","Bad"],counts),
              "",table(["Config","Avg input","Avg output*","Avg reason","Avg sec","Cost","Priced"],metrics),
              "* Output includes reasoning. Averages omit missing values. Cost covers saved results only."]
    if issues:
        lines += ["",table(["Sample","Scene","Config","Outcome"],issues)]
    return "\n".join(lines)
