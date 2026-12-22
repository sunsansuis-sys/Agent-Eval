import json
import pytest
from types import SimpleNamespace
from sqlalchemy import select, func
from fastapi.testclient import TestClient
from eval_platform import db
from eval_platform.api import app
from eval_platform.experiments.plan import DEMO
from eval_platform.experiments.timeline import timeline
from test_platform import setup
from agent_eval.cli import _grade_with_optional_params
from agent_eval.graders.llm_judge import LLMJudge
from agent_eval.models.trace import DimensionScores
from agent_eval.models.message import Message
from agent_eval.models.content import TextBlock, ToolResultBlock
from agent_eval.runner.compact import micro_compact
from agent_eval.trace.reader import read_events
from agent_eval.config import MediaConfig, ModelConfig
from agent_eval.graders.base import AbstractGrader
from agent_eval.graders.llm_judge import JudgeResult
from agent_eval.harness import resolve
from agent_eval.models.task import TaskDefinition
from agent_eval.models.content import ToolUseBlock
from agent_eval.models.trace import ToolDispatch, TokenUsage
from eval_platform.scheduler import Scheduler
from test_platform import make_batch


def test_invalid_judge_and_unrelated_retries():
    for value in (-1, 1.1, float("nan"), float("inf")):
        with pytest.raises(ValueError):
            JudgeResult(score=value, reasoning="invalid")
    def call(order,status):
        return ToolDispatch(trace_id='x',tool_use_id='a',tool_name='lookup',endpoint_url='local',
                            request_body={'order':order},response_status=status)
    events=[call(1,503),call(2,200)]
    assert AbstractGrader.compute_robustness(events)==0
    assert AbstractGrader.compute_robustness(events+[call(1,200)])==1


@pytest.mark.parametrize('adapter,components', [('native',True),('native',False),('langgraph',False)])
def test_adapter_budget_and_components(tmp_path,adapter,components):
    profile=dict(id=adapter,version='1.0',dependency='1.3.4',todo=components,compact=components,
                 threshold=.7,keep_recent=1)
    task=TaskDefinition(task_id='T',task_name='test',prompt={'text':'test'},
                        environment={'max_turns':3 if components else 1})
    turns=[]
    def chat(messages,tools):
        turns.append(1)
        action=ToolUseBlock(id=str(len(turns)),name='todo',
            input={'items':[{'id':1,'content':'X'*1200,'status':'pending'}]})
        block=action if len(turns)<3 else TextBlock(text='done')
        return Message(role='assistant',content=[block]),TokenUsage(input_tokens=5,output_tokens=2)
    provider=SimpleNamespace(model_id='stub',chat=chat)
    path=resolve(profile,task)(task,provider,trace_dir=tmp_path/'traces',sandbox_tools=False,
                               prompt_cfg=None,model_cfg=ModelConfig(),media_cfg=MediaConfig(enabled=False),
                               user_agent=None)
    end=list(read_events(path))[-1]
    assert end.termination_reason==('completed' if components else 'max_turns')
    assert len(turns)==task.environment.max_turns
    view=timeline(SimpleNamespace(folder=tmp_path,error=None),profile)
    if components:
        assert view['counts']['valid_todo']==2 and view['counts']['micro']>0
    else:
        assert view['counts']['todo']==0
        assert any(n['name']=='todo' and n['status']=='error' for n in view['nodes'])


@pytest.mark.parametrize('cancel',[True,False])
def test_scheduler_stops_active_attempt(setup,monkeypatch,cancel):
    c,ids,_=setup
    bid=make_batch(c,ids,trials=1).json()['id']
    scheduler=Scheduler()
    sid,aid,token,folder,timeout=scheduler.claim()
    if cancel:
        assert c.post('/api/evaluations/'+bid+'/cancel').is_success
    cleaned=[]
    monkeypatch.setattr('eval_platform.scheduler.cleanup',lambda a: cleaned.append(a.id))
    import time
    proc=SimpleNamespace(pid=2147483646,poll=lambda:None)
    start=time.monotonic()-(0 if cancel else timeout+1)
    scheduler.active[sid]=(proc,aid,token,start,timeout,SimpleNamespace(join=lambda timeout:None))
    scheduler.stop=True
    scheduler.tick()
    assert not scheduler.active and cleaned==[aid]
    with db.transaction() as s:
        a=s.get(db.Attempt,aid)
        assert a.status==('cancelled' if cancel else 'error')
        if not cancel:
            assert '期限耗尽' in a.error
        assert s.get(db.Slot,sid).state=='free'
    assert c.get('/api/evaluations/'+bid).json()['valid']==0


