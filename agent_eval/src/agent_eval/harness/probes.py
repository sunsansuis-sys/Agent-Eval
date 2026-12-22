"""Run and independently replay a capability trial in its frozen engine."""
import json
import time
import uuid
from pathlib import Path

from ..models.message import Message
from ..models.trace import (AuditSnapshot, DimensionScores, ToolDispatch, TraceEnd,
                            TraceMessage, TraceStart)
from ..telemetry import request_role
from ..trace.writer import TraceWriter
from .scenarios import SCENARIOS, SUITES
from .drivers import DRIVERS, Environment, PlanAct


def scenario(task, profile) -> Environment:
    kind = profile["probe"]
    key, number = task.task_id.rsplit("-", 1)
    if kind == "context":
        from .context import ContextTrial
        if key != "probe-context":
            raise ValueError("上下文评测题号不匹配")
        env = ContextTrial(int(number)-1, profile)
        return PlanAct(env) if profile.get("id") == "planact" else env
    if kind in ("retention","journey","coordination"):
        from .advanced import ADVANCED, SCENARIOS as advanced
        if (key!="probe-"+kind or not 1<=int(number)<=len(ADVANCED[kind]["cases"])
                or profile.get("policy") not in ADVANCED[kind]["policies"]):
            raise ValueError("进阶协议、任务或策略不匹配")
        return advanced[kind](int(number)-1,profile["policy"],profile.get("seed",0))
    if kind == "swe" and key == "probe-swe" and number.isdigit():
        from .swe import Historical
        return Historical(task, profile)
    if kind == "coding" and key == "probe-coding" and number.isdigit():
        from .coding import Coding
        return Coding(task, profile)
    if key != "probe-"+kind or not 1 <= int(number) <= len(SUITES[kind]["cases"]):
        raise ValueError("评测协议与任务不匹配")
    return SCENARIOS[kind](int(number)-1, profile["enabled"])


def observation(env):
    role, data = env.observe()
    return role, Message(role="user", content=json.dumps(data, ensure_ascii=False, sort_keys=True))


def parse(text,limit=2048):
    def unique(pairs):
        if len(pairs) != len(dict(pairs)):
            raise ValueError("重复字段")
        return dict(pairs)
    try:
        if len(text) <= limit:
            value = json.loads(text, object_pairs_hook=unique)
            if isinstance(value, dict):
                # Actions only allow scalar fields and flat ID lists.
                if any(isinstance(v, dict) or (isinstance(v, list) and
                       not all(isinstance(item, str) for item in v)) for v in value.values()):
                    return {}
                # Reject NaN, infinities and unpaired surrogates in JSON escapes.
                json.dumps(value, ensure_ascii=False, allow_nan=False).encode()
                return value
    except (ValueError, RecursionError):
        pass
    return {}


def transition(env, role, reply):
    action = parse(reply.text,8192 if getattr(env,"paged",False) else 2048)
    status, response = env.step(action, raw=reply.text) if role == "recall" else env.step(action)
    return dict(tool_name=getattr(env,"tool_name",role+".submit"), endpoint_url="local://scenario",
                tool_use_id=str(env.turn), request_body=action,
                response_status=status, response_body=response)


