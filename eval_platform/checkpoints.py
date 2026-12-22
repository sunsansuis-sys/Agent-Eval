"""Event-sourced snapshots for deterministic, local Native workloads only.

The private manifest commits to every pre-decision context, observation and
environment. Reconstruct on a fresh fixture by feeding recorded assistant
messages. Never send a reconstructed prefix to the model as new decisions.
"""
import hashlib
import json
from pathlib import Path
from urllib.parse import urlsplit


def checksum(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False,
                                     allow_nan=False, separators=(",", ":")).encode()).hexdigest()


def eligible(spec):
    h = spec.get("harness") or {}
    return (spec.get("protocol") in ("sourcing-v1", "reservations-v1-80c20r", "probe-v1")
            and not spec.get("holdout") and not spec.get("sandbox")
            and (h.get("id") == "native" or (spec.get("protocol") == "probe-v1"
                 and h.get("id") in ("langgraph","planact")))
            and not h.get("todo") and not h.get("compact"))


def manifest(folder):
    return Path(folder)/"workspace"/".decisions.json"


def read_recording(folder):
    record = json.loads(manifest(folder).read_text(encoding="utf-8"))
    points = record["points"]
    if record["version"] != 1 or not points or any(
            p["turn"] != i or checksum(p["state"]) != p["environment"]
            for i, p in enumerate(points, 1)):
        raise ValueError("检查点校验失败")
    return record


def commitment(record, turn):
    if not 1 <= turn <= len(record["points"]):
        raise ValueError("不存在该决策轮次")
    return checksum([record["version"], record["attempt"], record["task"],
                     record["points"][:turn-1],
                     {k:v for k,v in record["points"][turn-1].items() if k not in ("reply","usage")}])


class Decisions:
    def __init__(self, task, spec, folder, provider, client):
        from agent_eval.models.message import Message
        self.task, self.folder, self.client = task, folder, client
        self.chat_original = provider.chat
        self.fork = spec.get("fork")
        self.source = []
        self.record = dict(version=1, attempt=spec["id"], task=task.task_id, points=[])
        self.probe_state = None
        if self.fork:
            record = read_recording(spec["fork_source"])
            if (record["attempt"] != self.fork["attempt"] or record["task"] != task.task_id
                    or commitment(record, self.fork["turn"]) != self.fork["commitment"]):
                raise ValueError("检查点与预检快照不一致")
            self.source = record["points"][:self.fork["turn"]]
            # Do not load the original decision at the fork, or any subsequent response.
            self.prefix = [Message.model_validate(p["reply"]) for p in self.source[:-1]]
        provider.chat = self.chat
        provider.capture_state = self.capture_state
        self.baseline = None
        provider.capture_baseline = self.capture_baseline

    def capture_baseline(self, messages):
        self.baseline = checksum([m.model_dump(mode="json") for m in messages])

    def capture_state(self, state):
        # Materialise now. The probe mutates its local state after each call.
        self.probe_state = json.loads(json.dumps(state, ensure_ascii=False))

    def environment(self):
        if self.probe_state is not None:
            return self.probe_state
        if len(self.task.services) != 1:
            raise ValueError("缺少可核对的本地环境")
        service = self.task.services[0]
        url = urlsplit(service.reset_endpoint)
        if (service.name not in ("reservations", "sourcing") or url.scheme != "http"
                or url.hostname not in ("localhost", "127.0.0.1") or url.port != service.port):
            raise ValueError("仅支持内置本地服务的分支恢复")
        response = self.client.get(f"http://127.0.0.1:{service.port}/audit")
        response.raise_for_status()
        return response.json()

    def chat(self, messages, tools=None):
        from agent_eval.models.message import Message
        from agent_eval.models.trace import TokenUsage
        from agent_eval.telemetry import request_role
        turn = len(self.record["points"]) + 1
        state = self.environment()
        point = dict(turn=turn, role=request_role.get() or "agent", state=state,
                     environment=checksum(state),
                     context=checksum([m.model_dump(mode="json") for m in messages]),
                     tools=checksum([t.model_dump(mode="json") for t in tools or []]))
        if self.baseline is not None:
            if not self.fork or turn != self.fork["turn"]:
                raise ValueError("上下文干预轮次与快照不一致")
            point["context"], self.baseline = self.baseline, None
        if turn <= len(self.source):
            original = self.source[turn-1]
            if any(checksum(original[k]) != checksum(v) for k,v in point.items()):
                raise ValueError(f"第 {turn} 轮环境或上下文恢复不一致，已停止分支")
            if turn < len(self.source):
                self.record["points"].append(point)
                return self.prefix[turn-1], TokenUsage()
            (self.folder/"restored.json").write_text(json.dumps({
                **{k:point[k] for k in ("turn","environment","context","tools")},
                "commitment":self.fork["commitment"], "reused":turn-1,
            }), encoding="utf-8")
        if self.fork and self.fork["instruction"]:
            if messages[0].role != "system":
                raise ValueError("无法定位干预位置")
            messages = [Message(role="system", content=messages[0].text+"\n"+self.fork["instruction"]),
                        *messages[1:]]
        reply, usage = (self.chat_original(messages=messages, tools=tools) if tools is not None
                        else self.chat_original(messages=messages))
        # Only original (non-fork) executions are eligible as parents.
        if not self.fork:
            point["reply"] = reply.model_dump(mode="json")
            point["usage"] = usage.model_dump(mode="json")
        self.record["points"].append(point)
        return reply, usage

    def finish(self):
        if self.fork:
            if not (self.folder/"restored.json").exists():
                raise ValueError("重放未到达分叉点")
        elif self.record["points"]:
            manifest(self.folder).write_text(json.dumps(self.record, ensure_ascii=False, allow_nan=False),
                                             encoding="utf-8")

