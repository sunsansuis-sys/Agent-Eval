"""Offline only. No real scheduler, provider, production DB or campaign files."""
import csv
import os
from datetime import datetime
from types import SimpleNamespace
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import select
from eval_platform import db, night, night_budget as b, context_campaign as run


def stamp(date, clock):
    return datetime.fromisoformat(date+"T"+clock).replace(tzinfo=b.BEIJING).timestamp()


@pytest.mark.parametrize("clock,busy",[
    ("08:59",False),("09:00",True),("11:59:59",True),("12:00",False),
    ("13:59",False),("14:00",True),("17:59:59",True),("18:00",False)])
def test_hours(clock,busy):
    assert b.peak(stamp("2026-12-18",clock)) == busy


@pytest.mark.parametrize("day",["2026-12-19","2026-12-20","2026-10-01","2026-10-10",
                               "2027-02-08","2027-02-14","2027-09-15"])
def test_holidays_and_weekends(day):
    assert not b.peak(stamp(day,"11:00"))


@pytest.fixture
def isolated(monkeypatch,tmp_path):
    for module, attrs in [(b,("DAY","CROSS","CONTEXT")), (night,("PRICES","PREFIX","ROOT","STAGES","CUSTOM","CONFIRM","PHASES"))]:
        for key in attrs:
            monkeypatch.setattr(module,key,getattr(module,key))
    monkeypatch.setattr(b,"LIMITS",dict(b.LIMITS))
    monkeypatch.setattr(run,"ROOT",tmp_path/"test-only")
    for k in ("EVAL_NIGHT_STAGE","EVAL_NIGHT_PHASE","EVAL_NIGHT_LEDGER"):
        monkeypatch.setenv(k,"")
    monkeypatch.setenv("QWEN_BASE_URL","https://dashscope.aliyuncs.com/compatible-mode/v1")
    monkeypatch.setenv("DASHSCOPE_API_KEY","offline-preview-only")
    clock=[stamp("2026-12-18","21:00")]
    monkeypatch.setattr(b,"now",lambda:clock[0])
    run.configure()
    return tmp_path/"budget.sqlite",clock


def test_require_explicit_start(isolated,monkeypatch):
    monkeypatch.setattr(night,"run",lambda *a:pytest.fail("Unexpected launch"))
    monkeypatch.setattr(run,"carryover",lambda:26536371)
    night.main([])
    night.main(["status"])
    for args in (["start"],["resume"],["start","--confirm","TRANSFER-50CNY"]):
        with pytest.raises(SystemExit):
            night.main(args)
    assert not run.ROOT.exists()


def test_idle_window_and_response_boundary(isolated):
    path,clock=isolated
    day="2026-12-18"
    clock[0]=stamp(day,"12:00")
    assert b.window_end(clock[0])==stamp(day,"13:55")
    for at in ("09:00","08:55","13:59","14:30"):
        with pytest.raises(b.Pause):
            b.window_end(stamp(day,at))
    b.init(path,26536371)
    a=b.reserve(path,"survey","context84","a",2,300)
    q=b.reserve(path,"survey","context84","q",2,300,b.QWEN)
    clock[0]=stamp(day,"14:00")
    b.settle(path,q,1000,100)
    assert not (path.parent/"STOP").exists()
    b.settle(path,a,1000,100)
    assert (path.parent/"STOP").exists()
    assert b.status(path)["spent"]==pytest.approx(.0028+.00107)
    assert b.status(path)["peak_extra"]==.0014


@pytest.mark.parametrize("prior,usable",[(26536371,20000000),(35000000,15000000)])
def test_dual_cap_under_concurrency(isolated,prior,usable):
    path,_=isolated
    b.init(path,prior)
    assert b.status(path)["usable"]==usable/1e6
    room=b.charge(4096+99,b.OUTPUT,busy=True)
    with b.write(path) as c:
        c.execute("insert into calls(stage,worker,amount,state) values('survey','other',?,'held')",(usable-room,))
    def reserve(n):
        try:
            return b.reserve(path,"survey","context84",str(n),4,99)
        except b.Pause:
            return None
    with ThreadPoolExecutor(max_workers=4) as pool:
        assert sum(r is not None for r in pool.map(reserve,range(4)))==1
    assert b.status(path)["usable"]==0 and b.status(path)["uncertain"]==1
    assert (path.parent/"STOP").exists()


