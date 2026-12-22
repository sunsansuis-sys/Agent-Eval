from fastapi.testclient import TestClient
from eval_platform import db, verifier
from eval_platform.api import app
from eval_platform.dbbench_checks import calculate
from test_platform import setup
from test_external import external, bind, rule, enqueue, process


def test_preflight_controls_and_transport(external,monkeypatch):
    c,ids,calls,aid,_ = external
    body = bind(c, ids, aid, [rule('exact','done')])
    url = '/api/external/preflight'
    report = c.post(url,json=body).json()
    assert report['ready'] and any(row['name']=='评分器自测' for row in report['checks'])
    with monkeypatch.context() as m:
        m.setattr(verifier,'transport',lambda url:None)
        assert not c.post(url,json=body).json()['ready']
        assert enqueue(c,body).status_code==422
    monkeypatch.setattr(verifier.runner,'check',lambda *args:(True,''))
    assert not c.post(url,json=body).json()['ready']
    assert enqueue(c,body).status_code==422
    assert not calls
    with db.transaction() as s:
        assert s.query(db.Batch).count()==0


def test_replay_is_offline_and_immutable(external):
    c,ids,calls,aid,_ = external
    body = bind(c,ids,aid,[rule('exact','other')])
    bid = enqueue(c,body).json()['id']
    process()
    path = '/api/evaluations/'+bid
    verify = '/api/external/evaluations/'+bid+'/verify'
    detail = c.get(path).json()
    assert detail['snapshot']['preflight']['ready']
    row = detail['runs'][0]
    assert row['verification']['status']=='matched'
    with TestClient(app) as guest:
        guest.headers['X-CSRF-Token']=guest.post('/api/auth/login',json={'name':'other','password':'test-password-123'}).json()['csrf']
        assert guest.post(verify).status_code==404
    report = c.post(verify).json()[row['id']]
    assert report['controls']['tested']==1 and report['status']=='matched'
    assert c.get(path).json()['runs'][0]['result']==row['result']
    with db.transaction() as s:
        run=s.get(db.Run,row['id'])
        run.result=dict(run.result,task_score=1.0)
    assert c.post(verify).json()[row['id']]['status']=='mismatch'
    assert c.get(path).json()['runs'][0]['verification']['revision']==2
    with db.transaction() as s:
        s.get(db.Attempt,row['execution_id']).folder='missing'
    assert c.post(verify).json()[row['id']]['status']=='unavailable'
    assert len(calls)==1


def test_exclusions_cover_pass_and_failure_and_are_reversible(external):
    c,ids,calls,aid,_=external
    body = bind(c,ids,aid,[rule('exact','other')])
    bid = enqueue(c,dict(body,trials=2)).json()['id']
    process()
    process()
    with db.transaction() as s:
        r=s.query(db.Run).filter_by(batch_id=bid,trial=0).one()
        r.result=dict(r.result,passed=True,task_score=1)
    path='/api/evaluations/'+bid
    url='/api/quality/'+ids['task_set_id']+'/'+ids['task_id']
    for revision,status in enumerate(['pending','confirmed','cleared']):
        assert c.post(url,json=dict(revision=revision,reason='checked',kind='label',status=status)).is_success
        batch=c.get(path).json()
        card=batch['scorecard']
        assert c.get('/api/evaluations').json()[0]['scorecard']==card
        assert batch['pass_rate']==.5 and card['raw_passed']==1
        assert card['excluded']==(2 if status=='confirmed' else 0)
        assert card['pass_rate']==(.5 if status=='cleared' else None)
        assert card['pending']==(2 if status=='pending' else 0)


def test_manual_judge_not_invoked(monkeypatch):
    def forbidden(*args):
        raise AssertionError('unexpected network call')
    monkeypatch.setattr(verifier.runner,'post',forbidden)
    rules=[rule('manual','a',50),rule('judge','b',50)]
    rubric=dict(rules=rules,threshold=60)
    result=dict(criteria=[dict(r,passed=False) for r in rules],threshold=60,task_score=0,
                passed=False,vetoed=False,answer='x')
    assert verifier.selftest({'t':rubric})['skipped']==2
    assert verifier.replay('prompt',rubric,{'answer':'x'},result)['status']=='partial'


def test_controls_and_independent_calculation():
    values=dict(exact='hi',contains='hi',excludes='bad',json='{"x":1}',tools='["a"]',
                state='{"x":true}',regex='[0-9]+')
    test=verifier.selftest({'t':dict(rules=[rule(k,v) for k,v in values.items()])})
    assert test['tested']==7 and test['aggregation'] and not test['faults']
    assert calculate(11, [['','Giza','85,153'],['','Qena','107,887']])[0]==['Qena']
    assert calculate(0, [['','','date','other']])[0]==[]
    assert calculate(4, [['6','','Athlone Town']])[0]==['1']
