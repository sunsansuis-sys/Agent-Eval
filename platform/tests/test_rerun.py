"""Offline tests for M9 guards, response accounting and independent replay."""
import json
from pathlib import Path
from types import SimpleNamespace as Obj

import pytest
from agent_eval.harness.purchase_flow import PurchaseFlow
from agent_eval.harness.swe import Historical
from eval_platform import night_budget as budget
from eval_platform.context_demo import Script,trial


def test_workflow_with_truncated_write(tmp_path,monkeypatch):
    from agent_eval.models.task import TaskDefinition
    from agent_eval.models.message import Message
    from agent_eval.models.content import ToolUseBlock
    from agent_eval.models.trace import ToolDispatch, TokenUsage
    from agent_eval.harness import resolve
    from agent_eval.harness.allocation import propose
    from agent_eval.runner import loop
    from eval_platform.experiments.plan import profiles,Plan
    root=Path("agent_eval/tasks/P401")
    task=TaskDefinition.from_yaml(root/"task.yaml")
    task.services=[]
    board=json.loads((root/"offers.json").read_bytes())
    chosen=propose(board)
    seen=[]
    def dispatch(self,t,trace):
        seen.append(t.name)
        response=board if t.name=="list_offers" else dict(feasible=True,total=chosen["total"])
        return loop._make_local_tool_result(t,"ok"),ToolDispatch(trace_id=trace,tool_name=t.name,
            endpoint_url="local://fixture",tool_use_id=t.id,response_body=response)
    monkeypatch.setattr(loop.ToolDispatcher,"dispatch",dispatch)
    class Model:
        model_id="local"
        extra_body={}
        cut=False
        def chat(self,messages,tools):
            assert self.extra_body["max_tokens"]==1024
            if not tools:
                return Message(role="assistant",content="done"),TokenUsage()
            assert len(tools)==1
            name=tools[0].name
            data={"lines":chosen["lines"]} if name.endswith("_plan") else {}
            cut=name=="submit_plan" and not self.cut
            self.cut |= cut
            call=ToolUseBlock(id=str(len(messages)),name=name,input=data)
            return Message(role="assistant",content=[call]),TokenUsage(output_tokens=1024 if cut else 23)
    profile=profiles(Plan(name="unit",mode="optimization",factor="adaptive_stop",
        model_ids=["local"],task_set_id="test",execution_guard=True))[-1]
    run=resolve(profile,task)
    run(task,Model(),trace_dir=tmp_path)
    assert seen==["list_offers","quote_plan","submit_plan","get_purchase"]


@pytest.mark.parametrize("mode",["normal","empty","fee","mismatch","not_confirmed"])
def test_controller(mode):
    flow=PurchaseFlow()
    candidate=dict(lines=[{"vendor":"A","packs":1}],total=42)
    def tool(name):
        return Obj(name=name,input={"lines":candidate["lines"]} if name.endswith("_plan") else {})
    def event(**body):
        return Obj(response_status=200,response_body=body,advice=None if mode=="empty" else candidate)
    assert flow.permits(tool("list_offers"))
    flow.observe(event(confirmation_fee=3 if mode in ("fee","not_confirmed") else 0))
    assert not flow.permits(tool("submit_plan"))
    if mode!="empty":
        assert flow.permits(tool("quote_plan"))
        assert not flow.permits(Obj(name="quote_plan",input={"lines":[]}))
        if mode in ("fee","not_confirmed"):
            flow.observe(event(feasible=True,total=42,confirmed=False))
            assert flow.permits(tool("quote_plan")) and not flow.permits(tool("submit_plan"))
        flow.observe(event(feasible=True,total=40 if mode=="mismatch" else 42,confirmed=mode!="not_confirmed"))
        if mode in ("mismatch","not_confirmed"):
            assert flow.next is None
            return
        assert flow.permits(tool("submit_plan"))
        flow.observe(event(accepted=True,total=42))
    assert flow.permits(tool("get_purchase")) and not flow.permits(tool("submit_plan"))
    flow.observe(event())
    assert flow.next is None


