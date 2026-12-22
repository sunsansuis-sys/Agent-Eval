"""SWE-bench subsetting, provenance and opt-in local Docker integration."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from http.server import ThreadingHTTPServer
import shutil
import threading

import pytest
import test_probes
from test_forks import drain
from test_platform import setup
from agent_eval.harness.swe import Historical, apply_patch, outcomes
from agent_eval.models.task import TaskDefinition
from eval_platform import db
from eval_platform.experiments.coding_cases import VERIFIED


def test_patch_offsets_and_duplicate_outcomes():
    patch="diff --git a/x b/x\n--- a/x\n+++ b/x\n@@ -1,2 +1,2 @@\n context\n-old\n+new\n"
    assert apply_patch({"x":"header\ncontext\nold\n"},patch)=={"x":"header\ncontext\nnew\n"}
    with pytest.raises(ValueError):
        apply_patch({"x":"missing\n"},patch)
    with pytest.raises(ValueError):
        apply_patch({"x":"a\ncontext\nold\ncontext\nold\n"},patch)
    report=dict(events=[["passed",["good"]],["passed",["dup"]],["failed",["dup"]]])
    assert outcomes(report,["good","dup","missing"])=={"good":"passed","dup":"missing","missing":"missing"}


def test_offline_evidence():
    evidence=json.loads((db.ROOT/"docs/M6-verified-results.json").read_bytes())
    assert evidence["model_calls"]==0
    assert 10<=len(VERIFIED)<=20
    assert len(set(t["issue"] for t in VERIFIED))==len(VERIFIED)
    assert len(set(t["repo"] for t in VERIFIED))==3
    for trial,item in zip(evidence["results"],VERIFIED,strict=True):
        assert trial["instance"]==item["id"] and trial["base_commit"]==item["base"]
        assert trial["verified"] and trial["issue"]==item["issue"]
        assert trial["base"]["rc"]==1 and trial["gold"]["rc"]==trial["public"]["rc"]==0
        if item.get("base_exception"):
            assert trial["base_exception"]==item["base_exception"]
        assert trial["base"]["fail_to_pass"]==["error" if item.get("base_exception") else "failed"]*item["fail"]
        assert trial["gold"]["fail_to_pass"]==["passed"]*item["fail"]
        for stage in ["base","gold","public"]:
            assert trial[stage]["pass_to_pass"]==["passed"]*item["keep"]


def respond(obs):
    assert "test_empty_name_not_allowed" not in json.dumps(obs)
    guided="最小修复" in obs["instruction"]
    path="src/flask/blueprints.py"
    old='        if "." in name:'
    new=('        if not name:\n            raise ValueError("\'name\' may not be empty.")\n\n' if guided
         else '        # Missing check\n')+old
    steps=[dict(action="tree",path="src/flask/"),dict(action="search",query="in name:"),
           dict(action="read",path=path,start="185"),dict(action="replace",path=path,old=old,new=new),
           dict(action="test"),dict(action="diff"),dict(action="submit")]
    return steps[24-obs["turns_left"]]


@pytest.mark.skipif(os.getenv("EVAL_TEST_SWE")!="1", reason="prepared local SWE assets and Docker required")
def test_historical_workers(setup,monkeypatch):
    c,ids,_=setup
    base=db.ROOT/".local-tmp"
    base.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix="sw-",dir=base) as temp, ThreadingHTTPServer(("127.0.0.1",0),test_probes.LocalAgent) as server:
        monkeypatch.setattr(db,"DATA",Path(temp))
        monkeypatch.setattr(test_probes,"respond",respond)
        monkeypatch.setenv("NO_PROXY","localhost,127.0.0.1")
        route="/api/experiments"
        url=route+"/probes/swe"
        assert c.post(url+"?size=1").status_code==409
        upstream=db.ROOT/".eval-platform/swe-v1"
        shutil.copytree(upstream,db.DATA/"swe-v1",ignore=shutil.ignore_patterns("upstream","reference.json"))
        full=c.post(url)
        assert full.is_success,full.text
        sid=c.post(url+"?size=1").json()["id"]
        with db.transaction() as s:
            assert len(s.get(db.TaskSet,full.json()["id"]).task_ids)==len(VERIFIED)
            task=s.get(db.Task,s.get(db.TaskSet,sid).task_ids[0])
            folder=Path(task.bundle)/"tasks"/task.task_key
            assert {p.name for p in folder.iterdir()}=={"repository.json","project.zip","deps.zip","task.yaml"}
            env=Historical(TaskDefinition.from_yaml(folder/"task.yaml"),dict(image_digest="local",enabled=True))
            assert env.step(dict(action="read",path="../tests.json"))[0]==403
            assert env.step(dict(action="replace",path="tests/test_blueprints.py",old="import",new="x"))[0]==403
            assert not env.changed() and "_source" not in env.checkpoint()
            cfg=dict(base_url=f"http://127.0.0.1:{server.server_port}/v1",api_key="${TEST_KEY}",model_id="fake")
            s.get(db.Model,ids["model_id"]).config=dict(model=cfg,judge=dict(cfg,enabled=False),prompt=dict(enabled=False))
        plan=dict(mode="optimization",factor="swe",name="offline",model_ids=[ids["model_id"]],
                  task_set_id=sid,trials=1,max_turns=24,timeout=300)
        preview=c.post(route+"/preview",json=plan)
        assert preview.is_success,preview.text
        threading.Thread(target=server.serve_forever,daemon=True).start()
        try:
            headers={"Preview-Hash":preview.json()["fingerprint"],"Idempotency-Key":db.uid()}
            exp=c.post(route,json=plan,headers=headers).json()
            drain()
            a,b=exp["batch_ids"]
            report=c.get(route+"/"+exp["id"]+"/report",params=dict(baseline=a,candidate=b)).json()
            pair=report["entries"][0]
            assert pair["baseline"]["diagnosis"]["turn"]==4, pair["baseline"]["diagnosis"]
            assert pair["baseline"]["diagnosis"]["code"]=="hidden"
            assert pair["candidate"]["business"]["results"]["regression"]["passed"]==59
            assert report["paired"]==report["improved"]==1
            assert "test_empty_name_not_allowed" not in json.dumps(report)
        finally:
            server.shutdown()

