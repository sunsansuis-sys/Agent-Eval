"""Read all attempts, including errors/cancellations, without inventing missing usage."""
import json
from pathlib import Path

def usage_summary(attempts,prices=None,rule_only=False):
    rates=(prices or {}).get('rates',{})
    subtotal=0.0
    unpriced=set()
    metered=0
    roles={};unobserved=0
    for attempt in attempts:
        path=Path(attempt.folder)/'telemetry.jsonl'
        if not path.exists():
            if rule_only and getattr(attempt,'kind',None)=='grading':
                continue
            unobserved+=1
            continue
        started={};ended={}
        with path.open(encoding='utf-8',errors='replace') as f:
            for line in f:
                try:e=json.loads(line)
                except ValueError:continue
                if not isinstance(e,dict) or not e.get('request_id'):continue
                if e.get('type')=='llm_request_start':started[e['request_id']]=e
                elif e.get('type')=='llm_request':ended[e['request_id']]=e
        if not started and not ended:unobserved+=1
        for rid in started.keys()|ended.keys():
            e=ended.get(rid,started.get(rid));role=e.get('role','unknown')
            row=roles.setdefault(role,{'requests':0,'retries':0,'errors':0,'input_tokens':0,'output_tokens':0,'unknown_usage':0,'duration_s':0})
            row['requests']+=1;row['retries']+=e.get('attempt',1)>1
            row['errors']+=rid not in ended or e.get('status')!='success'
            row['unknown_usage']+=e.get('input_tokens') is None or e.get('output_tokens') is None
            row['input_tokens']+=e.get('input_tokens') or 0;row['output_tokens']+=e.get('output_tokens') or 0
            row['duration_s']+=e.get('duration_s') or 0
            model=e.get('model') or 'unknown'
            price=rates.get(model)
            if price is None:
                unpriced.add(model)
            elif e.get('input_tokens') is not None and e.get('output_tokens') is not None:
                subtotal+=(price['input']*e['input_tokens']+price['output']*e['output_tokens'])/1_000_000
                metered+=1
    cost=round(subtotal,9) if metered and not unpriced and not unobserved and not any(r['unknown_usage'] for r in roles.values()) else None
    return {'roles':roles,'unobserved_attempts':unobserved,'cost':cost,'unpriced':sorted(unpriced),
            'known_tokens':sum(r['input_tokens']+r['output_tokens'] for r in roles.values()),
            'unknown_usage':sum(r['unknown_usage'] for r in roles.values()),'attempts':len(attempts)}
