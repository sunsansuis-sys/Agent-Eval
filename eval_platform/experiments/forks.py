"""Preview and atomically submit paired interventions on a verified decision."""
from typing import Literal
from fastapi import Depends, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from .. import db
from ..catalog import verify_bundle
from ..checkpoints import checksum, commitment, eligible, read_recording
from .plan import digest, dependency
from .versions import PROMPTS
from .gates import Limits

POLICIES = {
    "restore": ("恢复历史", "本轮还原已收到的完整历史，其他决策保持原策略。"),
    "evidence": ("补回证据", "本轮从已获取的公开记录提取该任务最新字段，追加至历史。"),
    "placebo": ("等长干扰", "本轮追加与补回字段等参考 Token 长度的无关占位符。"),
    "stop": ("停止重复搜索", PROMPTS["quote-stop-v2"]),
    "verify": ("写入与回查", PROMPTS["verify-v1"]),
    "recover": ("异常恢复", "先依据最新观测确认已完成进度。丢失回执时先查询状态，不重复已完成的操作。严格按任务指定格式行动。"),
    "memory": ("记忆核验", "严格区分当前用户与其他用户。只处理明确的变更和撤销，按最新有效规则逐项核验，未知信息不要猜测。"),
    "team": ("交接核验", "只在自己负责的阶段内决策，逐项复核交接字段、数量、排序和禁运反馈。信息不完整时禁止批准。"),
    "coding": ("边界复核", "重新阅读接口契约，检查遗漏边界和旧行为，最小化补丁。修改后运行公开测试并复核差异，在预算内显式提交。"),
}