def test_full_offline_workflow(isolated,monkeypatch,tmp_path):
    path,_=isolated
    monkeypatch.setattr(db,"DATA",tmp_path)
    monkeypatch.setenv("EVAL_SLOTS","4")
    db.configure("sqlite:///"+str(tmp_path/"runs.sqlite"))
    db.initialize()
    b.init(path,26536371)

    class Synthetic:
        active={}
        count=0
        def recover(self):
            pass
        def tick(self):
            stage=os.environ["EVAL_NIGHT_STAGE"]
            with db.transaction() as session,b.write(path) as ledger:
                queued=select(db.Run,db.Task.task_key).join(db.Task,db.Task.id==db.Run.task_id).where(db.Run.status=="queued")
                snaps={batch.id:batch.snapshot for batch in session.scalars(select(db.Batch))}
                for r,key in session.execute(queued):
                    self.count+=1
                    snap=snaps[r.batch_id]
                    case=run.CASES[int(key.split("-")[-1])-1]
                    aid=db.uid()
                    session.add(db.Attempt(id=aid,run_id=r.id,kind="execution",number=1,status="succeeded",folder=str(tmp_path/aid)))
                    ledger.execute("insert into calls(stage,worker,amount,inputs,outputs,state,model) values(?,?,?,100,10,'paid',?)",
                                   (stage,aid,b.charge(100,10,model=snap["model_name"]),snap["model_name"]))
                    r.execution_id=aid
                    r.status="completed"
                    passed=snap["harness"]["policy"]!="window"
                    facts=dict(success=passed,domain=case["domain"],family=case["family"],policy=snap["harness"]["policy"],
                               seed=snap["scenario_seed"],source_hash=key+str(snap["scenario_seed"]),failures=[])
                    r.result=dict(passed=passed,business=facts,judge_calls=[])
                    if self.count==17:
                        b.stop(path,"synthetic interruption")
                        break

    fake=Synthetic()
    args=SimpleNamespace(action="simulate",through="context84",retry_errors=False,accept_held=False)
    with night.local_api(tmp_path,offline=True) as client:
        with pytest.raises(b.Pause,match="synthetic interruption"):
            night.execute(client,tmp_path,fake,args)
        assert fake.count==17
        (tmp_path/"STOP").rename(tmp_path/"test-pause")
        args.action="resume"
        b.reserve(path,"survey","context84","lost",1,300)
        with pytest.raises(b.Pause,match="未结算"):
            night.execute(client,tmp_path,fake,args)
        assert fake.count==17 and b.status(path)["uncertain"]==1
        args.accept_held=True
        night.execute(client,tmp_path,fake,args)
        assert b.status(path)["uncertain"]==0 and b.status(path)["held"]>0
        assert fake.count==2016
        assert b.status(path)["requests"]==2017
        with db.transaction() as s:
            assert len(list(s.scalars(select(db.Experiment))))==3
        def records(name):
            with (tmp_path/"reports"/name).open(encoding="utf-8-sig") as f:
                return list(csv.DictReader(f))
        levels=records("calibration.csv")
        assert len(levels)==84 and all(x["n"]=="12" and x["passed"]=="12" and
                                        x["seed_clusters"]=="3" and float(x["low95"])<1 for x in levels)
        stats=records("survey-domain-level.csv")
        assert len(stats)==192 and sum(int(r["n"]) for r in stats)==1344
        assert all(float(r["pass_rate"])==0 for r in stats if r["policy"]=="window")
    db._engine.dispose()


@pytest.mark.parametrize("model",run.MODELS)
@pytest.mark.parametrize("failure",["offline","partial","missing","429","503"])
def test_campaign_transport(isolated,monkeypatch,model,failure):
    path,clock=isolated
    b.init(path,26536371)
    monkeypatch.setattr(b,"time",SimpleNamespace(sleep=lambda s: clock.__setitem__(0,clock[0]+s)))
    for key,value in dict(LEDGER=str(path),PHASE="context84",STAGE="survey").items():
        monkeypatch.setenv("EVAL_NIGHT_"+key,value)
    sent=[]
    def create(**kwargs):
        sent.append(clock[0])
        if len(sent)==1:
            if failure=="offline":
                raise ConnectionRefusedError()
            if failure=="partial":
                yield SimpleNamespace(usage=None)
                raise ConnectionRefusedError()
            if failure=="missing":
                yield SimpleNamespace(usage=None)
                return
            exc=RuntimeError("mock")
            exc.status_code=int(failure)
            raise exc
        yield SimpleNamespace(usage=SimpleNamespace(prompt_tokens=50,completion_tokens=11))
    stub=SimpleNamespace(create=create)
    client=SimpleNamespace(chat=SimpleNamespace(completions=stub),base_url=b.endpoint(),
                           api_key="offline-preview-only",_client=SimpleNamespace())
    spec=dict(model_id=model,config=night.model_config(model),protocol="probe-v1",scenario="context-v1",
              fixed_context=True,trials=1,harness={"seed":42},scenario_seed=42,prices=b.tariff(),id="fake",max_turns=18)
    b.install(SimpleNamespace(client=client),spec)
    def invoke():
        return list(stub.create(model=model,stream=True,stream_options={"include_usage":True},
                                temperature=0,extra_body=b.EXTRA))
    if failure in ("partial","missing"):
        with pytest.raises((ConnectionRefusedError,b.Pause)):
            invoke()
        assert len(sent)==1 and b.status(path)["uncertain"]==1 and (path.parent/"STOP").exists()
    else:
        invoke()
        state=b.status(path)
        assert len(sent)==2 and sent[1]>sent[0] and state["spent"]==b.charge(50,11,model=model)/b.CNY
        assert (state["held"]>0)==(failure=="503")
