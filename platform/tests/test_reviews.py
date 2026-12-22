"""Offline review workflow and guardrails. All labels go to a disposable DB."""
import json

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from eval_platform import db
from eval_platform.api import app
from eval_platform.experiments.reviews import agreement
from test_platform import setup


def test_matrix_and_undefined_kappa():
    assert agreement([])['agreement'] is None
    assert agreement([('unsure','fail')])['kappa'] is None
    assert agreement([('pass','pass')]*3)['kappa'] is None
    values = agreement([('fail','fail'), ('pass','pass'), ('fail','pass'), ('unsure','fail')])
    assert values['decisive'] == 3 and values['agreed'] == 2 and values['unsure'] == 1
    assert values['matrix']['fail_pass'] == 1
    assert values['agreement'] == pytest.approx(2/3)
    assert values['kappa'] == pytest.approx(.4)
    assert agreement([('fail','pass'),('pass','fail')])['kappa'] == -1


def other_client():
    client = TestClient(app)
    login = client.post('/api/auth/login',json=dict(name='other',password='test-password-123'))
    client.headers['X-CSRF-Token'] = login.json()['csrf']
    return client


def test_archived_queue_reveal_history_and_isolation(setup):
    c,_,_ = setup
    root = '/api/reviews/sourcing-90'
    assert TestClient(app).get(root).status_code == 401
    original = c.get(root).json()
    assert original['total'] == 90 and original['reviewed'] == 0
    assert all('automatic' not in e for e in original['entries'])
    path = root+'/'+original['entries'][0]['id']
    detail = c.get(path).json()
    assert 'automatic' not in detail and detail['evidence']['events']
    assert 'issues' not in detail['evidence']['purchase']
    vote = dict(verdict='fail',reason='检查回执 local-test-secret',revision=0)
    assert c.post(path,json=vote,headers={'X-CSRF-Token':'invalid'}).status_code == 403
    for patch in (dict(verdict='maybe'),dict(reason=' '),dict(automatic='fail')):
        assert c.post(path,json={**vote,**patch}).status_code == 422
    first = c.post(path,json=vote)
    assert first.status_code == 200 and first.json()['revision']==1
    assert c.post(path,json=vote).status_code == 409
    r = c.get(root).json()
    assert r['reviewed'] == r['metrics']['decisive'] == 1
    assert r['entries'][0]['conflict'] == (first.json()['automatic']=='pass')
    assert c.post(path,json=dict(verdict='unsure',reason='修订',revision=1)).is_success
    download = c.get(root+'?download=true')
    assert 'attachment' in download.headers['content-disposition']
    assert 'local-test-secret' not in download.text and '[REDACTED]' in download.text
    after = download.json()
    assert after['metrics'] == r['metrics']
    assert [v['verdict'] for v in after['entries'][0]['history']] == ['fail','unsure']
    with other_client() as other:
        assert other.get(root).json() == original
        assert 'automatic' not in other.get(path).json()
        assert other.post(path,json={**vote,'verdict':'unsure'}).is_success
        assert other.get(root).json()['metrics']['decisive'] == 0
    assert c.get(root).json()['reviewed'] == 1
    with db.transaction() as s:
        assert len(list(s.scalars(select(db.Audit).where(db.Audit.action=='review')))) == 3


def test_experiment_queue_requires_access_and_current_grade(setup):
    client,ids,folder = setup
    eid,bid,rid,aid,gid = [db.uid() for _ in range(5)]
    path = '/api/reviews/'+eid
    with db.transaction() as s:
        owner = s.scalar(select(db.User).where(db.User.name=='admin')).id
        attrs = dict(name='demo',owner=owner,request_hash='test',idempotency_key='test')
        s.add(db.Experiment(id=eid,plan={},batch_ids=[bid],**attrs))
        s.add(db.Batch(id=bid,snapshot={},**attrs))
        s.flush()
        s.add(db.Run(id=rid,batch_id=bid,task_id=ids['task_id'],trial=0,status='grading_error'))
        s.flush()
        s.add(db.Attempt(id=aid,run_id=rid,folder=str(folder),kind='execution',number=1,status='succeeded'))
        s.add(db.Attempt(id=gid,run_id=rid,folder=str(folder),kind='grading',number=1,status='succeeded'))
    assert client.get(path).json()['total'] == 0
    result = dict(passed=False,task_score=0.1)
    with db.transaction() as s:
        run = s.get(db.Run,rid)
        run.execution_id,run.grading_id,run.status,run.result = aid,gid,'completed',result
    (folder/'traces').mkdir()
    event = dict(type='message',message=dict(role='user',content=[dict(type='text',text='请查询')]))
    (folder/'traces'/'trace.jsonl').write_text(json.dumps(event)+'\n', encoding='utf8')
    case = path+'/'+client.get(path).json()['entries'][0]['id']
    data = client.get(case).json()
    assert data['evidence']['events'][0]['name']=='用户'
    assert 'automatic' not in data
    vote = dict(verdict='pass',reason='复核事件 #1',revision=0)
    with other_client() as other:
        assert other.get(path).status_code == other.get(case).status_code == 404
        assert other.post(case,json=vote).status_code == 404
    assert client.post(case,json=vote).is_success
    assert client.get(path).json()['metrics']['matrix']['pass_fail'] == 1
    with db.transaction() as s:
        run = s.get(db.Run,rid)
        assert run.result == result
        run.grading_id = db.uid()
    assert client.get(case).status_code == client.post(case,json=vote).status_code == 404
    assert client.get(path).json()['reviewed'] == 0

