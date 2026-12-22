"""No external traffic. In-memory HTTP responses and temporary data only."""
import json
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from types import SimpleNamespace

import socket
import importlib
import pytest
from sqlalchemy import select
from agent_eval.models.message import Message
from agent_eval.models.tool import ToolSpec
from agent_eval.runner.providers.openai_compat import OpenAICompatProvider
from eval_platform import db, night, night_budget as budget
from eval_platform.experiments.versions import STOP_ARMS, PROMPTS
from test_platform import setup


def at(hour,minute=0):
    return datetime(2026,12,17,hour,minute,tzinfo=budget.BEIJING).timestamp()


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setenv("QWEN_BASE_URL","https://ws-test.cn-beijing.maas.aliyuncs.com/compatible-mode/v1")
    monkeypatch.setenv("DASHSCOPE_API_KEY","test-only")
    monkeypatch.setattr(budget,"now",lambda:at(23))


def test_entrypoint(tmp_path,monkeypatch):
    monkeypatch.setattr(night,"ROOT",tmp_path/"absent")
    monkeypatch.setattr(night,"run",lambda *a:pytest.fail("unexpected execution"))
    night.main([])
    night.main(["status"])
    with pytest.raises(SystemExit):
        night.main(["start"])
    with pytest.raises(SystemExit):
        night.main(["start","--confirm","CORE-13USD"])
    assert not night.ROOT.exists()
    assert sum(v[1] for v in night.STAGES.values())==712
    assert len({PROMPTS[k] for k in STOP_ARMS})==4
    assert night.model_config()["judge"]=={"enabled":False}
    assert night.model_config()["model"]["api_key"]=="${DASHSCOPE_API_KEY}"


@pytest.mark.parametrize("url",[
    "", "https://api.deepseek.com","http://dashscope.aliyuncs.com/compatible-mode/v1",
    "https://ws-test.cn-beijing.maas.aliyuncs.com.evil.example/compatible-mode/v1",
    "https://ws-test.us-east-1.maas.aliyuncs.com/compatible-mode/v1",
    "https://dashscope.aliyuncs.com/compatible-mode/v1?redirect=1",
])
def test_region_lock(monkeypatch,url):
    monkeypatch.setenv("QWEN_BASE_URL",url)
    with pytest.raises(budget.Pause):
        night.model_config()


def test_window_and_peak_settlement(monkeypatch,tmp_path):
    assert budget.window_end(at(22))==at(22)+8*3600
    assert budget.window_end(at(1))==at(7,55)
    for t in (at(7,55),at(8),at(21,59)):
        with pytest.raises(budget.Pause):
            budget.window_end(t)
    assert not budget.peak(at(8,59)) and budget.peak(at(9))
    assert budget.charge(1_000_000,1_000_000)==5*budget.CNY
    path=tmp_path/"ledger"
    monkeypatch.setattr(budget,"now",lambda:at(7,54))
    budget.init(path)
    rid=budget.reserve(path,"n01","screen","a",8,1000)
    assert budget.status(path)["held"]==(2*5096+8*4096)/1e6
    monkeypatch.setattr(budget,"now",lambda:at(7,55))
    with pytest.raises(budget.Pause):
        budget.reserve(path,"n01","screen","b",8,1000)
    monkeypatch.setattr(budget,"now",lambda:at(9))
    budget.settle(path,rid,1000,100)
    result=budget.status(path)
    assert result["requests"]==1 and result["held"]==0
    assert result["spent"]==0.0028 and result["peak_extra"]==0.0014
    assert result["currency"]=="CNY" and result["cap"]==50


@pytest.mark.parametrize(("phase","limit"),[("screen",8),("dev",25),("hidden",50)])
def test_cumulative_limits(tmp_path,phase,limit):
    path=tmp_path/"ledger"
    budget.init(path)
    with budget.write(path) as c:
        c.execute("insert into calls(stage,worker,state,amount) values('n01','old','held',?)",
                  (limit*budget.CNY-1,))
    with pytest.raises(budget.Pause,match="预算不足"):
        budget.reserve(path,phase,phase,"a",8,1000)
    assert budget.status(path)["requests"]==1


def test_reject_old_ledger(tmp_path):
    path=tmp_path/"ledger"
    with budget.write(path) as c:
        c.execute("CREATE TABLE campaign (cap INTEGER NOT NULL, deadline REAL NOT NULL)")
        c.execute("INSERT INTO campaign VALUES (13000000000,0)")
    with pytest.raises(budget.Pause,match="旧账本"):
        budget.status(path)


