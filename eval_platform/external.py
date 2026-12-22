"""External Agent registry, versioned rubrics and task-bound evaluations."""
import hashlib
import json
import os
import re
from typing import Literal
from urllib.parse import urlsplit

import regex
from fastapi import Depends, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from . import db
from . import verifier
from .external_runner import aggregate
from .security import freeze_config

PROTOCOL = 'external-v1'


class Form(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)


class Named(Form):
    name: str = Field(min_length=1, max_length=90)


class Agent(Named):
    adapter: Literal['http', 'dify', 'workflow', 'coze', 'langgraph', 'openai']
    url: str = Field(min_length=1, max_length=1024)
    key_env: str = Field(default='', max_length=100)
    header: Literal['bearer', 'api-key'] = 'bearer'
    target: str = Field(default='', max_length=200)
    input_key: str = Field(default='input', pattern=r'^[\w-]{1,80}$')
    output: str = Field(default='answer', min_length=1, max_length=160)
    tools: str = Field(default='', max_length=160)
    state: str = Field(default='', max_length=160)


class Rule(Named):
    kind: Literal['exact', 'contains', 'excludes', 'regex', 'json', 'tools', 'state', 'manual', 'judge']
    value: str = Field(min_length=1, max_length=3000)
    weight: int = Field(ge=1, le=100)
    veto: bool = False


class Template(Named):
    rules: list[Rule] = Field(min_length=1, max_length=20)
    threshold: int = Field(ge=1, le=100)
    judge_id: str = ''


class Binding(Form):
    task_ids: list[str] = Field(min_length=1, max_length=1000)
    rubric_id: str
    expected: str = Field(default='', max_length=3000)
    shared: bool = False


class Evaluation(Named):
    agent_id: str
    task_set_id: str
    trials: int = Field(default=1, ge=1, le=10)
    timeout: int = Field(default=120, ge=10, le=900)
    bindings: dict[str, str]


class Decision(Form):
    verdicts: list[bool] = Field(min_length=1, max_length=20)
    reason: str = Field(min_length=1, max_length=1000)


def require(ok, message):
    if not ok:
        raise HTTPException(422, message)


def validate_agent(body):
    try:
        url = urlsplit(body.url)
        local = url.hostname in ('localhost', '127.0.0.1', '::1')
        valid = (url.hostname and (url.scheme == 'https' or (url.scheme == 'http' and local))
                 and not (url.username is not None or url.query or url.fragment)
                 and not re.search(r'[\s\\\x00-\x1f]', body.url) and url.port != 0)
    except ValueError:
        valid = False
    require(valid, '请使用 HTTPS 完整地址，禁止内嵌凭据、查询串和片段。本机回环地址允许 HTTP')
    require(not body.key_env or re.fullmatch(r'EXTERNAL_AGENT_[A-Z0-9_]+_(KEY|TOKEN)', body.key_env),
            '仅允许专用环境变量名，例如 EXTERNAL_AGENT_DEMO_KEY')
    require(body.adapter not in ('coze', 'langgraph', 'openai') or body.target, '请填写工作流、助手或模型 ID')


def validate_rule(kind, value):
    if kind == 'regex':
        try:
            regex.compile(value)
        except (regex.error, OverflowError, RecursionError):
            raise HTTPException(422, '正则表达式无效')
    if kind in ('json', 'tools', 'state'):
        try:
            parsed = json.loads(value)
            json.dumps(parsed, allow_nan=False)
        except (ValueError, RecursionError):
            raise HTTPException(422, '请填写合法 JSON')
        if kind == 'tools':
            require(isinstance(parsed, list) and all(
                isinstance(t, str) or (isinstance(t, dict) and isinstance(t.get('name'), str)) for t in parsed),
                '工具顺序请填写名称或含 name 字段的对象数组')
        else:
            require(isinstance(parsed, dict), '请填写要核对的 JSON 对象')


def resolve_rules(template, expected):
    rules = []
    for rule in template.body['rules']:
        value = rule['value']
        if '{{expected}}' in value:
            require(expected, '此模板需要填写任务期望值')
            value = value.replace('{{expected}}', expected)
            require(len(value) <= 6000, '替换后规则过长')
        validate_rule(rule['kind'], value)
        rules.append(dict(rule, value=value))
    return dict(name=template.name, version=template.version, id=template.id,
                threshold=template.body['threshold'], rules=rules)


