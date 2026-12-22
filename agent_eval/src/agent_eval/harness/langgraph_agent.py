"""Independent StateGraph with the native provider, HTTP dispatcher and trace schema."""
import os
import time
from pathlib import Path
from typing import TypedDict
from uuid import uuid4
import httpx

from ..models.content import TextBlock
from ..models.message import Message
from ..models.trace import AuditSnapshot, TraceStart, TraceMessage, TraceEnd
from ..runner.dispatcher import ToolDispatcher
from ..runner.system_prompt import build_system_prompt
from ..trace.writer import TraceWriter


class State(TypedDict):
    messages: list[Message]
    turns: int


def run_task(task, provider, trace_dir, *, sandbox_tools, prompt_cfg, model_cfg, **kwargs):
    if sandbox_tools:
        raise ValueError("LangGraph HTTP 不支持沙箱工具")
    os.environ["LANGSMITH_TRACING"] = "false"
    os.environ["LANGCHAIN_TRACING_V2"] = "false"
    from langgraph.graph import StateGraph, START, END

    tid = str(uuid4())
    path = Path(trace_dir) / f"{task.task_id}_{tid[:8]}.jsonl"
    prompt = build_system_prompt(task, prompt_cfg)
    if model_cfg.system_prompt_prefix:
        prompt = model_cfg.system_prompt_prefix + "\n\n" + prompt
    initial = [Message(role="system", content=[TextBlock(text=prompt)]),
               Message(role="user", content=[TextBlock(text=task.prompt.text)])]
    started = time.monotonic()
    reason = "error"
    turns = inputs = outputs = 0
    model_s = tool_s = 0.0

    def budget():
        if time.monotonic() - started >= task.environment.timeout_seconds:
            raise TimeoutError("LangGraph 执行超时")

    def model(state: State):
        nonlocal turns, inputs, outputs, model_s
        budget()
        begin = time.monotonic()
        message, usage = provider.chat(state["messages"], tools=task.tools)
        elapsed = time.monotonic() - begin
        model_s += elapsed
        turns += 1
        inputs += usage.input_tokens
        outputs += usage.output_tokens
        writer.write_event(TraceMessage(trace_id=tid, message=message, usage=usage, latency_ms=elapsed*1000))
        return {"messages": [*state["messages"], message], "turns": turns}

    def tools(state: State):
        nonlocal tool_s
        results = []
        for call in state["messages"][-1].content:
            if call.type != "tool_use":
                continue
            budget()
            result, event = dispatcher.dispatch(call, tid)
            writer.write_event(event)
            results.append(result)
            tool_s += event.latency_ms / 1000
        feedback = Message(role="user", content=results)
        writer.write_event(TraceMessage(trace_id=tid, message=feedback))
        return {"messages": [*state["messages"], feedback]}

    graph = StateGraph(State)
    graph.add_node("model", model)
    graph.add_node("tools", tools)
    graph.add_edge(START, "model")
    graph.add_conditional_edges("model", lambda s: "tools" if any(
        b.type == "tool_use" for b in s["messages"][-1].content) else END)
    graph.add_conditional_edges("tools", lambda s: "model" if s["turns"] < task.environment.max_turns else END)
    dispatcher = ToolDispatcher(task.get_endpoint_map())
    try:
        with TraceWriter(path) as writer:
            writer.write_event(TraceStart(trace_id=tid, task_id=task.task_id, model=provider.model_id))
            writer.write_event(TraceMessage(trace_id=tid, message=initial[-1]))
            try:
                final = graph.compile().invoke({"messages": initial, "turns": 0},
                    {"recursion_limit": 2*task.environment.max_turns+3})
                reason = "completed" if final["messages"][-1].role == "assistant" else "max_turns"
                for service in task.services:
                    if service.reset_endpoint:
                        url = service.reset_endpoint.rsplit("/reset", 1)[0] + "/audit"
                        try:
                            data = httpx.get(url, timeout=5).raise_for_status().json()
                            writer.write_event(AuditSnapshot(trace_id=tid, service_name=service.name,
                                                             audit_url=url, audit_data=data))
                        except (httpx.HTTPError, ValueError):
                            pass
            finally:
                writer.write_event(TraceEnd(trace_id=tid, termination_reason=reason, total_turns=turns,
                    model_input_tokens=inputs, model_output_tokens=outputs, input_tokens=inputs,
                    output_tokens=outputs, total_tokens=inputs+outputs, wall_time_s=time.monotonic()-started,
                    model_time_s=model_s, tool_time_s=tool_s))
    finally:
        dispatcher.close()
    return path

