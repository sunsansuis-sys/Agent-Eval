"""Analysis and review are annotations. These routes never update attempts, grades or published tasks."""
from collections import defaultdict
from typing import Literal

from fastapi import Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from . import db
from . import verifier
from .security import redact

ERRORS = {'execution_error', 'grading_error', 'timed_out'}
QUALITY_KINDS = Literal['data', 'label', 'question', 'rubric', 'other']


class Note(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    revision: int = Field(ge=0)
    reason: str = Field(min_length=1, max_length=1500)
    suggestion: str = Field(default='', max_length=1000)


class Diagnosis(Note):
    attempt: str
    kind: Literal['model', 'tool', 'environment', 'grader', 'data', 'label', 'question', 'rubric', 'unknown']


class Decision(Note):
    kind: QUALITY_KINDS
    status: Literal['pending', 'confirmed', 'cleared']
    run_id: str | None = None


def task_subject(tid):
    return 'task:'+tid


def anchor(r, last):
    if r.status in ERRORS:
        return last.id if last else r.status
    return r.grading_id or r.execution_id or r.status


def run_subject(r, last):
    return 'run:'+r.id+':'+anchor(r, last)


def failed(r):
    return r.status in ERRORS or (
        r.status == 'completed' and r.result is not None and r.result.get('passed') is False)


def infer(r, last):
    """Conservative, deterministic hints. A mismatch alone doesn't establish agent fault."""
    def hint(kind, reason, suggestion):
        return dict(kind=kind, reason=reason, suggestion=suggestion, source='automatic', revision=0)

    if r.status in ERRORS:
        error = redact(str(last.error or ''))[:350] if last else ''
        if r.status == 'grading_error':
            return hint('grader', '评分未完成。'+error, '检查评分配置和执行证据，修复后仅重试评分。')
        if r.status == 'timed_out' or any(k in error.lower() for k in
                ('tls','ssl','timeout','timed out','network','connection','http ','超时','连接','期限耗尽','密钥')):
            return hint('environment', '执行时发生连接、服务或超时异常。'+error,
                        '核对服务日志、网络与超时设置。重试前确认远端没有重复写入。')
        return hint('unknown', '执行未完成。'+(error or '没有可用的错误信息。'), '查看最近一次执行日志，核对接口和运行环境。')

    result = r.result or {}
    criteria = [c for c in result.get('criteria') or [] if c.get('passed') is False]
    if criteria:
        names = '、'.join(c['name'] for c in criteria)[:300]
        kinds = {c.get('kind') for c in criteria}
        suffix = '。触发一票否决' if result.get('vetoed') else ''
        if 'tools' in kinds:
            return hint('tool', '工具轨迹未满足要求。未通过项为 '+names+suffix,
                        '对照工具调用顺序、参数与实际返回，检查是否有重试或遗漏。')
        if 'state' in kinds:
            return hint('unknown', '最终状态与要求不符。未通过项为 '+names+suffix,
                        '核对业务状态、工具返回和断言，确认数据来源是否可靠。')
        return hint('unknown', '未通过评分项「'+names+'」'+suffix,
                    '核对实际回答、参考答案及题面数据，再判断是模型、评分标准还是数据问题。')
    issues = (result.get('business') or {}).get('issues')
    if isinstance(issues, list) and issues:
        return hint('unknown', '业务校验未通过。'+redact('、'.join(map(str, issues)))[:350],
                    '对照业务回执与执行轨迹，定位第一个偏离预期的步骤。')
    if result.get('termination_reason') in ('max_turns', 'turn_limit', 'max_steps'):
        return hint('unknown', '达到轮次上限，任务未通过。', '检查是否出现重复调用或未及时结束。')
    return hint('unknown', '已评分但未达到通过条件，尚无充分证据确定原因。', '查看执行记录及评分项，补充人工归因。')


def append(s, subject, task_id, run_id, actor, revision, body):
    current = s.scalar(select(db.ReviewEvent.revision).filter_by(subject=subject)
                       .order_by(db.ReviewEvent.revision.desc()).limit(1)) or 0
    if current != revision:
        raise HTTPException(409, '该记录已更新，请刷新后再提交')
    row = db.ReviewEvent(subject=subject, task_id=task_id, run_id=run_id, actor=actor,
                         revision=revision+1, body=body)
    s.add(row)
    try:
        s.flush()
    except IntegrityError:
        raise HTTPException(409, '该记录已更新，请刷新后再提交')
    return row


def records(s, subjects):
    result = defaultdict(list)
    if not subjects:
        return result
    stmt = (select(db.ReviewEvent, db.User.name).outerjoin(db.User, db.ReviewEvent.actor == db.User.id)
            .where(db.ReviewEvent.subject.in_(subjects)).order_by(db.ReviewEvent.revision.desc()))
    for row, name in s.execute(stmt):
        result[row.subject].append(dict(**row.body, revision=row.revision, created=row.created,
                                        actor=name, run_id=row.run_id))
    return result


def visible_set(s, sid):
    ts = s.get(db.TaskSet, sid)
    if not ts or ts.status != 'published':
        raise HTTPException(404, '请选择已发布的业务评测集')
    return ts


def eligible(t):
    return t and t.category not in (db.PROBE_CATEGORY, db.HIDDEN_CATEGORY)


def batch_notes(s, batch, runs, attempts):
    last = {}
    for a in attempts:
        if a.run_id not in last or a.started > last[a.run_id].started:
            last[a.run_id] = a
    sid = batch.snapshot.get('task_set_id')
    ts = s.get(db.TaskSet, sid) if sid else None
    reviewable = set(ts.task_ids) if ts and ts.status == 'published' else set()
    subjects = {run_subject(r, last.get(r.id)) for r in runs if failed(r)}
    subjects.update(task_subject(tid) for tid in reviewable)
    external = batch.snapshot.get('protocol') == 'external-v1'
    if external:
        subjects.update(verifier.subject(r) for r in runs if r.grading_id)
    history = records(s, subjects)
    result = {}
    for r in runs:
        item = dict(diagnosis=None, quality=None, reviewable=r.task_id in reviewable)
        if external:
            checks = history[verifier.subject(r)]
            item['verification'] = checks[0] if checks else (r.result or {}).get('verification')
            if r.status in ERRORS:
                item['verification'] = dict(status='unavailable', reason='未取得完整评分，仅分析错误日志，不重复请求远端。')
        if failed(r):
            attempt = last.get(r.id)
            events = history[run_subject(r, attempt)]
            latest = events[0] if events else infer(r, attempt)
            proof = next((e['evidence'] for e in events if e.get('evidence')), [])
            item['diagnosis'] = dict(latest, attempt=anchor(r, attempt), history=events, evidence=proof)
        reviews = history[task_subject(r.task_id)]
        if item['reviewable'] and reviews:
            item['quality'] = {k:reviews[0][k] for k in ('kind','revision','status')}
        result[r.id] = item
    return result


def scorecard(runs, notes):
    """Exclude confirmed task versions symmetrically, including successful trials."""
    scored = [r for r in runs if r.status == 'completed' and r.result is not None]
    def state(r):
        return (notes[r.id].get('quality') or {}).get('status')
    valid = [r for r in scored if state(r) != 'confirmed']
    pending = sum(state(r) == 'pending' for r in scored)
    passed = sum(bool(r.result['passed']) for r in valid)
    return dict(raw_passed=sum(bool(r.result['passed']) for r in scored),
                excluded=len(scored)-len(valid), pending=pending,
                counted=len(valid), passed=passed,
                pass_rate=passed/len(valid) if valid and not pending else None,
                avg_score=sum(r.result['task_score'] for r in valid)/len(valid) if valid and not pending else None)


def payload(body):
    return dict(source='manual', kind=body.kind, reason=redact(body.reason), suggestion=redact(body.suggestion))


def install(app, auth, audit, owned):
    @app.post('/api/runs/{rid}/diagnosis')
    def annotate(rid: str, body: Diagnosis, user=Depends(auth)):
        with db.transaction() as s:
            r = s.get(db.Run, rid, with_for_update=True)
            if not r:
                raise HTTPException(404)
            owned(s, r.batch_id, user)
            last = s.scalar(select(db.Attempt).filter_by(run_id=rid).order_by(db.Attempt.started.desc()))
            if not failed(r) or anchor(r,last) != body.attempt:
                raise HTTPException(409, '本次执行已变化或不需要归因，请刷新批次')
            event = append(s, run_subject(r,last), r.task_id, r.id, user['id'], body.revision, payload(body))
            audit(s, user, 'annotate_run', event.id)
            return {'revision':event.revision}

    @app.get('/api/quality')
    def queue(sid: str = '', user=Depends(auth)):
        with db.transaction() as s:
            if sid:
                sets = [visible_set(s,sid)]
            else:
                sets = list(s.scalars(select(db.TaskSet).filter_by(status='published')
                                      .order_by(db.TaskSet.created.desc())))
            membership = defaultdict(list)
            for ts in sets:
                for tid in ts.task_ids:
                    membership[tid].append(dict(id=ts.id, name=ts.name))
            events = records(s, [task_subject(t) for t in membership])
            ids = [t for t in membership if sid or events[task_subject(t)]]
            tasks = {t.id:t for t in s.scalars(select(db.Task).where(db.Task.id.in_(ids)))}
            run_ids = {e['run_id'] for group in events.values() for e in group if e['run_id']}
            lookup = {}
            if run_ids:
                stmt = select(db.Run,db.Batch).join(db.Batch,db.Batch.id==db.Run.batch_id).where(db.Run.id.in_(run_ids))
                if user['role'] != 'admin':
                    stmt = stmt.where(db.Batch.owner==user['id'])
                for r,b in s.execute(stmt):
                    if not b.snapshot.get('holdout'):
                        lookup[r.id] = dict(id=b.id, name=b.name)
            items = []
            for tid in ids:
                t = tasks.get(tid)
                if not eligible(t):
                    continue
                history = events[task_subject(tid)]
                # Catalog notes are shared. Private batch identifiers and traces stay owner-only.
                for e in history:
                    source = lookup.get(e.pop('run_id'))
                    if source:
                        e['batch'] = source
                items.append(dict(task_id=t.id, task_key=t.task_key, name=t.name, digest=t.digest,
                                  prompt=t.definition.get('prompt',{}).get('text',''),
                                  sets=membership[tid], history=history))
            return items

    @app.post('/api/quality/{sid}/{tid}')
    def decide(sid: str, tid: str, body: Decision, user=Depends(auth)):
        with db.transaction() as s:
            ts = visible_set(s,sid)
            if tid not in ts.task_ids or not eligible(s.get(db.Task,tid,with_for_update=True)):
                raise HTTPException(404, '该任务版本不在此评测集中')
            previous = s.scalar(select(db.ReviewEvent).filter_by(subject=task_subject(tid))
                                .order_by(db.ReviewEvent.revision.desc()))
            if user['role'] != 'admin':
                if body.status != 'pending' or (previous and previous.body['status'] != 'cleared'):
                    raise HTTPException(403, '普通用户可提交新问题，已有问题由管理员复核')
            rid = body.run_id
            if rid:
                r = s.get(db.Run,rid)
                if not r or r.task_id != tid:
                    raise HTTPException(404)
                batch = owned(s,r.batch_id,user)
                if batch.snapshot.get('task_set_id') != sid:
                    raise HTTPException(422, '来源批次与评测集不一致')
            elif previous:
                rid = previous.run_id
            event = append(s,task_subject(tid),tid,rid,user['id'],body.revision,
                           dict(payload(body),status=body.status))
            audit(s,user,'review_task_quality',event.id)
            return {'revision':event.revision}
