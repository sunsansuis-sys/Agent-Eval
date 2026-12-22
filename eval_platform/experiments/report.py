"""Pair only complete valid runs, keeping unavailable measurements explicit."""
from statistics import mean
from math import ceil
from .timeline import timeline
from .intervals import intervals
from .diagnosis import analyse, intervention
from .gates import Limits, evaluate

SOURCING_ARMS = ('baseline', 'calculator', 'stop', 'candidate')


def context_frontier(cells):
    """Dominance requires equal coverage and a common cost unit across every arm."""
    rows=[]
    for cell in cells:
        runs=list(cell["runs"].values())
        complete=bool(runs) and all(r["passed"] is not None for r in runs)
        costs=[r["cost"] for r in runs]
        tokens=[r["tokens"] for r in runs]
        times=sorted(r["elapsed"] for r in runs if r["elapsed"] is not None)
        rows.append(dict(label=(cell["model"]+" / " if len({c.get("model_id") for c in cells})>1 else "")+cell["harness"]["label"], n=len(runs),
            success=mean(int(r["passed"]) for r in runs) if complete else None,
            cost=mean(costs) if complete and None not in costs else None,
            tokens=mean(tokens) if complete and None not in tokens else None,
            p95=times[ceil(.95*len(times))-1] if complete and len(times)==len(runs) else None))
    unit=next((k for k in ("cost","tokens") if all(r[k] is not None for r in rows)),None)
    if unit and len({frozenset(c["runs"]) for c in cells})==1:
        for r in rows:
            r["efficient"]=not any(other["success"]>=r["success"] and other[unit]<=r[unit] and
                (other["success"]>r["success"] or other[unit]<r[unit]) for other in rows)
    else:
        unit=None
    return dict(unit=unit,rows=rows)


def sourcing_effects(rows):
    """Matched, complete 2×2 blocks only. Deltas are proportions, not percentages."""
    matched = []
    for row in rows:
        runs = [row[arm] for arm in SOURCING_ARMS]
        if any(r.get('passed') is None or not r.get('business') for r in runs):
            continue
        if len({(r['business']['order'], r['trial']) for r in runs}) != 1:
            raise ValueError('采购任务或试验轮次未对齐')
        matched.append(row)
    result = dict(matched=len(matched), planned=len(rows))
    if not matched or len(matched) != len(rows):
        return result
    if len({(r['baseline']['business']['order'], r['baseline']['trial']) for r in matched}) != len(matched):
        raise ValueError('重复的采购任务与试验轮次')

    def differences(before, after):
        pairs = [(r[before], r[after]) for r in matched]
        return dict(before=before, after=after,
                    wins=sum(not a['passed'] and b['passed'] for a,b in pairs),
                    losses=sum(a['passed'] and not b['passed'] for a,b in pairs),
                    passed=delta(pairs, 'passed'),
                    ordered=mean((b['business']['actual'] is not None) -
                                 (a['business']['actual'] is not None) for a,b in pairs),
                    tokens=delta(pairs, 'tokens'), cost=delta(pairs, 'cost'))

    result['effects'] = [
        differences('baseline', 'calculator'), differences('stop', 'candidate'),
        differences('baseline', 'stop'), differences('calculator', 'candidate'),
    ]
    # Difference of differences on the additive probability scale.
    result['interaction'] = mean(int(r['candidate']['passed']) - int(r['stop']['passed'])
                                 - int(r['calculator']['passed']) + int(r['baseline']['passed'])
                                 for r in matched)
    return result


def business_summary(runs):
    facts=[r['business'] for r in runs.values() if r.get('business')]
    if facts and facts[0].get('kind') in ('memory','horizon','team','coding','retention','journey','coordination','context','custom_context','custom_harness'):
        metrics={}
        for key in dict.fromkeys(k for v in facts for k in v['metrics']):
            values=[v['metrics'][key] for v in facts if v['metrics'].get(key) is not None]
            metrics[key]=dict(mean=mean(values) if values else None,n=len(values))
        return dict(kind=facts[0]['kind'],checked=len(facts),metrics=metrics,
                    successes=sum(f['success'] for f in facts))
    exposed=[v for v in facts if v.get('recovered') is not None]
    if facts and all(v.get('kind')=='sourcing' for v in facts):
        return dict(kind='sourcing',checked=len(facts),ordered=sum(v['actual'] is not None for v in facts),
                    impossible=sum(v.get('feasible_count')==0 for v in facts),
                    abstained=sum(bool(v.get('abstained')) for v in facts),
                    optimal=sum(v['optimal'] for v in facts),duplicates=sum(v['duplicate'] for v in facts))
    return dict(checked=len(facts),exposed=len(exposed),
                recovery=mean(int(v["recovered"]) for v in exposed) if exposed else None,
                duplicates=sum(v["duplicate"] for v in facts))


