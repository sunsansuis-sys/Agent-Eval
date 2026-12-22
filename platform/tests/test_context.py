"""Local-only M7 validation. The HTTP fixture never sends traffic outside loopback."""
import json
from http.server import ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
import threading

import pytest

from agent_eval.harness.context import ContextTrial, SUITE, dossier
from agent_eval.harness.context_manager import count, latest, POLICIES
from eval_platform.context_demo import trial, respond, Script
from eval_platform import db, advanced_demo
from eval_platform.experiments.report import context_frontier
from test_platform import setup
from test_advanced import submit
from test_forks import drain
import test_probes


def test_dossier_lengths_and_version_conflict():
    for n in (1024,4096,8192,16384,32768,65536):
        distractors = set()
        for position in (10,50,90):
            order, expected, _, _, text, offset = dossier(12,1,n,position,70)
            assert count(text) == n
            assert abs(offset/n - position/100) < .015
            assert latest(text, order)==expected
            distractors.add(tuple(line for line in text.splitlines() if not line.startswith(order+" ")))
        assert len(distractors)==1
    order, expected, _, _, text, _ = dossier(4,3,1024,50,100)
    assert " v2 " in text and text.index(" v2 ") > text.index(" v3 ")
    assert latest(text, order)==expected
    assert count("工单号 ABC-123")>len("工单号 ABC-123")//4


@pytest.mark.parametrize("runner", ["native","langgraph","planact"])
def test_runners_and_replay(tmp_path,runner):
    full=trial(tmp_path,3,"full",runner)
    compressed=trial(tmp_path,3,"structured",runner)
    lost=trial(tmp_path,3,"window",runner)
    assert full["success"] and compressed["success"] and not lost["success"]
    assert full["source_hash"]==compressed["source_hash"]==lost["source_hash"]
    assert compressed["metrics"]["triggered"] and not full["metrics"]["triggered"]
    assert lost["metrics"]["retained"]==0 and lost["failures"]==["决策时缺少必要证据"]
    assert len(full["usage_by_turn"])==4+(runner=="planact")
    assert full.get("planning_calls",0)==int(runner=="planact")


def test_all_families_and_policy_budget(tmp_path):
    for i in range(6):
        for key in POLICIES:
            f=trial(tmp_path,i,key,config={"tools":100,"discovery":"search","steps":25})
            assert f["evidence"][0]["stage"]=="discover"
            if i==5:
                assert len([e for e in f["evidence"] if "available" in e])==25
            assert len(f["facts"])==5
            assert f["metrics"]["acquired"]
            if key!="full":
                assert f["metrics"]["history_tokens"]<=384
            if key not in ("micro","window"):
                assert f["success"]
    assert len(SUITE["cases"])==84
    assert trial(tmp_path,4,"full",config={"tools":100})["metrics"]["tool_tokens"] > f["metrics"]["tool_tokens"]


def test_summary_hallucination_and_repair(tmp_path):
    class Incorrect(Script):
        def chat(self,messages):
            reply, usage=super().chat(messages)
            if json.loads(messages[-1].text)["stage"]=="summary":
                reply.content[0].text=json.dumps(dict(json.loads(reply.text),budget="99999"))
            return reply, usage
    bad=trial(tmp_path,0,"summary",provider=Incorrect())
    assert not bad["success"] and bad["metrics"]["summary_errors"]==1
    assert bad["metrics"]["retained"]==.8
    for mode in ("restore","evidence","placebo"):
        f=trial(tmp_path,0,"summary",provider=Incorrect(),intervention=dict(turn=5,mode=mode))
        assert f["success"]==(mode!="placebo")


def test_no_acquisition_or_oracle():
    env=ContextTrial(1,dict(policy="window"))
    assert env.expected["reference"] not in json.dumps(env.observe())
    assert env.step(dict(tool="unknown"))[0]==422
    assert not env.facts()["metrics"]["acquired"]
    assert env.facts()["metrics"]["retained"] is None
    for _ in range(3):
        env.step(respond(env.observe()[1]))
    assert env.stage=="commit"
    assert env.expected["reference"] not in json.dumps(env.observe())
    assert set(env.observe()[1]).isdisjoint({"expected","source","winner","facts"})


