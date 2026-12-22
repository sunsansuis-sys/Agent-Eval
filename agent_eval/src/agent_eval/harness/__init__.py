"""Trusted adapters, each cancellable through the enclosing worker process."""
from importlib.metadata import version
from typing import Callable
from pathlib import Path

VERSION = "1.0"
CAPABILITIES = {
    "native": ["HTTP", "Docker", "多轮", "多模态", "Todo", "Compact"],
    "langgraph": ["HTTP", "文本", "StateGraph", "能力评测"],
    "planact": ["上下文评测", "独立规划请求", "执行前交接"],
}


def resolve(profile: dict, task) -> Callable[..., Path]:
    if profile["version"] != VERSION:
        raise ValueError("快照中的 Harness 版本不匹配")
    if profile.get("probe"):
        from functools import partial
        from .drivers import supported
        from .probes import run_probe
        if profile["id"] not in supported(profile["probe"]) or profile.get("todo") or profile.get("compact"):
            raise ValueError("执行器与能力协议不兼容")
        if profile["id"] == "langgraph" and profile.get("dependency") != version("langgraph"):
            raise ValueError("LangGraph 版本与快照不一致")
        return partial(run_probe, profile=profile)
    if profile["id"] == "native":
        from ..runner.loop import run_task
        env = task.environment
        env.enable_todo = profile["todo"]
        env.allocation_advice = profile.get("allocation") in ("dp-v1", "dp-v2")
        env.purchase_control = env.allocation_advice and bool(profile.get("controller"))
        env.concise_actions = bool(profile.get("concise"))
        if env.concise_actions:
            env.action_output_limit = profile["output_limit"]
        env.enable_compact = profile["compact"]
        env.compact_threshold_pct = profile["threshold"]
        env.compact_keep_recent = profile["keep_recent"]
        return run_task
    if profile["id"] == "langgraph":
        if version("langgraph") != profile["dependency"]:
            raise ValueError("LangGraph 版本与快照不一致")
        from ..runner.media_loader import collect_media_references
        if (profile["todo"] or profile["compact"] or task.user_agent.enabled
                or collect_media_references(task.prompt.text, task.prompt.attachments)):
            raise ValueError("LangGraph HTTP 仅支持单轮用户文本任务")
        from .langgraph_agent import run_task
        return run_task
    raise ValueError("未注册的 Harness")