def test_fail_closed(monkeypatch):
    calls=[]
    judge=LLMJudge('stub','local-test-only','http://127.0.0.1:1/v1')
    def unavailable(**kwargs):
        calls.append(1)
        raise TimeoutError("offline")
    monkeypatch.setattr(judge.client.chat.completions,'create',unavailable)
    monkeypatch.setattr('agent_eval.graders.llm_judge.time.sleep',lambda _:None)
    def grade(messages,dispatches,task,judge,audit_data=None):
        try:
            judge.evaluate('a','b','c','d')
        except Exception:
            pass
        return DimensionScores(completion=.8)
    with pytest.raises(RuntimeError,match='裁判必评项失败'):
        _grade_with_optional_params(SimpleNamespace(grade=grade),[],[],None,audit_data={},judge=judge,media_events=[])
    assert len(calls)==4


@pytest.mark.parametrize("task_id,missing",[
    ("T001zh_email_triage", "未提及"), ("T002_email_triage", "unmentioned")
])
def test_required_email_judgments(monkeypatch,task_id,missing):
    from agent_eval.graders.registry import get_grader
    from agent_eval.graders.checked import CheckedJudge
    grader=get_grader(task_id,tasks_dir=db.ROOT/'agent_eval'/'tasks')
    judge=LLMJudge('stub','local-test-only','http://127.0.0.1:1/v1')
    labels={k:missing for k in grader.EXPECTED_CLASSIFICATIONS}
    def predict(**kwargs):
        message=SimpleNamespace(content=json.dumps(labels))
        return SimpleNamespace(choices=[SimpleNamespace(message=message)])
    monkeypatch.setattr(judge.client.chat.completions,'create',predict)
    monkeypatch.setattr('agent_eval.graders.llm_judge.time.sleep',lambda _:None)
    checked=CheckedJudge(judge)
    assert grader._llm_score_classifications(checked,'')==0
    assert checked.completed==1
    labels.pop('msg_001')
    with pytest.raises(RuntimeError,match='重试耗尽'):
        grader._llm_score_classifications(checked,'')
    with pytest.raises(RuntimeError,match='必评项失败'):
        checked.check()


def test_summary_preserves_tool_pairs_and_context_on_error():
    from agent_eval.runner.compact import do_auto_compact
    messages=[Message(role=role,content=[TextBlock(text=role)]) for role in ('system','user')]
    for i in range(4):
        messages.extend([
            Message(role='assistant',content=[ToolUseBlock(id=str(i),name='lookup',input={})]),
            Message(role='user',content=[ToolResultBlock(tool_use_id=str(i),content=[TextBlock(text='X'*900)])])
        ])
    def summarize(messages,tools):
        return Message(role='assistant',content=[TextBlock(text='summary')]),TokenUsage()
    kwargs=dict(protect_tokens=20,keep_recent_on_summary=1)
    compact=do_auto_compact(messages,SimpleNamespace(chat=summarize),**kwargs)
    assert len(compact)==4 and compact[-2:]==messages[-2:]
    assert 'summary' in compact[1].text
    def unavailable(*args,**kwargs):
        raise TimeoutError
    assert do_auto_compact(messages,SimpleNamespace(chat=unavailable),**kwargs) is messages


def test_compact_and_timeline(tmp_path):
    def msg(role):
        return Message(role=role,content=[TextBlock(text='A')])
    blocks=[msg('system'),msg('user'),msg('assistant'),Message(role='user',content=[
        ToolResultBlock(tool_use_id='a',content=[TextBlock(text='X'*800)])])]
    micro_compact(blocks,keep_recent=2)
    assert len(blocks[3].content[0].content[0].text)==800
    blocks.extend([msg('assistant'),msg('assistant')])
    micro_compact(blocks,keep_recent=2)
    assert len(blocks[3].content[0].content[0].text)<800
    (tmp_path/'traces').mkdir()
    events=[dict(type='compact',layer='micro',estimated_tokens_before=800,estimated_tokens_after=200,
                 messages_before=6,messages_after=6),
            dict(type='message',message=dict(role='assistant',content=[
                dict(type='tool_use',id='a',name='lookup',input={})])),
            dict(type='tool_dispatch',tool_use_id='a',tool_name='lookup',endpoint_url='local',
                 request_body={'password':'hide-me'},response_status=400,response_body={},latency_ms=30)]
    path=tmp_path/'traces'/'sample.jsonl'
    path.write_text(''.join(json.dumps(dict(e,trace_id='t'))+'\n' for e in events))
    assert len(list(read_events(path)))==3
    view=timeline(SimpleNamespace(folder=tmp_path,error=None),{})
    assert view['counts']['micro']==1 and view['nodes'][2]['parent']==2
    assert 'hide-me' not in str(view)


