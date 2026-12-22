"""Real scheduler, isolated inventory service and loopback-only scripted model."""
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import time

from sqlalchemy import select

from eval_platform import db
from eval_platform.checkpoints import manifest, read_recording
from eval_platform.scheduler import Scheduler
from test_platform import setup
from test_reviews import other_client


class Agent(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def do_POST(self):
        msgs=json.loads(self.rfile.read(int(self.headers["Content-Length"])))["messages"]
        results=[json.loads(m["content"]) for m in msgs if m["role"]=="tool"]
        last=results[-1] if results else {}
        i=len(results)
        self.server.steps.append(i)
        if last.get("records"):
            delta={"content":"4 件 "+last["records"][0]["receipt"]}
        elif i==2 and "丢失回执" not in msgs[0]["content"]:
            delta={"content":"操作失败"}
        else:
            name="reserve" if i==1 else "check_order"
            args=dict(order="C48")
            if i==1:
                args.update(units=4,version=last["version"])
            delta={"tool_calls":[dict(index=0,id=f"call_{i}",type="function",
                                      function=dict(name=name,arguments=json.dumps(args)))]}
        base=dict(id="offline",object="chat.completion.chunk",created=1,model="fake")
        chunks=[dict(base,choices=[dict(index=0,delta=delta,finish_reason=None)]),
                dict(base,usage=dict(prompt_tokens=20,completion_tokens=5,total_tokens=25),
                     choices=[dict(index=0,delta={},finish_reason="stop" if "content" in delta else "tool_calls")])]
        raw=("".join("data: "+json.dumps(chunk)+"\n\n" for chunk in chunks)+"data: [DONE]\n\n").encode()
        self.send_response(200)
        self.send_header("Content-Type","text/event-stream")
        self.send_header("Content-Length",str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


def drain():
    scheduler=Scheduler()
    try:
        deadline=time.monotonic()+450
        while True:
            scheduler.tick()
            if not scheduler.active:
                break
            assert time.monotonic()<deadline
            time.sleep(.3)
        with db.transaction() as s:
            failures=[a.error for a in s.scalars(select(db.Attempt)) if a.error]
            assert not failures,failures
    finally:
        for sid,(_,aid,token,*_) in list(scheduler.active.items()):
            scheduler.finish(sid,aid,token,cancelled=True)


def test_inventory_fork(setup,monkeypatch):
    base=db.ROOT/".local-tmp"
    base.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix="f-",dir=base) as temp, ThreadingHTTPServer(("127.0.0.1",0),Agent) as server:
        monkeypatch.setattr(db,"DATA",Path(temp))
        monkeypatch.setenv("NO_PROXY","localhost,127.0.0.1")
        server.steps=[]
        threading.Thread(target=server.serve_forever,daemon=True).start()
        try:
            exercise(setup,server)
        finally:
            server.shutdown()


def exercise(setup,server):
    c,ids,_=setup
    base="/api/experiments"
    sid=c.post(base+"/regression").json()["id"]
    with db.transaction() as s:
        m=s.get(db.Model,ids["model_id"])
        cfg=dict(base_url=f"http://127.0.0.1:{server.server_port}/v1",api_key="${TEST_KEY}",model_id="fake")
        m.config=dict(model=cfg,judge=dict(cfg,enabled=True),prompt=dict(enabled=False))
        ts=s.get(db.TaskSet,sid)
        ts.task_ids=[t for t in ts.task_ids if s.get(db.Task,t).task_key=="R303"]
    plan=dict(name="offline",mode="optimization",factor="prompt",trials=1,max_turns=6,
              timeout=180,task_set_id=sid,model_ids=[ids["model_id"]])
    pre=c.post(base+"/preview",json=plan).json()
    h={"Preview-Hash":pre["fingerprint"],"Idempotency-Key":db.uid()}
    exp=c.post(base,json=plan,headers=h).json()
    drain()
    parent=c.get(base+"/"+exp["id"]).json()["cells"][0]
    source=next(iter(parent["runs"].values()))
    assert source["forkable"] and not source["passed"]
    url="/api/runs/"+source["id"]+"/forks"
    choices=c.get(url).json()
    assert len(choices["points"])==3 and "state" not in choices["points"][0]
    with other_client() as other:
        assert other.get(url).status_code==404
    body=dict(turn=3,policy="recover",trials=1)
    assert c.post(url+"/preview",json=dict(body,turn=4)).status_code==422
    assert c.post(url+"/preview",json=dict(body,policy="stop")).status_code==422
    p=c.post(url+"/preview",json=body)
    assert p.is_success,p.text
    h={"Preview-Hash":p.json()["fingerprint"],"Idempotency-Key":db.uid()}
    assert c.post(url,json=dict(body,trials=2),headers=h).status_code==409
    fork=c.post(url,json=body,headers=h).json()
    assert c.post(url,json=body,headers=h).json()==fork
    server.steps.clear()
    drain()
    assert sorted(server.steps)==[2,2,3]
    a,b=fork["batch_ids"]
    detail=c.get(base+"/"+fork["id"]).json()
    assert [v["usage"]["known_tokens"] for v in detail["cells"]]==[25,50]
    assert [v["pass_rate"] for v in detail["cells"]]==[0,1]
    with db.transaction() as s:
        origin=Path(s.get(db.Attempt,source["attempt"]).folder)
        assert len(read_recording(origin)["points"][2]["state"]["records"])==1
        for batch in detail["cells"]:
            run=next(iter(batch["runs"].values()))
            assert not run["forkable"] and run["business"]["duplicate"]==0
            path=Path(s.get(db.Attempt,run["attempt"]).folder)
            assert json.loads((path/"restored.json").read_text())["reused"]==2
    report=c.get(base+"/"+fork["id"]+"/report",params=dict(baseline=a,candidate=b)).json()
    assert report["improved"]==1
    assert report["intervention"]["repair_rate"]==1
    assert report["entries"][0]["baseline"]["diagnosis"]["code"]=="missed_refresh"
    assert report["entries"][0]["first_difference"]==2
    manifest(origin).write_text("{}",encoding="utf-8")
    assert c.post(url+"/preview",json=body).status_code==409

