"""Offline acceptance run using disposable SQLite, real workers, Mock services and a loopback model."""
import json
import os
import sys
import threading
import time
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from tempfile import TemporaryDirectory

sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from fastapi.testclient import TestClient
from eval_platform import db
from eval_platform.api import app
from eval_platform.security import password_hash
from eval_platform.scheduler import Scheduler


class LocalModel(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def do_POST(self):
        body=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        base=dict(id='mock',created=1,model='offline')
        usage=dict(prompt_tokens=50,completion_tokens=12,total_tokens=62)
        if body.get('stream'):
            names=[x['function']['name'] for x in body.get('tools',[])]
            actions=[(name,{}) for name in names if 'list' in name][:3]
            if {'contacts_search','crm_list_customers','gmail_list_messages','finance_list_transactions'} <= set(names):
                actions=[('contacts_search',{}),('contacts_search',{'query':'陈萍'}),*actions]
            used=sum(m['role']=='tool' for m in body['messages'])
            delta={'content':'本地连通性测试。'}
            stop='stop'
            if used<len(actions):
                stop='tool_calls'
                delta={'tool_calls':[dict(index=0,id=f'c{used}',type='function',
                    function=dict(name=actions[used][0],arguments=json.dumps(actions[used][1])))]}
            obj=dict(base,object='chat.completion.chunk')
            chunks=[dict(obj,choices=[dict(index=0,delta=delta,finish_reason=None)]),
                    dict(obj,usage=usage,choices=[dict(index=0,delta={},finish_reason=stop)])]
            payload=''.join('data: '+json.dumps(c)+'\n\n' for c in chunks)+'data: [DONE]\n\n'
            mime='text/event-stream'
        else:
            msg=dict(role='assistant',content=json.dumps(dict(score=.8,reasoning='Simulated judge for integration only')))
            payload=json.dumps(dict(base,usage=usage,object='chat.completion',choices=[
                dict(index=0,message=msg,finish_reason='stop')]))
            mime='application/json'
        data=payload.encode()
        self.send_response(200)
        self.send_header('Content-Type',mime)
        self.send_header('Content-Length',str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def run(root,endpoint):
    os.environ.update(EVAL_SLOTS='2',EVAL_SMOKE_KEY='offline-only',NO_PROXY='localhost,127.0.0.1',no_proxy='localhost,127.0.0.1')
    db.DATA=root
    db.configure('sqlite:///'+str(root/'isolated.sqlite'))
    db.initialize()
    with db.transaction() as s:
        s.add(db.User(name='tester',role='admin',password=password_hash('integration-only')))
        keys=[]
        for name in ('Mock A','Mock B'):
            cfg=dict(base_url=endpoint,api_key='${EVAL_SMOKE_KEY}')
            model=db.Model(name=name,config=dict(model=dict(cfg,model_id=name),
                judge=dict(cfg,model_id='mock-judge',enabled=True),prompt=dict(enabled=False)))
            s.add(model)
            s.flush()
            keys.append(model.id)
    c=TestClient(app)
    login=c.post('/api/auth/login',json=dict(name='tester',password='integration-only'))
    c.headers['X-CSRF-Token']=login.json()['csrf']
    demo=c.post('/api/experiments/demo')
    assert demo.is_success,demo.text
    body=dict(name='集成验证 · 模拟模型',mode='harness',model_ids=keys[:1],task_set_id=demo.json()['id'],
              trials=1,timeout=150,max_turns=6)
    url='/api/experiments'
    def submit(body):
        pre=c.post(url+'/preview',json=body)
        assert pre.is_success,pre.text
        exp=c.post(url,headers={'Preview-Hash':pre.json()['fingerprint'],'Idempotency-Key':db.uid()},json=body)
        assert exp.is_success,exp.text
        return exp.json()
    exp=submit(body)
    scheduler=Scheduler()
    last=set()
    try:
        deadline=time.monotonic()+600
        while True:
            scheduler.tick()
            current={a[1] for a in scheduler.active.values()}
            if current!=last:
                print('Active attempts',sorted(k[:7] for k in current),flush=True)
                last=current
            if not scheduler.active:
                break
            if time.monotonic()>deadline:
                raise TimeoutError
            time.sleep(.4)
    finally:
        for sid,(_,aid,token,*_) in list(scheduler.active.items()):
            scheduler.finish(sid,aid,token,cancelled=True)
    result=c.get(url+'/'+exp['id']).json()
    for cell in result['cells']:
        corrected=False
        print(cell['harness']['label'],cell['valid'],cell['errors'],cell['usage']['known_tokens'])
        for r in cell['runs'].values():
            if r['status']!='completed':
                print(r['name'],c.get('/api/runs/'+r['id']).json()['attempts'])
            else:
                view=c.get('/api/attempts/'+r['attempt']+'/timeline').json()
                assert view['turns']>0 and view['nodes']
                if '客户投诉多源调查' in r['name']:
                    responses=[json.loads(n['detail']) for n in view['nodes'] if n['name']=='contacts_search']
                    assert [v['status'] for v in responses]==[422,200], responses
                    assert 'CT-601' in str(responses[1]['response'])
                    corrected=True
        assert corrected
    assert all(cell['valid']==6 for cell in result['cells'])
    c.close()


if __name__=='__main__':
    (db.ROOT/'.local-tmp').mkdir(exist_ok=True)
    with TemporaryDirectory(dir=db.ROOT/'.local-tmp') as tmp,ThreadingHTTPServer(('127.0.0.1',0),LocalModel) as server:
        threading.Thread(target=server.serve_forever,daemon=True).start()
        try:
            run(Path(tmp),f'http://127.0.0.1:{server.server_port}/v1')
        finally:
            server.shutdown()
            db._engine.dispose()

