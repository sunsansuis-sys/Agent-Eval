"""Run from the project root. Synthetic UI fixtures only, no worker or model calls."""
from pathlib import Path
import sys,os,threading,json,time,subprocess,tempfile
sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from eval_platform.api import app
from eval_platform import db
from eval_platform.experiments import plan
# No execution worker here. Real image resolution is covered in test_coding.
plan.preflight = lambda tasks: 'sha256:'+'a'*64
examples=json.loads((db.ROOT/'docs/M6-capabilities.json').read_bytes())['suites']
ctx=json.loads((db.ROOT/'docs/M7-context.json').read_bytes())['examples']
from eval_platform.security import password_hash
from sqlalchemy import select
import uvicorn
from fastapi import Request
from starlette.concurrency import run_in_threadpool

def fill():
    with db.transaction() as s:
        for b in s.scalars(select(db.Batch)):
            k=b.snapshot['harness']['id']=='native'
            for i,r in enumerate(s.scalars(select(db.Run).where(db.Run.batch_id==b.id))):
                if r.status!='queued': continue
                path=db.DATA/r.id
                path.mkdir(exist_ok=True)
                (path/'traces').mkdir(exist_ok=True)
                a=db.Attempt(run_id=r.id,kind='execution',number=1,folder=str(path),status='succeeded')
                s.add(a)
                s.flush()
                r.execution_id=a.id
                score=0.60 if (i%5==0 if k else i%3==0) else 0.92
                r.result=dict(passed=score>=.75,task_score=score)
                profile=b.snapshot["harness"]
                kind=profile.get("probe")
                if kind=="context":
                    example=ctx[profile["policy"]]
                    ok=example["success"]
                    r.result=dict(passed=ok,task_score=float(ok),business=example)
                if kind in examples:
                    index=int(s.get(db.Task,r.task_id).task_key.rsplit("-",1)[1])-1
                    example=examples[kind][profile["policy"]][index]
                    passed=example["passed"]
                    r.result=dict(passed=passed,task_score=float(passed),business=dict(
                        example,kind=kind,policy=profile["policy"],success=passed,invalid=0))
                if b.snapshot['harness'].get('probe')=='coding':
                    ok=bool(b.snapshot['harness']['enabled'])
                    r.result=dict(passed=ok,task_score=float(ok),business=dict(
                        kind='coding',submitted=True,success=ok,invalid=0,blocked=[],checked=True,
                        revision=1,outside=[],added=1,removed=1,changed=['app/logic.py'],
                        metrics=dict(public=1.,hidden=float(ok),regression=1.,submitted=1.,verified=1.,
                                     scoped=1.,test_runs=1,changed_lines=2),
                        tests=[dict(turn=3,revision=1,passed=2,total=2)],
                        results=dict(public=dict(passed=2,total=2),regression=dict(passed=2,total=2),
                                     hidden=dict(passed=2*int(ok),total=2,error=None if ok else 'wrong_answer')),
                        diff='--- a/app/logic.py\n+++ b/app/logic.py\n@@ -4 +4 @@\n-        stock[sku] = n\n+        stock[sku] = stock.get(sku, 0) + '+('n' if ok else 'abs(n)'),
                        findings=[] if ok else [dict(code='hidden',turn=1,description='隐藏用例未通过')],
                        failures=[] if ok else ['隐藏用例未通过']))
                if b.snapshot['harness'].get('probe')=='team':
                    r.result['business']=dict(kind='team',success=score>=.75,invalid=0,
                        metrics=dict(handoff=1.,rejected=1,approved=score>=.75,unsafe=False),
                        failures=[] if score>=.75 else ['未批准最优可行方案'])
                    if not b.snapshot.get('fork'):
                        from eval_platform.checkpoints import manifest,checksum
                        record=dict(version=1,attempt=a.id,task=s.get(db.Task,r.task_id).task_key,
                                    points=[dict(turn=n,context='c'*64,state={},environment=checksum({}),
                                                 role='agent',tools=checksum([]),reply={}) for n in (1,2,3)])
                        manifest(path).parent.mkdir(exist_ok=True)
                        manifest(path).write_text(json.dumps(record),encoding='utf8')
                        r.result=dict(r.result,checkpoint=checksum(record))
                r.status='completed'
                a.finished=db.now()
                import datetime
                a.started=(datetime.datetime.now(datetime.timezone.utc)-datetime.timedelta(seconds=13+i%5)).isoformat()
                (path/'telemetry.jsonl').write_text(json.dumps(dict(timestamp=time.time(),type='llm_request',request_id='smoke',role='agent',input_tokens=1123+i*113,output_tokens=234,status='success',duration_s=2))+'\n')
                rows=[dict(type='trace_start'),dict(type='message',message=dict(role='assistant',content=[dict(type='tool_use',id='1',name='lookup')])),dict(type='tool_dispatch',tool_use_id='1',tool_name='lookup',request_body={'test':1},response_status=200,response_body={'ok':True},latency_ms=21),dict(type='trace_end',total_turns=1,wall_time_s=0.32,termination_reason='completed')]
                if b.snapshot.get('reservation_suite'):
                    rows[2].update(response_status=422,response_body={'error':'invalid parameters'})
                (path/'traces'/'sample.jsonl').write_text(''.join(json.dumps(dict(d,timestamp=db.now()))+'\n' for d in rows))
@app.middleware('http')
async def fake(request:Request,call_next):
    r=await call_next(request)
    if (request.url.path=='/api/experiments' or request.url.path.endswith('/forks')) and request.method=='POST' and r.status_code==201: await run_in_threadpool(fill)
    return r

Path('.local-tmp').mkdir(exist_ok=True)
with tempfile.TemporaryDirectory(dir='.local-tmp') as tmp:
    db.DATA=Path(tmp).resolve()
    db.configure('sqlite:///'+str(db.DATA/'offline.sqlite'))
    db.initialize()
    os.environ['EVAL_SMOKE_KEY']='offline-only'
    with db.transaction() as s:
        s.add(db.User(name='testadmin',role='admin',password=password_hash('temporary-local-test')))
        for name in ('Mock A','Mock B'):
            cfg=dict(base_url='http://127.0.0.1:1/v1',api_key='${EVAL_SMOKE_KEY}')
            s.add(db.Model(name=name,config=dict(model=dict(cfg,model_id=name),judge=dict(cfg,model_id='judge'))))
    server=uvicorn.Server(uvicorn.Config(app,host='127.0.0.1',port=18774,log_level='error'))
    thread=threading.Thread(target=server.run,daemon=True)
    thread.start()
    try:
        for i in range(120):
            if server.started:break
            time.sleep(.1)
        assert server.started
        subprocess.run(['node','platform/tests/harness_preview.cjs'],check=True,timeout=480)
    finally:
        server.should_exit=True
        thread.join(10)
        db._engine.dispose()

