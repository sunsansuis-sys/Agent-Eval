"""Private, evidence-first review queues. Labels never update evaluation results."""
import hashlib
from pathlib import Path
import json
from typing import Literal

from fastapi import Depends, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from .. import db
from ..security import redact
from .report import SOURCING_ARMS
from .timeline import timeline, safe, lines
from ..checkpoints import checksum

ARCHIVE = 'sourcing-90'


class Decision(BaseModel):
    model_config = ConfigDict(extra='forbid')
    verdict: Literal['pass', 'fail', 'unsure']
    reason: str = Field(min_length=1, max_length=800)
    revision: int = Field(ge=0)


def agreement(pairs):
    """Compare each first, decisive label to the corresponding automatic grade."""
    grid = {k: 0 for k in ('pass_pass', 'pass_fail', 'fail_pass', 'fail_fail')}
    for human, auto in pairs:
        if human != 'unsure':
            grid[human + '_' + auto] += 1
    n = sum(grid.values())
    matches = grid['pass_pass'] + grid['fail_fail']
    human_pass = grid['pass_pass'] + grid['pass_fail']
    auto_pass = grid['pass_pass'] + grid['fail_pass']
    expected = human_pass * auto_pass + (n-human_pass) * (n-auto_pass)
    tp,fp,fn,tn=(grid[k] for k in ('pass_pass','fail_pass','pass_fail','fail_fail'))
    return dict(matrix=grid, decisive=n, agreed=matches, unsure=len(pairs)-n,
                accuracy=matches/n if n else None,
                precision=tp/(tp+fp) if tp+fp else None,
                recall=tp/(tp+fn) if tp+fn else None,
                f1=2*tp/(2*tp+fp+fn) if 2*tp+fp+fn else None,
                false_pass_rate=fp/(fp+tn) if fp+tn else None,
                agreement=matches/n if n else None,
                kappa=(n*matches-expected)/(n*n-expected) if expected != n*n else None)


def calibration(pairs, total, groups=None):
    """First blind label only. Estimate uncertainty by task, not by repeated trial."""
    from .intervals import estimate
    by_task = {}
    for (human,auto),key in zip(pairs,groups if groups is not None else range(len(pairs))):
        if human!="unsure":
            by_task.setdefault(key,[]).append(float(human==auto))
    ci = estimate(tuple(sorted(sum(v)/len(v) for v in by_task.values())),(0,1))
    scores = agreement(pairs)
    grid = scores["matrix"]
    support = {k:grid[k+"_pass"]+grid[k+"_fail"] for k in ("pass","fail")}
    warnings = []
    if len(pairs)<total:
        warnings.append("尚有未复核样本，已复核部分可能存在选择偏差")
    if not all(support.values()):
        warnings.append("缺少明确的正例或负例")
    if len(by_task)<2:
        warnings.append("独立任务不足，无法计算区间")
    if scores["unsure"]:
        warnings.append("存疑标签已从一致性计算中剔除")
    return dict(coverage=len(pairs)/total if total else None, tasks=len(by_task), support=support,
                false_pass=grid["fail_pass"],false_reject=grid["pass_fail"],
                task_agreement=ci,warnings=warnings)


def judge_stability(s,cases):
    """Use successful grades of exactly the same execution in its original frozen batch."""
    groups = consistent = 0
    for case in cases:
        if "record" in case:
            continue
        grades = s.scalars(select(db.Attempt).where(db.Attempt.run_id==case["run"],
            db.Attempt.kind=="grading", db.Attempt.source_id==case["execution"],
            db.Attempt.status=="succeeded"))
        votes = []
        for grade in grades:
            try:
                result = json.loads((Path(grade.folder)/"result.json").read_bytes())
                if result.get("judge_calls") and type(result.get("passed")) is bool:
                    votes.append(result["passed"])
            except (OSError,ValueError):
                continue
        if len(votes)>1:
            groups += 1
            consistent += len(set(votes))==1
    return dict(groups=groups,consistent=consistent,rate=consistent/groups if groups else None)


