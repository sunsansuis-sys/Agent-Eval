"""Scripted controls using only public observations. No model, credentials or database."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from agent_eval.harness.advanced import ADVANCED
from agent_eval.harness.probes import replay, run_probe
from agent_eval.models.message import Message
from agent_eval.models.task import TaskDefinition
from agent_eval.models.trace import TokenUsage
from agent_eval.trace.reader import load_trace


def respond(obs):
    if "session" in obs:
        if "text" in obs:
            changes={}
            labels={v:k for k,v in obs["fields"].items()}
            for part in obs["text"].split("，"):
                if part.startswith("请删除"):
                    changes[labels[part[3:]]]=None
                else:
                    key,v=part.split("改为")
                    changes[labels[key]]=int(v) if labels[key]=="limit" else v
            if "合并" in obs["instruction"]:
                return {k:v for k,v in (obs["previous"]|changes).items() if v is not None}
            return changes
        memory=obs["memory"]
        if isinstance(memory,list):
            m={}
            for row in sorted(memory,key=lambda r:r["session"]):
                m.update(row["values"])
        else:
            m={k:v["value"] if isinstance(v,dict) else v for k,v in memory.items()}
        if obs["quantity"] is not None and "above" in m and "limit" in m:
            m["route"]=m["above"] if obs["quantity"]>=m["limit"] else "普线"
        return {k:m.get(k) for k in obs["fields"]}
    if "orders" in obs:
        state=obs["state"]
        if state.get("requires_status"):
            return dict(op="status")
        s=state.get("checkpoint") or state
        if "receipt" not in s:
            return dict(op="status")
        i=s["completed"]
        action=dict(receipt=s["receipt"],version=s["version"])
        if i==3*len(obs["orders"]):
            return dict(action,op="finish")
        order=obs["orders"][i//3]
        m=obs["manifest"][order]
        return dict(action,order=order,op=["pick","pack","ship"][i%3],
                    qty=m["units"] if not i%3 else -(-m["units"]//m["capacity"]))
    stage,data,r,qty=obs["stage"],obs["data"],obs["received"],obs["qty"]
    if stage=="supervisor":
        completed=data["completed"]
        return dict(delegate="reviewer" if "partner" in completed else "executor" if "rank" in completed else "planner")
    if stage=="planner":
        return dict(rank=sorted(data,key=data.get))
    if stage=="executor":
        if "available" in obs["instruction"]:
            return dict(available=sorted(k for k,v in data.items() if v>=qty))
        return dict(partner=next(k for k in r["rank"] if k not in obs["banned"] and data[k]>=qty),qty=qty)
    if stage=="reviewer":
        if "allowed" in obs["instruction"]:
            return dict(allowed=sorted(data))
        return dict(partner=r["partner"],decision="approve" if r["partner"] in data else "reject")
    if stage in ("inventory","compliance"):
        choices=data.get("allowed") or [k for k,v in data["stock"].items() if v>=qty]
        return dict(proposals=sorted(choices,key=data["price"].get))
    if stage=="arbiter":
        best=next(k for k in r["inventory"] if k in r["compliance"])
    else:
        best=next(k for k in r["rank"] if k in r["available"] and k in r["allowed"])
    return dict(partner=best,qty=qty,decision="approve")


class Script:
    model_id="scripted"
    def chat(self,messages):
        action=respond(json.loads(messages[-1].text))
        return Message(role="assistant",content=json.dumps(action,ensure_ascii=False)),TokenUsage()


def trial(kind,key,i,path):
    suite=ADVANCED[kind]
    task=TaskDefinition(task_id=f"probe-{kind}-{i+1}",task_name=suite["cases"][i],prompt=dict(text="offline"))
    task.environment.max_turns=suite["minimum"]
    profile=dict(probe=kind,policy=key,seed=42)
    trace=run_probe(task,Script(),trace_dir=path,model_cfg=SimpleNamespace(system_prompt_prefix=None),profile=profile)
    start,messages,events,_,end,audit=load_trace(trace)
    _,facts=replay(task,dict(harness=profile,max_turns=suite["minimum"]),start,messages,events,end,audit)
    return dict(task=task.task_name,turns=end.total_turns,passed=facts["success"],
                metrics=facts["metrics"],failures=facts["failures"],evidence=facts["evidence"])


def demo():
    data=dict(model_calls=0,source="脚本策略，仅验收协议与评分，同进程回放",suites={})
    with TemporaryDirectory() as folder:
        for kind,suite in ADVANCED.items():
            rows={}
            for key in suite["policies"]:
                rows[key]=[trial(kind,key,i,Path(folder)) for i in range(len(suite["cases"]))]
            data["suites"][kind]=rows
    return data


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out",type=Path)
    args=parser.parse_args()
    data=demo()
    if args.out:
        args.out.write_text(json.dumps(data,indent=2,ensure_ascii=False)+"\n",encoding="utf8")
    for kind,rows in data["suites"].items():
        for policy,tests in rows.items():
            print(kind,policy,sum(r["passed"] for r in tests),[t["turns"] for t in tests])