def fingerprint(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def save(s, user, kind, body, audit):
    version = s.scalar(select(func.max(db.ExternalResource.version)).filter_by(
        owner=user['id'], kind=kind, name=body.name)) or 0
    obj = db.ExternalResource(owner=user['id'], kind=kind, name=body.name, version=version+1,
                              body=body.model_dump(exclude={'name'}))
    s.add(obj)
    try:
        s.flush()
    except IntegrityError:
        raise HTTPException(409, '版本已更新，请刷新后重试')
    audit(s, user, 'create_external_'+kind, obj.id)
    return dict(id=obj.id, version=obj.version)


def available(s, user):
    R = db.ExternalResource
    return list(s.scalars(select(R).join(db.User, R.owner == db.User.id).where(
        (R.owner == user['id']) | (db.User.role == 'admin')).order_by(R.created.desc())))


def bindings(s, user, ids):
    B = db.RubricBinding
    rows = list(s.scalars(select(B).where(B.scope.in_(['shared', user['id']]), B.task_id.in_(ids))))
    return {r.task_id: r for r in sorted(rows, key=lambda r: r.scope != 'shared')}


def visible_task(t):
    return t and t.category not in (db.PROBE_CATEGORY, db.HIDDEN_CATEGORY)


def token(binding):
    return fingerprint([binding.rubric_id, binding.expected])


def describe_tasks(s, user, ids):
    bound = bindings(s, user, ids)
    tasks = {t.id: t for t in s.scalars(select(db.Task).where(db.Task.id.in_(ids)))}
    rows = []
    for tid in ids:
        t, b = tasks.get(tid), bound.get(tid)
        require(visible_task(t), '任务版本不可用')
        prompt = t.definition.get('prompt', {})
        rows.append(dict(id=tid, name=t.name, digest=t.digest[:8], prompt=prompt.get('text', ''),
                         attachments=bool(prompt.get('attachments')), rubric_id=b.rubric_id if b else '',
                         expected=b.expected if b else '', shared=bool(b and b.scope == 'shared'),
                         token=token(b) if b else ''))
    return rows


def snapshot(s, body, user):
    resources = {r.id: r for r in available(s, user)}
    agent = resources.get(body.agent_id)
    require(agent and agent.kind == 'agent', '请选择已接入的 Agent')
    require(not agent.body['key_env'] or os.getenv(agent.body['key_env']), '服务端未配置 Agent 密钥')
    ts = s.get(db.TaskSet, body.task_set_id)
    require(ts and ts.status == 'published' and ts.task_ids, '请选择已发布的业务评测集')
    bound = bindings(s, user, ts.task_ids)
    require(set(body.bindings) == set(ts.task_ids), '请先为每个任务版本绑定评分模板')
    tasks = {t.id: t for t in s.scalars(select(db.Task).where(db.Task.id.in_(ts.task_ids)))}
    rubrics, judge = {}, None
    for tid in ts.task_ids:
        task = tasks.get(tid)
        require(visible_task(task), '任务版本不可用')
        require(task.definition.get('prompt', {}).get('text', '').strip(), task.name+' 缺少文本题面')
        binding = bound.get(tid)
        require(binding and token(binding) == body.bindings[tid], '评分绑定已变化，请刷新后确认')
        template = resources.get(binding.rubric_id)
        require(template and template.kind == 'rubric', '评分模板不可用，请重新绑定')
        rubric = resolve_rules(template, binding.expected)
        rubrics[tid] = rubric
        for rule in rubric['rules']:
            if rule['kind'] in ('tools', 'state'):
                require(agent.body[rule['kind']], task.name+' 需要配置工具记录或状态字段')
            if rule['kind'] == 'judge':
                model = s.get(db.Model, template.body['judge_id'])
                require(model, '评分模型不可用')
                try:
                    cfg = freeze_config(model.config)['judge']
                except ValueError as exc:
                    raise HTTPException(422, str(exc))
                require(judge is None or judge == cfg, '同一批次请使用相同评分模型')
                judge = cfg
    require(len(json.dumps(rubrics, ensure_ascii=False).encode()) <= 4000000, '评分规则过大，请拆分评测集')
    return dict(**body.model_dump(exclude={'bindings'}), protocol=PROTOCOL, task_ids=ts.task_ids,
                set_name=ts.name, model_id=agent.id, model_name=f'{agent.name} · v{agent.version}',
                external_agent=agent.body, rubrics=rubrics, rubric_hash=fingerprint(rubrics),
                config={'judge': judge}, concurrency=1, max_turns=1, sandbox=False)


def install(app, auth, admin, audit, owned):
    @app.get('/api/external')
    def library(user=Depends(auth)):
        with db.transaction() as s:
            result = {'agents': [], 'rubrics': []}
            for r in available(s, user):
                info = dict(id=r.id, name=r.name, version=r.version, mine=r.owner == user['id'])
                if r.kind == 'agent':
                    cfg = dict(r.body)
                    ready = not cfg['key_env'] or bool(os.getenv(cfg['key_env']))
                    if user['role'] != 'admin':
                        cfg = {k: cfg[k] for k in ('adapter', 'tools', 'state')}
                    result['agents'].append(dict(info, **cfg, ready=ready))
                elif r.kind == 'rubric':
                    result['rubrics'].append(dict(info, **r.body))
            return result

    @app.post('/api/external/agents')
    def connect(body: Agent, user=Depends(admin)):
        validate_agent(body)
        with db.transaction() as s:
            return save(s, user, 'agent', body, audit)

    @app.post('/api/external/rubrics')
    def create_template(body: Template, user=Depends(auth)):
        require(sum(r.weight for r in body.rules) == 100, '评分项权重之和必须为 100%')
        for rule in body.rules:
            if '{{expected}}' not in rule.value:
                validate_rule(rule.kind, rule.value)
        with db.transaction() as s:
            if any(r.kind == 'judge' for r in body.rules):
                model = s.get(db.Model, body.judge_id)
                require(model and model.config.get('judge', {}).get('enabled', True), '请选择启用评分模型的配置')
            return save(s, user, 'rubric', body, audit)

    @app.get('/api/external/sets/{sid}')
    def task_bindings(sid: str, user=Depends(auth)):
        with db.transaction() as s:
            ts = s.get(db.TaskSet, sid)
            require(ts and ts.status == 'published', '请选择已发布的业务评测集')
            return describe_tasks(s, user, ts.task_ids)

    @app.get('/api/external/tasks/{tid}')
    def one_task(tid: str, user=Depends(auth)):
        with db.transaction() as s:
            return describe_tasks(s, user, [tid])

    @app.put('/api/external/bindings')
    def bind(body: Binding, user=Depends(auth)):
        if body.shared and user['role'] != 'admin':
            raise HTTPException(403, '只有管理员可以设置公共默认规则')
        scope = 'shared' if body.shared else user['id']
        with db.transaction() as s:
            if body.rubric_id:
                template = next((r for r in available(s, user) if r.kind == 'rubric' and r.id == body.rubric_id), None)
                require(template, '模板不存在')
                resolve_rules(template, body.expected)
            tasks = list(s.scalars(select(db.Task).where(db.Task.id.in_(body.task_ids)).order_by(db.Task.id).with_for_update()))
            require(len(tasks) == len(body.task_ids) and all(map(visible_task, tasks)), '任务版本无效')
            for t in tasks:
                old = s.get(db.RubricBinding, (scope, t.id))
                if body.rubric_id:
                    if not old:
                        old = db.RubricBinding(scope=scope, task_id=t.id)
                        s.add(old)
                    old.rubric_id, old.expected = body.rubric_id, body.expected
                elif old:
                    s.delete(old)
            audit(s, user, 'bind_external_'+scope, body.rubric_id)
            return {'count': len(tasks)}

    @app.post('/api/external/preflight')
    def inspect_evaluation(body: Evaluation, user=Depends(auth)):
        with db.transaction() as s:
            return verifier.preflight(s, snapshot(s, body, user))

    @app.post('/api/external/evaluations', status_code=201)
    def evaluate(body: Evaluation, user=Depends(auth), idempotency_key: str = Header(min_length=8, max_length=128)):
        digest = fingerprint([PROTOCOL, body.model_dump()])
        with db.transaction() as s:
            s.get(db.User, user['id'], with_for_update=True)
            old = s.scalar(select(db.Batch).filter_by(owner=user['id'], idempotency_key=idempotency_key))
            if old:
                if old.request_hash != digest:
                    raise HTTPException(409, '重复请求冲突')
                return {'id': old.id}
            snap = snapshot(s, body, user)
            report = verifier.preflight(s, snap)
            require(report['ready'], '自检未通过。' + ' '.join(c['name']+' '+c['reason']
                    for c in report['checks'] if c['status']=='error')[:500])
            snap['preflight'] = report
            batch = db.Batch(owner=user['id'], name=body.name, snapshot=snap,
                             request_hash=digest, idempotency_key=idempotency_key)
            s.add(batch)
            s.flush()
            for tid in snap['task_ids']:
                for trial in range(body.trials):
                    s.add(db.Run(batch_id=batch.id, task_id=tid, trial=trial))
            audit(s, user, 'evaluate_external', batch.id)
            return {'id': batch.id}

    @app.post('/api/external/evaluations/{bid}/verify')
    def verify_batch(bid: str, user=Depends(auth)):
        with db.transaction() as s:
            b = owned(s, bid, user)
            require(b.snapshot.get('protocol') == PROTOCOL, '仅支持外部 Agent 批次')
            runs = list(s.scalars(select(db.Run).filter_by(batch_id=bid, status='completed')
                                  .order_by(db.Run.id).with_for_update()))
            require(runs, '暂无已评分记录')
            report = verifier.verify_saved(s, b, runs, user['id'])
            audit(s, user, 'verify_external', bid)
            return report

    @app.post('/api/external/review/{rid}')
    def review(rid: str, body: Decision, user=Depends(auth)):
        with db.transaction() as s:
            run = s.get(db.Run, rid, with_for_update=True)
            if not run:
                raise HTTPException(404)
            batch = owned(s, run.batch_id, user)
            if batch.cancel or run.status != 'waiting_review' or batch.snapshot['protocol'] != PROTOCOL:
                raise HTTPException(409, '当前任务不在待复核状态')
            result = dict(run.result)
            rows = [dict(r) for r in result['criteria']]
            manual = [r for r in rows if r['kind'] == 'manual']
            require(len(body.verdicts) == len(manual), '请完成每个复核项')
            for row, verdict in zip(manual, body.verdicts):
                row.update(passed=verdict, reason=body.reason)
            run.result = aggregate(dict(result, criteria=rows, reviewer=user['name'], reviewed=db.now()))
            run.status = 'completed'
            if run.result['passed'] is False:
                verifier.verify_saved(s, batch, [run], user['id'])
            audit(s, user, 'review_external', rid)
            return {'id': rid}
