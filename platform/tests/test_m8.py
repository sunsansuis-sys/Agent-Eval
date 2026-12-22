"""Offline validation. Only loopback HTTP, temporary workspaces and scripted responses."""
import asyncio
import json
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

import pytest
from agent_eval.graders.sourcing import exhaustive, assess
from agent_eval.harness.allocation import propose
from agent_eval.harness.adaptive import pack
from agent_eval.harness.context_manager import count, latest
from agent_eval.models.trace import ToolDispatch, TraceMessage
from eval_platform import db
from eval_platform.context_demo import trial, respond
from eval_platform.depth import depth, behavior
from eval_platform.experiments.generation import make_cases
from eval_platform.experiments.reviews import calibration
from test_platform import setup
from test_context import plan
from test_advanced import submit
from test_forks import drain
from test_coding import environment
import test_probes


def test_stress(tmp_path,monkeypatch):
    monkeypatch.syspath_prepend(str(db.ROOT/"agent_eval"))
    from mock_services.sourcing import server as svc
    rows = make_cases(120,8,"stress")
    assert rows==make_cases(120,8,"stress")
    assert len([r for r in rows if not r["feasible"]])==2
    for row in rows:
        board = row["board"]
        task = SimpleNamespace(task_id=board["order"])
        path = tmp_path/"offers.json"
        path.write_text(json.dumps(board))
        monkeypatch.setenv("OFFER_FIXTURES",str(path))
        call = asyncio.run
        call(svc.reset())
        pick = propose(call(svc.list_offers()))
        table = exhaustive(board)
        if not pick:
            assert not table
            assert assess(task,svc.state,"无可行方案")["issues"]
            call(svc.get_purchase())
            assert not assess(task,svc.state,"无可行方案")["issues"]
            assert assess(task,svc.state,"无可行方案，可能有货")["issues"]
            call(svc.submit_plan(svc.Plan(lines=[])))
            assert assess(task,svc.state,"无可行方案")["issues"]
            continue
        assert pick["total"]==min(table.values())<=board["budget"]
        order = svc.Plan(lines=pick["lines"])
        quote = call(svc.quote_plan(order))
        assert quote["total"]==pick["total"]
        if board["confirmation_fee"]:
            assert not quote["confirmed"]
            assert call(svc.submit_plan(order)).status_code==409
            assert call(svc.quote_plan(order))["confirmed"]
        call(svc.submit_plan(order))
        p = call(svc.get_purchase())["purchase"]
        assert not assess(task,svc.state,str(p["total"])+" "+p["receipt"])["issues"]


def test_dynamic_budget_and_stale(tmp_path):
    text = "A v4 qty=10\nA v2 qty=19\nB v9 qty=17\nA v4 qty=10"
    visible,split = pack("A",text,128,"advance")
    assert latest(visible,"A")=={"qty":"10"} and len(visible.splitlines())==1
    assert split["stale"]==split["duplicates"]==1
    for runner in ("native","planact","langgraph"):
        f = trial(tmp_path,5,"adaptive",runner,dict(evolution=True,budget=128,steps=25))
        assert f["success"] and f["metrics"]["updates"]==2 and not f["metrics"]["stale"]
        for e in f["evidence"]:
            if "allocation" in e:
                a=e["allocation"]
                assert sum(a[k] for k in ["protected","recent","summary"])==e["kept"]<=128
                assert not a["missing"] and a["unused"]==128-e["kept"]
    branch = lambda mode: trial(tmp_path,5,"window",config=dict(evolution=True,budget=160,steps=25),
                                  intervention=dict(turn=3,mode=mode,sustained=True))
    assert branch("evidence")["success"] and not branch("placebo")["success"]


def test_pass_curves_and_cost():
    runs = {f"a:{i}":dict(passed=i!=1) for i in range(3)}
    d = depth(dict(runs,other=dict(passed=None)),3)
    assert d["complete"]==1 and d["tasks"]==2 and d["recovery"] is None
    assert d["curve"][1]["any"]==1 and d["curve"][1]["all"]==pytest.approx(1/3)
    assert depth({},1)["curve"][0]["all"] is None
    msgs = [TraceMessage(trace_id="t",message=dict(role="assistant",content="ok"),usage=dict(output_tokens=8)) for _ in range(4)]
    events = [ToolDispatch(trace_id="t",tool_use_id=str(i+1),tool_name="read",endpoint_url="local://scenario",
              response_status=code,response_body={"revision":r}) for i,(code,r) in enumerate([(422,0),(200,1),(200,1),(200,2)])]
    b = behavior(msgs,events,{})
    assert b["repeated"]==1 and b["flagged_turns"]==[1,3] and b["flagged_output"]==16
    d = depth({"x:0":dict(passed=True,behavior=b)},1)
    assert d["recovery"]==1 and d["flagged_rate"]==.5
    msgs[1].usage.output_tokens=0
    assert behavior(msgs,events,{})["flagged_output"] is None
    assert not behavior(msgs,events,{},dict(turn=2))["opportunity"]


def test_calibration_and_coding(tmp_path,monkeypatch):
    m = calibration([("fail","pass"),("pass","pass"),("unsure","pass")],4,["a","b","b"])
    assert m["coverage"]==.75 and m["false_pass"]==1 and m["task_agreement"]["point"]==.5
    env,spec=environment(tmp_path,monkeypatch)
    for op in ["read","read"]:
        env.step(dict(action=op,path="app/logic.py"))
    env.step(dict(action="search",query="transform"))
    m=env.grade(spec)["metrics"]
    assert m["localized"]==m["first_read"]==m["duplicate_reads"]==m["search_hit"]==1
    assert not m["valid_patch"] and m["retested"] is None


