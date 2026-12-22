import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from eval_platform import db
from eval_platform.api import app
from eval_platform.scheduler import Scheduler
from eval_platform.external_runner import payload, observe, run, check
from eval_platform.worker import write_json
from test_platform import setup


@pytest.fixture
def external(setup):
    c, ids, tmp = setup
    with db.transaction() as s:
        task = s.get(db.Task, ids['task_id'])
        task.definition = dict(task.definition, prompt={'text':'query the order'})
    calls = []

    class Local(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            calls.append(json.loads(self.rfile.read(int(self.headers['Content-Length']))))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"answer":"refund done","tools":[{"name":"query","id":1}],"state":{"amount":299}}')

    server = ThreadingHTTPServer(('127.0.0.1',0),Local)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        agent = dict(name='test',adapter='http',url=f'http://127.0.0.1:{server.server_port}/',tools='tools',state='state')
        aid = c.post('/api/external/agents',json=agent).json()['id']
        yield c, ids, calls, aid, agent
    finally:
        server.shutdown()
        server.server_close()


def rule(kind, value, weight=100, veto=False):
    return dict(name=kind,kind=kind,value=value,weight=weight,veto=veto)


def bind(c, ids, aid, rules, expected='', shared=False):
    template = c.post('/api/external/rubrics',json=dict(name='demo',threshold=75,rules=rules))
    assert template.status_code == 200, template.text
    body = dict(task_ids=[ids['task_id']],rubric_id=template.json()['id'],expected=expected,shared=shared)
    assert c.put('/api/external/bindings',json=body).status_code == 200
    tasks = c.get('/api/external/sets/'+ids['task_set_id']).json()
    return dict(name='run',agent_id=aid,task_set_id=ids['task_set_id'],bindings={r['id']:r['token'] for r in tasks})


def enqueue(c, data, key='agent-key-001'):
    return c.post('/api/external/evaluations',json=data,headers={'Idempotency-Key':key})


def process():
    scheduler = Scheduler()
    for kind in ('execution','grading'):
        sid, aid, token, path, _ = scheduler.claim()
        folder = Path(path)
        spec = json.loads((folder/'spec.json').read_text(encoding='utf-8'))
        assert spec['kind'] == kind
        write_json(folder/'result.json',run(spec,folder))
        scheduler.finish(sid,aid,token)


def test_immutable_scoring_and_real_http(external):
    c, ids, calls, aid, agent = external
    data = bind(c,ids,aid,[rule('contains','{{expected}}',60),rule('state','{"amount":299}',20),
                           rule('tools','["query"]',10),rule('excludes','done',10,True)],'refund')
    bid = enqueue(c,data).json()['id']
    assert enqueue(c,data).json()['id'] == bid
    newer = bind(c,ids,aid,[rule('exact','other')])
    assert enqueue(c,data,'agent-key-002').status_code == 422
    process()
    assert calls == [{'input':'query the order'}]
    detail = c.get('/api/evaluations/'+bid).json()
    assert detail['valid'] == 1 and detail['pass_rate'] == 0 and detail['avg_score'] == .9
    assert detail['snapshot']['rubrics'][ids['task_id']]['version'] == 1
    assert detail['runs'][0]['result']['vetoed']
    other = enqueue(c,newer,'agent-key-003').json()['id']
    assert c.post('/api/comparisons',json={'batch_ids':[bid,other]}).status_code == 409


def test_manual_and_permissions(external):
    c, ids, calls, aid, agent = external
    data = bind(c,ids,aid,[rule('manual','verify')])
    bid = enqueue(c,data).json()['id']
    process()
    detail = c.get('/api/evaluations/'+bid).json()
    assert detail['status']=='waiting_review' and detail['valid']==0 and detail['avg_score'] is None
    url = '/api/external/review/'+detail['runs'][0]['id']
    decision = dict(verdicts=[True],reason='checked')
    with TestClient(app) as guest:
        guest.headers['X-CSRF-Token'] = guest.post('/api/auth/login',json={'name':'other','password':'test-password-123'}).json()['csrf']
        assert guest.post('/api/external/agents',json=agent).status_code == 403
        assert guest.post(url,json=decision).status_code == 404
        assert 'url' not in guest.get('/api/external').json()['agents'][0]
        assert enqueue(guest,data).status_code == 422
    assert c.post(url,json=decision).status_code == 200
    assert c.post(url,json=decision).status_code == 409
    assert c.get('/api/evaluations/'+bid).json()['pass_rate']==1
    assert len(calls)==1


