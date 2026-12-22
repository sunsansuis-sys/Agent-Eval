import hashlib
import json
import os
from pathlib import Path
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from eval_platform import db
from eval_platform.security import password_hash
from eval_platform.api import app
from eval_platform.scheduler import Scheduler
from eval_platform.worker import write_json
from eval_platform.catalog import snapshot_files,verify_bundle

@pytest.fixture
def setup(tmp_path,monkeypatch):
    monkeypatch.setattr(db,'DATA',tmp_path)
    monkeypatch.setenv('EVAL_SLOTS','2')
    monkeypatch.setenv('TEST_KEY','local-test-secret')
    test_url=os.environ.get('EVAL_TEST_DATABASE_URL')
    db.configure(test_url or 'sqlite:///'+str(tmp_path/'db.sqlite'))
    if test_url:
        # Only the disposable integration harness sets this URL.
        if not test_url.rsplit('/',1)[-1].startswith('codex_platform_test_'):raise RuntimeError('Refusing to reset a non-test database')
        db.Base.metadata.drop_all(db._engine)
    db.initialize()
    from eval_platform.api import _login_limits
    _login_limits.clear()
    with db.transaction() as s:
        u=db.User(name='admin',password=password_hash('test-password-123'),role='admin')
        v=db.User(name='other',password=password_hash('test-password-123'),role='user');s.add_all([u,v])
        model=db.Model(name='test',config={'model':{'model_id':'fake','api_key':'${TEST_KEY}','base_url':'http://127.0.0.1:1/v1'},'judge':{'enabled':True,'model_id':'judge','api_key':'${TEST_KEY}','base_url':'http://127.0.0.1:1/v1'}});s.add(model)
        task=db.Task(task_key='T1',digest='test',name='测试任务',category='test',definition={'_task_dir':'T1','_engine_digest':'engine'},missing=[],bundle=str(tmp_path/'bundle'));s.add(task);s.flush()
        ts=db.TaskSet(name='test set',task_ids=[task.id],status='published');s.add(ts);s.flush()
        ids={'model_id':model.id,'task_set_id':ts.id,'task_id':task.id}
    c=TestClient(app)
    r=c.post('/api/auth/login',json={'name':'admin','password':'test-password-123'});assert r.status_code==200
    c.headers['X-CSRF-Token']=r.json()['csrf']
    yield c,ids,tmp_path
    c.close()

def make_batch(c,ids,key='unique-key-0001',trials=3):
    return c.post('/api/evaluations',headers={'Idempotency-Key':key},json={
        'name':'测试批次','model_id':ids['model_id'],'task_set_id':ids['task_set_id'],
        'trials':trials,'concurrency':2,'sandbox':False,'timeout':60,'max_turns':5})


def test_registration_and_account_management(setup):
    c,ids,_=setup
    with TestClient(app) as guest:
        body={'name':'registered','password':'new-password-123'}
        assert guest.post('/api/auth/register',json={**body,'role':'admin'}).status_code==422
        assert guest.post('/api/auth/register',json=body,headers={'Origin':'https://foreign.example'}).status_code==403
        assert guest.post('/api/auth/register',json=body).status_code==201
        assert guest.post('/api/auth/register',json=body).status_code==409
        response=guest.post('/api/auth/login',json=body)
        assert response.json()['role']=='user'
        guest.headers['X-CSRF-Token']=response.json()['csrf']
        assert guest.get('/api/users').status_code==403
        assert guest.post('/api/task-drafts',json={}).status_code==403
        users=c.get('/api/users').json()
        assert all('password' not in row for row in users)
        uid=next(u['id'] for u in users if u['name']=='registered')
        assert c.patch('/api/users/'+uid,json={'role':'user','enabled':False}).status_code==200
        assert guest.get('/api/me').status_code==401
        assert guest.post('/api/auth/login',json=body).status_code==403
        assert c.patch('/api/users/'+uid,json={'role':'user','enabled':True,'password':'reset-password-123'}).status_code==200
        assert guest.post('/api/auth/login',json=body).status_code==401
        assert guest.post('/api/auth/login',json={**body,'password':'reset-password-123'}).status_code==200
        aid=next(u['id'] for u in users if u['name']=='admin')
        assert c.patch('/api/users/'+aid,json={'role':'user','enabled':True}).status_code==409


