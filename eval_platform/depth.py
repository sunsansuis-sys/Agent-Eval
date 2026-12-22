"""Descriptive, trace-backed measurements. No model calls or estimates for absent usage."""
from collections import defaultdict, deque
from math import comb
from statistics import mean
import json


def behavior(messages, events, facts, fork=None):
    start = (fork or {}).get("turn", 1)
    turns = [m for m in messages if m.message.role=="assistant"]
    calls = defaultdict(deque)
    expected = {}
    for i,m in enumerate(turns,1):
        uses = [b for b in m.message.content if b.type=="tool_use"]
        expected[i] = len(uses)
        for use in uses:
            calls[use.id].append(i)
    by_turn = defaultdict(list)
    seen = set()
    first = None
    repeats = errors = total = 0
    for e in events:
        if e.endpoint_url=="local://scenario":
            i = int(e.tool_use_id)
            expected[i] = 1
        else:
            i = calls[e.tool_use_id].popleft() if calls[e.tool_use_id] else None
        if start>1 and (i is None or i<start):
            continue
        total += 1
        signature = json.dumps([e.tool_name,e.request_body,e.response_status,e.response_body],
                               sort_keys=True,ensure_ascii=False)
        if e.tool_name=="code.replace" and e.response_status==200:
            seen.clear()
        repeated = signature in seen
        seen.add(signature)
        repeats += repeated
        bad = e.response_status>=400 or (isinstance(e.response_body,dict) and
            (e.response_body.get("feasible") is False or bool(e.response_body.get("error"))))
        errors += bad
        if bad and i and first is None:
            first = i
        if i:
            by_turn[i].append(repeated or bad)
    flagged = [i for i,flags in by_turn.items() if all(flags) and len(flags)==expected.get(i)]
    outputs = {i:m.usage.output_tokens for i,m in enumerate(turns,1) if i>=start}
    known = bool(outputs) and all(v>0 for v in outputs.values())
    return dict(calls=total, repeated=repeats, errors=errors, first_error=first,
                opportunity=not fork and (first is not None or (facts or {}).get("recovered") is not None),
                flagged_turns=flagged, output=sum(outputs.values()) if known else None,
                flagged_output=sum(outputs[i] for i in flagged) if known else None)


def depth(runs, trials):
    groups = defaultdict(list)
    for key,r in runs.items():
        groups[key.rsplit(":",1)[0]].append(r.get("passed"))
    wins = [sum(g) for g in groups.values() if len(g)==trials and all(type(p) is bool for p in g)]
    curve = []
    for k in range(1,trials+1):
        denom = comb(trials,k)
        curve.append(dict(k=k, any=mean(1-comb(trials-w,k)/denom for w in wins) if wins else None,
                          all=mean(comb(w,k)/denom for w in wins) if wins else None))
    observed = [(r["behavior"], r["passed"]) for r in runs.values()
                if r.get("behavior") and r.get("passed") is not None]
    exposed = [p for b,p in observed if b["opportunity"]]
    errors = [b["first_error"] for b,p in observed if b["first_error"] is not None]
    metered = [b for b,p in observed if b["output"] is not None]
    output = sum(b["output"] for b in metered)
    flagged = sum(b["flagged_output"] for b in metered)
    calls = sum(b["calls"] for b,p in observed)
    repeated = sum(b["repeated"] for b,p in observed)
    return dict(tasks=len(groups), complete=len(wins), curve=curve, observed=len(observed),
                exposed=len(exposed), recovered=sum(exposed), recovery=mean(exposed) if exposed else None,
                first_error=mean(errors) if errors else None, calls=calls, repeated=repeated,
                repeat_rate=repeated/calls if calls else None, errors=sum(b["errors"] for b,p in observed),
                metered=len(metered), flagged_output=flagged if output else None,
                flagged_rate=flagged/output if output else None)


def branches(cells):
    base = cells[0]["runs"]
    rows = []
    for c in cells[1:]:
        pairs = [(r["passed"],c["runs"][k]["passed"]) for k,r in base.items()
                 if r["passed"] is not None and c["runs"][k]["passed"] is not None]
        rows.append(dict(label=c["harness"]["label"], paired=len(pairs),
            natural=mean(a for a,b in pairs) if pairs else None,
            treated=mean(b for a,b in pairs) if pairs else None,
            delta=mean(int(b)-int(a) for a,b in pairs) if pairs else None,
            fixed=sum(not a and b for a,b in pairs), lost=sum(a and not b for a,b in pairs)))
    return rows