def test_concurrent_admission(tmp_path):
    path=tmp_path/"ledger"
    budget.init(path)
    with budget.write(path) as conn:
        conn.execute("insert into calls(stage,worker,state,amount) values('old','old','paid',?)",
                     (budget.CAP-budget.charge(5096,4096,busy=True),))
    sync=threading.Barrier(4)
    def task(i):
        sync.wait()
        try:
            return budget.reserve(path,"hidden","hidden",str(i),8,1000)
        except budget.Pause:
            return None
    with ThreadPoolExecutor(4) as pool:
        results=list(pool.map(task,range(4)))
    assert sum(bool(r) for r in results)==1
    assert budget.status(path)["uncertain"]==1
    assert (tmp_path/"STOP").exists()
    rid=next(i for i in results if i)
    budget.settle(path,rid,100,20)
    with pytest.raises(budget.Pause):
        budget.settle(path,rid,100,20)
    assert not budget.status(path)["uncertain"]


@pytest.mark.parametrize("mode",["ok","tools","missing","rejected","broken","drift"])
def test_sdk_budget(tmp_path,monkeypatch,mode):
    path=tmp_path/"ledger"
    budget.init(path)
    monkeypatch.setenv("EVAL_NIGHT_LEDGER",str(path))
    monkeypatch.setenv("EVAL_NIGHT_STAGE","context")
    monkeypatch.setenv("EVAL_NIGHT_PHASE","screen")
    monkeypatch.setenv("AGENT_EVAL_TELEMETRY",str(tmp_path/"telemetry.jsonl"))
    sent=[]
    monkeypatch.setattr(budget,"endpoint",lambda:"http://127.0.0.1:1/compatible-mode/v1")
    monkeypatch.setattr(socket.socket,"connect",lambda *a:pytest.fail("unexpected socket"))
    monkeypatch.setattr(socket,"getaddrinfo",lambda *a:pytest.fail("unexpected DNS"))
    cfg=night.model_config()
    def respond(self,request,**kwargs):
        httpx=importlib.import_module(type(request).__module__.split(".")[0])
        assert request.url.path=="/compatible-mode/v1/chat/completions"
        assert request.headers["authorization"]=="Bearer test-only"
        body=json.loads(request.content)
        sent.append(body)
        if mode=="rejected":
            return httpx.Response(429,request=request,json={"error":{"message":"test"}})
        msg=dict(id="offline",model=budget.MODEL,created=1,object="chat.completion.chunk",
                 choices=[dict(index=0,delta=dict(content="ok"),finish_reason="stop")])
        if mode=="tools":
            assert body["tools"][0]["function"]["name"]=="quote_plan"
            call=dict(index=0,id="tool1",type="function",function=dict(name="quote_plan",arguments="{}"))
            msg["choices"]=[dict(index=0,delta=dict(tool_calls=[call]),finish_reason="tool_calls")]
        if mode=="broken":
            msg["choices"][0]["finish_reason"]=None
        chunks=[msg]
        if mode in ("ok","tools"):
            chunks.append(dict(msg,choices=[],usage=dict(prompt_tokens=50,completion_tokens=10,total_tokens=60)))
        return httpx.Response(200,request=request,headers={"content-type":"text/event-stream"},
                              content="".join("data: "+json.dumps(c)+"\n\n" for c in chunks)+"data: [DONE]\n\n")
    model=OpenAICompatProvider(**dict(cfg["model"],api_key="test-only"))
    monkeypatch.setattr(type(model.client._client),"send",respond)
    budget.install(model,dict(config=cfg,prices=budget.PRICES,id="worker",protocol="probe-v1",max_turns=2))
    try:
        if mode=="drift":
            model.extra_body={"enable_thinking":True,"max_tokens":4096}
            with pytest.raises(budget.Pause):
                model.chat([Message(role="user",content="test")])
            assert sent==[] and budget.status(path)["requests"]==0
            return
        if mode in ("ok","tools"):
            tools=[ToolSpec(name="quote_plan",description="test")] if mode=="tools" else None
            msg,usage=model.chat([Message(role="user",content="test")],tools)
            assert usage.input_tokens==50 and usage.output_tokens==10
            if mode=="tools":
                assert msg.content[0].name=="quote_plan"
            else:
                assert msg.text=="ok"
            assert budget.status(path)["spent"]==budget.charge(50,10)/budget.CNY
        else:
            with pytest.raises(Exception):
                model.chat([Message(role="user",content="test")])
            assert (tmp_path/"STOP").exists()
            assert budget.status(path)["uncertain"]==int(mode!="rejected")
        assert len(sent)==1 and sent[0]["max_tokens"]==4096 and sent[0]["enable_thinking"] is False
        assert sent[0]["model"]=="deepseek-v4.1-flash-1214" and "thinking" not in sent[0]
        assert sent[0]["stream_options"]=={"include_usage":True}
    finally:
        model.client.close()


