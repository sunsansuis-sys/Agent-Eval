import json
import pytest
from pydantic import ValidationError
from types import SimpleNamespace
from eval_platform.checkpoints import Decisions, checksum, commitment, manifest
from eval_platform.experiments.diagnosis import diagnose, align, analyse
from eval_platform.experiments.gates import Limits, evaluate
from eval_platform.experiments.reviews import agreement, stability
from eval_platform.experiments.report import comparison
from agent_eval.models.message import Message
from agent_eval.models.trace import TokenUsage
from test_platform import setup


def step(event,name,**kw):
    return dict(event=event,name=name,status=200,**kw)


def test_alignment_and_clusters():
    a=[step(1,"read"),step(2,"write",args="a"),step(3,"check",outcome="b")]
    b=[step(1,"read"),step(2,"refresh"),step(3,"write",args="c"),step(4,"check",outcome="x")]
    assert [v["kind"] for v in align(a,b)]==["same","added","arguments","outcome"]
    assert align([],[])==[]
    repeated=[step(i,"quote",args=str(i)) for i in (1,2,3)]
    assert [v["kind"] for v in align(repeated,repeated[::2])]==["same","removed","same"]
    assert len(align([a[0]]*350,[a[0]]*350))==350
    fail=dict(passed=False,tools=a,findings=[dict(code="parameters",events=[2],summary="bad")])
    good=dict(passed=True,tools=b)
    entries=[dict(key=i,baseline=fail.copy(),candidate=good.copy()) for i in range(3)]
    result=analyse(entries)
    assert len(result["clusters"])==1 and result["clusters"][0]["count"]==3
    assert entries[0]["first_difference"]==1 and entries[0]["baseline"]["diagnosis"]["event"]==2
    assert diagnose(dict(passed=False))["family"]=="unknown"
    assert diagnose(dict(passed=None,status="grading_error"))["family"]=="grading"
    assert diagnose(dict(passed=None,status="queued")) is None


def test_archive(setup):
    c,_,_=setup
    result=c.get("/api/harnesses/diagnosis").json()
    assert len(result["entries"])==18
    assert result["diagnostics"]["count"]==18
    assert result["diagnostics"]["clusters"][0]["code"]=="search_after_optimum"
    item=result["entries"][0]
    assert item["candidate"]["diagnosis"] is None
    assert len(item["baseline"]["diagnosis"]["evidence"])==2


def test_gate_no_missing_as_zero():
    from eval_platform.check_gate import decision
    a=dict(passed=False,score=.1,cost=.5,tokens=80,safety=1,elapsed=2)
    b=dict(passed=True,score=1.,cost=.6,tokens=88,safety=1,elapsed=2.2)
    policy=Limits(cost_growth=20,pass_drop=0,latency_growth=10,safety_violations=0,tokens_growth=10)
    assert evaluate([(a,b)],1,policy)["status"]=="ok"
    assert evaluate([(a,dict(b,safety=0))],1,policy)["status"]=="regression"
    assert evaluate([(a,dict(b,cost=None))],1,policy)["status"]=="incomplete"
    assert evaluate([(dict(a,cost=0),b)],1,policy)["status"]=="incomplete"
    assert evaluate([(a,b)],2,policy)["status"]=="incomplete"
    for value in [{},{"cost_growth":-1},{"regressions":1.2},{"pass_drop":101},{"score_drop":float("nan")}]:
        with pytest.raises(ValidationError):
            Limits(**value)
    cells=[dict(id=k,runs={"1:0":r}) for k,r in (("a",a),("b",b))]
    data=dict(id="id",created="",name="test",plan={"limits":{"cost_growth":15}},cells=cells)
    report=comparison(data,"a","b",None,Limits(cost_growth=25))
    assert report["gate"]=="regression" and report["simulation"]["status"]=="ok"
    assert decision(report)==1 and decision(dict(report,unpaired=1))==2
    assert decision(comparison(dict(data,plan={}),"a","b",None))==0
    hidden=comparison(dict(data,holdout={"ready":True}),"a","b",None)
    assert hidden["diagnostics"] is None and not hidden["entries"]


def test_judge_metrics():
    result=agreement([("pass","pass")]*2+[("fail","pass"),("fail","fail"),("unsure","pass")])
    assert result["accuracy"]==.75 and result["precision"]==pytest.approx(2/3)
    assert result["recall"]==1 and result["f1"]==.8 and result["false_pass_rate"]==.5
    assert agreement([])["precision"] is None
    assert stability(None,[])["rate"] is None


def test_prefix_price():
    from eval_platform.experiments.forks import prefix_usage
    snap=dict(config=dict(model=dict(model_id='mock')),prices=dict(rates={'mock':dict(input=1,output=2)}))
    p=dict(usage=dict(input_tokens=8,output_tokens=2))
    assert prefix_usage([p,p],snap)==dict(tokens=20,cost=.000024)
    assert prefix_usage([{}],snap)==dict(tokens=None,cost=None)


def test_probe_fork_checks_every_input(tmp_path):
    from agent_eval.harness.probes import run_probe
    from agent_eval.models.task import TaskDefinition
    from test_probes import Fake
    task=TaskDefinition(task_id="probe-memory-1",task_name="probe",prompt={"text":"test"})
    profile=dict(probe="memory",enabled=True)
    def run(path,provider,spec):
        (path/"workspace").mkdir(parents=True)
        bound=Decisions(task,spec,path,provider,None)
        run_probe(task,provider,trace_dir=path/"traces",model_cfg=SimpleNamespace(system_prompt_prefix=None),profile=profile)
        bound.finish()
    src=tmp_path/"origin"
    run(src,Fake(),dict(id="source"))
    recording=json.loads(manifest(src).read_text(encoding="utf-8"))
    fork=dict(attempt="source",turn=4,commitment=commitment(recording,4),instruction="核对记忆")
    spec=dict(id="new",fork_source=src,fork=fork)
    class Once(Fake):
        calls=0
        def chat(self,messages,tools=None):
            self.calls+=1
            assert self.calls==1 and "核对记忆" in messages[0].text
            return super().chat(messages)
    agent=Once()
    run(tmp_path/"ok",agent,spec)
    assert agent.calls==1
    recording["points"][1]["context"]="different"
    manifest(src).write_text(json.dumps(recording),encoding="utf8")
    with pytest.raises(ValueError,match="预检快照"):
        run(tmp_path/"changed",Once(),spec)
    fork["commitment"]=commitment(recording,4)
    with pytest.raises(ValueError,match="第 2 轮"):
        run(tmp_path/"drift",Once(),spec)

