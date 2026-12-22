import pytest
from fastapi.testclient import TestClient
from eval_platform import db
from eval_platform.api import app
from eval_platform.quality import infer
from test_platform import setup, make_batch


def fixture(c, ids, status='completed'):
    bid = make_batch(c, ids, trials=1).json()['id']
    with db.transaction() as s:
        r=s.query(db.Run).filter_by(batch_id=bid).one()
        r.status=status
        if status=='completed':
            r.result=dict(passed=False,task_score=0.0,criteria=[
                dict(name='工具顺序',kind='tools',value='["lookup"]',passed=False)])
        else:
            a=db.Attempt(run_id=r.id,kind='execution',number=1,status='error',error='TLS local-test-secret',folder='unused')
            s.add(a)
    return '/api/evaluations/'+bid,r.id


def login_other():
    c=TestClient(app)
    c.headers['X-CSRF-Token']=c.post('/api/auth/login',json=dict(name='other',password='test-password-123')).json()['csrf']
    return c


def test_diagnosis_revision_and_separation(setup):
    c,ids,_=setup
    path,rid=fixture(c,ids)
    before=c.get(path).json()
    run=before['runs'][0]
    assert run['diagnosis']['kind']=='tool'
    url='/api/runs/'+rid+'/diagnosis'
    note=dict(kind='model',reason='漏调 local-test-secret',revision=0,attempt=run['diagnosis']['attempt'])
    assert c.post(url,json={**note,'reason':'  '}).status_code==422
    assert c.post(url,json={**note,'attempt':'stale'}).status_code==409
    assert c.post(url,json=note,headers={'X-CSRF-Token':'bad'}).status_code==403
    with login_other() as other:
        assert other.post(url,json=note).status_code==404
    assert c.post(url,json=note).is_success
    assert c.post(url,json=note).status_code==409
    assert c.post(url,json=dict(note,revision=1,kind='question',reason='题意有歧义')).is_success
    after=c.get(path).json()
    assert before['pass_rate']==after['pass_rate']==0 and run['result']==after['runs'][0]['result']
    diagnosis=after['runs'][0]['diagnosis']
    assert len(diagnosis['history'])==2 and diagnosis['kind']=='question'
    assert 'local-test-secret' not in str(diagnosis)


def test_retries_and_ungraded_errors(setup):
    c,ids,_=setup
    path,rid=fixture(c,ids,'execution_error')
    before=c.get(path).json()
    assert before['valid']==0 and before['pass_rate'] is None
    hint=before['runs'][0]['diagnosis']
    assert hint['kind']=='environment' and 'local-test-secret' not in hint['reason']
    url='/api/runs/'+rid+'/diagnosis'
    note=dict(kind='environment',reason='TLS',revision=0,attempt=hint['attempt'])
    assert c.post(url,json=note).is_success
    assert c.post('/api/runs/'+rid+'/retry-execution').is_success
    assert c.get(path).json()['runs'][0]['diagnosis'] is None
    with db.transaction() as s:
        r=s.get(db.Run,rid)
        r.status='grading_error'
        s.add(db.Attempt(run_id=r.id,kind='grading',number=1,status='error',error='no grade',folder='unused'))
    assert c.get(path).json()['runs'][0]['diagnosis']['kind']=='grader'
    assert c.post(url,json=note).status_code==409


def test_review_queue_status_history_and_scope(setup):
    c,ids,_=setup
    path,rid=fixture(c,ids)
    sid,tid=ids['task_set_id'],ids['task_id']
    url='/api/quality/'+sid+'/'+tid
    draft=dict(kind='data',status='pending',reason='缺行',revision=0,run_id=rid)
    assert TestClient(app).get('/api/quality').status_code==401
    assert c.get('/api/quality').json()==[]
    assert c.get('/api/quality?sid='+sid).json()[0]['history']==[]
    with login_other() as other:
        assert other.post(url,json=draft).status_code==404
        assert c.post(url,json=draft).is_success
        assert 'batch' not in other.get('/api/quality').json()[0]['history'][0]
        assert other.post(url,json=dict(draft,status='confirmed',revision=1)).status_code==403
    assert c.post(url,json=draft).status_code==409
    assert c.post(url,json=dict(draft,status='confirmed',revision=1)).is_success
    row=c.get('/api/quality').json()[0]
    assert row['history'][0]['batch']['id']==path.split('/')[-1] and len(row['history'])==2
    assert c.get(path).json()['runs'][0]['quality']['status']=='confirmed'
    with db.transaction() as s:
        t=db.Task(task_key='T1',digest='new',name='新版',definition={},bundle='empty')
        s.add(t);s.flush()
        for state in ['published','sealed','draft']:
            ts=db.TaskSet(name=state,status=state,task_ids=[t.id])
            s.add(ts);s.flush()
            ids[state]=ts.id
    assert c.get('/api/quality?sid='+ids['published']).json()[0]['history']==[]
    assert c.get('/api/quality?sid='+ids['sealed']).status_code==404
    assert c.post('/api/quality/'+ids['published']+'/'+tid,json=draft).status_code==404
    assert c.get('/api/quality?sid='+ids['draft']).status_code==404
    assert c.post(url,json=dict(draft,status='cleared',revision=2)).is_success
    assert c.get(path).json()['pass_rate']==0
