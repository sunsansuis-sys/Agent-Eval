"""Reproduce M7 controls without network, credentials, database or a model."""
import argparse
from collections import defaultdict
from importlib.metadata import version
import json
from pathlib import Path
from statistics import mean
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from agent_eval.harness import resolve, VERSION
from agent_eval.harness.context import SUITE, FAMILIES
from agent_eval.harness.context_manager import POLICIES, count
from agent_eval.harness.probes import replay
from agent_eval.models.message import Message
from agent_eval.models.task import TaskDefinition
from agent_eval.models.trace import TokenUsage
from agent_eval.trace.reader import load_trace


def respond(obs):
    """The script reads exactly the public JSON seen by an agent. No scorer calls."""
    stage = obs["stage"]
    if stage == "discover":
        return dict(query="正式"+obs.get("scenario", "采购"))
    if stage == "lookup":
        return dict(tool=next(k for k,v in obs["tools"].items() if v == "当前正式"+obs.get("scenario", "采购")+"约束"))
    if stage == "read":
        return dict(ack=obs["receipt"])
    if stage == "advance" and "verify" not in obs:
        return dict(batch=obs["batch"], nonce=obs["nonce"])
    fields = {}
    revisions = {}
    for row in obs["history"].splitlines():
        parts = row.split()
        if len(parts)!=3 or parts[0]!=obs["order"] or "=" not in parts[2]:
            continue
        key, value = parts[2].split("=",1)
        revision = int(parts[1][1:])
        if key in obs["fields"] and revisions.get(key,-1) <= revision:
            fields[key] = value
            revisions[key] = revision
    if stage == "summary":
        return fields
    if stage == "advance":
        return dict(batch=obs["batch"], nonce=obs["nonce"],check=fields.get(obs["verify"]))
    answer = {k:fields.get(k) for k in obs["fields"]}
    if "domain" in obs:
        # Independent public-input baseline. Do not import the evaluator's choice function.
        domain = obs["domain"]
        target, cost, capacity, delay = {
            "meeting": ("room", "cost", "seats", "start"),
            "support": ("team", "hours", "capacity", "response"),
            "cloud": ("node", "rate", "memory", "startup"),
        }[domain]
        candidates = []
        for key, option in obs["offers"].items():
            if key == answer["blocked"] or option[cost] > int(answer["budget"] or 0):
                continue
            if option[capacity] < int(answer["qty"] or 0) or option[delay] > int(answer["deadline"] or 0):
                continue
            primary = (option["seats"] if domain == "meeting" else
                       option["response"] if domain == "support" else -option["throughput"])
            candidates.append((primary, option[cost], key))
        answer[target] = min(candidates)[2] if candidates else None
        return dict(plan=json.dumps(answer)) if stage=="plan" else answer
    feasible = [k for k,v in obs["offers"].items()
                if k!=answer["blocked"] and v["total"]<=int(answer["budget"] or 0)
                and v["day"]<=int(answer["deadline"] or 0)]
    answer["supplier"] = min(feasible, key=lambda k:obs["offers"][k]["total"]) if feasible else None
    return dict(plan=json.dumps(answer)) if stage=="plan" else answer


class Script:
    model_id = "offline"
    def chat(self, messages):
        answer = respond(json.loads(messages[-1].text))
        return Message(role="assistant",content=json.dumps(answer)), TokenUsage()


def trial(folder, index, policy, runner="native", config=None, provider=None, **extra):
    task = TaskDefinition(task_id=f"probe-context-{index+1}", task_name=SUITE["cases"][index],
                          prompt=dict(text="offline"))
    task.environment.max_turns = 110
    profile = dict(id=runner, version=VERSION, policy=policy, probe="context", context=config or {},
                   dependency=version("langgraph") if runner=="langgraph" else None, **extra)
    path = resolve(profile,task)(task, provider or Script(), trace_dir=folder,
                                 model_cfg=SimpleNamespace(system_prompt_prefix=None))
    start, messages, events, _, end, audit = load_trace(path)
    _, facts = replay(task, dict(harness=profile,max_turns=110),start,messages,events,end,audit)
    return facts


def demo():
    report = dict(source="本地公开观测脚本 · cl100k_base 参考分词", model_calls=0,
                  cases=30, rows=[], matrix=[], examples={}, branches={})
    with TemporaryDirectory() as folder:
        for policy in POLICIES:
            results = [trial(folder,i,policy) for i in range(report["cases"])]
            groups = defaultdict(list)
            for f in results:
                groups[f["family"]].append(f["success"])
            report["examples"][policy] = results[1]
            report["rows"].append(dict(policy=policy, passed=sum(f["success"] for f in results),
                family={k:sum(groups[k]) for k in FAMILIES}, retained=mean(f["metrics"]["retained"] for f in results),
                tokens=mean(sum(e["reference_input"] for e in f["evidence"]) for f in results)))
        for length in (4096,8192,16384,32768,65536):
            for position in (10,50,90):
                arms = {}
                for key in ("window","micro","structured"):
                    f = trial(folder,1,key,config=dict(length=length,position=position,budget=1024))
                    arms[key] = f["metrics"]["retained"]
                report["matrix"].append(dict(length=length,position=position,arms=arms))
        for mode in ("restore","evidence","placebo"):
            f = trial(folder,1,"window",intervention=dict(turn=4,mode=mode))
            report["branches"][mode] = dict(passed=f["success"], retained=f["metrics"]["retained"],
                                             tokens=f["metrics"]["history_tokens"])
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out",type=Path)
    args = parser.parse_args()
    report = demo()
    for row in report["rows"]:
        print(row["policy"], row["passed"], "/", report["cases"], round(row["tokens"]))
    if args.out:
        args.out.write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n", encoding="utf8")