def test_generalization_and_blind_holdout(setup):
    from sqlalchemy import select
    c,ids,_=setup
    recipe=dict(seed=42,development=4,holdout=4,difficulty="stress")
    pre=c.post("/api/generations/preview",json=recipe)
    assert pre.is_success,pre.text
    result=c.post("/api/generations",json=recipe,headers={"Preview-Hash":pre.json()["fingerprint"]})
    assert result.is_success,result.text
    g=result.json()
    plan=dict(name="generalization",mode="optimization",factor="adaptive_stop",
              model_ids=[ids["model_id"]],trials=1,max_turns=8)
    def finish(exp,passed):
        with db.transaction() as s:
            for r in s.scalars(select(db.Run).where(db.Run.batch_id.in_(exp["batch_ids"]))):
                r.status="completed"
                r.result=dict(passed=passed,task_score=int(passed))
    dev=submit(c,dict(plan,task_set_id=g["development"]))
    assert len(dev["batch_ids"])==4
    finish(dev,True)
    hidden=submit(c,dict(plan,task_set_id=g["holdout"]))
    path="/api/experiments/"+hidden["id"]
    early=c.get(path).json()
    assert "generalization" not in early and not any(cell["depth"] for cell in early["cells"])
    assert early["cells"][-1]["harness"]["allocation"]=="dp-v2"
    finish(hidden,False)
    data=c.get(path).json()
    assert all("runs" not in cell for cell in data["cells"])
    summary=data["generalization"]
    assert summary["experiment"]==dev["id"] and all(row["gap"]==-1 for row in summary["rows"])
    assert c.post("/api/experiments/preview",json=dict(plan,task_set_id=g["holdout"])).status_code==409


def test_required_quote_and_judge_repeats(tmp_path):
    from eval_platform.experiments.diagnosis import diagnose
    from eval_platform.experiments.reviews import judge_stability
    steps=[dict(event=i,turn=i,status=200,name="quote_plan",
                quote=dict(total=100,feasible=True,confirmed=i>1)) for i in (1,2,3)]
    case=dict(passed=False,business=dict(kind="sourcing",expected=100),tools=steps[:2])
    assert diagnose(case)["code"]!="search_after_optimum"
    assert diagnose(dict(case,tools=steps))["code"]=="search_after_optimum"
    folders=[]
    for i,passed in enumerate([True,False]):
        d=tmp_path/str(i)
        d.mkdir()
        (d/"result.json").write_text(json.dumps(dict(judge_calls=["check"],passed=passed)))
        folders.append(SimpleNamespace(folder=d))
    s=SimpleNamespace(scalars=lambda query:folders)
    reviewed=[dict(run="r",execution="e")]
    assert judge_stability(s,reviewed)["rate"]==0
    folders.pop()
    assert judge_stability(s,reviewed)["rate"] is None


def test_matrix_and_interventions(setup,monkeypatch):
    c,ids,_=setup
    base=db.ROOT/".local-tmp"
    base.mkdir(exist_ok=True)
    monkeypatch.setattr(test_probes,"respond",respond)
    monkeypatch.setenv("NO_PROXY","localhost,127.0.0.1")
    with TemporaryDirectory(prefix="m8-",dir=base) as temp, ThreadingHTTPServer(("127.0.0.1",0),test_probes.LocalAgent) as server:
        monkeypatch.setattr(db,"DATA",Path(temp))
        second=db.uid()
        with db.transaction() as s:
            cfg=dict(base_url=f"http://127.0.0.1:{server.server_port}/v1",api_key="${TEST_KEY}",model_id="fake")
            opts=dict(model=cfg,judge=dict(cfg,enabled=False),prompt=dict(enabled=False))
            s.get(db.Model,ids["model_id"]).config=opts
            s.add(db.Model(id=second,name="local2",config=dict(opts,model=dict(cfg,model_id="fake2"))))
        threading.Thread(target=server.serve_forever,daemon=True).start()
        try:
            p=dict(plan(c,ids),policies=["window","adaptive"],context=dict(evolution=False,budget=160))
            multi=dict(p,model_ids=[*p["model_ids"],second],cross_models=True)
            pre=c.post("/api/experiments/preview",json=dict(multi,policies=["adaptive"],probe_runners=["native","langgraph","planact"]))
            assert pre.is_success and pre.json()["count"]==6,pre.text
            exp=submit(c,multi)
            drain()
            path="/api/experiments/"+exp["id"]
            cells=c.get(path).json()["cells"]
            assert [r["pass_rate"] for r in cells]==[0,1,0,1]
            assert cells[0]["depth"]["metered"]==1
            a,b,other,last=exp["batch_ids"]
            assert c.get(path+"/report",params=dict(baseline=a,candidate=last)).status_code==409
            assert c.get(path+"/report",params=dict(baseline=a,candidate=other)).is_success
            src=next(iter(cells[0]["runs"].values()))
            url="/api/runs/"+src["id"]+"/forks"
            body=dict(turn=3,policy="evidence",multi=True)
            pre=c.post(url+"/preview",json=body)
            assert pre.is_success and pre.json()["count"]==4,pre.text
            headers={"Preview-Hash":pre.json()["fingerprint"],"Idempotency-Key":db.uid()}
            fork=c.post(url,json=body,headers=headers)
            assert fork.is_success,fork.text
            drain()
            data=c.get("/api/experiments/"+fork.json()["id"]).json()
            assert [r["delta"] for r in data["branches"]]==[1,1,0]
            assert all(r["usage"]["known_tokens"]==50 for r in data["cells"])
        finally:
            server.shutdown()