def delta(pairs, key):
    if not pairs or any(a.get(key) is None or b.get(key) is None for a,b in pairs):
        return None
    return round(mean(b[key]-a[key] for a,b in pairs),9)


def detailed_run(run,cell,get_attempt):
    details={**run,"findings":[]}
    for aid in [run.get("attempt"),run.get("grading")]:
        if not aid:
            continue
        attempt=get_attempt(aid)
        if not attempt or attempt.run_id!=run["id"]:
            continue
        view=timeline(attempt,cell["harness"])
        if aid==run.get("attempt"):
            details["turns"]=view["turns"]
            details["wall"]=view["wall"]
            details["tools"]=[dict(event=n["id"],name=n["name"],status=n["http_status"],
                                   **{k:n[k] for k in ("quote","allocation","turn","args","outcome","unknown_tool") if k in n})
                              for n in view["nodes"] if "http_status" in n]
            details["steps"]=list(details["tools"])
            if not cell["harness"].get("probe"):
                details["steps"].extend(dict(event=n["id"],name="answer",turn=n["turn"],status=200,
                                             outcome=n["output_hash"]) for n in view["nodes"] if n.get("answer"))
                details["steps"].sort(key=lambda x:x["event"])
            facts=run.get('business') or {}
            if facts.get('kind') in ('custom_context','custom_harness'):
                for reason in facts['failures']:
                    details['findings'].append(dict(code='custom_rule',attempt=aid,events=[],summary=reason))
            if facts.get("kind")=="coding":
                for finding in facts["findings"]:
                    refs=[s["event"] for s in details["steps"] if s.get("turn")==finding["turn"]]
                    details["findings"].append(dict(code="coding_"+finding["code"],attempt=aid,
                                                     events=refs,summary=finding["description"]))
            if facts.get('kind')=='sourcing' and facts.get('actual') is not None and not facts['optimal']:
                refs=[n["id"] for n in view["nodes"] if n["name"]=="审计 · sourcing"]
                details["findings"].append(dict(code="suboptimal",attempt=aid,events=refs,
                    summary=f"成交价高于最低可行价 {facts['actual']-facts['expected']} 元"))
        details["findings"].extend(dict(f,attempt=aid) for f in view["findings"])
    if run["passed"] is False and not details["findings"]:
        details["findings"].append(dict(code="unknown",summary="未通过，现有规则证据不足",
                                          attempt=run.get("grading"),events=[]))
    return details


def comparison(data, baseline, candidate, get_attempt, limits=None):
    cells={c["id"]:c for c in data["cells"]}
    left,right=cells[baseline],cells[candidate]
    pairs=[]
    entries=[]
    for key, a in left["runs"].items():
        b=right["runs"][key]
        valid=a["passed"] is not None and b["passed"] is not None
        if valid:
            pairs.append((a,b))
        if not data.get('holdout'):
            entries.append(dict(key=key,paired=valid,baseline=detailed_run(a,left,get_attempt),
                                candidate=detailed_run(b,right,get_attempt)))
    wins=sum(not a["passed"] and b["passed"] for a,b in pairs)
    losses=sum(a["passed"] and not b["passed"] for a,b in pairs)
    def group(c):
        return {k:v for k,v in c.items() if k not in ("runs","owner") and
                not (data.get('holdout') and k=='task_digests')}
    total=len(left['runs'])
    frozen=Limits.model_validate(data["plan"].get("limits") or dict(regressions=0,score_drop=0))
    gate_result=evaluate(pairs,total,frozen)
    diagnostics=analyse(entries) if not data.get("holdout") else None
    branch=intervention(pairs,data["plan"]) if data["plan"].get("mode")=="fork" else None
    return dict(experiment=data["id"],name=data["name"],plan=data["plan"],created=data["created"],
                baseline=group(left),candidate=group(right),paired=len(pairs),unpaired=total-len(pairs),
                holdout=data.get('holdout'),intervals=intervals(left['runs'],data['plan'].get('trials',1),right['runs']),
                improved=wins,regressed=losses,gate=gate_result["status"],gate_result=gate_result,
                simulation=evaluate(pairs,total,limits) if limits else None,
                diagnostics=diagnostics,intervention=branch,branches=data.get('branches'),
                generalization=data.get('generalization'),
                elapsed_delta=delta(pairs,"elapsed"),
                mean_delta={k:delta(pairs,k) for k in ["score","passed","tokens","input_tokens","output_tokens","cost"]},entries=entries)