def plan(c,ids,kind="context",size=1):
    result=c.post(f"/api/experiments/probes/{kind}?size={size}")
    assert result.is_success,result.text
    return dict(name="M7 offline",mode="optimization",factor=kind,task_set_id=result.json()["id"],
        model_ids=[ids["model_id"]], max_turns=18,trials=1,timeout=300,scenario_seed=18)


def test_context_preview_public_material(setup):
    c, _, _ = setup
    url = "/api/harnesses/context-preview"
    for family in range(1, 7):
        result = c.post(url, params={"family": family}, json={})
        assert result.is_success, result.text
        rows = result.json()
        assert [r["id"] for r in rows] == list(range(family, 31, 6))
        for r in rows:
            env = ContextTrial(r["id"]-1, dict(policy="window"))
            assert r["history"] == env.source and r["initial"] == latest(env.source, env.order)
            assert r["tools"] == env.catalog and r["offers"] == env.offers
            assert not r["updates"] and not {"winner", "expected", "tool", "supplier"} & r.keys()
    config = dict(length=4096, position=90, noise=10, steps=25, tools=50, evolution=True)
    row = c.post(url, params={"family": 6, "seed": 7}, json=config).json()[-1]
    env = ContextTrial(29, dict(policy="structured", seed=7, context=config))
    assert row["history"] == env.source and row["position"] == 90 and row["batches"] == 25
    assert [u["after"] for u in row["updates"]] == [0, 12]
    for update in row["updates"]:
        env.revise()
        assert env.history.endswith(update["records"])
    for query in ("family=0", "family=7", "family=2&seed=-1"):
        assert c.post(url+"?"+query, json={}).status_code == 422
    assert c.post(url+"?family=1", json={"length": 1000000}).status_code == 422


def test_pick_context_cases(setup):
    c, ids, _ = setup
    cfg = dict(plan(c, ids, size=30), policies=["structured", "window"],
               context_cases=[29, 4], trials=3, fixed_context=True)
    url = "/api/experiments/preview"
    pre = c.post(url, json=cfg).json()
    assert pre["count"] == 12 and pre["per_cell"] == 6
    for patch in [dict(context_cases=[4]), dict(fixed_context=False), dict(scenario_seed=19)]:
        assert c.post(url,json=dict(cfg,**patch)).json()["fingerprint"] != pre["fingerprint"]
    for case_ids in [[], [1,1], [31], [0], [True], ["1"]]:
        assert c.post(url,json=dict(cfg,context_cases=case_ids)).status_code == 422
    small = plan(c, ids, size=6)
    assert c.post(url,json=dict(small,context_cases=[7])).status_code == 422
    assert c.post(url,json=dict(cfg,context_cases=[30],context={"steps":100})).status_code == 422
    assert c.post(url,json=dict(cfg,context_cases=[1,2,3,4,5,7],context={"steps":100})).is_success
    exp = submit(c, cfg)
    with db.transaction() as s:
        for bid in exp["batch_ids"]:
            snap = s.get(db.Batch, bid).snapshot
            assert snap["fixed_context"] and set(snap["task_ids"]) == set(snap["task_digests"])
            assert [s.get(db.Task, tid).task_key for tid in snap["task_ids"]] == ["probe-context-4","probe-context-29"]
            assert len(s.get(db.TaskSet, cfg["task_set_id"]).task_ids) == 30


