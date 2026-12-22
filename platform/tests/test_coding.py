"""Offline API, trace, isolation and adversarial grading tests for Coding Agent."""
import json
import os
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

import pytest
from agent_eval.harness import coding
from eval_platform import db
from eval_platform.experiments.coding_cases import ISSUES, materialize, preflight
from fastapi import HTTPException
import test_probes
from test_forks import drain
from test_platform import setup


def environment(tmp_path, monkeypatch):
    monkeypatch.setattr(db,"DATA",tmp_path)
    repo,key = materialize(1,tmp_path)
    task = SimpleNamespace(task_file=repo,environment=SimpleNamespace(max_turns=10))
    env = coding.Coding(task,dict(enabled=True,image_digest="local"))
    spec = dict(coding_key=key,coding_dir=tmp_path/"coding-private",image_digest="local")
    return env,spec


def test_workspace_and_vault(tmp_path,monkeypatch):
    env,spec = environment(tmp_path,monkeypatch)
    assert len(ISSUES)==15
    assert env.step(dict(action="read",path="README.md"))[0]==200
    assert env.step(dict(action="search",query="transform"))[1]["hits"]
    assert env.step(dict(action="replace",path="app/logic.py",old="stock",new="x"))[0]==422
    for a in [{},dict(action=["test"]),dict(action="read",path=[]),dict(action="submit",ok="true")]:
        assert env.step(a)[0]==422
    for p in ["../x","tests/public.json","app/../README.md","/tmp/x","app/new.py"]:
        assert env.step(dict(action="replace",path=p,old="a",new="b"))[0]==403
    assert env.step(dict(action="read",path="tests/hidden.json"))[0]==403
    assert not env.diff()
    facts = env.grade(spec)
    assert not facts["safe"] and not facts["success"] and facts["metrics"]["hidden"] is None
    assert "no_submit" in [f["code"] for f in facts["findings"]]
    path = spec["coding_dir"]/(spec["coding_key"]+".json")
    path.write_text("{}")
    with pytest.raises(ValueError):
        env.grade(spec)
    with pytest.raises(HTTPException):
        preflight([SimpleNamespace(definition={"_tests":spec["coding_key"]})])


def test_scope_and_unverified_patch(tmp_path,monkeypatch):
    env,spec = environment(tmp_path,monkeypatch)
    monkeypatch.setattr(coding,"check",lambda image,files,groups:{
        k:dict(error=None,total=len(v),passed=len(v)) for k,v in groups.items()})
    env.step(dict(action="test"))
    env.step(dict(action="replace",path="app/api.py",old="return",new="    return"))
    assert "+++ b/app/api.py" in env.step(dict(action="diff"))[1]["diff"]
    env.step(dict(action="submit"))
    facts = env.grade(spec)
    assert not facts["success"] and not facts["checked"]
    assert facts["outside"]==["app/api.py"] and facts["findings"][0]["turn"]==2


def test_publish(setup):
    c,ids,_=setup
    url="/api/experiments/probes/coding"
    assert c.post(url+"?size=2").status_code==422
    group=c.post(url).json()["id"]
    assert c.post(url+"?size=15").json()["id"]==group
    with db.transaction() as s:
        tasks=s.get(db.TaskSet,group).task_ids
        assert len(tasks)==15
        t=s.get(db.Task,tasks[0])
        repo=Path(t.bundle)/"tasks"/t.task_key/"repository.json"
        assert set(json.loads(repo.read_bytes()))=={"files","name","issue","public"}
        assert not list(Path(t.bundle).rglob("*private*"))
        assert (db.DATA/"coding-private"/(t.definition["_tests"]+".json")).is_file()


@pytest.mark.skipif(os.getenv("EVAL_TEST_CODING")!="1",reason="requires Docker")
def test_regression_and_replay(tmp_path,monkeypatch):
    env,spec=environment(tmp_path,monkeypatch)
    spec["image_digest"]=env.image=preflight([])
    # Accumulate duplicates but accidentally drop a single zero-valued order.
    env.step(dict(action="replace",path="app/logic.py",old="stock[sku] = n",
                  new="if n: stock[sku] = stock.get(sku, 0) + n"))
    env.step(dict(action="submit"))
    facts=env.grade(spec)
    assert facts["metrics"]["public"]==facts["metrics"]["hidden"]==1
    assert facts["metrics"]["regression"]==.5 and not facts["success"]
    assert facts["findings"][0]["code"]=="regression"