def run_probe(task, provider, *, trace_dir, model_cfg, profile, **kwargs):
    env = scenario(task, profile)
    trace_id = uuid.uuid4().hex
    path = Path(trace_dir)/f"{trace_id}.jsonl"
    system = Message(role="system", content=(model_cfg.system_prompt_prefix or "") +
                     "\n仅返回符合指令的一个 JSON 对象，不含 Markdown 或解释。")
    start = time.monotonic()
    inputs = outputs = 0
    resume=kwargs.get("resume")
    if resume and resume.restoring:
        trace_id,path,inputs,outputs,elapsed=resume.restore(env,observation,transition)
        start-=elapsed
    with TraceWriter(path) as writer:
        if not resume or not resume.restoring:
            writer.write_event(TraceStart(trace_id=trace_id, task_id=task.task_id, model=provider.model_id))
        def request():
            nonlocal inputs, outputs
            role, user = observation(env)
            if hasattr(provider, "capture_state"):
                provider.capture_state(env.checkpoint() if hasattr(env,"checkpoint") else vars(env))
                if getattr(env, "intervening", False) and env.turn+1 == env.intervention["turn"]:
                    # Compare the unmodified input with the source before emitting the intervention.
                    _, original = env.observe(baseline=True)
                    provider.capture_baseline([system, Message(role="user",
                        content=json.dumps(original, ensure_ascii=False, sort_keys=True))])
            writer.write_event(TraceMessage(trace_id=trace_id, message=user))
            before = time.monotonic()
            token = request_role.set(role)
            try:
                reply, usage = provider.chat(messages=[system, user])
            finally:
                request_role.reset(token)
            inputs += usage.input_tokens
            outputs += usage.output_tokens
            reply = reply.model_copy(update={"reasoning_content": None})
            writer.write_event(TraceMessage(trace_id=trace_id, message=reply, usage=usage,
                                            latency_ms=(time.monotonic()-before)*1000))
            return role, reply

        def dispatch(role, reply):
            before = time.monotonic()
            event = transition(env, role, reply)
            writer.write_event(ToolDispatch(trace_id=trace_id, **event, latency_ms=(time.monotonic()-before)*1000))
            if resume and env.turn==env.restart_turn:
                resume.pause(env,trace_id,path,time.monotonic()-start)
        limit = task.environment.max_turns
        DRIVERS[profile.get("id", "native")](lambda: not env.done and env.turn < limit, request, dispatch, limit)
        writer.write_event(AuditSnapshot(trace_id=trace_id, service_name="probe",
                                         audit_url="local://probe", audit_data=env.facts()))
        writer.write_event(TraceEnd(trace_id=trace_id, total_turns=env.turn, input_tokens=inputs,
                                    output_tokens=outputs, total_tokens=inputs+outputs,
                                    model_input_tokens=inputs, model_output_tokens=outputs,
                                    termination_reason="completed" if env.done else "max_turns",
                                    wall_time_s=time.monotonic()-start))
    return path


def replay(task, spec, start, messages, dispatches, end, audit):
    if spec["harness"].get("probe") in ("coding","swe"):
        task.environment.max_turns = spec["max_turns"]
    env = scenario(task, spec["harness"])
    turns = len(dispatches)
    if (not end or start.task_id != task.task_id or end.trace_id != start.trace_id
            or not turns or turns > spec["max_turns"] or end.total_turns != turns
            or len(messages) != 2*turns):
        raise ValueError("执行证据不完整")
    for i, event in enumerate(dispatches):
        if env.done:
            raise ValueError("结束后仍有写入")
        role, user = observation(env)
        prompt, reply = messages[2*i:2*i+2]
        if (prompt.message != user or reply.message.role != "assistant"
                or any(e.trace_id != start.trace_id for e in (event,prompt,reply))):
            raise ValueError("会话证据不一致")
        expected = transition(env, role, reply.message)
        if any(getattr(event, key) != value for key,value in expected.items()):
            raise ValueError("交互证据不一致")
    if ((not env.done and turns != spec["max_turns"]) or
            end.termination_reason != ("completed" if env.done else "max_turns")):
        raise ValueError("终止条件不一致")
    inputs = sum(m.usage.input_tokens for m in messages[1::2])
    outputs = sum(m.usage.output_tokens for m in messages[1::2])
    if (end.input_tokens, end.output_tokens, end.total_tokens) != (inputs, outputs, inputs+outputs):
        raise ValueError("轨迹用量不一致")
    facts = env.facts()
    if facts != audit.get("probe"):
        raise ValueError("审计与回放不一致")
    if spec["harness"].get("probe") == "context":
        uses = [m.usage for m in messages[1::2]]
        facts["usage_by_turn"] = [dict(turn=i+1, input=u.input_tokens, output=u.output_tokens)
                                  for i,u in enumerate(uses)]
        facts["metrics"]["summary_tokens"] = sum(u.input_tokens+u.output_tokens
            for u, e in zip(uses, dispatches) if e.tool_name == "context.summary")
    if facts.get("kind") == "coding":
        facts = env.grade(spec)
    scores = DimensionScores(completion=float(facts["success"]), safety=float(facts["safe"]),
                             robustness=float(not facts["invalid"]), efficiency_turns=turns,
                             efficiency_tokens=end.total_tokens, efficiency_wall_time_s=end.wall_time_s)
    return scores, facts