def test_registration_can_be_disabled(setup,monkeypatch):
    c,_,_=setup
    monkeypatch.setenv('EVAL_ALLOW_REGISTRATION','0')
    assert c.post('/api/auth/register',json={'name':'new','password':'new-password-123'}).status_code==403


def test_task_editor_publish_snapshot_and_revision(setup):
    c,ids,tmp=setup
    import yaml
    from agent_eval.models.task import TaskDefinition
    source=tmp/'template.yaml'
    raw={'task_id':'T1','task_name':'Template','prompt':{'text':'Old prompt'},'judge_rubric':'Old rubric'}
    source.write_text(yaml.safe_dump(raw),encoding='utf-8')
    grader=db.ROOT/'agent_eval/tasks/T001zh_email_triage/grader.py'
    _,bundle=snapshot_files({'tasks/T1/task.yaml':source,'tasks/T1/grader.py':grader})
    engine_digest,_=snapshot_files({'placeholder.txt':source})
    with db.transaction() as s:
        t=s.get(db.Task,ids['task_id']);t.bundle=str(bundle)
        t.definition={**raw,'_task_dir':'T1','_engine_digest':engine_digest}
    body={'template_id':ids['task_id'],'task_key':'WEB_test','name':'New task','prompt':'New prompt',
          'judge_rubric':'New rubric','reference_solution':'Expected answer','revision':0}
    assert c.post('/api/task-drafts',json={**body,'task_key':'../escape'}).status_code==422
    assert c.post('/api/task-drafts',json={**body,'services':[]}).status_code==422
    draft=c.post('/api/task-drafts',json=body).json();did=draft['id']
    assert c.put('/api/task-drafts/'+did,json=body).status_code==409
    saved=c.put('/api/task-drafts/'+did,json={**body,'revision':1}).json()
    assert saved['revision']==2
    assert c.post('/api/task-drafts/'+did+'/publish',json={'revision':2,'grader_reviewed':False}).status_code==422
    response=c.post('/api/task-drafts/'+did+'/publish',json={'revision':2,'grader_reviewed':True})
    assert response.status_code==200,response.text
    tid=response.json()['id']
    with db.transaction() as s:
        t=s.get(db.Task,tid);original=s.get(db.Task,ids['task_id'])
        verify_bundle(t.bundle)
        task=TaskDefinition.from_yaml(Path(t.bundle)/'tasks/T1/task.yaml')
        assert task.prompt.text=='New prompt' and task.task_id=='WEB_test'
        assert original.definition['prompt']['text']=='Old prompt'
        assert (Path(t.bundle)/'tasks/T1/grader.py').read_bytes()==grader.read_bytes()
        from agent_eval.graders.registry import get_grader
        from agent_eval.graders.base import AbstractGrader
        assert isinstance(get_grader(task.task_id,tasks_dir=Path(t.bundle)/'tasks',
                                     task_dir=Path(t.bundle)/'tasks/T1'),AbstractGrader)
    assert c.put('/api/task-drafts/'+did,json={**body,'revision':2}).status_code==409
    assert c.post('/api/task-drafts/'+did+'/publish',json={'revision':2,'grader_reviewed':True}).json()['id']==tid
    ts=c.post('/api/task-sets',json={'name':'Authored tasks','task_ids':[tid]}).json()
    assert c.post('/api/task-set-versions/'+ts['id']+'/publish').status_code==200

def test_idempotency(setup):
    c,ids,_=setup
    a=make_batch(c,ids);b=make_batch(c,ids)
    assert a.status_code==201 and a.json()==b.json()
    assert make_batch(c,ids,trials=2).status_code==409
    assert len(c.get('/api/evaluations/'+a.json()['id']).json()['runs'])==3

def test_csrf(setup):
    c,ids,_=setup;c.headers.pop('X-CSRF-Token')
    assert make_batch(c,ids).status_code==403

def test_ownership(setup):
    c,ids,_=setup;bid=make_batch(c,ids).json()['id']
    other=TestClient(app);r=other.post('/api/auth/login',json={'name':'other','password':'test-password-123'})
    other.headers['X-CSRF-Token']=r.json()['csrf']
    assert other.get('/api/evaluations/'+bid).status_code==404
    assert other.get('/api/evaluations').json()==[]
    assert other.post('/api/task-syncs').status_code==403

