"""M11: isolated 84-case, two-model campaign. No paid action by default."""
from collections import defaultdict
from contextlib import closing
import csv
import json
import sqlite3
import sys

from sqlalchemy import select
from agent_eval.harness.context import CASES, DOMAINS, FAMILIES
from . import db, night, night_budget as budget
from .experiments.intervals import estimate
from .night import require
from .security import redact
from .worker import write_json

MODELS = (budget.QWEN, budget.MODEL)
ALL = ("full", "window", "micro", "summary", "structured", "retrieve", "hybrid", "adaptive")
REFERENCE = ("full", "structured")
ROUNDS = {"survey": (42, ALL), "repeat43": (43, REFERENCE), "repeat44": (44, REFERENCE)}
CONFIG = dict(length=2048, budget=384, position=0, noise=50, steps=10, tools=20,
              discovery="all", evolution=False)
STAGES = {key: ("context84", 84 * 2 * len(policies), f"种子 {seed}，{len(policies)} 种策略")
          for key, (seed, policies) in ROUNDS.items()}
ROOT = db.ROOT / ".local-tmp" / "n11"
CONFIRM = "CONTEXT84-2016-20CNY"


def configure():
    budget.activate_context()
    night.PRICES = budget.CONTEXT_PRICES
    night.CONFIRM = CONFIRM
    night.ROOT = ROOT
    night.PREFIX = "context84-v1-"
    night.STAGES = STAGES
    night.PHASES = ("context84",)
    night.CUSTOM = sys.modules[__name__]


def carryover():
    """Read each generation once. M8's unresolved call remains fully reserved."""
    total = 0
    for folder, prices, minimum in (("n8",budget.PRICES,1848676), ("n9",budget.DAY_PRICES,20922186),
                                    ("n10",budget.CROSS_PRICES,3765509)):
        path = ROOT.parent / folder / "budget.sqlite"
        with closing(sqlite3.connect(path.as_uri()+"?mode=ro", uri=True)) as ledger:
            require(ledger.execute("select cap, tariff from campaign").fetchall() ==
                    [(budget.CAP,prices["version"])], folder+" 账本版本或限额不匹配")
            if folder != "n8":
                require(ledger.execute("select prior from circuit").fetchall()==[(total,)],
                        folder+" 历史结转不一致")
            amount, pending = ledger.execute("select sum(amount),sum(state='pending') from calls").fetchone()
            require(amount is not None and amount >= minimum and (folder == "n8" or pending == 0),
                    folder+" 费用记录缺失或仍有待结算请求")
            total += amount
    require(total < budget.CAP, "累计预算已耗尽")
    return total


def plan():
    prior = carryover()
    print("仅查看计划，未启动。百炼北京，程序判分，4 个工作槽。", *MODELS)
    for key, (_, count, label) in STAGES.items():
        print(key, label, count, "次")
    print("合计 2016 次。仅在闲时发起，忙时前 5 分钟停止。")
    print("历史占用 %.6f 元，累计上限 50 元，本轮可用上限 %.6f 元" %
          (prior/budget.CNY,min(budget.CONTEXT_CAP,budget.CAP-prior)/budget.CNY))


def matrix(client):
    require(len(CASES)==84 and len(set(x["title"] for x in CASES))==84, "题库规模或名称异常")
    task_set = night.request(client, "/api/experiments/probes/context?size=84", {})["id"]
    return {stage: dict(name=night.PREFIX+stage, task_set_id=task_set,
                        mode="optimization", framework="native", factor="context",
                        model_ids=list(night.model_ids()), cross_models=True, concurrency=2,
                        max_turns=18, timeout=1800, trials=1, fixed_context=True,
                        context_cases=list(range(1,85)), scenario_seed=seed, policies=list(policies),
                        context=dict(CONFIG))
            for stage,(seed,policies) in ROUNDS.items()}


def verify_arms(stage, cells):
    expected = [(m,p) for m in MODELS for p in ROUNDS[stage][1]]
    require([(cell["model"],cell["harness"]["policy"]) for cell in cells]==expected,
            "模型或上下文策略矩阵漂移")
    require(all(c["harness"]["id"]=="native" and c["harness"]["context"]==CONFIG
                and c["harness"]["probe"]=="context" for c in cells), "执行流程或场景参数漂移")


def save_csv(path, rows):
    temp = path.with_suffix(".csv.tmp")
    with temp.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    temp.replace(path)


def group_rates(rows, fields):
    groups = defaultdict(list)
    for row in rows:
        groups[tuple(row[k] for k in fields)].append(row)
    for key, group in sorted(groups.items()):
        passed = sum(r["passed"] for r in group)
        ci = estimate(tuple(sorted(int(r["passed"]) for r in group)), (0,1))
        yield dict(zip(fields,key), n=len(group),passed=passed,pass_rate=passed/len(group),
                   low95=ci["low"], high95=ci["high"], interval_method=ci["method"],
                   tokens=sum(r["tokens"] for r in group), cost_cny=sum(r["amount"] for r in group)/budget.CNY)


