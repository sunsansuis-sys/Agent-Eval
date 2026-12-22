"""Reproducible public-data simulation, without provider settings or external calls."""
import json
from pathlib import Path
from statistics import mean
from tempfile import TemporaryDirectory

from agent_eval.graders.sourcing import exhaustive
from agent_eval.harness.allocation import propose
from .context_demo import trial
from .experiments.generation import make_cases
from .experiments.reviews import agreement, calibration


def demo():
    config = dict(length=2048,budget=160,steps=25,evolution=True,noise=75)
    seed = 817
    report = dict(source="公开记录脚本 · 离线机制验证",model_calls=0,config=config,seed=seed,
                  cases=30,rows=[],runners=[],branches=[],procurement=[])
    with TemporaryDirectory() as folder:
        def run(i,policy,runner="native",**extra):
            return trial(folder,i,policy,runner,config,seed=seed,**extra)
        for policy in ("full","window","micro","structured","hybrid","adaptive"):
            results = [run(i,policy) for i in range(report["cases"])]
            report["rows"].append(dict(policy=policy,success=sum(f["success"] for f in results),
                retained=mean(f["metrics"]["retained"] for f in results),
                stale=sum(bool(f["metrics"]["stale"]) for f in results),
                reference_input=round(mean(sum(e["reference_input"] for e in f["evidence"]) for f in results)),
                failed=[i+1 for i,f in enumerate(results) if not f["success"]]))
            if policy=="adaptive":
                report["budget"] = [dict(turn=e["turn"],**e["allocation"]) for e in results[5]["evidence"]
                                    if "allocation" in e]
        for runner in ("native","langgraph","planact"):
            rows = [run(i,"adaptive",runner) for i in range(6)]
            report["runners"].append(dict(runner=runner,success=sum(r["success"] for r in rows),n=len(rows)))
        for mode in ("natural","restore","evidence","placebo"):
            rows = [run(i,"window",intervention=None if mode=="natural" else
                        dict(mode=mode,turn=3,sustained=True)) for i in range(5,30,6)]
            report["branches"].append(dict(mode=mode,n=len(rows),success=sum(r["success"] for r in rows)))
    ids=set()
    for split,key,n in [("development",817,20),("new",818,30)]:
        cases = make_cases(key,n,"stress")
        impossible = 0
        for case in cases:
            b=case["board"]
            assert b["order"] not in ids
            ids.add(b["order"])
            p=propose(b)
            feasible=exhaustive(b)
            assert (not p and not feasible) or (p and feasible and p["total"]==min(feasible.values()))
            impossible+=int(not feasible)
        report["procurement"].append(dict(split=split,seed=key,n=n,infeasible=impossible,matched=n))
    pairs=[("pass","pass"),("pass","pass"),("pass","fail"),("fail","pass"),("fail","fail"),("unsure","fail")]
    report["synthetic_calibration"]=dict(**agreement(pairs),**calibration(pairs,len(pairs)))
    return report


if __name__=="__main__":
    target=Path(__file__).resolve().parents[1]/"docs/M8-offline.json"
    target.write_bytes((json.dumps(demo(),ensure_ascii=False,indent=2)+"\n").encode())
    print(target)