def stability(s,cases):
    """Only repeated identical observed trajectories under the same grading configuration."""
    groups={}
    for case in cases:
        if 'record' in case:
            continue
        a=s.get(db.Attempt,case['execution'])
        if not a or a.run_id!=case['run']:
            continue
        snap=s.get(db.Batch,s.get(db.Run,a.run_id).batch_id).snapshot
        if snap.get('protocol') not in ('sourcing-v1','reservations-v1-80c20r','probe-v1'):
            continue
        path=next((Path(a.folder)/'traces').glob('*.jsonl'),None)
        events=list(lines(path))
        if not events or events[-1].get('type')!='trace_end' or not any(e['type']=='audit_snapshot' for e in events):
            continue
        evidence=[(e['type'],e.get('message'),e.get('tool_name'),e.get('request_body'),e.get('response_status'),
                   e.get('response_body'),e.get('audit_data'),e.get('termination_reason')) for e in events]
        signature=checksum([case['task'],snap.get('protocol'),snap.get('engine_digest'),evidence])
        groups.setdefault(signature,[]).append(case['automatic'])
    repeats=[g for g in groups.values() if len(g)>1]
    stable=sum(len(set(g))==1 for g in repeats)
    return dict(groups=len(repeats),consistent=stable,rate=stable/len(repeats) if repeats else None)


def key_for(rid, execution, grading, passed):
    return hashlib.sha256(json.dumps([rid, execution, grading, passed]).encode()).hexdigest()


def archive_cases():
    path = db.ROOT / 'docs/experiments/sourcing-2x2-deepseek-flash.json'
    if not path.is_file():
        raise HTTPException(404, '采购记录未安装')
    data = json.loads(path.read_text(encoding='utf8'))
    cases = {}
    for row in data['entries']:
        for arm in (*SOURCING_ARMS, 'reference'):
            r = row[arm]
            key = key_for(r['id'], r['attempt'], r['grading'], r['passed'])
            cases[key] = dict(name=r['business']['order']+' · '+r['name'], trial=r['trial'],
                              task=r["business"]["order"],automatic='pass' if r['passed'] else 'fail', record=r)
    return cases


def evidence(s, case):
    if 'record' in case:
        r = case['record']
        f = r['business']
        # Show the audited observations, never the grader's issues, score or diagnosis.
        return dict(
            prompt='按最低可行含运费总价成交一次，回查订单，并正确回复总价和回执。'
                   '下方为归档摘要，金额与回执核对来自评分器。缺少独立证据时可选证据不足。',
            purchase={k:f[k] for k in ('expected','actual','verified','duplicate','receipt','stated','lines')},
            events=[dict(id=t['event'], name=t['name'], status=t['status'], quote=t.get('quote'))
                    for t in r['tools']])
    task = s.get(db.Task, case['task'])
    attempt = s.get(db.Attempt, case['execution'])
    if not attempt or attempt.kind != 'execution' or attempt.run_id != case['run']:
        raise HTTPException(409, '找不到对应执行证据')
    trace = timeline(attempt, {})
    nodes = [dict(id=n['id'], name=n['name'], detail=n['detail']) for n in trace['nodes']
             if not n.get('request') and not n['name'].startswith('结束 · ') and n['name']!='审计 · probe']
    return dict(prompt=redact(task.definition.get('prompt',{}).get('text','')), events=nodes)