def verify_rows(stage, rows):
    seed, policies = ROUNDS[stage]
    expected = {(i,m,p) for i in range(1,85) for m in MODELS for p in policies}
    require(len(rows)==len(expected) and {(r["case_id"],r["model"],r["policy"]) for r in rows}==expected,
            "存在漏题、重复记录或实验组不匹配")
    sources = {}
    for r in rows:
        require(r["seed"]==seed and type(r["passed"]) is bool and r["source_hash"]
                and sources.setdefault(r["case_id"],r["source_hash"])==r["source_hash"],
                "同题材料、种子或评分未对齐")


def level(rate):
    return "简单" if rate >= .85 else "中等" if rate >= .50 else "困难"


def calibration(stages):
    refs = defaultdict(list)
    for stage in ROUNDS:
        verify_rows(stage, stages[stage])
        for r in stages[stage]:
            if r["policy"] in REFERENCE:
                refs[r["case_id"]].append(r)
    for case_id, records in sorted(refs.items()):
        case = CASES[case_id-1]
        require(len(records)==12 and len({r["source_hash"] for r in records})==3, "校准轮次或材料重复")
        passed = sum(r["passed"] for r in records)
        rate = passed / 12
        by_model = [sum(r["passed"] for r in records if r["model"]==model)/6 for model in MODELS]
        # Both models and both policies share one material per seed. Keep them together.
        by_seed = tuple(sum(r["passed"] for r in records if r["seed"]==seed)/4
                        for seed,_ in ROUNDS.values())
        ci = estimate(by_seed,(0,1))
        review = []
        if min(abs(rate-.85),abs(rate-.50)) <= 1/12 + 1e-9:
            review.append("临近分界")
        if abs(by_model[0]-by_model[1]) >= 1/3 - 1e-9:
            review.append("模型分歧")
        yield dict(case_id=case_id, title=case["title"], domain=DOMAINS[case["domain"]]["name"],
                   design=case["level"], passed=passed,n=12,pass_rate=rate,
                   qwen=by_model[0],deepseek=by_model[1], suggested=level(rate),
                   seed_clusters=len(by_seed), low95=ci["low"], high95=ci["high"], interval_method=ci["method"],
                   review="、".join(review) or "无需标记")


def write_report(root, stage, exp):
    """Rebuild from committed results; charge every attempt, including abandoned retries."""
    rows = []
    with budget.write(root/"budget.sqlite") as ledger:
        usage = {k:(model,amount,tokens) for k,model,amount,tokens in ledger.execute(
            "select worker,model,sum(amount),coalesce(sum(inputs+outputs),0) from calls "
            "where stage=? group by worker,model", (stage,))}
    total = sum(v[1] for v in usage.values())
    with db.transaction() as s:
        for bid in exp.batch_ids:
            snap = s.get(db.Batch,bid).snapshot
            model = snap["model_name"]
            policy = snap["harness"]["policy"]
            query = (select(db.Run,db.Task.task_key,db.Attempt.id)
                     .join(db.Task,db.Task.id==db.Run.task_id)
                     .join(db.Attempt,db.Attempt.id==db.Run.execution_id)
                     .where(db.Run.batch_id==bid,db.Attempt.kind=="execution"))
            for run, key, aid in s.execute(query):
                require(run.status=="completed" and run.trial==0 and not run.result.get("judge_calls"),
                        "存在未完成任务或意外裁判请求")
                case_id = int(key.rsplit("-",1)[1])
                case = CASES[case_id-1]
                f = run.result["business"]
                require(key==f"probe-context-{case_id}" and f["domain"]==case["domain"]
                        and f["policy"]==policy and f["family"]==case["family"]
                        and f["success"]==run.result["passed"], "判分结果与题库不匹配")
                require(aid in usage and usage[aid][0]==model and usage[aid][2]>0,"缺少有效请求账目")
                rows.append(dict(case_id=case_id,title=case["title"],domain=DOMAINS[f["domain"]]["name"],
                                 family=FAMILIES[f["family"]],level=case["level"],model=model,policy=policy,
                                 seed=f["seed"],source_hash=f["source_hash"],passed=run.result["passed"],
                                 tokens=usage[aid][2],amount=usage[aid][1],failure="、".join(f["failures"])))
    verify_rows(stage,rows)
    out = root/"reports"
    out.mkdir(exist_ok=True)
    rows.sort(key=lambda r:(r["case_id"],r["model"],r["policy"]))
    write_json(out/(stage+".json"),rows)
    groups = list(group_rates(rows,["model","policy"]))
    if stage=="survey":
        save_csv(out/"survey-overall.csv",groups)
        for fields in (["domain"],["level"],["domain","level"]):
            save_csv(out/("survey-"+"-".join(fields)+".csv"),list(group_rates(rows,["model","policy",*fields])))
    if stage=="repeat44":
        records = {k:json.loads((out/(k+".json")).read_bytes()) for k in ROUNDS}
        save_csv(out/"calibration.csv",list(calibration(records)))
    return dict(id=exp.id,completed=len(rows),currency="CNY",cost=total/budget.CNY,
                other_attempts_cny=(total-sum(r["amount"] for r in rows))/budget.CNY,groups=groups)


if __name__=="__main__":
    configure()
    try:
        night.main()
    except Exception as exc:
        print("暂停",type(exc).__name__,redact(str(exc))[:400],file=sys.stderr)
        sys.exit(2)
