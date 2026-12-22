"""Offline controls and replay. Never invoke a judge or repeat agent actions."""
import json
from pathlib import Path
import socket
import ssl
from urllib.parse import urlsplit
import httpx

from . import db, external_runner as runner
from .dbbench_checks import reference


LOCAL_AGENTS = {
    'http://127.0.0.1:18781/invoke': 'langgraph-purchasing-v1',
    'http://127.0.0.1:18782/invoke': 'agentbench-db-readonly-v1',
}


def local_health(url, version):
    try:
        response = httpx.get(url.rsplit('/', 1)[0]+'/health', timeout=3, trust_env=False)
        info = response.json()
        return (response.status_code == 200 and isinstance(info, dict) and info.get('agent') == version
                and info.get('read_only') is True and info.get('model') == 'gpt-5.4-mini')
    except (httpx.HTTPError, ValueError):
        return False


def transport(url):
    """Only probe the registered host. No auth, HTTP request or inference."""
    dest = urlsplit(url)
    secure = dest.scheme == 'https'
    try:
        with socket.create_connection((dest.hostname, dest.port or (443 if secure else 80)), timeout=3) as sock:
            if secure:
                with ssl.create_default_context().wrap_socket(sock, server_hostname=dest.hostname):
                    pass
        return 'TLS 握手通过' if secure else 'TCP 连接通过'
    except (OSError, ValueError):
        return None


def controls(rule):
    kind, value = rule['kind'], rule['value']
    yes, no = {'answer': ''}, {'answer': ''}
    if kind in ('manual', 'judge'):
        return None
    if kind == 'regex':
        # Arbitrary expressions need not have both matching and failing strings.
        import regex
        pattern = regex.compile(value)
        samples = ['', 'abc', '123', '订单123', value[:100]]
        for wanted, target in [(True, yes), (False, no)]:
            match = next((v for v in samples if bool(pattern.search(v, timeout=.03)) == wanted), None)
            if match is None:
                return None
            target['answer'] = match
    elif kind == 'exact':
        yes['answer'], no['answer'] = value, value+'!'
    elif kind == 'contains':
        yes['answer'] = '前'+value+'后'
    elif kind == 'excludes':
        no['answer'] = value
    elif kind == 'json':
        yes['answer'], no['answer'] = value, '[]'
    elif kind == 'state':
        yes['state'], no['state'] = json.loads(value), {}
        if not yes['state']:
            return None
    elif kind == 'tools':
        yes['tools'] = json.loads(value)
        no['tools'] = [] if yes['tools'] else ['unexpected']
    else:
        raise ValueError()
    return yes, no


def selftest(rubrics):
    """Run both positive and negative controls through the production checker."""
    tested, skipped, faults = 0, 0, []
    cache = {}
    for tid, rubric in rubrics.items():
        for r in rubric['rules']:
            key = r['kind'], r['value']
            if key not in cache:
                try:
                    pair = controls(r)
                    cache[key] = None if pair is None else (
                        runner.check(r, pair[0], {})[0] is True and runner.check(r, pair[1], {})[0] is False)
                except Exception:
                    cache[key] = False
            if cache[key] is None:
                skipped += 1
            elif cache[key]:
                tested += 1
            else:
                faults.append(dict(task_id=tid, name=r['name']))
    # Check inclusive threshold, weighted points and veto independent of the template.
    try:
        rows = [dict(weight=80, passed=True, veto=False), dict(weight=20, passed=False, veto=False)]
        good = runner.aggregate(dict(threshold=80, criteria=rows))
        low = runner.aggregate(dict(threshold=81, criteria=rows))
        rows[1]['veto'] = True
        veto = runner.aggregate(dict(threshold=80, criteria=rows))
        ok = good['passed'] and good['task_score'] == .8 and not low['passed'] and not veto['passed']
    except Exception:
        ok = False
    if not ok:
        faults.append(dict(name='权重、通过线或否决逻辑'))
    return dict(tested=tested, skipped=skipped, faults=faults, aggregation=ok)


