"""Synthetic and isolated. Every model request in these tests goes to loopback."""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest
from sqlalchemy import select
from agent_eval.graders.sourcing import exhaustive
from agent_eval.harness.allocation import propose
from eval_platform import db
from eval_platform.experiments.generation import make_cases, VERSION
from eval_platform.experiments.intervals import intervals
from eval_platform.experiments.plan import digest
from eval_platform.scheduler import Scheduler
from test_platform import setup
from test_reviews import other_client

RECIPE=dict(seed=314,development=2,holdout=2,difficulty='mixed')


def generate(c):
    url='/api/generations'
    preview=c.post(url+'/preview',json=RECIPE)
    assert preview.is_success,preview.text
    headers={'Preview-Hash':preview.json()['fingerprint']}
    assert c.post(url,json={**RECIPE,'seed':42},headers=headers).status_code==409
    result=c.post(url,json=RECIPE,headers=headers)
    assert result.is_success,result.text
    return result.json(),headers


def params(ids,g):
    return dict(name='密封集测试',mode='ablation',variants=['base','todo'],trials=1,timeout=150,
                max_turns=8,model_ids=[ids['model_id']],task_set_id=g['holdout'])


def submit(c,p):
    preview=c.post('/api/experiments/preview',json=p)
    assert preview.is_success,preview.text
    assert preview.json()['count']==4
    h={'Preview-Hash':preview.json()['fingerprint'],'Idempotency-Key':db.uid()}
    request=c.post('/api/experiments',json=p,headers=h)
    assert request.status_code==201,request.text
    return request.json(),h


def test_generation_consistent_variants():
    rows=make_cases(123,6,'mixed')
    assert rows==make_cases(123,6,'mixed')
    assert len({r['board']['order'] for r in rows+make_cases(456,6,'mixed')})==12
    assert {x['difficulty'] for x in rows}=={'standard','hard'}
    for row in rows:
        b=row['board']
        assert b['order']==row['task']['task_id']
        assert row['task']['services'][0]['env']['OFFER_FIXTURES']==f"tasks/{b['order']}/offers.json"
        assert len(exhaustive(b))==row['feasible']>=2
        assert min(exhaustive(b).values())==propose(b)['total']


def test_cluster_interval_coverage_pairing_and_bounds():
    a={f'{i}:{j}':dict(passed=bool(i),score=float(bool(i)),tokens=15,cost=None) for i in range(6) for j in range(3)}
    b={k:dict(v,passed=True,score=1,tokens=25) for k,v in a.items()}
    ci=intervals(a,3,b)
    assert ci['complete']==6 and ci['metrics']['passed']['point']==pytest.approx(1/6)
    assert ci['metrics']['cost']['method']=='missing' and ci['metrics']['tokens']['method']=='constant'
    assert ci['metrics']['passed']['low']==0 and ci['metrics']['passed']['high']>0
    assert ci==intervals(dict(reversed(list(a.items()))),3,b)
    single=lambda d:{k:v for k,v in d.items() if k.endswith(':0')}
    assert intervals(single(a),1,single(b))['metrics']==ci['metrics']
    full=intervals(b,3)['metrics']['passed']
    assert full['method']=='hoeffding' and full['low']<1==full['high']
    assert intervals(a,3,a)['metrics']['passed']['point']==0
    b.pop('0:2')
    b['1:0']['passed']=None
    assert intervals(a,3,b)['complete']==4
    assert intervals({'x:0':a['0:0']},1)['metrics']['passed']['low'] is None


