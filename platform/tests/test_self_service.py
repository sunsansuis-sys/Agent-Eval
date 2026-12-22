from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient
from sqlalchemy import select
from agent_eval.models.task import TaskDefinition
from agent_eval.models.scoring import compute_task_score
from agent_eval.graders.registry import get_grader
from eval_platform import db
from eval_platform.api import app
from eval_platform.catalog import verify_bundle
from test_platform import setup


def test_builtin_selection_for_regular_account(setup):
    _, ids, _ = setup
    with TestClient(app) as c:
        response = c.post('/api/auth/login', json=dict(name='other',password='test-password-123'))
        c.headers['X-CSRF-Token'] = response.json()['csrf']
        assert c.post('/api/experiments/probes/horizon').status_code == 403
        assert c.post('/api/experiments/builtins/unknown').status_code == 404
        assert c.post('/api/task-sets',json={}).status_code == 403
        for kind, n, selected in [('horizon',3,[1,3]),('context',84,[31,84])]:
            path = '/api/experiments/builtins/'+kind
            sid = c.post(path).json()['id']
            assert c.post(path).json()['id'] == sid
            pool = [s for s in c.get('/api/task-sets').json() if s['status']==kind]
            assert len(pool)==1 and pool[0]['case_ids']==list(range(1,n+1))
            field = 'context_cases' if kind=='context' else 'probe_cases'
            body=dict(name='subset',mode='optimization',factor=kind,task_set_id=sid,
                      trials=1,model_ids=[ids['model_id']],max_turns=110)
            if kind=='context':
                body['policies']=['full','structured']
            for bad in ([],[1,1],[n+1]):
                assert c.post('/api/experiments/preview',json={**body,field:bad}).status_code==422
            assert c.post('/api/experiments/preview',json={**body,'task_set_id':ids['task_set_id']}).status_code==422
            body[field]=selected
            pre=c.post('/api/experiments/preview',json=body)
            assert pre.status_code==200,pre.text
            assert pre.json()['count']==4
            resp=c.post('/api/experiments',json=body,headers={'Idempotency-Key':'self-service-'+kind,
                                                             'Preview-Hash':pre.json()['fingerprint']})
            assert resp.status_code==201,resp.text
            with db.transaction() as s:
                exp=s.get(db.Experiment,resp.json()['id'])
                for bid in exp.batch_ids:
                    assert s.get(db.Batch,bid).snapshot['task_ids']==[pool[0]['task_ids'][i-1] for i in selected]
                assert len(s.get(db.TaskSet,sid).task_ids)==n


def test_blank_text_publication_and_grade(setup):
    c, ids, _ = setup
    data=dict(task_key='WEB_shipping',name='物流时效',scene='供应链',ability='时效判断',difficulty='hard',
              prompt='哪条路线更快？A 3天，B 4天。',judge_rubric='答对为 1，否则 0',reference_solution='路线 A')
    assert c.post('/api/task-drafts',json=dict(data,services=[{}])).status_code==422
    assert c.post('/api/task-drafts',json=dict(data,template_id='missing')).status_code==422
    draft=c.post('/api/task-drafts',json=data).json()
    publish=c.post('/api/task-drafts/'+draft['id']+'/publish',json=dict(revision=1,grader_reviewed=True))
    assert publish.status_code==200,publish.text
    tid=publish.json()['id']
    row=c.get('/api/tasks?q=WEB_shipping').json()[0]
    assert row['scene']=='供应链' and row['difficulty']=='困难' and row['abilities']==['时效判断']
    assert 'reference_solution' not in row
    with db.transaction() as s:
        t=s.get(db.Task,tid)
        verify_bundle(t.bundle)
        tasks=Path(t.bundle)/'tasks'
        definition=TaskDefinition.from_yaml(tasks/t.task_key/'task.yaml')
        assert not definition.tools and not definition.services
        grader=get_grader(t.task_key,tasks_dir=tasks)
        def evaluate(**kwargs):
            assert '路线 A' in kwargs['rubric'] and kwargs['conversation']=='A'
            return SimpleNamespace(score=.75)
        messages=[SimpleNamespace(message=SimpleNamespace(role='assistant',text='A'))]
        judge=SimpleNamespace(evaluate=evaluate)
        assert compute_task_score(grader.grade(messages,[],definition,judge=judge))==.8
        assert compute_task_score(grader.grade([],[],definition,judge=judge))==0
    sid=c.post('/api/task-sets',json={'name':'文本集','task_ids':[tid]}).json()['id']
    assert c.post('/api/task-set-versions/'+sid+'/publish').status_code==200
    pre=c.post('/api/experiments/preview',json=dict(mode='ablation',name='blank',model_ids=[ids['model_id']],
                                                 task_set_id=sid,trials=1))
    assert pre.status_code==200,pre.text
    assert pre.json()['count']==4


def test_text_worker_reference_only_sent_to_judge(setup, monkeypatch):
    import json
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from test_forks import drain

    client, ids, _ = setup
    seen = []

    class LocalText(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            req=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            seen.append((req['model'], 'REFERENCE_ONLY' in json.dumps(req['messages'])))
            base=dict(id='local', created=1, model=req['model'])
            usage=dict(prompt_tokens=32, completion_tokens=10, total_tokens=42)
            if req.get('stream'):
                chunks=[dict(base,object='chat.completion.chunk',choices=[dict(index=0,delta=dict(content='A'))]),
                        dict(base,object='chat.completion.chunk',usage=usage,
                             choices=[dict(index=0,delta={},finish_reason='stop')])]
                raw=(''.join('data: '+json.dumps(c)+'\n\n' for c in chunks)+'data: [DONE]\n\n').encode()
                mime='text/event-stream'
            else:
                answer=json.dumps(dict(score=1.,reasoning='correct'))
                raw=json.dumps(dict(base,object='chat.completion', usage=usage,choices=[
                    dict(index=0,message=dict(role='assistant',content=answer),finish_reason='stop')])).encode()
                mime='application/json'
            self.send_response(200)
            self.send_header('Content-Type', mime)
            self.send_header('Content-Length', str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    monkeypatch.setenv('NO_PROXY','localhost,127.0.0.1')
    with ThreadingHTTPServer(('127.0.0.1',0),LocalText) as server:
        with db.transaction() as s:
            cfg=dict(base_url=f"http://127.0.0.1:{server.server_port}/v1",api_key="${TEST_KEY}")
            s.get(db.Model,ids['model_id']).config=dict(model=dict(cfg,model_id='fake'),
                judge=dict(cfg,model_id='judge',enabled=True),prompt=dict(enabled=False))
        draft=client.post('/api/task-drafts',json=dict(task_key='WEB_custom',name='Demo',prompt='Choose A or B',
                          judge_rubric='A is correct',reference_solution='REFERENCE_ONLY')).json()
        tid=client.post('/api/task-drafts/'+draft['id']+'/publish',
                        json=dict(revision=1,grader_reviewed=True)).json()['id']
        sid=client.post('/api/task-sets',json=dict(name='demo',task_ids=[tid])).json()['id']
        assert client.post('/api/task-set-versions/'+sid+'/publish').is_success
        batch=client.post('/api/evaluations',json=dict(name='test',model_id=ids['model_id'],task_set_id=sid,trials=1),
                          headers={'Idempotency-Key':'offline-text'})
        assert batch.is_success, batch.text
        threading.Thread(target=server.serve_forever,daemon=True).start()
        try:
            drain()
        finally:
            server.shutdown()
        assert seen==[('fake',False),('judge',True)]
        with db.transaction() as s:
            assert s.scalar(select(db.Run)).result['passed']
