"""Isolated resume-project campaign. No scheduling or billable calls on plan/check."""
import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import secrets
import shutil
import signal
import sys
import tempfile
import time

from sqlalchemy import select, func
from . import db, night_budget as budget
from .catalog import file_hash, snapshot_engine
from .experiments.plan import digest, PLAN_PRICES
from .night_budget import PRICES
from .experiments.versions import STOP_ARMS
from .experiments.coding_cases import VERIFIED
from .scheduler import Scheduler
from .security import load_env, password_hash, redact
from .worker import write_json

ROOT = db.ROOT / ".local-tmp" / "n8"
CACHE = db.ROOT / ".eval-platform" / "swe-v1"
STAGES = {
    "n01": ("screen", 24, "专用停止规则拆解"),
    "context": ("screen", 54, "动态上下文三组"),
    "fork": ("screen", 12, "有真实失败才进行四分支回放"),
    "pilot": ("screen", 16, "压力采购小样"),
    "swe": ("screen", 6, "三个开源 Issue"),
    "dev": ("dev", 240, "正式开发集"),
    "hidden": ("hidden", 360, "一次性隐藏集"),
}
PHASES = tuple(budget.LIMITS)
CONFIRM = "BAILIAN-50CNY"
CUSTOM = None


def model_config(model=budget.MODEL):
    return dict(model=dict(model_id=model, base_url=budget.endpoint(),
                           api_key=budget.KEY_REF, temperature=0., extra_body=dict(budget.EXTRA)),
                judge=dict(enabled=False),prompt=dict(enabled=False),media=dict(enabled=False))


PREFIX = "resume-core-01-"
RECIPES = dict(pilot=dict(seed=121701,development=4,holdout=2,difficulty="stress"),
               formal=dict(seed=121702,development=20,holdout=30,difficulty="stress"))


def require(condition, reason):
    if not condition:
        raise budget.Pause(reason)


def request(c, path, body=None, **kwargs):
    r = c.get(path, **kwargs) if body is None else c.post(path,json=body,**kwargs)
    if not r.is_success:
        raise budget.Pause(f"{path} HTTP {r.status_code} {redact(r.text)[:240]}")
    return r.json()


def prepare_swe(root):
    target = root/"swe-v1"
    require([v["issue"].split("/")[-1] for v in VERIFIED[:3]]==["5010","33303","21845"],"开源题目顺序变化")
    for rec in VERIFIED if budget.CROSS else VERIFIED[:3]:
        directory = Path(rec["id"])
        for rel in [Path("deps.zip"), *[directory/f for f in (
                "calibration.json","repository.json","project.zip","tests.json","reference.json")]]:
            dest = target/rel
            if not dest.exists():
                dest.parent.mkdir(exist_ok=True,parents=True)
                shutil.copyfile(CACHE/rel,dest)


@contextmanager
def local_api(root, *, offline=False):
    from fastapi.testclient import TestClient
    from .api import app
    password = secrets.token_hex(18)
    with db.transaction() as s:
        user=s.scalar(select(db.User).filter_by(name="night"))
        if not user:
            user=db.User(name="night",role="admin")
            s.add(user)
        user.password=password_hash(password)
        for key,model in model_ids().items():
            m=s.get(db.Model,key)
            if m:
                require(m.config==model_config(model),"模型快照发生变化")
            else:
                s.add(db.Model(id=key,name=model,config=model_config(model)))
    token=PLAN_PRICES.set(PRICES)
    saved_key=os.environ.get('DASHSCOPE_API_KEY')
    try:
        if offline:
            os.environ['DASHSCOPE_API_KEY']='offline-preview-only'
        with TestClient(app,base_url="https://testserver") as c:
            c.headers["X-CSRF-Token"]=request(c,"/api/auth/login",dict(name="night",password=password))["csrf"]
            yield c
    finally:
        PLAN_PRICES.reset(token)
        if offline:
            if saved_key is None:
                os.environ.pop('DASHSCOPE_API_KEY',None)
            else:
                os.environ['DASHSCOPE_API_KEY']=saved_key


def generate(c,recipe):
    path="/api/generations"
    pre=request(c,path+"/preview",recipe)
    return request(c,path,recipe,headers={"Preview-Hash":pre["fingerprint"]})


def model_ids():
    if budget.CROSS:
        return {"qwen":budget.QWEN,"flash":budget.MODEL}
    return {"flash":budget.MODEL}


