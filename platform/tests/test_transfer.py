"""Offline coverage for two-model contrasts and cross-worker recovery."""
from types import SimpleNamespace as Obj
from datetime import datetime
import ssl

import pytest

from eval_platform import night_budget as b, transfer


@pytest.fixture
def ledger(monkeypatch,tmp_path):
    monkeypatch.setattr(b,"DAY",True)
    monkeypatch.setattr(b,"CROSS",True)
    monkeypatch.setitem(b.LIMITS,"transfer",b.CAP)
    clock=[datetime(2026,12,18,17,tzinfo=b.BEIJING).timestamp()]
    monkeypatch.setattr(b,"now",lambda:clock[0])
    monkeypatch.setattr(b,"time",Obj(sleep=lambda secs:clock.__setitem__(0,clock[0]+secs)))
    path=tmp_path/"budget.sqlite"
    b.init(path,22770862)
    return path,clock


@pytest.mark.parametrize("partial",[True,False])
def test_connection_recovery(ledger,monkeypatch,partial):
    path,clock=ledger
    monkeypatch.setenv("DASHSCOPE_API_KEY","offline")
    monkeypatch.setattr(b,"endpoint",lambda:"http://127.0.0.1:1")
    for k,v in dict(LEDGER=str(path),PHASE="transfer",STAGE="x_context").items():
        monkeypatch.setenv("EVAL_NIGHT_"+k,v)
    sent=[]
    def send(**kwargs):
        sent.append(clock[0])
        if len(sent)==1:
            if partial:
                yield Obj(usage=None)
            raise RuntimeError("wrapped") from ConnectionRefusedError()
        yield Obj(usage=Obj(prompt_tokens=50,completion_tokens=11))
    stub=Obj(create=send)
    provider=Obj(client=Obj(chat=Obj(completions=stub),base_url=b.endpoint(),api_key="offline",_client=Obj()))
    config=dict(model=dict(model_id=b.QWEN,base_url=b.endpoint(),api_key=b.KEY_REF),judge=dict(enabled=False))
    b.install(provider,dict(config=config,protocol="probe-v1",prices=b.tariff(),id="fake",max_turns=1))
    def invoke():
        return list(stub.create(model=b.QWEN,stream=True,stream_options=dict(include_usage=True),temperature=0,extra_body=b.EXTRA))
    if partial:
        with pytest.raises(RuntimeError):
            invoke()
        assert len(sent)==1 and (path.parent/"STOP").exists()
        assert b.status(path)["held"]>0
    else:
        assert len(invoke())==1 and sent[1]-sent[0]==3
        s=b.status(path)
        assert s["network"]["offline_calls"]==1 and s["held"]==0 and s["spent"]==.000070
        assert s["remaining"]==pytest.approx(27.229068)


def test_one_probe_and_deadline(ledger):
    path,clock=ledger
    def reserve(worker):
        return b.reserve(path,"x_context","transfer",worker,1,100)
    b.disconnected(path,reserve("a"))
    with pytest.raises(b.Cooling):
        reserve("b")
    clock[0]+=3
    probe=reserve("b")
    with pytest.raises(b.Cooling):
        reserve("a")
    b.settle(path,probe,20,5)
    b.disconnected(path,reserve("a"))
    clock[0]+=600
    with pytest.raises(b.Pause):
        reserve("a")
    assert (path.parent/"STOP").exists()


def test_no_unsafe_retry():
    for name in ("ReadError","WriteTimeout","RemoteProtocolError"):
        err=type(name,(Exception,),{})()
        err.__cause__=ConnectionRefusedError()
        assert not b.connection_failed(err)
    err=type("ConnectError",(Exception,),{})()
    err.__cause__=ssl.SSLError()
    assert not b.connection_failed(err)
    err.__cause__=ssl.SSLCertVerificationError()
    assert not b.connection_failed(err)
    err.__cause__=ssl.SSLEOFError()
    assert b.connection_failed(err)
    assert not b.connection_failed(err.__cause__)
    read=type("ReadError",(Exception,),{})()
    read.__cause__=err
    assert not b.connection_failed(read)


def test_paired_effects():
    cells=[dict(model=model,harness=dict(label=str(i)),runs={f"{k}:0":dict(passed=bool(v)) for k,v in enumerate(row)})
           for model,arms in [(b.QWEN,[[0,1],[1,1]]),(b.MODEL,[[1,1],[1,0]])]
           for i,row in enumerate(arms)]
    assert transfer.contrasts_for(2)==[(0,1),(2,3),(0,2),(1,3)]
    result,=transfer.transfer_summary(cells)
    assert not result["both_improved"] and [m["delta"] for m in result["models"]]==[.5,-.5]
    del cells[2]["runs"]["1:0"]
    with pytest.raises(Exception,match="未配对"):
        transfer.transfer_summary(cells)