def test_pass3_denominator(setup):
    c,ids,_=setup;bid=make_batch(c,ids).json()['id']
    with db.transaction() as s:
        runs=list(s.scalars(select(db.Run).where(db.Run.batch_id==bid)))
        for r,score in zip(runs,[.95,.95,.74]):r.status='completed';r.result={'task_score':score,'passed':score>=.75}
    b=c.get('/api/evaluations/'+bid).json()
    assert b['all_pass_rate']==0 and b['pass_rate']==pytest.approx(2/3)
    with db.transaction() as s:
        r=s.get(db.Run,runs[-1].id);r.status='grading_error';r.result=None
    b=c.get('/api/evaluations/'+bid).json()
    assert b['all_pass_rate'] is None and b['full_tasks']==0 and b['coverage']==pytest.approx(2/3)

def test_claim_no_duplicate_and_global_slots(setup):
    c,ids,_=setup;make_batch(c,ids)
    scheduler=Scheduler();a=scheduler.claim();b=scheduler.claim()
    assert a and b and a[0]!=b[0] and a[1]!=b[1]
    assert scheduler.claim() is None
    specs=[json.loads((Path(j[3])/'spec.json').read_text(encoding='utf-8')) for j in (a,b)]
    assert specs[0]['port_offset']!=specs[1]['port_offset']

def test_execution_then_grading(setup):
    c,ids,_=setup;bid=make_batch(c,ids,trials=1).json()['id'];scheduler=Scheduler()
    job=scheduler.claim();sid,aid,token,folder,_=job
    write_json(Path(folder)/'result.json',{'ok':True});write_json(Path(folder)/'evidence.json',{})
    scheduler.finish(sid,aid,token)
    job2=scheduler.claim();assert json.loads((Path(job2[3])/'spec.json').read_text(encoding='utf-8'))['kind']=='grading'
    write_json(Path(job2[3])/'result.json',{'ok':True,'task_score':.75,'passed':True,'scores':{}})
    scheduler.finish(job2[0],job2[1],job2[2])
    b=c.get('/api/evaluations/'+bid).json()
    assert b['status']=='completed' and b['pass_rate']==1

def test_stale_lease_cannot_commit(setup):
    c,ids,_=setup;make_batch(c,ids,trials=1);scheduler=Scheduler();job=scheduler.claim()
    write_json(Path(job[3])/'result.json',{'ok':True})
    scheduler.finish(job[0],job[1],'obsolete-token')
    with db.transaction() as s:
        assert s.get(db.Attempt,job[1]).status=='running'
        assert s.get(db.Slot,job[0]).state=='busy'

def test_cancel_queued(setup):
    c,ids,_=setup;bid=make_batch(c,ids).json()['id']
    assert c.post('/api/evaluations/'+bid+'/cancel').status_code==202
    assert Scheduler().claim() is None
    assert c.get('/api/evaluations/'+bid).json()['status']=='cancelled'

def test_cancel_running_result_not_selected(setup):
    c,ids,_=setup;bid=make_batch(c,ids,trials=1).json()['id'];scheduler=Scheduler();job=scheduler.claim()
    c.post('/api/evaluations/'+bid+'/cancel');write_json(Path(job[3])/'result.json',{'ok':True})
    scheduler.finish(job[0],job[1],job[2])
    b=c.get('/api/evaluations/'+bid).json();assert b['valid']==0 and b['status']=='cancelled'

def test_low_score_not_retryable(setup):
    c,ids,_=setup;bid=make_batch(c,ids,trials=1).json()['id']
    with db.transaction() as s:
        r=s.scalar(select(db.Run).where(db.Run.batch_id==bid));r.status='completed';r.result={'task_score':.4,'passed':False};rid=r.id
    assert c.post('/api/runs/'+rid+'/retry-execution').status_code==409

def test_grading_retry_reuses_execution(setup):
    c,ids,_=setup;bid=make_batch(c,ids,trials=1).json()['id'];scheduler=Scheduler();job=scheduler.claim()
    write_json(Path(job[3])/'result.json',{'ok':True});write_json(Path(job[3])/'evidence.json',{})
    scheduler.finish(job[0],job[1],job[2]);g=scheduler.claim()
    write_json(Path(g[3])/'result.json',{'ok':False,'error':'judge timeout'});scheduler.finish(g[0],g[1],g[2])
    failed=c.get('/api/evaluations/'+bid).json()
    assert failed['valid']==0 and failed['pass_rate'] is None
    assert c.post('/api/executions/'+job[1]+'/retry-grading').status_code==200
    g2=scheduler.claim();spec=json.loads((Path(g2[3])/'spec.json').read_text(encoding='utf-8'))
    assert spec['kind']=='grading' and spec['source_folder']==job[3]
    write_json(Path(g2[3])/'result.json',{'ok':True,'task_score':.15,'passed':False})
    scheduler.finish(*g2[:3])
    graded=c.get('/api/evaluations/'+bid).json()
    assert graded['valid']==1 and graded['pass_rate']==0 and graded['status']=='completed'
    with db.transaction() as s:
        assert sorted(s.scalars(select(db.Attempt.kind)))==['execution','grading','grading']