def test_one_axis_only_and_snapshot(setup):
    c,ids,_=setup
    cfg=plan(c,ids,size=6)
    preview="/api/experiments/preview"
    result=c.post(preview,json=cfg)
    assert result.is_success,result.text
    assert result.json()["count"]==42
    runners=["native","langgraph","planact"]
    arm=dict(cfg,policies=["window"],probe_runners=runners)
    check=c.post(preview,json=arm).json()
    assert check["count"]==18
    assert [r["harness"]["id"] for r in check["cells"]]==runners
    assert c.post(preview,json=dict(arm,context={"position":10})).json()["fingerprint"]!=check["fingerprint"]
    for patch in [dict(probe_runners=runners),dict(context={"budget":2048}),dict(policies=["window"]),
                  dict(context={"steps":100}),dict(context={"length":17}),dict(probe_runners=["native"]*2),
                  dict(probe_runners=["native","unknown"],policies=["full"])]:
        assert c.post(preview,json=dict(cfg,**patch)).status_code==422
    assert c.post("/api/experiments/probes/context?size=3").status_code==422
    for kind in ("journey","retention","coordination"):
        legacy=plan(c,ids,kind)
        legacy["max_turns"]=38
        assert c.post(preview,json=dict(legacy,framework="langgraph")).is_success
        assert c.post(preview,json=dict(legacy,framework="planact")).status_code==422


def test_cost_frontier_missing_and_incomplete():
    def cell(name,passed,cost,tokens):
        return dict(harness=dict(label=name),runs={"t:1":dict(passed=passed,cost=cost,tokens=tokens,elapsed=2)})
    rows=[cell("full",True,2,900),cell("summary",True,1,600),cell("short",False,.3,200)]
    report=context_frontier(rows)
    assert report["unit"]=="cost" and [r["efficient"] for r in report["rows"]]==[False,True,True]
    rows[2]["runs"]["t:1"]["cost"]=None
    assert context_frontier(rows)["unit"]=="tokens"
    rows[1]["runs"]["t:1"]["passed"]=None
    assert context_frontier(rows)["unit"] is None


def test_evidence_length_matched(tmp_path):
    branches={mode:trial(tmp_path,3,"window",intervention=dict(turn=4,mode=mode))
              for mode in ("evidence","placebo")}
    assert branches["evidence"]["metrics"]["history_tokens"]==branches["placebo"]["metrics"]["history_tokens"]
    assert branches["evidence"]["success"] and not branches["placebo"]["success"]


def test_context_graph_worker_and_fork(setup,monkeypatch):
    c,ids,_=setup
    base=db.ROOT/".local-tmp"
    base.mkdir(exist_ok=True)
    monkeypatch.setattr(test_probes,"respond",lambda obs:advanced_demo.respond(obs) if "orders" in obs else respond(obs))
    monkeypatch.setenv("NO_PROXY","localhost,127.0.0.1")
    with TemporaryDirectory(prefix="ctx-",dir=base) as temp, ThreadingHTTPServer(("127.0.0.1",0),test_probes.LocalAgent) as server:
        monkeypatch.setattr(db,"DATA",Path(temp))
        with db.transaction() as s:
            cfg=dict(base_url=f"http://127.0.0.1:{server.server_port}/v1",api_key="${TEST_KEY}",model_id="fake")
            s.get(db.Model,ids["model_id"]).config=dict(model=cfg,judge=dict(cfg,enabled=False),prompt=dict(enabled=False))
        threading.Thread(target=server.serve_forever,daemon=True).start()
        try:
            exp=submit(c,dict(plan(c,ids),framework="langgraph",policies=["window","summary"]))
            drain()
            a,b=exp["batch_ids"]
            report=c.get("/api/experiments/"+exp["id"]+"/report",params=dict(baseline=a,candidate=b)).json()
            assert report["improved"]==1
            assert c.get("/api/experiments/"+exp["id"]).json()["frontier"]["unit"]=="tokens"
            pair=report["entries"][0]
            assert pair["candidate"]["business"]["metrics"]["summary_tokens"]==25
            source=pair["baseline"]
            assert source["diagnosis"]["family"]=="context"
            assert source["business"]["seed"]==18 and source["forkable"]
            url="/api/runs/"+source["id"]+"/forks"
            body=dict(turn=4,policy="evidence",trials=1)
            assert c.post(url+"/preview",json=dict(body,turn=2)).status_code==422
            pre=c.post(url+"/preview",json=body)
            assert pre.is_success,pre.text
            headers={"Preview-Hash":pre.json()["fingerprint"],"Idempotency-Key":db.uid()}
            fork=c.post(url,json=body,headers=headers)
            assert fork.is_success,fork.text
            drain()
            children=c.get("/api/experiments/"+fork.json()["id"]).json()["cells"]
            assert [v["usage"]["known_tokens"] for v in children]==[25,25]
            assert [v["pass_rate"] for v in children]==[0,1]
            for child in children:
                row=next(iter(child["runs"].values()))
                assert row["business"]["source_hash"]==source["business"]["source_hash"]
            # Reuse the existing M6 environment across both schedulers, including its process boundary.
            journey=submit(c,dict(plan(c,ids,"journey"),policies=["journal"],max_turns=36,
                                  probe_runners=["native","langgraph"]))
            drain()
            rows=c.get("/api/experiments/"+journey["id"]).json()["cells"]
            results=[next(iter(row["runs"].values()))["business"] for row in rows]
            assert len(results)==2 and results[0]["ledger"]==results[1]["ledger"]
            assert all(f["resume_proof"]["verified"] and f["success"] for f in results)
            fixed = submit(c, dict(plan(c,ids,size=6), policies=["window","structured"],
                                   context_cases=[4], fixed_context=True, trials=2))
            drain()
            cells = c.get("/api/experiments/"+fixed["id"]).json()["cells"]
            runs = [run["business"] for cell in cells for run in cell["runs"].values()]
            assert len(runs)==4 and all(r["seed"]==18 and r["family"]=="conflict" for r in runs)
            assert len({r["order"] for r in runs}) == 1
        finally:
            server.shutdown()