def test_preflight(external):
    c, ids, calls, aid, agent = external
    assert c.post('/api/external/agents',json=dict(agent,key_env='DATABASE_PASSWORD')).status_code==422
    assert c.post('/api/external/agents',json=dict(agent,url='https://foo:bar@example.com')).status_code==422
    assert c.post('/api/external/rubrics',json=dict(name='test',threshold=80,rules=[rule('manual','x',80)])).status_code==422
    data = bind(c,ids,aid,[rule('state','{"amount":299}')])
    data['agent_id'] = c.post('/api/external/agents',json=dict(agent,state='')).json()['id']
    assert enqueue(c,data).status_code==422
    assert not calls
    with pytest.raises(ValueError):
        observe(dict(agent,output='answer'),{'answer':'ok'})
    assert check(rule('json','{"ok":true}'),{'answer':'{"ok":1}'},{})[0] is False


@pytest.mark.parametrize('adapter,path,result',[
    ('dify','answer',{'answer':'done'}),
    ('workflow','data.outputs.text',{'data':{'status':'succeeded','outputs':{'text':'done'}}}),
    ('coze','data.output',{'code':0,'data':'{"output":"done"}'}),
    ('langgraph','messages.-1.content',{'messages':[{'type':'ai','content':'done'}]}),
    ('openai','choices.0.message.content',{'choices':[{'message':{'content':'done'}}]}),
])
def test_protocols(adapter,path,result):
    agent=dict(adapter=adapter,target='app',input_key='query',output=path,tools='',state='')
    assert 'question' in json.dumps(payload(agent,'question','test'))
    assert observe(agent,result)=={'answer':'done'}


def test_direct_binding_default_and_personal_override(external):
    c, ids, calls, aid, agent = external
    base = bind(c,ids,aid,[rule('contains','refund')],shared=True)
    url = '/api/external/tasks/'+ids['task_id']
    with TestClient(app) as guest:
        guest.headers['X-CSRF-Token'] = guest.post('/api/auth/login',json={'name':'other','password':'test-password-123'}).json()['csrf']
        row = guest.get(url).json()[0]
        assert row['shared'] and row['token']==base['bindings'][row['id']]
        personal = bind(guest,ids,aid,[rule('contains','done')])
        assert not guest.get(url).json()[0]['shared']
        assert c.get(url).json()[0]['shared']
        assert enqueue(guest,personal).status_code == 201
        assert guest.put('/api/external/bindings',json={'task_ids':[row['id']],'rubric_id':'','shared':True}).status_code==403
        assert guest.put('/api/external/bindings',json={'task_ids':[row['id']],'rubric_id':''}).status_code==200
        assert guest.get(url).json()[0]['shared']


def test_judge_sees_only_prompt_and_answer(monkeypatch):
    from eval_platform import external_runner as runner
    def judge(url,body,key,*args):
        assert url=='https://example.org/v1/chat/completions'
        assert key=='TEST_KEY'
        assert json.loads(body['messages'][1]['content'])=={'prompt':'task','answer':'response'}
        return {'choices':[{'message':{'content':'{"passed":false,"reason":"wrong"}'}}]}
    monkeypatch.setattr(runner,'post',judge)
    spec=dict(id='test',prompt='task',config={'judge':dict(base_url='https://example.org/v1',model_id='judge',api_key='${TEST_KEY}')})
    assert check(rule('judge','check'),dict(answer='response',state={'private':1}),spec)==(False,'wrong')
