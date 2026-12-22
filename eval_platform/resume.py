"""Durable, single-use process handoff for the dynamic fulfilment protocol."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time

from .checkpoints import checksum

PAUSED=75


def write_atomic(path, value):
    tmp=path.with_suffix(".tmp")
    with tmp.open("wb") as out:
        out.write(json.dumps(value,ensure_ascii=False,allow_nan=False).encode())
        out.flush()
        os.fsync(out.fileno())
    tmp.replace(path)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def supervise(folder):
    # The scheduler's normal slot, cancellation tree and wall deadline span both children.
    args=[sys.executable,"-m","eval_platform.worker",str(folder),"--segment"]
    def segment(*extra):
        return subprocess.run([*args,*extra],creationflags=subprocess.CREATE_NO_WINDOW if os.name=="nt" else 0).returncode
    code=segment()
    if code==PAUSED:
        path=folder/"journey.json"
        if not path.is_file():
            raise ValueError("中断点未写入")
        code=segment(digest(path))
    if code or not (folder/"result.json").exists():
        if not (folder/"result.json").exists():
            raise RuntimeError("长程子进程在已知断点之外退出，未自动重发模型请求")
        return 1
    return 0


class Resume:
    def __init__(self,folder,spec,recorder,expected=None):
        self.folder=folder
        self.binding=checksum(spec)
        self.recorder=recorder
        self.expected=expected
        self.restoring=expected is not None

    def pause(self,env,trace_id,path,elapsed):
        if self.restoring or (self.folder/"journey.json").exists():
            raise ValueError("重复中断")
        payload=dict(version=1,binding=self.binding,trace=trace_id,prefix=digest(path),
                     length=path.stat().st_size,state=vars(env),points=self.recorder.record["points"],
                     elapsed=elapsed,paused=time.monotonic(),pid=os.getpid())
        write_atomic(self.folder/"journey.json",payload)
        raise SystemExit(PAUSED)

    def restore(self,env,observe,transition):
        from agent_eval.trace.reader import load_trace
        file=self.folder/"journey.json"
        if digest(file)!=self.expected or (self.folder/"journey-restored.json").exists():
            raise ValueError("恢复文件已变动或已使用")
        data=json.loads(file.read_bytes())
        if data["version"]!=1 or data["binding"]!=self.binding or data["pid"]==os.getpid():
            raise ValueError("中断点不属于本次执行或进程没有切换")
        path=self.folder/"traces"/(data["trace"]+".jsonl")
        if digest(path)!=data["prefix"]:
            raise ValueError("中断前轨迹不一致")
        start,messages,events,_,end,audit=load_trace(path)
        points=data["points"]
        if (end or audit or start.trace_id!=data["trace"] or len(messages)!=2*len(points)
                or len(events)!=len(points) or not points):
            raise ValueError("恢复证据不完整")
        inputs=outputs=0
        for i,(event,point) in enumerate(zip(events,points)):
            role,expected=observe(env)
            prompt,reply=messages[2*i:2*i+2]
            if (point["turn"]!=i+1 or point["role"]!=role or prompt.message!=expected
                    or checksum(point["state"])!=point["environment"]
                    or checksum(vars(env))!=point["environment"]):
                raise ValueError("恢复前决策状态不一致")
            evidence=transition(env,role,reply.message)
            if any(getattr(event,k)!=v for k,v in evidence.items()):
                raise ValueError("恢复前动作与回执不一致")
            inputs+=reply.usage.input_tokens
            outputs+=reply.usage.output_tokens
        if env.turn!=env.restart_turn or checksum(vars(env))!=checksum(data["state"]):
            raise ValueError("断点账本校验失败")
        # Restore exact mutable state only after validating it against the durable event log.
        vars(env).update(data["state"])
        self.recorder.record["points"]=points
        downtime=time.monotonic()-data["paused"]
        write_atomic(self.folder/"journey-restored.json",dict(checkpoint=self.expected,turn=env.turn,
                     pid=os.getpid(),seconds=downtime,state=checksum(vars(env))))
        return start.trace_id,path,inputs,outputs,data["elapsed"]+downtime


def verify_resume(source,trace,facts):
    turn=facts["restart_turn"]
    if turn is None:
        return
    file=source/"journey.json"
    data=json.loads(file.read_bytes())
    proof=json.loads((source/"journey-restored.json").read_bytes())
    original=json.loads((source/"spec.json").read_bytes())
    prefix=Path(trace).read_bytes()[:data["length"]]
    if (data["binding"]!=checksum(original) or proof["checkpoint"]!=digest(file)
            or proof["pid"]==data["pid"] or proof["turn"]!=turn or data["state"]["turn"]!=turn
            or checksum(data["state"])!=proof["state"] or hashlib.sha256(prefix).hexdigest()!=data["prefix"]
            or data["state"]["ledger"]!=facts["ledger"][:len(data["state"]["ledger"])]):
        raise ValueError("进程恢复证据校验失败")
    facts["resume_proof"]=dict(turn=turn,verified=True,checkpoint=proof["checkpoint"],seconds=proof["seconds"])