class Fork(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    turn: int = Field(ge=1, le=200)
    multi: bool = False
    policy: Literal["stop","verify","recover","memory","team","coding","restore","evidence","placebo"]
    trials: int = Field(default=1, ge=1, le=10)
    limits: Limits | None = None


def load(s, rid, user):
    run = s.get(db.Run,rid)
    b = s.get(db.Batch,run.batch_id) if run else None
    if not b or b.snapshot.get("holdout") or (b.owner!=user["id"] and user["role"]!="admin"):
        raise HTTPException(404)
    snap = b.snapshot
    if (not eligible(snap) or snap.get("fork") or run.status!="completed"
            or not (run.result or {}).get("checkpoint")):
        raise HTTPException(409,"仅支持带检查点且已评分的兼容原始实验")
    a = s.get(db.Attempt,run.execution_id)
    t = s.get(db.Task,run.task_id)
    try:
        if (not a or a.run_id!=rid or a.kind!="execution" or a.status!="succeeded"
                or snap["task_digests"][run.task_id]!=t.digest):
            raise ValueError
        rec = read_recording(a.folder)
        if (rec["attempt"]!=a.id or rec["task"]!=t.task_key or checksum(rec)!=run.result["checkpoint"]):
            raise ValueError
    except (ValueError,KeyError,TypeError,OSError) as exc:
        raise HTTPException(409,"原始检查点缺失或已变更") from exc
    return run,t,snap,rec


def options(snap):
    kind = snap["harness"].get("probe")
    if kind == "context":
        return ["evidence","restore","placebo"]
    if kind in ("retention","journey","coordination"):
        return [{"retention":"memory","journey":"recover","coordination":"team"}[kind]]
    return {"memory":["memory"],"team":["team"],"horizon":["recover"],"coding":["coding"],"swe":["coding"]}.get(
        kind, ["stop","verify"] if snap["protocol"]=="sourcing-v1" else ["recover","verify"])


def prefix_usage(points,snap):
    rows=[p.get("usage") or {} for p in points]
    if any(not u.get("input_tokens") or not u.get("output_tokens") for u in rows):
        return dict(tokens=None,cost=None)
    rates=snap["prices"]["rates"].get(snap["config"]["model"]["model_id"])
    inputs=sum(u["input_tokens"] for u in rows)
    outputs=sum(u["output_tokens"] for u in rows)
    cost=round((inputs*rates["input"]+outputs*rates["output"])/1_000_000,9) if rates else None
    return dict(tokens=inputs+outputs,cost=cost)


def prepare(s,rid,user,body):
    run,task,snap,record = load(s,rid,user)
    if body.policy not in options(snap) or body.turn>len(record["points"]):
        raise HTTPException(422,"干预与环境不匹配或轮次超出范围")
    try:
        verify_bundle(task.bundle)
        verify_bundle(db.DATA/"bundles"/snap["engine_digest"])
    except (OSError,ValueError) as exc:
        raise HTTPException(409,"冻结的任务或引擎发生变更") from exc
    if any(dependency(k)!=v for k,v in snap["dependencies"].items()):
        raise HTTPException(409,"依赖版本与源实验不一致")
    if snap.get("scenario") in ("coding-v1","swe-v1"):
        from .coding_cases import preflight
        if preflight([task]) != snap["image_digest"]:
            raise HTTPException(409,"代码执行镜像与源实验不一致")
    label,instruction = POLICIES[body.policy]
    point = record["points"][body.turn-1]
    context = snap["harness"].get("probe")=="context"
    if body.multi and len(options(snap)) < 2:
        raise HTTPException(422,"本协议只有一种干预")
    sustained = context and point["role"]=="advance"
    if sustained and not (db.DATA/"bundles"/snap["engine_digest"]/"src/agent_eval/harness/adaptive.py").is_file():
        raise HTTPException(422,"持续干预需 M8 版本的源实验")
    if context and point["role"] not in ("commit","planner","advance"):
        raise HTTPException(422,"上下文干预请选择规划或提交轮次")
    source = dict(run=rid, attempt=run.execution_id, experiment=snap["experiment_id"],
                  turn=body.turn, commitment=commitment(record,body.turn),
                  context=point["context"], environment=point["environment"],
                  passed=run.result["passed"], role=point["role"],
                  prefix=prefix_usage(record["points"][:body.turn-1],snap))
    name = f"分支 · {task.name} · 第 {body.turn} 轮 · {label}"
    plan = dict(mode="fork", name=name, source=source, model_ids=[snap["model_id"]],
                instruction=instruction, max_turns=snap["max_turns"], timeout=snap["timeout"], **body.model_dump())
    rows=[]
    branches = options(snap) if body.multi else [body.policy]
    plan.update(branches=branches, sustained=sustained)
    for key in [None,*branches]:
        arm,text = POLICIES[key] if key else ("原策略续跑","")
        row = dict(snap,task_ids=[task.id],task_digests={task.id:task.digest},factor="fork",
                   tools={task.id:snap["tools"][task.id]},trials=body.trials,
                   concurrency=1,name=name+" / "+arm,
                   harness=dict(snap["harness"],label=arm),
                   fork=dict(source,instruction="" if context else text))
        row["limits"]=plan["limits"]
        if snap["harness"].get("probe") in ("journey","context"):
            row["harness"]["seed"]=record["points"][0]["state"]["seed"]
        if context and text:
            row["harness"]["intervention"]=dict(turn=body.turn,mode=key,**({"sustained":True} if sustained else {}))
        rows.append(row)
    return plan, rows, digest([plan,rows])


def install_forks(app,auth,audit,title):
    url="/api/runs/{rid}/forks"

    @app.get(url)
    def choices(rid:str,user=Depends(auth)):
        with db.transaction() as s:
            run,task,snap,rec = load(s,rid,user)
            return dict(name=task.name, model=snap["model_name"], max_turns=snap["max_turns"],
                        policies=[dict(key=k,label=POLICIES[k][0],text=POLICIES[k][1]) for k in options(snap)],
                        points=[dict({k:p[k] for k in ("turn","role","context","environment")},
                            disabled=snap["harness"].get("probe")=="context" and p["role"] not in ("commit","planner","advance"))
                            for p in rec["points"]])

    @app.post(url+"/preview")
    def preview(rid:str,body:Fork,user=Depends(auth)):
        with db.transaction() as s:
            plan,rows,fp=prepare(s,rid,user,body)
            return dict(plan=plan,fingerprint=fp,count=len(rows)*body.trials,
                        decisions=len(rows)*body.trials*(plan["max_turns"]-body.turn+1))

    @app.post(url,status_code=201)
    def launch(rid:str,body:Fork,user=Depends(auth),idempotency_key:str=Header(min_length=8,max_length=128),
               preview_hash:str=Header(min_length=64,max_length=64)):
        key=digest([rid,body.model_dump(),preview_hash])
        def previous(s):
            old=s.scalar(select(db.Experiment).filter_by(owner=user["id"],idempotency_key=idempotency_key))
            if old and old.request_hash!=key:
                raise HTTPException(409,"幂等键已被使用")
            return old
        try:
            with db.transaction() as s:
                old=previous(s)
                if old:
                    return title(old)
                plan,rows,fp=prepare(s,rid,user,body)
                if fp!=preview_hash:
                    raise HTTPException(409,"快照或参数发生变化，请重新预检")
                ids=[db.uid() for _ in rows]
                exp=db.Experiment(id=db.uid(),owner=user["id"],name=plan["name"],plan=plan,batch_ids=ids,
                                  idempotency_key=idempotency_key,request_hash=key)
                s.add(exp)
                s.flush()
                for bid,snap in zip(ids,rows):
                    snap["experiment_id"]=exp.id
                    s.add(db.Batch(id=bid,owner=user["id"],name=snap["name"],snapshot=snap,
                                   request_hash=digest(snap),idempotency_key="exp-"+bid))
                    s.flush()
                    s.add_all(db.Run(batch_id=bid,task_id=snap["task_ids"][0],trial=i)
                              for i in range(body.trials))
                audit(s,user,"create_fork",exp.id)
                return title(exp)
        except IntegrityError:
            with db.transaction() as s:
                old=previous(s)
                if old:
                    return title(old)
            raise HTTPException(409,"分支提交冲突")