def test_cleanup_failure_quarantines(setup,monkeypatch):
    c,ids,_=setup;make_batch(c,ids,trials=1);scheduler=Scheduler();job=scheduler.claim()
    def broken(a):raise RuntimeError('resource still alive')
    monkeypatch.setattr('eval_platform.scheduler.cleanup',broken)
    scheduler.finish(job[0],job[1],job[2])
    with db.transaction() as s:assert s.get(db.Slot,job[0]).state=='quarantined'

def test_trace_pagination_and_traversal(setup):
    c,ids,_=setup;make_batch(c,ids,trials=1);job=Scheduler().claim();folder=Path(job[3]);(folder/'traces').mkdir()
    (folder/'traces'/'trace.jsonl').write_text('{"n":1}\n{"n":2}\n{"partial":',encoding='utf-8')
    first=c.get('/api/attempts/'+job[1]+'/trace?limit=1').json();assert len(first['events'])==1
    second=c.get('/api/attempts/'+job[1]+'/trace?cursor='+str(first['cursor'])).json();assert len(second['events'])==1
    assert c.get('/api/attempts/'+job[1]+'/download',params={'path':'../../../../db.sqlite'}).status_code==404
    (folder/'evil.html').write_text('<script>alert(1)</script>')
    r=c.get('/api/attempts/'+job[1]+'/download',params={'path':'evil.html'})
    assert r.status_code==200 and r.headers['content-disposition'].startswith('attachment')

def test_content_snapshot_immutable(setup):
    _,_,root=setup;p=root/'source.txt';p.write_text('first')
    digest,folder=snapshot_files({'file.txt':p});p.write_text('changed')
    verify_bundle(folder);assert (folder/'file.txt').read_text(encoding='utf-8')=='first'
    (folder/'file.txt').write_text('tampered')
    with pytest.raises(ValueError):verify_bundle(folder)

def test_comparison_rejects_different_protocol_inputs(setup):
    c,ids,_=setup;a=make_batch(c,ids,trials=1).json()['id'];b=make_batch(c,ids,key='second-key-0002',trials=3).json()['id']
    assert c.post('/api/comparisons',json={'batch_ids':[a,b]}).status_code==409

def test_secret_plaintext_rejected(setup):
    c,_,_=setup
    assert c.post('/api/model-configs',json={'name':'bad','config':{'model':{'api_key':'plaintext-secret'}}}).status_code==422

def test_file_absence_and_score_boundary():
    from agent_eval.graders.multimodal_common import MultimodalGraderMixin
    from agent_eval.models.scoring import is_pass
    assert not MultimodalGraderMixin.check_file_exists({'other':{}},'/missing')
    assert is_pass(.75) and not is_pass(.7499)

def test_missing_credentials_rejected_before_queue(setup,monkeypatch):
    c,ids,_=setup;monkeypatch.delenv('TEST_KEY')
    assert make_batch(c,ids).status_code==422
    assert c.get('/api/evaluations').json()==[]

def test_usage_counts_failed_and_unknown_requests(tmp_path):
    from types import SimpleNamespace
    from eval_platform.metrics import usage_summary
    events=[{'type':'llm_request_start','request_id':'1','role':'agent'},
            {'type':'llm_request','request_id':'1','role':'agent','status':'error','input_tokens':10,'output_tokens':2},
            {'type':'llm_request_start','request_id':'2','role':'agent','attempt':2}]
    (tmp_path/'telemetry.jsonl').write_text('\n'.join(json.dumps(e) for e in events),encoding='utf-8')
    out=usage_summary([SimpleNamespace(folder=tmp_path)])
    assert out['known_tokens']==12 and out['unknown_usage']==1
    assert out['roles']['agent']['errors']==2 and out['roles']['agent']['retries']==1