def test_context_correction(tmp_path):
    class WrongFirst(Script):
        def chat(self,messages):
            reply,usage=super().chat(messages)
            obs=json.loads(messages[-1].text)
            if obs["stage"]=="commit" and "correction" not in obs:
                fields=json.loads(reply.text)
                fields["supplier"]=fields["blocked"]
                reply.content[0].text=json.dumps(fields)
            return reply,usage
    for i in range(12):
        f=trial(tmp_path,i,"validated",provider=WrongFirst(),config=dict(evolution=True,steps=25,budget=160,noise=75,length=2048),seed=817)
        assert f["success"] and f["metrics"]["corrected"]==1
        assert f["evidence"][-2]["rejected"]=="所选供应商在禁用名单中"


def test_coding_guard():
    env=Historical.__new__(Historical)
    env.setup(dict(issue="offline"),Obj(environment=Obj(max_turns=5)),dict(enabled=True,coding_guard=True,image_digest="test"))
    env.meta={"item":{"repo":"repo"},"prefix":"pkg"}
    env.original={"a":"before"}
    env.files={"a":"after"}
    env.revision=1
    env.edits={"a":1}
    env.public_test=lambda:dict(total=1,passed=1,error=None)
    assert env.step(dict(action="test",extra="x"))[0]==422
    assert env.step(dict(action="test",start="1"))[0]==200
    assert '仅输出 {"action": "diff"}' in env.observe()[1]["instruction"]
    assert env.step(dict(action="diff",start="1"))[0]==200
    assert '仅输出 {"action": "submit"}' in env.observe()[1]["instruction"]
    assert not env.done
    env.step(dict(action="submit"))
    assert env.done


@pytest.mark.parametrize("code",[429,500,502,503,504,401])
def test_retry_and_budget(monkeypatch,tmp_path,code):
    from datetime import datetime
    monkeypatch.setattr(budget,"DAY",True)
    clock=[datetime(2026,12,18,11,tzinfo=budget.BEIJING).timestamp()]
    monkeypatch.setattr(budget,"now",lambda:clock[0])
    monkeypatch.setattr(budget,"time",Obj(sleep=lambda secs: clock.__setitem__(0,clock[0]+secs)))
    monkeypatch.setenv("DASHSCOPE_API_KEY","offline")
    monkeypatch.setattr(budget,"endpoint",lambda:"http://127.0.0.1:1")
    path=tmp_path/"budget.sqlite"
    budget.init(path,1848676)
    for k,v in dict(LEDGER=str(path),PHASE="screen",STAGE="n01").items():
        monkeypatch.setenv("EVAL_NIGHT_"+k,v)
    sent=[]
    def send(**kwargs):
        sent.append(clock[0])
        if len(sent)==1:
            exc=RuntimeError("mock")
            exc.status_code=code
            raise exc
        yield Obj(usage=Obj(prompt_tokens=50,completion_tokens=10))
    stub=Obj(create=send)
    provider=Obj(client=Obj(chat=Obj(completions=stub),base_url=budget.endpoint(),api_key="offline",_client=Obj()))
    config=dict(model=dict(model_id=budget.MODEL,base_url=budget.endpoint(),api_key=budget.KEY_REF),judge=dict(enabled=False))
    budget.install(provider,dict(config=config,protocol="probe-v1",prices=budget.tariff(),id="fake",max_turns=1))
    def invoke():
        return list(stub.create(model=budget.MODEL,stream=True,stream_options=dict(include_usage=True),temperature=0,extra_body=budget.EXTRA))
    if code==401:
        with pytest.raises(RuntimeError):
            invoke()
        assert len(sent)==1 and (tmp_path/"STOP").exists()
        return
    invoke()
    a=budget.status(path)
    assert len(sent)==2 and sent[1]>sent[0] and a["spent"]==.00018
    assert a["uncertain"]==0 and (a["held"]>0)==(code!=429)
    assert a["remaining"]==pytest.approx(50-1.848676-a["spent"]-a["held"])
    assert not (tmp_path/"STOP").exists()
    with pytest.raises(budget.Pause):
        invoke()