def test_business_cases_and_difficulty(tmp_path):
    for i in range(30, 84):
        case = SUITE["metadata"][i]
        profile = dict(policy="structured", seed=17, context=dict(length=1024, evolution=True, discovery="search"))
        env = ContextTrial(i, profile)
        assert len(env.offers) == {"简单":4, "中等":6, "困难":8}[case["level"]]
        assert env.family == case["family"] and count(env.source) == 1024
        if case["level"] == "困难":
            cost, capacity, delay, *_ = env.spec["attributes"]
            primary = {"meeting": "seats", "support": "response", "cloud": "throughput"}[env.domain]
            winning = env.offers[env.winner]
            assert any(k != env.expected["blocked"] and v[primary] == winning[primary] and
                       winning[cost] < v[cost] <= int(env.expected["budget"]) and
                       v[capacity] >= int(env.expected["qty"]) and v[delay] <= int(env.expected["deadline"])
                       for k,v in env.offers.items())
        assert "采购" not in str(env.observe())
        while not env.done:
            _, obs = env.observe()
            assert env.step(respond(obs))[0] == 200
        f = env.facts()
        assert f["success"] and f["difficulty"] == case["level"] and f["domain"] == case["domain"]
        assert f["metrics"]["updates"] == (2 if env.family == "long" else 1)
        env.submission[env.action_key] = env.expected["blocked"]
        assert not env.facts()["success"]
    for i in (42, 60, 78):
        for runner in ("native", "planact", "langgraph"):
            assert trial(tmp_path, i, "structured", runner)["success"]


def test_business_case_api(setup):
    c, ids, _ = setup
    for domain in ("meeting","support","cloud"):
        rows = c.post("/api/harnesses/context-preview", params=dict(family=4,domain=domain),json={}).json()
        assert [r["level"] for r in rows] == ["简单","中等","困难"]
        for row in rows:
            env = ContextTrial(row["id"]-1,dict(policy="structured"))
            assert row["domain"] == env.domain == domain and env.offers == row["offers"]
            assert env.source == row["history"] and not {"winner","expected"} & row.keys()
    assert c.post("/api/harnesses/context-preview?family=4&domain=bad",json={}).status_code == 422
    cfg = dict(plan(c,ids,size=84), policies=["window","structured"], context_cases=[4,31,54,84],fixed_context=True)
    url = "/api/experiments/preview"
    assert c.post(url,json=cfg).json()["count"] == 8
    assert c.post(url,json=dict(cfg,context_cases=[85])).status_code == 422
    assert c.post(url,json=dict(cfg,context_cases=[84],context={"steps":100})).status_code == 422