def plans(c):
    if CUSTOM:
        return CUSTOM.matrix(c)
    if budget.CROSS:
        from .transfer import matrix
        return matrix(c)
    day=budget.DAY
    tasks = request(c,"/api/experiments/sourcing",{})["id"]
    context = request(c,"/api/experiments/probes/context?size="+("12" if day else "6"),{})["id"]
    swe = request(c,"/api/experiments/probes/swe?size=3",{})["id"]
    pilot = generate(c,RECIPES["pilot"])
    formal = generate(c,RECIPES["formal"])
    def make(key,ts,factor,turns=8,trials=1,timeout=360,**extra):
        if day and factor=="adaptive_stop":
            extra.update(execution_guard=True)
        if day and factor=="swe":
            extra.update(policies=["base","active","guarded"])
        return dict(name=PREFIX+key,task_set_id=ts,model_ids=["flash"],mode="optimization",
                    framework="native",factor=factor,concurrency=2,max_turns=turns,
                    trials=trials,timeout=timeout,**extra)
    return {
        "n01":make("n01",tasks,"stop_ablation"),
        "context":make("context",context,"context",32,3,900,
                       policies=["window","structured","adaptive"]+(["validated"] if day else []),scenario_seed=817,
                       context=dict(length=2048,budget=160,noise=75,steps=25,evolution=True)),
        "pilot":make("pilot",pilot["development"],"adaptive_stop"),
        "swe":make("swe",swe,"swe",24,1,1200),
        "dev":make("dev",formal["development"],"adaptive_stop",trials=3),
        "hidden":make("hidden",formal["holdout"],"adaptive_stop",trials=3),
    }


def fork_body(c,eid,index=0):
    # Prefer the first real evidence-loss failure in trial order, never a passing parent.
    data=request(c,"/api/experiments/"+eid)
    candidates=[]
    for cell in data["cells"]:
        for r in cell["runs"].values():
            if r["passed"] is not False or not r["forkable"]:
                continue
            f=r["business"]
            turn=f.get("bad_turn")
            evidence=next((e for e in f["evidence"] if e["turn"]==turn),None)
            if not evidence or evidence["stage"] not in ("advance","commit"):
                continue
            missing=evidence.get("available") is False or (
                evidence["stage"]=="commit" and any(not v["retained"] for v in f["facts"]))
            candidates.append((not missing,cell["harness"]["policy"]!="window",r["trial"],r["name"],r["id"],turn))
    ordered=sorted(candidates)
    if len(ordered)<=index:
        return None
    *_,rid,turn=ordered[index]
    return "/api/runs/"+rid+"/forks",dict(turn=turn,policy="evidence",multi=True,trials=3)


def preview(c,stage,path,body):
    result=request(c,path+"/preview",body)
    require(result["count"]==STAGES[stage][1],stage+" 规模变化")
    if CUSTOM:
        CUSTOM.verify_arms(stage,result["cells"])
    elif budget.CROSS:
        from .transfer import verify_arms
        verify_arms(stage,result["cells"])
    if stage=="n01":
        cells=result["cells"]
        require(tuple(r["strategy"]["prompt"] for r in cells)==STOP_ARMS
                and len({r["strategy"]["sha256"] for r in cells})==4
                and all(r["harness"].get("allocation")=="dp-v1" for r in cells),"停止规则消融异常")
    if stage in ("pilot","dev","hidden"):
        if budget.DAY:
            require([bool(r["harness"].get("controller")) for r in result["cells"]]==[False]*3+[True]
                    and all(r["harness"].get("output_limit")==1024 for r in result["cells"]),"采购执行约束缺失")
        require([r["harness"].get("allocation") for r in result["cells"]]==[None]+["dp-v2"]*3,
                "压力采购计算器版本不符")
    return result


def existing(stage):
    with db.transaction() as s:
        return s.scalar(select(db.Experiment).where(db.Experiment.idempotency_key==PREFIX+stage))


def verify_snapshot(exp,engine):
    with db.transaction() as s:
        for bid in exp.batch_ids:
            b=s.get(db.Batch,bid)
            snap=b.snapshot
            require(snap["config"]==model_config(model_ids()[snap["model_id"]]) and snap["engine_digest"]==engine and
                    digest(snap)==b.request_hash and snap["prices"]==PRICES and
                    snap["protocol"] in ("probe-v1","sourcing-v1"),"实验快照不一致")



