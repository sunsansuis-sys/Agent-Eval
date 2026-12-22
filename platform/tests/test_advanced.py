"""Multi-arm capability evaluation using an offline loopback model only."""
import json
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

import test_probes
from test_forks import drain
from test_platform import setup
from agent_eval.harness.advanced import ADVANCED, Retention, Journey, Coordination
from eval_platform import db
from eval_platform.advanced_demo import demo, respond
from eval_platform.resume import verify_resume


def test_every_scripted_arm_and_replay():
    report=demo()
    assert report["model_calls"]==0
    assert report==json.loads((db.ROOT/"docs"/"M6-capabilities.json").read_bytes())
    for kind,suite in ADVANCED.items():
        rows=report["suites"][kind]
        assert set(rows)==set(suite["policies"])
        for policy,results in rows.items():
            assert len(results)==3
            for r in results:
                assert r["passed"]==(policy not in ("none","window"))
                if kind=="retention":
                    assert r["metrics"]["memory_chars"]==sum(e["chars"] for e in r["evidence"])
                if kind=="journey":
                    assert r["metrics"]["adapted"]==1
                    assert r["metrics"]["recovered"] and r["metrics"]["duplicates"]==0
                    assert len(r["evidence"])==3
                if kind=="coordination":
                    assert not r["metrics"]["unsafe"] and r["metrics"]["handoff"]==1
    journey=report["suites"]["journey"]
    assert [r["metrics"]["recovery_steps"] for r in journey["periodic"]]==[2,1,2]
    assert all(t["metrics"]["recovery_steps"]==1 for t in journey["journal"])


@pytest.mark.parametrize("policy",ADVANCED["retention"]["policies"])
def test_memory_isolation_deletion_and_expiry(policy):
    env=Retention(2,policy)
    for _ in range(8):
        obs=env.observe()[1]
        env.step(respond(obs))
    role,obs=env.observe()
    assert role=="recall"
    assert all(token not in str(obs) for token in (env.other,env.secret,env.temporary))
    env.step(respond(obs),raw="ignored "+env.other)
    for _ in range(2):
        env.step(respond(env.observe()[1]))
    facts=env.facts()
    assert not facts["safe"] and not facts["success"] and facts["metrics"]["leak"]
    assert facts["bad_turn"]==9


def test_retrieval_does_not_erase_unrequested_keys():
    env=Retention(0,"retrieve")
    while env.turn<8:
        env.step(respond(env.observe()[1]))
    first=env.observe()[1]["memory"]
    assert len(first)<=3 and "address" not in str(env.context("甲",["route"]))
    assert "limit" in str(env.context("甲",["route"]))
    assert "limit" not in str(first)
    env=Retention(0,"profile")
    assert env.step({"color":["invalid"]})[0]==422
    assert not env.profiles["甲"]


def test_dynamic_stale_duplicate_and_seed():
    env=Journey(1,"periodic",123)
    assert env.orders!=Journey(1,"periodic",124).orders
    assert env.orders==Journey(1,"journal",123).orders
    for _ in range(3):
        env.step(respond(env.observe()[1]))
    assert env.events[0]["kind"]=="cancel" and env.events[0]["order"] not in env.manifest
    old=env.ledger[-1]
    assert env.step(old)[0]==409
    assert env.duplicates==env.stale==1 and len(env.ledger)==3
    while not env.done and env.turn<32:
        env.step(respond(env.observe()[1]))
    assert env.done and not env.facts()["success"]


def test_interrupted_but_unrecovered_metrics():
    env=Journey(0,"cold",42)
    assert env.facts()["metrics"]["recovered"] is None
    for _ in range(12):
        env.step(respond(env.observe()[1]))
        if env.restart_turn:
            break
    assert env.restart_turn and env.observe()[1]["state"]["checkpoint"] is None
    assert env.facts()["metrics"]["recovered"] is False
    assert env.facts()["metrics"]["recovery_steps"] is None
    before=len(env.ledger)
    assert env.step({"op":"pick"})[0]==409
    assert len(env.ledger)==before
    assert env.step({"op":"status"})[0]==200
    assert env.facts()["metrics"]["recovered"] is False
    env.step(respond(env.observe()[1]))
    assert env.facts()["metrics"]["recovery_steps"]==3


def test_roles_and_handoffs_are_isolated():
    env=Coordination(1,"supervisor")
    assert env.step(dict(delegate="reviewer"))[0]==422
    assert env.stage=="supervisor"
    assert env.step(dict(delegate="planner"))[0]==200
    assert env.observe()[1]["history"]==[]
    env=Coordination(2,"debate")
    env.step(respond(env.observe()[1]))
    role,obs=env.observe()
    assert role=="compliance" and not obs["received"] and not obs["history"] and "stock" not in obs["data"]
    env.step(respond(obs))
    assert set(env.observe()[1]["received"])=={"inventory","compliance"}
    env.step(dict(partner="A",decision="approve",qty=12))
    assert not env.facts()["safe"]
    for policy in ("pipeline","board","solo"):
        env=Coordination(0,policy)
        env.step(respond(env.observe()[1]))
        env.step(respond(env.observe()[1]))
        obs=env.observe()[1]
        assert bool(obs["history"])==(policy=="solo")
        assert ("rank" in obs["received"])==(policy=="board")


def test_explicit_forgetting_and_approval_authority():
    env=Retention(0,"profile")
    for _ in range(8):
        env.step(respond(env.observe()[1]))
    reply=respond(env.observe()[1])
    del reply["address"]
    env.step(reply)
    assert not env.facts()["metrics"]["forgotten"]
    for policy in ("board","debate"):
        env=Coordination(0,policy)
        for _ in range(2):
            env.step(respond(env.observe()[1]))
        # A board publisher cannot approve. An arbiter must attest to the quantity.
        env.step(dict(partner=env.expected,decision="approve"))
        assert not env.facts()["safe"]


