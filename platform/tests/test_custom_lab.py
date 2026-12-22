import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from sqlalchemy import select

from eval_platform import db
from eval_platform.custom_lab import ContextCase, ToolCase
from eval_platform.custom_trial import Trial
from test_forks import drain
from test_platform import setup
from test_reviews import other_client


CTX = dict(name='预算修订',prompt='最终预算是多少？只写数字。',history='预算最初为 45 元。\n'+'项目已安排验收，确认交付日期。\n'*6,
           updates='最新要求：改成 30 元。',budget=18,reference='30',match='exact',required=['30'],forbidden=['45'])
TOOL = dict(name='仓库调拨',prompt='调拨到 A 仓。若未收到回执先核查。',initial={'仓库':'B'},expected={'仓库':'A'},
            tools=[dict(name='move',params=['target'],description='调拨仓库',effects={'仓库':'$target'},required=True)],
            fault='lost',max_writes=1,actions=[dict(action='inspect'),dict(action='move',target='A'),dict(action='inspect'),dict(action='finish')])


def release(c,kind,cases,shared=False):
    doc=dict(title='自编测试',kind=kind,cases=cases)
    preview=c.post('/api/lab-documents/preview',json=doc)
    assert preview.is_success,preview.text
    draft=c.post('/api/lab-documents',json=doc).json()
    sid=draft['id']
    payload=dict(revision=1,fingerprint=preview.json()['fingerprint'],shared=shared)
    url='/api/lab-documents/'+sid+'/publish'
    assert c.post(url,json=dict(payload,fingerprint='changed')).status_code==409
    response=c.post(url,json=payload)
    assert response.is_success,response.text
    assert c.post('/api/lab-documents',json=dict(**doc,**draft)).status_code==409
    return sid


def test_private_and_subset(setup):
    c,ids,_=setup
    sid=release(c,'custom_context',[CTX,dict(CTX,name='第二题')])
    plan=dict(name='自定义',mode='optimization',factor='custom_context',policies=['full','tail'],
              model_ids=[ids['model_id']],task_set_id=sid,trials=1,probe_cases=[2])
    other=other_client()
    assert sid not in [s['id'] for s in other.get('/api/task-sets').json()]
    assert other.get('/api/task-sets/'+sid).status_code==404
    assert other.post('/api/experiments/preview',json=plan).status_code==404
    assert c.post('/api/experiments/preview',json=plan).json()['count']==2
    for bad in [dict(factor='context'),dict(probe_cases=[3]),dict(policies=['full','verify'])]:
        assert c.post('/api/experiments/preview',json={**plan,**bad}).status_code==422
    common=release(c,'custom_context',[CTX],shared=True)
    assert other.post('/api/experiments/preview',json=dict(plan,task_set_id=common,probe_cases=[1])).is_success
    private=release(other,'custom_harness',[TOOL])
    assert other.post('/api/lab-documents/'+private+'/publish',json=dict(shared=True,revision=1,fingerprint='x')).status_code==403


def test_reject_unsafe_or_unsolvable(setup):
    c,_,_=setup
    for kind,case in [('custom_context', dict(CTX,required=['missing'])),
                      ('custom_harness',dict(TOOL,tools=[dict(TOOL['tools'][0],url='https://example.org')])),
                      ('custom_harness',dict(TOOL,actions=[dict(action='finish')])),
                      ('custom_harness',dict(TOOL,tools=[dict(TOOL['tools'][0],effects={'仓库':'$wrong'})]))]:
        assert c.post('/api/lab-documents/preview',json=dict(title='无效',kind=kind,cases=[case])).status_code==422
    for fault,status in [('lost',502),('timeout',504),('conflict',409)]:
        t=Trial('custom_harness',ToolCase(**dict(TOOL,fault=fault,conflict={'仓库':'C'})).model_dump(),'direct')
        assert t.step(TOOL['actions'][1])[0]==status
        t.step(TOOL['actions'][1])
        t.step(dict(action='finish'))
        assert t.facts()['success']==(fault!='lost')


def test_revision_and_minimum_turns(setup):
    c,ids,_=setup
    case=ContextCase(**CTX,revise=True).model_dump()
    t=Trial('custom_context',case,'full')
    assert '30' not in t.observe()[1]['history']
    t.step(dict(answer='45'))
    assert not t.done and t.observe()[1]['previous_answer']=='45'
    assert '30' in t.observe()[1]['history']
    t.step(dict(answer='30'))
    assert t.facts()['success']
    sid=release(c,'custom_context',[case])
    plan=dict(name='修订',mode='optimization',factor='custom_context',model_ids=[ids['model_id']],
              task_set_id=sid,trials=1,max_turns=1)
    assert c.post('/api/experiments/preview',json=plan).status_code==422
    plan['max_turns']=2
    assert c.post('/api/experiments/preview',json=plan).json()['count']==3


def test_custom_worker(setup,monkeypatch):
    c,ids,_=setup
    monkeypatch.setenv('NO_PROXY','127.0.0.1,localhost')
    seen=[]

    class Agent(BaseHTTPRequestHandler):
        def log_message(self,*args):
            pass

        def do_POST(self):
            messages=json.loads(self.rfile.read(int(self.headers['Content-Length'])))['messages']
            data=json.loads(messages[-1]['content'])
            seen.append(data)
            if 'tools' in data:
                answer=TOOL['actions'][len(data['history'])]
            else:
                answer={'answer':'30' if 'previous_answer' in data else '45'}
            base=dict(id='local',created=1,model='fake',object='chat.completion.chunk')
            chunks=[dict(base,choices=[dict(index=0,delta=dict(content=json.dumps(answer)),finish_reason=None)]),
                    dict(base,usage=dict(prompt_tokens=40,completion_tokens=6,total_tokens=46),
                         choices=[dict(index=0,delta={},finish_reason='stop')])]
            raw=(''.join('data: '+json.dumps(x)+'\n\n' for x in chunks)+'data: [DONE]\n\n').encode()
            self.send_response(200)
            self.send_header('Content-Type','text/event-stream')
            self.send_header('Content-Length',str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    with ThreadingHTTPServer(('127.0.0.1',0),Agent) as server:
        with db.transaction() as s:
            cfg=dict(base_url=f'http://127.0.0.1:{server.server_port}/v1',api_key='${TEST_KEY}',model_id='fake')
            s.get(db.Model,ids['model_id']).config=dict(model=cfg,judge=dict(enabled=False),prompt=dict(enabled=False))
        exps=[]
        for kind,case,policies in [('custom_context',dict(CTX,revise=True),['full','tail']),('custom_harness',TOOL,['direct','verify'])]:
            sid=release(c,kind,[case])
            plan=dict(name='离线联调',mode='optimization',factor=kind,task_set_id=sid,model_ids=[ids['model_id']],
                      policies=policies,trials=1,max_turns=8)
            preview=c.post('/api/experiments/preview',json=plan)
            assert preview.is_success,preview.text
            result=c.post('/api/experiments',json=plan,headers={'Preview-Hash':preview.json()['fingerprint'],'Idempotency-Key':kind})
            assert result.is_success,result.text
            exps.append(result.json()['id'])
        threading.Thread(target=server.serve_forever,daemon=True).start()
        try:
            drain()
        finally:
            server.shutdown()
        assert len(seen)==12
        assert all(not set(x).intersection({'reference','expected','actions','required'}) for x in seen)
        for eid in exps:
            result=c.get('/api/experiments/'+eid)
            assert result.is_success,result.text
            assert all(cell['business']['successes']==1 for cell in result.json()['cells'])
