"""M10. Cross the same tasks and harness variants with two pinned Bailian models."""
from contextlib import closing
from itertools import combinations
from statistics import fmean
import sqlite3
import sys

from . import night, night_budget as budget
from .experiments.intervals import estimate
from .security import redact

STAGES = {
    "x_context": ("transfer", 36, "6 个动态场景 × 3 策略 × 2 模型"),
    "x_purchase": ("transfer", 48, "12 个新采购订单 × 2 策略 × 2 模型"),
    "x_coding": ("transfer", 52, "13 个开源 Issue × 2 策略 × 2 模型"),
}


def configure():
    budget.activate_cross()
    night.PRICES=budget.CROSS_PRICES
    night.CONFIRM="TRANSFER-50CNY"
    night.ROOT=night.db.ROOT/".local-tmp"/"n10"
    night.PREFIX="transfer-01-"
    night.STAGES=STAGES
    night.PHASES=("transfer",)


def carryover():
    """M9's prior already includes M8. Keep all unresolved reservations."""
    root=night.db.ROOT/".local-tmp"/"n9"
    with closing(sqlite3.connect((root/"budget.sqlite").as_uri()+"?mode=ro",uri=True)) as conn:
        cap,version=conn.execute("select cap,tariff from campaign").fetchone()
        prior=conn.execute("select prior from circuit").fetchone()[0]
        n,total,pending=conn.execute("select count(*),sum(amount),sum(state='pending') from calls").fetchone()
    night.require(cap==budget.CAP and version==budget.DAY_PRICES["version"] and not pending
                  and n>=5743 and prior+total>=22770862,"旧版账本缺失、未结束或价格不匹配")
    return prior+total


def matrix(c):
    cases=night.VERIFIED
    night.require(len(cases)==13 and len({v["issue"] for v in cases})==13,"锁定的历史 Issue 发生变化")
    request=night.request
    ctx=request(c,"/api/experiments/probes/context?size=6",{})["id"]
    code=request(c,f"/api/experiments/probes/swe?size={len(cases)}",{})["id"]
    orders=night.generate(c,dict(seed=121803,development=12,holdout=2,difficulty="stress"))
    def make(stage,ts,factor,turns,**extra):
        return dict(name=night.PREFIX+stage,task_set_id=ts,model_ids=list(night.model_ids()),
                    mode="optimization",framework="native",factor=factor,cross_models=True,
                    concurrency=2,max_turns=turns,trials=1,timeout=1800,**extra)
    return {
        "x_context":make("x_context",ctx,"context",32,
                         policies=["window","structured","validated"],scenario_seed=121803,
                         context=dict(length=2048,budget=160,noise=75,steps=25,evolution=True)),
        "x_purchase":make("x_purchase",orders["development"],"adaptive_stop",8,execution_guard=True),
        "x_coding":make("x_coding",code,"swe",24,policies=["active","guarded"]),
    }


def verify_arms(stage,cells):
    width=3 if stage=="x_context" else 2
    night.require([c["model"] for c in cells]==[m for m in night.model_ids().values() for _ in range(width)],
                  "实验矩阵模型顺序不匹配")
    for a,b in zip(cells[:width],cells[width:]):
        night.require(a["harness"]==b["harness"] and a["strategy"]==b["strategy"],"模型间执行条件不同")
    h=[v["harness"] for v in cells[:width]]
    if stage=="x_purchase":
        night.require([bool(r.get("controller")) for r in h]==[False,True]
            and all(r.get("allocation")=="dp-v2" and r.get("output_limit")==1024 for r in h)
            and [r["strategy"]["prompt"] for r in cells[:width]]==["quote-stop-v2","adaptive-stop-v1"],
            "采购对照缺少控制条件")
    elif stage=="x_coding":
        night.require([bool(r.get("coding_guard")) for r in h]==[False,True]
                      and all(r["enabled"] for r in h),"代码对照策略不匹配")
    else:
        night.require([r.get("policy") for r in h]==["window","structured","validated"],"上下文对照策略不匹配")


def contrasts_for(width):
    # Compare one axis at a time. Never mix a model and strategy change in a pair.
    return [(offset+a,offset+b) for offset in (0,width) for a,b in combinations(range(width),2)]+[
        (i,i+width) for i in range(width)]


def transfer_summary(cells):
    width=len(cells)//2
    rows=[v["runs"] for v in cells]
    keys=sorted(rows[0])
    night.require(keys and all(sorted(row)==keys and all(type(v["passed"]) is bool for v in row.values())
                               for row in rows),"跨模型比较存在缺失或未配对记录")
    results=[]
    for i,j in combinations(range(width),2):
        effects=[]
        for offset in (0,width):
            diff=[int(rows[offset+j][k]["passed"])-int(rows[offset+i][k]["passed"]) for k in keys]
            effects.append(diff)
        models=[dict(model=cells[k*width]["model"],delta=fmean(d),
                     wins=d.count(1),losses=d.count(-1),interval=estimate(tuple(d),(-1,1)))
                for k,d in enumerate(effects)]
        results.append(dict(before=cells[i]["harness"]["label"],after=cells[j]["harness"]["label"],
            n=len(keys),models=models,both_improved=all(m["delta"]>0 for m in models),
            first_minus_second=estimate(tuple(a-b for a,b in zip(*effects)),(-2,2))))
    return results


if __name__=="__main__":
    configure()
    try:
        night.main()
    except Exception as exc:
        print("暂停",type(exc).__name__,redact(str(exc))[:300],file=sys.stderr)
        sys.exit(2)