def test_gates_and_fork(tmp_path,monkeypatch):
    path=tmp_path/"ledger"
    budget.init(path)
    summaries={"pilot":dict(completed=16,groups=[dict(passed=.25)]),
               "dev":dict(completed=240,cost=3,groups=[dict(passed=.5)])}
    a=budget.status(path)
    night.gate("hidden",summaries,a)
    with pytest.raises(budget.Pause):
        night.gate("hidden",summaries,dict(a,spent=33,held=1))
    with pytest.raises(budget.Pause):
        night.gate("hidden",summaries,dict(a,uncertain=1))
    summaries["pilot"]["groups"][0]["passed"]=0
    with pytest.raises(budget.Pause):
        night.gate("dev",summaries,a)
    r=dict(id="test",trial=1,name="order",forkable=True,passed=True,business=dict(bad_turn=5,
            evidence=[dict(turn=5,stage="advance",available=False)]))
    monkeypatch.setattr(night,"request",lambda *a:dict(cells=[dict(harness=dict(policy="window"),runs={"x":r})]))
    assert not night.fork_body(None,"id")
    r["passed"]=False
    assert night.fork_body(None,"id")==("/api/runs/test/forks",dict(turn=5,policy="evidence",multi=True,trials=3))


def test_tool_report_and_partial_metrics():
    from eval_platform.experiments.report import business_summary
    rows=[dict(business=dict(kind="sourcing",actual=88,expected=88,verified=True),
               tools=[dict(name="quote_plan",turn=i,quote=dict(feasible=True,total=88))
                      for i in (1,1,2)])]
    counts=night.n01_observations("A",rows)
    assert counts["first_optimal"]==counts["searched_later"]==counts["submitted"]==1
    assert counts["quotes"]==3
    r=business_summary({"a":dict(business=dict(kind="context",success=True,metrics=dict(updates=1))),
                        "b":dict(business=dict(kind="context",success=False,metrics={}))})
    assert r["metrics"]["updates"]==dict(n=1,mean=1)


def test_isolated_reporting_and_restart(setup,monkeypatch):
    """Exercise real plan, SQLite, API, pairing, idempotency and exports. Never spawn a worker."""
    _,_,root=setup
    for k in ("EVAL_NIGHT_LEDGER","EVAL_NIGHT_STAGE","EVAL_NIGHT_PHASE"):
        monkeypatch.delenv(k,raising=False)
        monkeypatch.setenv(k,"")
    monkeypatch.setattr(night,"STAGES",{"n01":night.STAGES["n01"]})
    def only_n01(c):
        ts=night.request(c,"/api/experiments/sourcing",{})["id"]
        return {"n01":dict(mode="optimization",name="dry",factor="stop_ablation",task_set_id=ts,
                           model_ids=["flash"],max_turns=8,trials=1)}
    monkeypatch.setattr(night,"plans",only_n01)
    budget_file=root/"budget.sqlite"
    class Fake:
        active={}
        ticks=0
        def recover(self):
            pass
        def tick(self):
            with db.transaction() as s:
                for run in s.scalars(select(db.Run).where(db.Run.status=="queued")):
                    self.ticks+=1
                    folder=root/run.id
                    folder.mkdir()
                    aid=db.uid()
                    rid=budget.reserve(budget_file,"n01","screen",aid,8,100)
                    budget.settle(budget_file,rid,100,10)
                    e=dict(type="llm_request",request_id=aid,model=budget.MODEL,role="agent",
                           input_tokens=100,output_tokens=10,status="success")
                    (folder/"telemetry.jsonl").write_text(json.dumps(e)+"\n")
                    s.add(db.Attempt(id=aid,run_id=run.id,kind="execution",number=1,status="succeeded",folder=str(folder)))
                    run.execution_id=aid
                    run.status="completed"
                    run.result=dict(task_score=1.,passed=True,judge_calls=[])
    budget.init(budget_file)
    scheduler=Fake()
    args=SimpleNamespace(action="simulate",through="screen",retry_errors=False,accept_held=False)
    with night.local_api(root) as c:
        night.execute(c,root,scheduler,args)
        assert scheduler.ticks==24
        args.action="resume"
        (root/"runs.sqlite").touch()
        night.execute(c,root,scheduler,args)
        assert scheduler.ticks==24
        assert (root/"reports"/"n01-0-3.json").exists()
        with db.transaction() as s:
            assert len(list(s.scalars(select(db.Experiment))))==1
        assert budget.status(budget_file)["requests"]==24
        report=json.loads((root/"reports"/"n01.json").read_bytes())
        assert report["budget_with_retries_cny"]==24*140/1e6
        assert all(cell["prices"]==budget.PRICES for cell in report["cells"])
        assert "test-only" not in (root/"manifest.json").read_text(encoding="utf8")
    assert night.PLAN_PRICES.get()["currency"]=="USD"