def test_private_split_and_one_use(setup):
    c,ids,_=setup
    g,h=generate(c)
    assert c.post('/api/generations',json=RECIPE,headers=h).json()==g
    assert c.post('/api/generations/preview',json={**RECIPE,'holdout':1000}).status_code==422
    p=params(ids,g)
    with db.transaction() as s:
        record=s.get(db.Generation,g['id'])
        hidden=s.get(db.TaskSet,g['holdout'])
        dev=s.get(db.TaskSet,g['development'])
        assert set(hidden.task_ids).isdisjoint(dev.task_ids)
        rebuilt=make_cases(record.private_seed,2,'mixed')
        assert digest([record.config['engine'],rebuilt])==g['commitment']
        task=s.get(db.Task,hidden.task_ids[0])
        assert task.task_key==rebuilt[0]['board']['order']
        assert json.loads((Path(task.bundle)/'tasks'/task.task_key/'offers.json').read_text())==rebuilt[0]['board']
    private=[record.private_seed,task.id,task.task_key,task.name,task.digest]
    def clean(response):
        assert response.is_success,response.text
        assert not any(v in response.text for v in private)
    for route in ('/api/tasks','/api/task-sets','/api/generations'):
        clean(c.get(route))
    assert c.get('/api/task-templates/'+task.id).status_code==404
    assert c.post('/api/task-sets',json=dict(name='leak',task_ids=[task.id])).status_code==422
    assert c.post('/api/task-set-versions/'+hidden.id+'/publish').status_code==404
    assert c.post('/api/evaluations',json=dict(name='test',model_id=ids['model_id'],task_set_id=hidden.id),
                  headers={'Idempotency-Key':db.uid()}).status_code==422
    with other_client() as other:
        assert other.get('/api/generations').status_code==403
        assert other.post('/api/experiments/preview',json=p).status_code==422
        assert other.post('/api/experiments/preview',json={**p,'task_set_id':dev.id}).is_success
    for factor in ['allocation','allocation_2x2']:
        clean(c.post('/api/experiments/preview',json={**p,'mode':'optimization','factor':factor}))
    exp,headers=submit(c,p)
    assert c.post('/api/experiments',json=p,headers=headers).json()==exp
    assert c.post('/api/experiments',json=p,headers={**headers,'Idempotency-Key':db.uid()}).status_code==409
    assert c.post('/api/experiments/preview',json=p).status_code==409
    assert c.get('/api/generations').json()[0]['experiment']==exp['id']
    path='/api/experiments/'+exp['id']
    a,b=exp['batch_ids']
    pending=c.get(path).json()
    assert not pending['holdout']['ready']
    assert pending['cells'][0]['intervals'] is None
    assert c.get(path+'/report?baseline='+a+'&candidate='+b).status_code==409
    assert c.get('/api/experiments').json()[0]['sealed'] is True
    with db.transaction() as s:
        for r in s.scalars(select(db.Run)):
            r.status='completed'
            r.result=dict(passed=False,task_score=0,business=dict(kind='sourcing',order=task.task_key,
                                                                actual=None,optimal=False,duplicate=0))
        attempt=db.Attempt(run_id=r.id,kind='execution',folder='invalid',number=1)
        s.add(attempt)
        s.flush()
        r.execution_id=attempt.id
    for route in ('/api/evaluations',path,path+'/report?baseline='+a+'&candidate='+b+'&download=true'):
        clean(c.get(route))
    assert c.get(path).json()['holdout']['ready']
    assert 'runs' not in c.get(path).json()['cells'][0]
    assert c.get(path+'/report?baseline='+a+'&candidate='+b).json()['entries']==[]
    assert c.get('/api/reviews/'+exp['id']).status_code==403
    for route in ('/api/evaluations/'+a,'/api/runs/'+r.id,
                  *('/api/attempts/'+attempt.id+'/'+tail for tail in ['timeline','artifacts','trace','download?path=result.json'])):
        assert c.get(route).status_code==404
    assert c.post('/api/comparisons',json=dict(batch_ids=[a,b])).status_code==404


class LocalAgent(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def do_POST(self):
        request=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        replies=[json.loads(m['content']) for m in request['messages'] if m['role']=='tool']
        i=len(replies)
        if i < 4:
            name=['list_offers','quote_plan','submit_plan','get_purchase'][i]
            args={'lines':propose(replies[0])['lines']} if i in (1,2) else {}
            delta={'tool_calls':[dict(index=0,id=f'call_{i}',type='function',
                                      function=dict(name=name,arguments=json.dumps(args)))]}
        else:
            purchase=replies[-1]['purchase']
            delta={'content':str(purchase['total'])+' '+purchase['receipt']}
        base=dict(id='offline',object='chat.completion.chunk',created=1,model='fake')
        chunks=[dict(base,choices=[dict(index=0,delta=delta,finish_reason=None)]),
                dict(base,usage=dict(prompt_tokens=90,completion_tokens=10,total_tokens=100),
                     choices=[dict(index=0,delta={},finish_reason='stop' if i==4 else 'tool_calls')])]
        raw=(''.join('data: '+json.dumps(chunk)+'\n\n' for chunk in chunks)+'data: [DONE]\n\n').encode()
        self.send_response(200)
        self.send_header('Content-Type','text/event-stream')
        self.send_header('Content-Length',str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


def test_offline_generated_workers(setup,monkeypatch):
    # Short artifact root for Windows CreateProcess working-directory limits.
    base=db.ROOT/'.local-tmp'
    base.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix='m4-',dir=base) as temp:
        monkeypatch.setattr(db,'DATA',Path(temp))
        run_workers(setup,monkeypatch)


def run_workers(setup,monkeypatch):
    c,ids,_=setup
    monkeypatch.setenv('NO_PROXY','localhost,127.0.0.1')
    server=ThreadingHTTPServer(('127.0.0.1',0),LocalAgent)
    threading.Thread(target=server.serve_forever,daemon=True).start()
    scheduler=Scheduler()
    try:
        with db.transaction() as s:
            m=s.get(db.Model,ids['model_id'])
            cfg=dict(base_url=f'http://127.0.0.1:{server.server_port}/v1',api_key='${TEST_KEY}',model_id='fake')
            m.config=dict(model=cfg,judge=dict(cfg,enabled=True),prompt=dict(enabled=False))
        g,_=generate(c)
        exp,_=submit(c,params(ids,g))
        start=time.monotonic()
        while True:
            scheduler.tick()
            if not scheduler.active:
                break
            assert time.monotonic()-start<360
            time.sleep(.25)
        with db.transaction() as s:
            failures=[a.error for a in s.scalars(select(db.Attempt)) if a.error]
            assert not failures,failures
            assert all(r.result['business']['optimal'] for r in s.scalars(select(db.Run)))
        a,b=exp['batch_ids']
        report=c.get('/api/experiments/'+exp['id']+'/report',params=dict(baseline=a,candidate=b)).json()
        assert report['paired']==2 and report['entries']==[]
        assert report['baseline']['pass_rate']==report['candidate']['pass_rate']==1
        assert report['intervals']['complete']==2
    finally:
        for sid,(_,aid,token,*_) in list(scheduler.active.items()):
            scheduler.finish(sid,aid,token,cancelled=True)
        server.shutdown()
        server.server_close()