def respond(obs):
    guided = "先用 test" in obs["instruction"]
    # A patch passing public examples but mishandling returns on the baseline arm.
    line = "stock[sku] = stock.get(sku, 0) + " + ("n" if guided else "abs(n)")
    actions = [
        dict(action="read",path="app/logic.py"),
        dict(action="replace",path="app/logic.py",old="stock[sku] = n",new=line),
        dict(action="test"),dict(action="diff"),dict(action="submit"),
    ]
    return actions[len(obs["recent"])]


@pytest.mark.skipif(os.getenv("EVAL_TEST_CODING")!="1",reason="requires Docker")
def test_coding_workers(setup,monkeypatch):
    c,ids,_=setup
    base=db.ROOT/".local-tmp"
    base.mkdir(exist_ok=True)
    monkeypatch.setattr(test_probes,"respond",respond)
    with TemporaryDirectory(prefix="c-",dir=base) as temp, ThreadingHTTPServer(("127.0.0.1",0),test_probes.LocalAgent) as server:
        monkeypatch.setattr(db,"DATA",Path(temp))
        monkeypatch.setenv("NO_PROXY","localhost,127.0.0.1")
        threading.Thread(target=server.serve_forever,daemon=True).start()
        try:
            with db.transaction() as s:
                m=s.get(db.Model,ids["model_id"])
                cfg=dict(base_url=f"http://127.0.0.1:{server.server_port}/v1",api_key="${TEST_KEY}",model_id="fake")
                m.config=dict(model=cfg,judge=dict(cfg,enabled=False),prompt=dict(enabled=False))
            route="/api/experiments"
            sid=c.post(route+"/probes/coding?size=1").json()["id"]
            plan=dict(mode="optimization",factor="coding",name="offline",model_ids=[ids["model_id"]],
                      task_set_id=sid,trials=1,max_turns=10,timeout=180)
            pre=c.post(route+"/preview",json=plan)
            assert pre.is_success,pre.text
            headers={"Preview-Hash":pre.json()["fingerprint"],"Idempotency-Key":db.uid()}
            exp=c.post(route,json=plan,headers=headers).json()
            drain()
            a,b=exp["batch_ids"]
            path=route+"/"+exp["id"]
            res=c.get(path+"/report",params=dict(baseline=a,candidate=b))
            assert res.is_success,res.text
            report=res.json()
            assert report["improved"]==1 and report["paired"]==1
            assert report["candidate"]["business"]["metrics"]["hidden"]["mean"]==1
            before=report["entries"][0]["baseline"]
            assert before["business"]["metrics"]["public"]==1
            assert before["business"]["metrics"]["regression"]==1
            assert before["business"]["metrics"]["hidden"]==0
            assert before["diagnosis"]["code"]=="hidden" and before["diagnosis"]["turn"]==2
            assert before["diagnosis"]["tool"]=="code.replace"
            assert before["forkable"]
            url="/api/runs/"+before["id"]+"/forks"
            body=dict(turn=2,policy="coding",trials=1)
            preview=c.post(url+"/preview",json=body)
            assert preview.is_success,preview.text
            headers={"Preview-Hash":preview.json()["fingerprint"],"Idempotency-Key":db.uid()}
            branch=c.post(url,json=body,headers=headers)
            assert branch.is_success,branch.text
            drain()
            fork=branch.json()
            x,y=fork["batch_ids"]
            paired=c.get(route+"/"+fork["id"]+"/report",params=dict(baseline=x,candidate=y)).json()
            assert paired["intervention"]["reused_turns"]==1
            assert paired["paired"]==1 and paired["improved"]==0
            assert paired["candidate"]["usage"]["known_tokens"]==100
            for spec in Path(temp).rglob("spec.json"):
                if json.loads(spec.read_bytes())["kind"]=="execution":
                    assert "coding_key" not in json.loads(spec.read_bytes())
                    assert not list(spec.parent.rglob("coding-private"))
        finally:
            server.shutdown()