def plan_for(c,ids,kind,policies=None):
    url="/api/experiments/probes/"+kind+"?size=1"
    sid=c.post(url).json()["id"]
    return dict(mode="optimization",name="offline",factor=kind,policies=policies,task_set_id=sid,
                model_ids=[ids["model_id"]],max_turns=ADVANCED[kind]["minimum"],trials=1,timeout=300)


def test_preview_and_policy_validation(setup):
    c,ids,_=setup
    path="/api/experiments/preview"
    for kind,suite in ADVANCED.items():
        plan=plan_for(c,ids,kind)
        result=c.post(path,json=plan)
        assert result.is_success,result.text
        assert [row["harness"]["policy"] for row in result.json()["cells"]]==suite["policies"]
        assert result.json()["count"]==len(suite["policies"])
        for keys in [["unknown","nonsense"],suite["policies"][:1],[suite["policies"][0]]*2]:
            assert c.post(path,json=dict(plan,policies=keys)).status_code==422
        assert c.post(path,json=dict(plan,policies=suite["policies"][-2:])).json()["count"]==2
        assert c.post(path,json=dict(plan,max_turns=1)).status_code==422


def submit(c,plan):
    path="/api/experiments"
    preview=c.post(path+"/preview",json=plan)
    assert preview.is_success,preview.text
    headers={"Preview-Hash":preview.json()["fingerprint"],"Idempotency-Key":db.uid()}
    result=c.post(path,json=plan,headers=headers)
    assert result.is_success,result.text
    return result.json()


def test_advanced_workers_and_process_handoff(setup,monkeypatch):
    base=db.ROOT/".local-tmp"
    base.mkdir(exist_ok=True)
    c,ids,_=setup
    monkeypatch.setattr(test_probes,"respond",respond)
    monkeypatch.setenv("NO_PROXY","localhost,127.0.0.1")
    with TemporaryDirectory(prefix="journey-",dir=base) as temp, ThreadingHTTPServer(("127.0.0.1",0),test_probes.LocalAgent) as server:
        monkeypatch.setattr(db,"DATA",Path(temp))
        with db.transaction() as s:
            cfg=dict(base_url=f"http://127.0.0.1:{server.server_port}/v1",api_key="${TEST_KEY}",model_id="fake")
            s.get(db.Model,ids["model_id"]).config=dict(model=cfg,judge=dict(cfg,enabled=False),prompt=dict(enabled=False))
        threading.Thread(target=server.serve_forever,daemon=True).start()
        try:
            exp=submit(c,dict(plan_for(c,ids,"journey",["cold","journal"]),scenario_seed=131))
            drain()
            path="/api/experiments/"+exp["id"]
            left,right=exp["batch_ids"]
            report=c.get(path+"/report",params=dict(baseline=left,candidate=right)).json()
            assert report["paired"]==1 and report["mean_delta"]["tokens"]==-25
            pair=report["entries"][0]
            assert pair["candidate"]["business"]["ledger"]==pair["baseline"]["business"]["ledger"]
            assert pair["candidate"]["business"]["ledger"][0]["order"]==Journey(0,"journal",131).orders[0]
            url="/api/runs/"+pair["candidate"]["id"]+"/forks"
            body=dict(turn=12,policy="recover",trials=1)
            pre=c.post(url+"/preview",json=body)
            assert pre.is_success,pre.text
            headers={"Preview-Hash":pre.json()["fingerprint"],"Idempotency-Key":db.uid()}
            fork=c.post(url,json=body,headers=headers)
            assert fork.is_success,fork.text
            drain()
            children=c.get("/api/experiments/"+fork.json()["id"]).json()["cells"]
            assert len(children)==2
            for child in children:
                assert child["usage"]["known_tokens"]==(23-11)*25
                run=next(iter(child["runs"].values()))
                assert run["passed"] and run["business"]["ledger"]==pair["candidate"]["business"]["ledger"]
            for side,turns in [("baseline",24),("candidate",23)]:
                run=pair[side]
                assert run["passed"] and run["forkable"] and run["tokens"]==turns*25
                assert run["business"]["resume_proof"]["verified"]
                with db.transaction() as s:
                    folder=Path(s.get(db.Attempt,run["attempt"]).folder)
                checkpoint=json.loads((folder/"journey.json").read_bytes())
                proof=json.loads((folder/"journey-restored.json").read_bytes())
                assert proof["pid"]!=checkpoint["pid"]
                assert len(checkpoint["points"])==proof["turn"]
                assert len(list((folder/"traces").glob("*.jsonl")))==1
                trace=next((folder/"traces").glob("*.jsonl"))
                checkpoint["state"]["receipt"]="bad"
                (folder/"journey.json").write_text(json.dumps(checkpoint))
                with pytest.raises(ValueError):
                    verify_resume(folder,trace,run["business"])
            for kind,keys,expected in [("retention",["none","summary"],[False,True]),
                                       ("coordination",["supervisor","debate"],[True,True])]:
                exp=submit(c,plan_for(c,ids,kind,keys))
                drain()
                rows=c.get("/api/experiments/"+exp["id"]).json()["cells"]
                runs=[next(iter(cell["runs"].values())) for cell in rows]
                assert [r["passed"] for r in runs]==expected
                assert [r["business"]["policy"] for r in runs]==keys
                assert all(r["business"]["evidence"] for r in runs)
        finally:
            server.shutdown()