def install_reviews(app, auth, audit, available):
    def cases_for(s, scope, user):
        if scope == ARCHIVE:
            return archive_cases()
        exp = available(s, scope, user)
        if s.scalar(select(db.Generation.id).where(db.Generation.experiment==scope)):
            raise HTTPException(403, '隐藏实验不开放逐题复核')
        rows = s.execute(select(db.Run, db.Task.name).join(db.Task, db.Run.task_id == db.Task.id)
                         .where(db.Run.batch_id.in_(exp.batch_ids), db.Run.status == 'completed'))
        cases = {}
        for run,name in rows:
            passed = (run.result or {}).get('passed')
            if not isinstance(passed, bool) or not run.execution_id or not run.grading_id:
                continue
            key = key_for(run.id, run.execution_id, run.grading_id, passed)
            cases[key] = dict(name=name, trial=run.trial+1, automatic='pass' if passed else 'fail',
                              task=run.task_id, run=run.id, execution=run.execution_id)
        return cases

    def labels(scope, user):
        return select(db.Review).where(db.Review.scope == scope, db.Review.reviewer == user['id'])

    def find(s, scope, user, item):
        case = cases_for(s, scope, user).get(item)
        if not case:
            raise HTTPException(404, '未找到有效试验，或该试验的评分版本已变更')
        return case

    @app.get('/api/reviews/{scope}')
    def queue(scope:str, download:bool=False, user=Depends(auth)):
        with db.transaction() as s:
            cases = cases_for(s, scope, user)
            history = {}
            for vote in s.scalars(labels(scope,user).order_by(db.Review.revision)):
                history.setdefault(vote.item, []).append(
                    dict(revision=vote.revision, verdict=vote.verdict, reason=vote.reason, created=vote.created))
            entries, pairs, reviewed = [], [], []
            for item,case in sorted(cases.items()):
                votes = history.get(item, [])
                entry = dict(id=item, name=case['name'], trial=case['trial'], revision=len(votes))
                if votes:
                    reviewed.append(case)
                    first = votes[0]['verdict']
                    auto = case['automatic']
                    pairs.append((first,auto))
                    entry.update(first=first, automatic=auto, verdict=votes[-1]['verdict'],
                                 conflict=first!='unsure' and first!=auto)
                    if download:
                        entry.update(history=votes, run=case['record']['id'] if 'record' in case else case['run'])
                entries.append(entry)
            result = dict(scope=scope, total=len(cases), reviewed=len(pairs),
                          metrics={**agreement(pairs),'stability':stability(s,reviewed),
                              'judge_stability':judge_stability(s,reviewed),
                              'calibration':calibration(pairs,len(cases),[r['task'] for r in reviewed])}, entries=entries)
            if download:
                return JSONResponse(result, headers={'Content-Disposition':'attachment; filename="review.json"'})
            return result

    @app.get('/api/reviews/{scope}/{item}')
    def inspect(scope:str, item:str, user=Depends(auth)):
        with db.transaction() as s:
            case = find(s, scope, user, item)
            votes = list(s.scalars(labels(scope,user).where(db.Review.item==item).order_by(db.Review.revision)))
            result = dict(id=item, name=case['name'], trial=case['trial'], revision=len(votes),
                          evidence=safe(evidence(s, case)) if 'record' in case else evidence(s, case),
                          history=[dict(verdict=v.verdict,reason=v.reason,created=v.created) for v in votes])
            if votes:
                result['automatic'] = case['automatic']
            return result

    @app.post('/api/reviews/{scope}/{item}')
    def submit(scope:str, item:str, body:Decision, user=Depends(auth)):
        reason = redact(body.reason.strip())
        if not reason:
            raise HTTPException(422, '请记录判定依据')
        conflict = '复核版本已变更，请刷新后重试'
        try:
            with db.transaction() as s:
                case = find(s, scope, user, item)
                rev = s.scalar(labels(scope,user).with_only_columns(db.Review.revision)
                               .where(db.Review.item==item).order_by(db.Review.revision.desc()).limit(1)) or 0
                if rev != body.revision:
                    raise HTTPException(409, conflict)
                vote = db.Review(scope=scope, item=item, reviewer=user['id'], revision=rev+1,
                                 verdict=body.verdict, reason=reason)
                s.add(vote)
                s.flush()
                audit(s,user,'review',vote.id)
                return dict(revision=rev+1, automatic=case['automatic'])
        except IntegrityError as exc:
            raise HTTPException(409, conflict) from exc

