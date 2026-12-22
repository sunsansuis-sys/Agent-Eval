"""Reproduce three scripted repair traces locally. No credentials or model clients."""
import argparse
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from agent_eval.harness.probes import replay, run_probe
from agent_eval.models.message import Message
from agent_eval.models.task import TaskDefinition
from agent_eval.models.trace import TokenUsage
from agent_eval.trace.reader import load_trace

from .experiments.coding_cases import ISSUES, preflight
from .experiments.diagnosis import analyse
from .experiments.timeline import timeline


class Scripted:
    model_id="scripted-offline"

    def __init__(self, replacement):
        self.sequence=iter([
            dict(action="read",path="app/logic.py"),
            dict(action="test"),
            dict(action="replace",path="app/logic.py",old="stock[sku] = n",new=replacement),
            dict(action="test"),dict(action="diff"),dict(action="submit"),
        ])

    def chat(self, messages):
        return (Message(role="assistant",content=json.dumps(next(self.sequence))),
                TokenUsage(input_tokens=0,output_tokens=0))


def demo(root, image):
    public,private=ISSUES[0]
    (root/"repository.json").write_text(json.dumps(public),encoding="utf8")
    blob=json.dumps(private,sort_keys=True).encode()
    key=hashlib.sha256(blob).hexdigest()
    vault=root/"private"
    vault.mkdir()
    (vault/(key+".json")).write_bytes(blob)
    task=TaskDefinition(task_id="probe-coding-1",task_name=public["name"],prompt=dict(text=public["issue"]),
                        task_file=str(root/"task.yaml"))
    task.environment.max_turns=12
    profile=dict(probe="coding",enabled=False,image_digest=image)
    spec=dict(harness=profile,image_digest=image,max_turns=12,coding_key=key,coding_dir=str(vault))
    runs={}
    correct="stock[sku] = stock.get(sku, 0) + n"
    for name, patch in [("boundary",correct[:-1]+"abs(n)"),("regression","if n: "+correct),("fixed",correct)]:
        folder=root/name
        traces=folder/"traces"
        traces.mkdir(parents=True)
        path=run_probe(task,Scripted(patch),trace_dir=traces,model_cfg=SimpleNamespace(system_prompt_prefix=None),
                       profile=profile)
        start,msg,events,_,end,audit=load_trace(path)
        scores,facts=replay(task,spec,start,msg,events,end,audit)
        view=timeline(SimpleNamespace(folder=folder,error=None),profile)
        steps=[dict(event=n["id"],name=n["name"],turn=n["turn"],status=n["http_status"],
                    args=n["args"],outcome=n["outcome"]) for n in view["nodes"] if "http_status" in n]
        runs[name]=dict(passed=bool(scores.completion),business=facts,steps=steps)
    entries=[dict(key=k,baseline=runs[k],candidate=runs["fixed"]) for k in ("boundary","regression")]
    diagnostics=analyse(entries)
    for e in entries:
        assert not e["baseline"]["passed"] and e["candidate"]["passed"]
        assert e["baseline"]["diagnosis"]["turn"]==3
    return dict(source="离线脚本 · 三个预置补丁，仅验证评分和诊断逻辑",model_calls=0,
                issue=public["issue"],image_digest=image,private_digest=key,runs=runs,
                clusters=diagnostics["clusters"])


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out",type=Path)
    args=parser.parse_args()
    with TemporaryDirectory() as temp:
        report=demo(Path(temp),preflight([]))
    if args.out:
        args.out.write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf8")
    print(report["source"])
    for name,run in report["runs"].items():
        print(name,{k:r["passed"] for k,r in run["business"]["results"].items()},run["business"]["failures"])


if __name__=="__main__":
    main()