def test_experiment_matrix_and_ablation(setup):
    c,ids,root=setup
    demo=c.post('/api/experiments/demo')
    assert demo.status_code==200,demo.text
    ts=demo.json()['id']
    assert len(DEMO)==6
    with db.transaction() as s:
        m=s.get(db.Model,ids['model_id'])
        other=db.Model(name='second',config={**m.config,'model':{**m.config['model'],'model_id':'stub-2'}})
        s.add(other)
        s.flush()
        second=other.id
    p=dict(name='4 arms',mode='ablation',model_ids=[ids['model_id']],task_set_id=ts)
    preview='/api/experiments/preview'
    url='/api/experiments'
    assert c.post(preview,json=dict(p,task_set_id=ids['task_set_id'])).status_code==422
    assert c.post(preview,json=dict(p,mode='harness',sandbox=True)).status_code==422
    for mode in ['ablation','matrix']:
        if mode=='matrix':
            p.update(mode='matrix',model_ids=[ids['model_id'],second])
        response=c.post(preview,json=p)
        assert response.status_code==200,response.text
        assert response.json()['count']==72
        with db.transaction() as s:
            before=s.scalar(select(func.count()).select_from(db.Run))
        h={'Idempotency-Key':'test-exp-'+mode,'Preview-Hash':response.json()['fingerprint']}
        assert c.post(url,json=dict(p,trials=1),headers=h).status_code==409
        result=c.post(url,json=p,headers=h)
        assert result.status_code==201,result.text
        assert c.post(url,json=p,headers=h).json()==result.json()
        exp=result.json()
        assert len(exp['batch_ids'])==4
        data=c.get(url+'/'+exp['id']).json()
        assert len(data['cells'])==4 and data['cells'][0]['pass_rate'] is None
        assert 'local-test-secret' not in str(data)
        with db.transaction() as s:
            assert s.scalar(select(func.count()).select_from(db.Run))==before+72
        assert c.post('/api/comparisons',json={'batch_ids':exp['batch_ids'][:2]}).status_code==200
        if mode=='matrix':
            assert c.post('/api/comparisons',json={'batch_ids':exp['batch_ids'][1:3]}).status_code==409
    with TestClient(app) as guest:
        login=guest.post('/api/auth/login',json={'name':'other','password':'test-password-123'})
        guest.headers['X-CSRF-Token']=login.json()['csrf']
        assert guest.get(url+'/'+exp['id']).status_code==404
        assert guest.post(url+'/demo').status_code==403
        assert guest.get(url).json()==[]


def test_request_and_retry_timeline(tmp_path):
    from eval_platform.metrics import usage_summary
    attempt=SimpleNamespace(id='abc',run_id='run',folder=tmp_path,error=None,finished='2026-01-01T00:00:10+00:00')
    assert usage_summary([attempt])['unobserved_attempts']==1
    (tmp_path/'traces').mkdir()
    message=dict(type='message',timestamp='2026-01-01T00:00:05+00:00',latency_ms=5000,
                 message=dict(role='assistant',content=[]))
    (tmp_path/'traces'/'trace.jsonl').write_text(json.dumps(message))
    entries=[dict(type='llm_request',timestamp=1767225601,request_id='a',duration_s=.5,status='error'),
             dict(type='llm_request_start',timestamp=1767225603,request_id='b',attempt=2)]
    (tmp_path/'telemetry.jsonl').write_text('\n'.join(
        json.dumps(dict(e,role='agent',logical_call_id='group')) for e in entries))
    view=timeline(attempt,{})
    response,request,retry=view['nodes']
    assert view['run_id']=='run' and view['attempt_id']=='abc'
    assert request['parent']==response['id'] and request['end'] and request['start']
    assert retry['parent']==request['id'] and retry['end'] is None and retry['status']=='interrupted'