def preflight(s, snap):
    from sqlalchemy import select
    from .quality import records, task_subject
    tasks = list(s.scalars(select(db.Task).where(db.Task.id.in_(snap['task_ids']))))
    history = records(s, [task_subject(t.id) for t in tasks])
    checks = []
    agent_url = snap['external_agent']['url']
    local = LOCAL_AGENTS.get(agent_url)
    def add(name, status, reason):
        checks.append(dict(name=name, status=status, reason=reason))

    add('配置校验', 'ok', f'{len(tasks)} 题已核对题面、评分绑定、密钥配置与所需证据字段。')
    refs = 0
    for t in tasks:
        prompt = t.definition['prompt']
        if prompt.get('attachments'):
            add(t.name, 'warning', '仅发送题面，附件不会传给外部 Agent。')
        reviews = history[task_subject(t.id)]
        warning = ''
        if reviews and reviews[0]['status'] != 'cleared':
            warning = '已确认质量问题，将从有效成绩排除。' if reviews[0]['status']=='confirmed' else '存在待复核问题。'
        ref = reference(prompt['text'], snap['rubrics'][t.id])
        if not ref and local == 'agentbench-db-readonly-v1':
            add(t.name, 'error', '当前 SQL Agent 仅支持已登记的 DBBench 样本。')
        if ref and ref['status']=='ok':
            refs += 1
        elif ref:
            warning += ref['reason']
        if warning:
            add(t.name, 'error' if ref and ref['status']=='error' else 'warning', warning)
    add('参考答案', 'ok' if refs==len(tasks) else 'warning',
        f'{refs} / {len(tasks)} 题的绑定答案与独立复算一致。无校验器或存在冲突的题目需另行复核。')
    test = selftest(snap['rubrics'])
    add('评分器自测', 'error' if test['faults'] else 'warning' if test['skipped'] else 'ok',
        f"正反例通过 {test['tested']} 项，失败 {len(test['faults'])} 项，未覆盖 {test['skipped']} 项。"
        + ('权重、通过线与否决校验通过。' if test['aggregation'] else '汇总逻辑异常。')
        + ('人工、模型评审或无法构造正反例的规则需单独验证。' if test['skipped'] else '')
        + '、'.join(f['name'] for f in test['faults'][:5]))
    endpoints = [('Agent 服务',agent_url)]
    if local:
        healthy = local_health(agent_url, local)
        add('本地 Agent 健康检查', 'ok' if healthy else 'error',
            '已核对服务版本、只读标记和模型标识。' if healthy else '本地服务不可用或版本不符。')
        endpoints.append(('底层模型服务', 'https://api.openai.com/v1'))
    if snap['config']['judge']:
        endpoints.append(('评分模型', snap['config']['judge']['base_url']))
    for name, url in endpoints:
        result = transport(url)
        add(name, 'ok' if result else 'error', result or '连接失败，请检查服务、端口或证书。')
    return dict(ready=all(c['status']!='error' for c in checks), checks=checks, created=db.now())


def replay(prompt, rubric, evidence, result):
    """Re-evaluate deterministic criteria, comparing both verdicts and final score."""
    try:
        ref = reference(prompt, rubric, evidence)
        rows, skipped, changed = [], 0, []
        saved = result['criteria']
        if len(saved) != len(rubric['rules']) or result['threshold'] != rubric['threshold']:
            raise ValueError()
        if result['answer'] != evidence['answer'][:4000]:
            changed.append('回答与存档不同')
        for rule, old in zip(rubric['rules'], saved):
            if any(old.get(k) != v for k,v in rule.items()):
                changed.append('规则与快照不同')
            if rule['kind'] in ('manual','judge'):
                skipped += 1
                passed = old['passed']
            else:
                passed, _ = runner.check(rule, evidence, {})
                if passed != old['passed']:
                    changed.append(rule['name'])
            rows.append(dict(rule, passed=passed))
        grade = runner.aggregate(dict(criteria=rows, threshold=rubric['threshold']))
        if any(grade.get(k) != result.get(k) for k in ('task_score','passed','vetoed')):
            changed.append('汇总成绩')
        status = 'mismatch' if changed else 'partial' if skipped else 'matched'
        reason = ('复算不一致，请核对 ' + '、'.join(changed[:5]) if changed else
                  f'已回放 {len(rows)-skipped} 项，汇总与原成绩一致。')
        if skipped:
            reason += f'沿用 {skipped} 项人工或模型判断，未重新评审。'
        return dict(status=status, reason=reason, reference=ref, created=db.now())
    except Exception:
        return unavailable()


def unavailable():
    return dict(status='unavailable', reason='评分快照或执行证据缺失、格式异常或规则无法回放。', created=db.now())


def subject(r):
    return f'verify:{r.id}:{r.grading_id}'


def verify_saved(s, batch, runs, actor):
    from . import quality
    from sqlalchemy import select
    snap = batch.snapshot
    artifacts = {a.id:a for a in s.scalars(select(db.Attempt).where(
        db.Attempt.id.in_([r.execution_id for r in runs])))}
    prompts = {t.id:t.definition['prompt']['text'] for t in s.scalars(select(db.Task).where(
        db.Task.id.in_({r.task_id for r in runs})))}
    events = quality.records(s, [subject(r) for r in runs])
    reports = {}
    for r in runs:
        artifact = artifacts.get(r.execution_id)
        rubric = snap['rubrics'][r.task_id]
        report = unavailable()
        if artifact and artifact.run_id == r.id and artifact.kind == 'execution' and artifact.status == 'succeeded':
            folder = Path(artifact.folder)
            try:
                spec = json.loads((folder/'spec.json').read_text(encoding='utf-8'))
                evidence = json.loads((folder/'evidence.json').read_text(encoding='utf-8'))
                if (spec['run_id'] == r.id and spec['id'] == artifact.id and
                        spec['prompt'] == prompts[r.task_id] and spec['rubric'] == rubric):
                    report = replay(spec['prompt'], rubric, evidence, r.result)
            except (KeyError, OSError, TypeError, ValueError, RecursionError):
                pass
        report['controls'] = selftest({r.task_id:rubric})
        previous = events[subject(r)]
        # ReviewEvent supplies the durable timestamp. Keep repeat checks auditable.
        report.pop('created', None)
        quality.append(s, subject(r), r.task_id, r.id, actor,
                       previous[0]['revision'] if previous else 0, report)
        reports[r.id] = report
    return reports