def n01_observations(label,entries):
    quotes=hits=continued=submitted=checked=0
    for r in entries:
        if not r.get("business"):
            continue
        f=r["business"]
        calls=[s for s in r.get("tools",[]) if s["name"]=="quote_plan"]
        quotes+=len(calls)
        submitted+=int(f["actual"] is not None)
        checked+=int(f["verified"])
        matched=[s for s in calls if (s.get("quote") or {}).get("feasible")
                 and s["quote"].get("total")==f["expected"]]
        hits+=int(bool(matched and matched[0] is calls[0]))
        if matched and matched[0].get("turn"):
            continued+=int(any((s.get("turn") or 0)>matched[0]["turn"] for s in calls))
    return dict(label=label,n=len(entries),first_optimal=hits,searched_later=continued,
                quotes=quotes,submitted=submitted,verified=checked)


def write_report(c,root,stage,exp):
    if CUSTOM:
        return CUSTOM.write_report(root,stage,exp)
    path="/api/experiments/"+exp.id
    data=request(c,path)
    count=STAGES[stage][1]
    require(sum(r["valid"] for r in data["cells"])==count,stage+" 有缺失评分")
    # Include interrupted/denied attempts in the ledger. They can make raw telemetry incomplete.
    with budget.write(root/"budget.sqlite") as conn:
        entries=conn.execute("""SELECT worker,sum(amount),sum(inputs),sum(outputs),sum(peak_extra)
            FROM calls WHERE stage=? GROUP BY worker""",(stage,)).fetchall()
    by_worker={worker:(amount,inputs,outputs) for worker,amount,inputs,outputs,_ in entries}
    with db.transaction() as s:
        for run in s.scalars(select(db.Run).where(db.Run.batch_id.in_(exp.batch_ids))):
            require(run.execution_id in by_worker and not run.result.get("judge_calls"),
                    "存在未纳入账本的执行或意外裁判请求")
            _,inputs,outputs=by_worker[run.execution_id]
            require(inputs and outputs,"成功执行缺少可核对用量")
    total=sum(r[1] for r in entries)/budget.CNY
    extra=sum(r[4] for r in entries)/budget.CNY
    reported=[r["usage"]["cost"] for r in data["cells"]]
    expected=sum(budget.charge(i or 0,o or 0,busy=budget.DAY) for _,_,i,o,_ in entries)/budget.CNY
    if budget.CROSS:
        with budget.write(root/"budget.sqlite") as conn:
            usage=conn.execute("SELECT model,sum(inputs),sum(outputs) FROM calls WHERE stage=? GROUP BY model",(stage,)).fetchall()
        expected=sum((PRICES["rates"][m]["input"]*i+PRICES["rates"][m]["output"]*o)/1e6 for m,i,o in usage)
    if all(x is not None for x in reported):
        require(abs(expected-sum(reported))<1e-6,"请求账本与报告费用不一致")
    data.update(currency="CNY", budget_with_retries_cny=total, peak_extra_cny=extra)
    if stage=="hidden":
        require(data["holdout"]["ready"] and data.get("generalization") and
                all("runs" not in cell for cell in data["cells"]),"隐藏集覆盖或配置未对齐")
    folder=root/"reports"
    folder.mkdir(exist_ok=True)
    ids=exp.batch_ids
    contrasts=[(0,j) for j in range(1,len(ids))]
    if stage in ("pilot","dev","hidden","context"):
        contrasts.append((len(ids)-2,len(ids)-1))
    if budget.DAY and stage=="context":
        contrasts.extend([(1,2),(1,3)])
    if budget.DAY and stage=="swe":
        contrasts.append((1,2))
    if budget.CROSS:
        from .transfer import contrasts_for, transfer_summary
        contrasts=contrasts_for(len(ids)//2)
        data["transfer"]=transfer_summary(data["cells"])
    observations=[]
    paired=[]
    for a,b in contrasts:
        report=request(c,path+"/report",params=dict(baseline=ids[a],candidate=ids[b]))
        require(report["unpaired"]==0 and (stage!="hidden" or not report["entries"]),"报告配对异常")
        if stage=="n01":
            for key in (["baseline","candidate"] if b==1 else ["candidate"]):
                observations.append(n01_observations(report[key]["harness"]["label"],
                                                     [r[key] for r in report["entries"]]))
        paired.append(dict(before=a,after=b,n=report["paired"],delta=report["mean_delta"],
                           improved=report["improved"],regressed=report["regressed"],
                           pass_ci=report["intervals"]["metrics"].get("passed")))
        report.update(currency="CNY", cost_basis=PRICES["basis"])
        write_json(folder/f"{stage}-{a}-{b}.json",report)
    if observations:
        write_json(folder/"n01-tools.json",observations)
    write_json(folder/(stage+".json"),data)
    return dict(id=exp.id,completed=count,currency="CNY",cost=total,peak_extra_cny=extra,paired=paired,
                groups=[dict(model=v["model"],label=v["harness"]["label"],passed=v["pass_rate"],valid=v["valid"],
                             cost=v["usage"]["cost"]) for v in data["cells"]])



def progress(exp):
    with db.transaction() as s:
        return dict(s.execute(select(db.Run.status,func.count()).where(
            db.Run.batch_id.in_(exp.batch_ids)).group_by(db.Run.status)).all())


def retry_errors(exp,allow):
    with db.transaction() as s:
        for run in s.scalars(select(db.Run).where(db.Run.batch_id.in_(exp.batch_ids),
                       db.Run.status.in_(["execution_error","grading_error"]))):
            kind="grading" if run.status=="grading_error" else "execution"
            n=s.scalar(select(func.count()).select_from(db.Attempt).filter_by(run_id=run.id,kind=kind))
            require(allow and n==1,"需核查失败尝试。仅允许显式补跑一次")
            run.status="waiting_grading" if kind=="grading" else "queued"


class CampaignScheduler(Scheduler):
    def claim(self):
        if (db.DATA/"STOP").exists():
            return None
        with db.transaction() as s:
            if s.scalar(select(db.Run).where(db.Run.status.in_(["execution_error","grading_error","cancelled"]))):
                budget.stop(db.DATA/"budget.sqlite","执行或评分异常，已停止领取任务")
                return None
        return super().claim()


def supervise(scheduler,root,stage,exp,retry):
    ledger=root/"budget.sqlite"
    require(not (root/"STOP").exists(),"已暂停")
    with db.transaction() as s:
        require(not s.scalar(select(db.Run).where(~db.Run.batch_id.in_(exp.batch_ids),
                db.Run.status!="completed")),"存在其他未完成批次")
    retry_errors(exp,retry)
    os.environ.update(EVAL_NIGHT_STAGE=stage,EVAL_NIGHT_PHASE=STAGES[stage][0],
                      EVAL_NIGHT_LEDGER=str(ledger))
    last=None
    deadline=budget.status(ledger)["deadline"]
    while True:
        stats=progress(exp)
        if budget.now()>=deadline or shutil.disk_usage(root).free<2*1024**3:
            budget.stop(ledger,"超过总时限或剩余磁盘不足 2 GiB")
        if any(k.endswith("_error") or k=="cancelled" for k in stats):
            budget.stop(ledger,"执行或评分发生基础设施错误")
        if last!=stats:
            report=dict(stage=stage,counts=stats,budget=budget.status(ledger))
            write_json(root/"progress.json",report)
            print(json.dumps(report,ensure_ascii=False),flush=True)
            last=stats
        # Stop claiming immediately. Let current workers save their final response or error.
        scheduler.stop=(root/"STOP").exists()
        scheduler.tick()
        if not scheduler.active:
            if (root/"STOP").exists():
                raise budget.Pause((root/"STOP").read_text(encoding="utf8"))
            state=progress(exp)
            require(state=={"completed":STAGES[stage][1]},f"{stage} 未完全结束 {state}")
            require(budget.status(ledger)["uncertain"]==0,"存在未结算请求")
            break
        time.sleep(.5)


def gate(stage,summary,account):
    require(not account["uncertain"] and budget.now()<account["deadline"],"尚有未结算请求或超时")
    if stage in ("dev","hidden"):
        pilot=summary["pilot"]
        require(pilot["completed"]==16 and pilot["groups"][-1]["passed"]>0,
                "条件停止组小样无通过，先检查工具链与策略")
    if stage=="hidden":
        dev=summary["dev"]
        require(dev["completed"]==240 and dev["groups"][-1]["passed"]>0,
                "开发集检查未通过，保留隐藏集")
        need=max(16.57,dev["cost"]*1.5*1.25)
        require(account.get("prior",0)+account["spent"]+account["held"]+need<=account["cap"],"余额不足以完成预计隐藏验收，保留隐藏集")


def freeze(root,values):
    path=root/"manifest.json"
    platform=Path(__file__).parent
    manifest=dict(config={k:model_config(m) for k,m in model_ids().items()} if budget.CROSS else model_config(),prices=PRICES,plans=values,stages=STAGES,
                  engine=snapshot_engine(),cap_cny=budget.CAP/budget.CNY,
                  limits_cny={k:v/budget.CNY for k,v in budget.LIMITS.items()},
                  code=digest({str(p.relative_to(platform)):file_hash(p) for p in platform.rglob("*.py")}))
    if path.exists():
        require(digest(json.loads(path.read_bytes()))==digest(manifest),"代码、配置或题集变化，拒绝续跑")
    else:
        write_json(path,manifest)
    return manifest["engine"]


def execute(c,root,scheduler,args):
    ledger=root/"budget.sqlite"
    resume=args.action=="resume"
    if resume:
        require(ledger.is_file() and (root/"runs.sqlite").is_file(),"缺少原账本或运行库")
        scheduler.recover()
        account=budget.status(ledger)
        if account["deadline"]<=budget.now():
            with budget.write(ledger) as conn:
                conn.execute("UPDATE campaign SET deadline=?",(budget.window_end(budget.now()),))
        if account["uncertain"]:
            require(args.accept_held,"存在未结算请求，先核对账单。未确认前不会自动重发")
            with budget.write(ledger) as conn:
                conn.execute("UPDATE calls SET state='held' WHERE state='pending'")
        with db.transaction() as s:
            require(not s.scalar(select(db.Slot).where(db.Slot.state!="free")),"存在未清理的槽位")
    require(ledger.is_file(),"缺少请求账本")
    if resume:
        with budget.write(ledger) as conn:
            conn.execute("update network set started=0,retry_at=0,probe=0,failures=0")
    values=plans(c)
    engine=freeze(root,values)
    # Resolve every static arm and dependency before the first paid call.
    for name,body in values.items():
        if not existing(name):
            pre=preview(c,name,"/api/experiments",body)
            require(pre["engine"]==engine,"预检引擎不一致")
    summary={}
    for stage,(phase,count,label) in STAGES.items():
        if PHASES.index(phase)>PHASES.index(args.through):
            break
        exp=existing(stage)
        if not exp:
            require(not (root/"STOP").exists(),"已暂停")
            gate(stage,summary,budget.status(ledger))
            if stage.startswith("fork"):
                branch=fork_body(c,summary["context"]["id"],int(stage[4:] or "1")-1)
                if not branch:
                    summary[stage]=dict(skipped="无可干预的失败检查点")
                    write_json(root/"summary.json",summary)
                    continue
                path,body=branch
            else:
                path,body="/api/experiments",values[stage]
            pre=preview(c,stage,path,body)
            require(not (root/"STOP").exists(),"已暂停")
            if stage=="hidden":
                require(pre.get("holdout") and pre["holdout"]["count"]==30,"隐藏集身份异常")
            gate(stage,summary,budget.status(ledger))
            request(c,path,body,headers={"Idempotency-Key":PREFIX+stage,"Preview-Hash":pre["fingerprint"]})
            exp=existing(stage)
        require(exp is not None,"实验未入库")
        verify_snapshot(exp,engine)
        done=progress(exp)=={"completed":count}
        if not done:
            supervise(scheduler,root,stage,exp,args.retry_errors)
        result=write_report(c,root,stage,exp)
        summary[stage]=result
        write_json(root/"summary.json",summary)
        print(stage, result["completed"], result["cost"], result["groups"],flush=True)
    print("本次范围结束",budget.status(ledger),flush=True)


def previous_cost():
    if CUSTOM:
        return CUSTOM.carryover()
    import sqlite3
    from contextlib import closing
    if budget.CROSS:
        from .transfer import carryover
        return carryover()
    old=db.ROOT/".local-tmp"/"n8"
    require((old/"STOP").exists(),"历史实验未暂停")
    with closing(sqlite3.connect((old/"budget.sqlite").as_uri()+"?mode=ro",uri=True)) as conn:
        require(conn.execute("select tariff from campaign").fetchone()==(budget.PRICES["version"],),"旧账本异常")
        n,amount=conn.execute("select count(*),sum(amount) from calls").fetchone()
        require(n>=1062 and amount>=1848676,"历史账本不完整")
        return amount


def run(root,args):
    load_env()
    check=args.action=="check"
    configured=bool(os.environ.get("DASHSCOPE_API_KEY","").strip())
    budget.endpoint()
    if not check:
        budget.window_end(budget.now())
        require(configured,"缺少 DASHSCOPE_API_KEY")
    require(PRICES==budget.tariff() and PRICES["currency"]=="CNY" and budget.charge(1,1)==5 and
            budget.charge(1,1,busy=True)==10,"百炼价表已变化")
    os.environ.update(EVAL_SLOTS="4",EVAL_FIXED_REAL_SAMPLE="0",
                      NO_PROXY="localhost,127.0.0.1",no_proxy="localhost,127.0.0.1")
    db.DATA=root
    root.mkdir(parents=True,exist_ok=True)
    require(shutil.disk_usage(root).free>4*1024**3,"剩余磁盘不足 4 GiB")
    if args.action=="resume":
        require((root/"runs.sqlite").is_file() and (root/"budget.sqlite").is_file(),"无可续跑记录")
        if budget.DAY:
            require(budget.status(root/"budget.sqlite")["prior"]==previous_cost()/budget.CNY,"历史账本变化")
    if args.action=="start" and (root/"runs.sqlite").exists() and not (root/"budget.sqlite").exists():
        raise budget.Pause("发现既有运行库但账本丢失，禁止重置预算")
    db.configure("sqlite:///"+str(root/"runs.sqlite"))
    scheduler=CampaignScheduler()
    scheduler.lock()
    try:
        if args.action=="start":
            require(not (root/"budget.sqlite").exists(),"本轮已创建，禁止重复启动，请查看 status")
            budget.init(root/"budget.sqlite",prior=previous_cost() if budget.DAY else 0)
        if args.action=="resume" and (root/"STOP").exists():
            (root/"STOP").rename(root/("pause-"+db.uid()+".txt"))
        db.initialize()
        if not CUSTOM:
            prepare_swe(root)
        with local_api(root,offline=check) as client:
            if check:
                for stage,body in plans(client).items():
                    pre=preview(client,stage,"/api/experiments",body)
                    print(stage,pre["count"],[x["harness"]["label"] for x in pre["cells"]])
                with db.transaction() as s:
                    require(s.scalar(select(func.count()).select_from(db.Experiment))==0,"预检出现实验记录")
                print("临时库预检，静态次数",sum(STAGES[k][1] for k in STAGES if not k.startswith("fork")),"百炼北京",list(model_ids().values()),"密钥已配置",configured)
                return
            def pause(*_):
                budget.stop(root/"budget.sqlite","用户请求暂停")
            signal.signal(signal.SIGINT,pause)
            signal.signal(signal.SIGTERM,pause)
            execute(client,root,scheduler,args)
    finally:
        scheduler.stop=True
        for sid,(_,aid,token,*_) in list(scheduler.active.items()):
            scheduler.finish(sid,aid,token,forced="调度器安全退出")
        if scheduler.lock_file:
            scheduler.lock_file.close()
        db._engine.dispose()


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    parser.add_argument("action",nargs="?",default="plan",
                        choices=["plan","check","status","stop","start","resume"])
    parser.add_argument("--through",choices=PHASES,default=PHASES[0])
    parser.add_argument("--confirm",help=f"真实运行需显式指定 {CONFIRM}")
    parser.add_argument("--retry-errors",action="store_true")
    parser.add_argument("--accept-held",action="store_true")
    args=parser.parse_args(argv)
    ledger=ROOT/"budget.sqlite"
    if args.action=="plan":
        if CUSTOM:
            CUSTOM.plan()
            return
        print("仅展示计划，百炼北京",list(model_ids().values()),"程序评分，无模型裁判。","允许忙时，含上轮费用" if budget.DAY else "北京时间 22:00–07:55 前可发请求")
        print("累计控制线 CNY", {k:v/budget.CNY for k,v in budget.LIMITS.items()})
        for key,row in STAGES.items():
            print(key,*row)
        return
    if args.action in ("stop","status"):
        if not ledger.exists():
            print("未启动")
            return
        if args.action=="stop":
            budget.stop(ledger,"用户请求暂停")
        print(budget.status(ledger))
        for name in ("progress.json","summary.json","STOP"):
            if (ROOT/name).is_file():
                print((ROOT/name).read_text(encoding="utf8"))
        return
    if args.action=="check":
        if CUSTOM:
            CUSTOM.plan()
        ROOT.parent.mkdir(parents=True,exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="n8c-",dir=ROOT.parent) as d:
            run(Path(d),args)
        return
    if args.confirm!=CONFIRM:
        parser.error("真实实验未授权，未启动")
    if args.action!="resume" and (args.retry_errors or args.accept_held):
        parser.error("补跑参数仅适用于 resume")
    run(ROOT,args)


if __name__=="__main__":
    try:
        main()
    except Exception as exc:
        print("暂停",type(exc).__name__,redact(str(exc))[:400],file=sys.stderr)
        sys.exit(2)
