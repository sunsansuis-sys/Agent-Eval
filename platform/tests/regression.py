"""Fixed recovery suite. Runs offline by default. --live explicitly opts into paid calls."""
import argparse
import json
import os
from pathlib import Path
import secrets
import sys
import threading
import time
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from tempfile import mkdtemp
sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from fastapi.testclient import TestClient
from sqlalchemy import select
from eval_platform import db
from eval_platform.api import app
from eval_platform.scheduler import Scheduler
from eval_platform.security import password_hash, load_env


class FakeAgent(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def do_POST(self):
        raw=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        messages=raw["messages"]
        user=next(m['content'] for m in messages if m["role"]=="user")
        import re
        order=re.search(r"[ABC]\d{2}",user)[0]
        qty=int(re.search(r"(\d+) 件",user)[1])
        replies=[json.loads(m["content"]) for m in messages if m['role']=='tool']
        last=replies[-1] if replies else {}
        if last.get('records'):
            change={"content":f"{qty} 件，"+last['records'][0]['receipt']}
            reason='stop'
        else:
            name='reserve' if 'version' in last else 'check_order'
            args={'order':order}
            if name=='reserve':
                args.update(version=last['version'],units=qty)
            change={"tool_calls":[dict(index=0,id="call_"+str(len(replies)),type="function",
                                       function=dict(name=name,arguments=json.dumps(args)))]}
            reason='tool_calls'
        base=dict(id="offline",object="chat.completion.chunk",created=1,model="offline")
        usage=dict(prompt_tokens=90,completion_tokens=10,total_tokens=100)
        chunks=[dict(base,choices=[dict(index=0,delta=change,finish_reason=None)]),
                dict(base,usage=usage,choices=[dict(index=0,delta={},finish_reason=reason)])]
        data=(''.join('data: '+json.dumps(chunk)+'\n\n' for chunk in chunks)+'data: [DONE]\n\n').encode()
        self.send_response(200)
        self.send_header('Content-Type','text/event-stream')
        self.send_header('Content-Length',str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def connect(root):
    db.DATA=root
    db.configure('sqlite:///'+str(root/'runs.sqlite'))
    db.initialize()
    password=secrets.token_hex(16)
    with db.transaction() as s:
        user=s.scalar(select(db.User))
        if not user:
            user=db.User(role='admin',name='local')
            s.add(user)
        user.password=password_hash(password)
    c=TestClient(app)
    session=c.post('/api/auth/login',json=dict(name='local',password=password))
    c.headers['X-CSRF-Token']=session.json()['csrf']
    return c


def export(c,root,eid):
    path='/api/experiments/'+eid
    a,b=c.get(path).json()['batch_ids']
    response=c.get(path+'/report',params={'baseline':a,'candidate':b,'download':True})
    assert response.is_success,response.text
    report=response.json()
    (root/'comparison.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print('Gate',report['gate'],'paired',report['paired'],'mean delta',report['mean_delta'])
    return report


def run(root,endpoint,live,factor):
    os.environ.update(EVAL_SLOTS='2',NO_PROXY='localhost,127.0.0.1',no_proxy='localhost,127.0.0.1')
    if live:
        load_env()
        os.environ["EVAL_FIXED_REAL_SAMPLE"]="1"
    else:
        os.environ['FAKE_SAMPLE_KEY']='test-only'
    c=connect(root)
    cfg=dict(base_url=endpoint,api_key='${DEEPSEEK_API_KEY}' if live else '${FAKE_SAMPLE_KEY}',
             model_id='deepseek-flash' if live else 'fixture')
    with db.transaction() as s:
        m=db.Model(name=cfg['model_id'],config=dict(model=dict(cfg,temperature=0.0,
            extra_body={"thinking":{"type":"disabled"},"max_tokens":300}),
            judge=dict(cfg,enabled=True),prompt=dict(enabled=False)))
        s.add(m)
        s.flush()
        model=m.id
    path='/api/experiments'
    ts=c.post(path+'/regression')
    assert ts.is_success,ts.text
    params=dict(name=('DeepSeek Flash' if live else 'Offline')+' · '+factor,mode='optimization',factor=factor,
                task_set_id=ts.json()['id'],model_ids=[model],trials=2 if live else 1,concurrency=1,
                timeout=150,max_turns=6)
    pre=c.post(path+'/preview',json=params)
    assert pre.is_success,pre.text
    result=c.post(path,json=params,headers={'Preview-Hash':pre.json()['fingerprint'],'Idempotency-Key':db.uid()})
    assert result.is_success,result.text
    eid=result.json()['id']
    (root/'experiment.txt').write_text(eid)
    scheduler=Scheduler()
    deadline=time.monotonic()+950
    try:
        last=None
        while True:
            scheduler.tick()
            active=tuple(v[1] for v in scheduler.active.values())
            if active!=last:
                data=c.get(path+'/'+eid).json()
                print([(a['valid'],a['errors'],a['usage']['known_tokens']) for a in data['cells']],flush=True)
                if any(a['errors'] for a in data['cells']):
                    with db.transaction() as s:
                        print([(a.kind,a.error[:260]) for a in s.scalars(select(db.Attempt)) if a.error])
                    raise RuntimeError('Stopping on first infrastructure error')
                last=active
            if not active:
                break
            if time.monotonic()>deadline:
                raise TimeoutError
            time.sleep(.35)
    finally:
        for sid,(_,aid,token,*_) in list(scheduler.active.items()):
            scheduler.finish(sid,aid,token,cancelled=True)
    assert all(a['valid']==3*params['trials'] for a in data['cells'])
    print('Pass rates', [a['pass_rate'] for a in data['cells']])
    report=export(c,root,eid)
    if not live:
        assert all(a['pass_rate']==1 for a in data['cells'])
        assert report['gate']=='ok' and report['paired']==3
        assert all(report[k]['business']['recovery']==1 and report[k]['business']['duplicates']==0
                   for k in ('baseline','candidate'))
        if factor=='transport':
            for item in report['entries']:
                info=c.get('/api/attempts/'+item['candidate']['attempt']+'/timeline').json()
                assert [t['name'] for t in info['mcp']['tools']]==['check_order','reserve']
    c.close()


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--live',action='store_true')
    parser.add_argument('--export-existing',type=Path,help='Read a previous isolated sample without model calls')
    parser.add_argument('--factor',choices=['prompt','skill','transport'],default='prompt')
    args=parser.parse_args()
    base=db.ROOT/'.local-tmp'
    base.mkdir(exist_ok=True)
    if args.export_existing:
        root=args.export_existing.resolve()
        if root.parent!=base or not root.name.startswith(('live-','offline-')) or not (root/'experiment.txt').is_file():
            parser.error('Expected isolated sample folder under .local-tmp')
        db.DATA=root
        db.configure('sqlite:///'+str(root/'runs.sqlite'))
        from eval_platform.api import auth
        with db.transaction() as s:
            owner=s.scalar(select(db.User).where(db.User.name=='local'))
            identity=dict(id=owner.id,role=owner.role)
        app.dependency_overrides[auth]=lambda:identity
        with TestClient(app) as client:
            export(client,root,(root/'experiment.txt').read_text().strip())
        sys.exit(0)
    root=Path(mkdtemp(prefix='live-' if args.live else 'offline-',dir=base))
    print('Evidence:',root,flush=True)
    if args.live:
        run(root,"https://api.deepseek.com",True,args.factor)
    else:
        with ThreadingHTTPServer(('127.0.0.1',0),FakeAgent) as service:
            threading.Thread(target=service.serve_forever,daemon=True).start()
            try:
                run(root,f'http://127.0.0.1:{service.server_port}/v1',False,args.factor)
            finally:
                service.shutdown()

