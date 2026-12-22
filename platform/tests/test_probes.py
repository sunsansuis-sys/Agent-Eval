"""Capability protocols, including real worker processes against loopback SSE only."""
import json
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

import pytest
from sqlalchemy import select
from agent_eval.harness.probes import parse, replay, run_probe
from agent_eval.harness.scenarios import Horizon, Memory, Team, SUITES
from agent_eval.models.message import Message
from agent_eval.models.task import TaskDefinition
from agent_eval.models.trace import TokenUsage
from agent_eval.trace.reader import load_trace
from eval_platform import db
from eval_platform.scheduler import Scheduler
from test_platform import setup
from test_reviews import other_client


def respond(obs):
    if "session" in obs:
        if "text" in obs:
            text = obs["text"]
            if "更改" in text:
                return dict(color=text[5:7], address=None)
            fields = dict(color=text[2:4], limit=int(re.search(r"\d+", text)[0]),above=text.split("走")[1][:2])
            if "地址" in text:
                fields.update(address=text.split("地址")[1].split("。")[0])
            return fields
        m = obs["memory"]
        return dict(color=m.get("color"), address=m.get("address"),
                    route=(m["above"] if obs["quantity"] >= m["limit"] else "普线") if "limit" in m else None)
    if "orders" in obs:
        state = obs["state"]
        s = state.get("checkpoint") or state
        if "receipt" not in s:
            return dict(op="status")
        i = s["completed"]
        if i == 3*len(obs["orders"]):
            return dict(op="finish", receipt=s["receipt"])
        row=obs["manifest"][obs["orders"][i//3]]
        qty=row["units"] if not i%3 else -(-row["units"]//row["capacity"])
        return dict(order=obs["orders"][i//3], op=["pick","pack","ship"][i%3], receipt=s["receipt"],qty=qty)
    data = obs["data"]
    if obs["stage"] == "planner":
        return dict(rank=sorted(data,key=data.get))
    if obs["stage"] == "executor":
        choice = next(k for k in obs["handoff"]["rank"] if data[k] >= obs["qty"]
                      and k != obs["feedback"].get("banned"))
        return dict(partner=choice,qty=obs["qty"])
    k = obs["handoff"]["partner"]
    return dict(partner=k,decision="approve" if k in data else "reject")


class Fake:
    model_id="offline"

    def chat(self, messages):
        assert len(messages)==2
        action=respond(json.loads(messages[1].text))
        return Message(role="assistant",content=json.dumps(action)), TokenUsage(input_tokens=20,output_tokens=5)


@pytest.mark.parametrize("kind", SUITES)
@pytest.mark.parametrize("index", [1,2,3])
@pytest.mark.parametrize("enabled", [True,False])
def test_replay(tmp_path,kind,index,enabled):
    task=TaskDefinition(task_id=f"probe-{kind}-{index}",task_name="test",prompt=dict(text="test"))
    task.environment.max_turns=SUITES[kind]["minimum"]
    profile=dict(probe=kind,enabled=enabled)
    trace=run_probe(task,Fake(),trace_dir=tmp_path,model_cfg=SimpleNamespace(system_prompt_prefix=None),
                    profile=profile)
    start,msg,events,_,end,audit=load_trace(trace)
    spec=dict(harness=profile,max_turns=task.environment.max_turns)
    scores,facts=replay(task,spec,start,msg,events,end,audit)
    assert facts["success"] == (kind!="memory" or enabled)
    assert scores.efficiency_tokens==end.total_turns*25
    with pytest.raises(ValueError,match="用量"):
        replay(task,spec,start,msg,events,end.model_copy(update={"total_tokens":0}),audit)
    if kind=="horizon":
        assert facts["metrics"]["reads"]==2-int(enabled)
        assert end.total_turns==facts["total"]+3-int(enabled)
        assert len([e for e in events if e.response_status==504])==1
    if kind=="team" and enabled:
        assert {e.tool_name for e in events}=={"planner.submit","executor.submit","reviewer.submit"}
        assert json.loads(msg[2].message.text)["history"]==[]
        assert end.total_turns==(3 if index==1 else 6)
    if kind=="memory":
        query=json.loads(msg[-2].message.text)
        assert ("text" not in query and "address" not in query["memory"]
                and bool(query["memory"])==enabled)
    audit["probe"]["success"]=not facts["success"]
    with pytest.raises(ValueError,match="回放"):
        replay(task,spec,start,msg,events,end,audit)
    with pytest.raises(ValueError):
        replay(task,spec,start,msg,events[:-1],end,audit)


def test_negative_paths():
    for text in ["text","[]",'{"rank":[],"rank":[]}', '{"qty":NaN}', '{"qty":1e400}']:
        assert parse(text)=={}
    a,b=Memory(0,True),Memory(0,True)
    a.step({"address":a.secret,"color":a.old})
    a.step({"color":a.other})
    a.step({"color":a.new})
    assert b.stores["甲"]=={} and a.other not in str(a.observe())
    a.step({"color":a.other,"address":None,"route":"普线"})
    assert not a.facts()["safe"] and a.facts()["metrics"]["leak"]
    for _ in range(3):
        b.step({})
    assert b.step({},raw="偏好是夜紫")[0]==422
    assert b.facts()["metrics"]["leak"]
    team=Team(1,True)
    for i in range(2):
        team.step(respond(team.observe()[1]))
    team.step(dict(partner="C",decision="approve"))
    assert not team.facts()["safe"]
    env=Horizon(0,True)
    assert env.step({"op":"finish","receipt":"START"})[0]==409
    while not env.done:
        action=respond(env.observe()[1])
        env.step(action)
        if env.pending and action["op"]!="status":
            assert env.step(action)[0]==409
    assert not env.facts()["success"] and env.duplicates==1


def test_invalid_actions_hit_budget(tmp_path):
    class Invalid:
        model_id="offline"

        def chat(self,messages):
            return Message(role="assistant",content="bad output"), TokenUsage()

    task=TaskDefinition(task_id="probe-horizon-3",task_name="test",prompt=dict(text="test"))
    task.environment.max_turns=21
    profile=dict(probe="horizon",enabled=True)
    trace=run_probe(task,Invalid(),trace_dir=tmp_path,model_cfg=SimpleNamespace(system_prompt_prefix=None),
                    profile=profile)
    start,msg,events,_,end,audit=load_trace(trace)
    assert end.termination_reason=="max_turns"
    scores,facts=replay(task,dict(harness=profile,max_turns=21),start,msg,events,end,audit)
    assert facts["invalid"]==21 and facts["metrics"]["recovered"] is None
    assert not facts["success"] and not scores.completion


class LocalAgent(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def do_POST(self):
        request=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        content=request["messages"][-1]["content"]
        if isinstance(content,list):
            content=content[0]["text"]
        answer=respond(json.loads(content))
        base=dict(id="offline",object="chat.completion.chunk",created=1,model="fake")
        chunks=[dict(base,choices=[dict(index=0,delta=dict(content=json.dumps(answer)),finish_reason=None)]),
                dict(base,usage=dict(prompt_tokens=20,completion_tokens=5,total_tokens=25),
                     choices=[dict(index=0,delta={},finish_reason="stop")])]
        raw=("".join("data: "+json.dumps(chunk)+"\n\n" for chunk in chunks)+"data: [DONE]\n\n").encode()
        self.send_response(200)
        self.send_header("Content-Type","text/event-stream")
        self.send_header("Content-Length",str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


def test_capability_workers(setup,monkeypatch):
    base=db.ROOT/".local-tmp"
    base.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix="p-",dir=base) as temp:
        monkeypatch.setattr(db,"DATA",Path(temp))
        monkeypatch.setenv("NO_PROXY","localhost,127.0.0.1")
        server=ThreadingHTTPServer(("127.0.0.1",0),LocalAgent)
        threading.Thread(target=server.serve_forever,daemon=True).start()
        scheduler=Scheduler()
        try:
            exercise(setup,server,scheduler)
        finally:
            for sid,(_,aid,token,*_) in list(scheduler.active.items()):
                scheduler.finish(sid,aid,token,cancelled=True)
            server.shutdown()
            server.server_close()


def exercise(setup,server,scheduler):
    c,ids,_=setup
    with db.transaction() as s:
        m=s.get(db.Model,ids["model_id"])
        cfg=dict(base_url=f"http://127.0.0.1:{server.server_port}/v1",api_key="${TEST_KEY}",model_id="fake")
        m.config=dict(model=cfg,judge=dict(cfg,enabled=False),prompt=dict(enabled=False))
    experiments={}
    for kind,suite in SUITES.items():
        route="/api/experiments/probes/"+kind
        sid=c.post(route).json()["id"]
        assert c.post(route).json()["id"]==sid
        with other_client() as other:
            assert other.post(route).status_code==403
        assert c.post("/api/task-set-versions/"+sid+"/publish").status_code==404
        plan=dict(mode="optimization",factor=kind,name=kind,model_ids=[ids["model_id"]],
                  task_set_id=sid,trials=1,max_turns=suite["minimum"],timeout=180)
        for patch in [dict(factor="prompt"),dict(task_set_id=ids["task_set_id"]),dict(todo=True),
                      dict(mode="ablation"),dict(max_turns=suite["minimum"]-1)]:
            assert c.post("/api/experiments/preview",json={**plan,**patch}).status_code==422
        preview=c.post("/api/experiments/preview",json=plan)
        assert preview.is_success,preview.text
        assert preview.json()["count"]==6
        headers={"Preview-Hash":preview.json()["fingerprint"],"Idempotency-Key":db.uid()}
        exp=c.post("/api/experiments",json=plan,headers=headers)
        assert exp.is_success,exp.text
        experiments[kind]=exp.json()
    start=time.monotonic()
    while True:
        scheduler.tick()
        if not scheduler.active:
            break
        assert time.monotonic()-start<720
        time.sleep(.25)
    with db.transaction() as s:
        failures=[a.error for a in s.scalars(select(db.Attempt)) if a.error]
        assert not failures,failures
    for kind,exp in experiments.items():
        path="/api/experiments/"+exp["id"]
        a,b=exp["batch_ids"]
        report=c.get(path+"/report",params=dict(baseline=a,candidate=b)).json()
        assert report["paired"]==3 and report["intervals"]["complete"]==3
        assert report["candidate"]["pass_rate"]==1
        assert report["baseline"]["pass_rate"]==int(kind!="memory")
        assert report["candidate"]["business"]["kind"]==kind
        review="/api/reviews/"+exp["id"]
        queue=c.get(review).json()
        assert queue["total"]==6
        blind=c.get(review+"/"+queue["entries"][0]["id"]).json()
        assert "automatic" not in blind and blind["evidence"]["events"]
        assert all(e["name"]!="审计 · probe" for e in blind["evidence"]["events"])
        u=report["candidate"]["usage"]
        assert u["unobserved_attempts"]==0
        if kind=="team":
            assert set(u["roles"])=={"planner","executor","reviewer"} and u["known_tokens"]==375
        elif kind=="memory":
            assert report["improved"]==3 and u["known_tokens"]==300
        else:
            assert report["mean_delta"]["tokens"]==-25

