"""Metadata-only SDK request telemetry. Never stores prompts, keys or URLs."""
import json
import os
import threading
import time
import uuid
import contextvars
import functools
from pathlib import Path

_lock = threading.Lock()

def emit(event):
    target = os.environ.get("AGENT_EVAL_TELEMETRY")
    if not target:
        return
    event = dict(event, timestamp=time.time())
    try:
        with _lock:
            with Path(target).open("a", encoding="utf-8") as out:
                out.write(json.dumps(event, ensure_ascii=False) + "\n")
    except OSError:
        pass  # monitoring must not fail the evaluation


def instrument(client, role):
    """Each SDK call is one attempt; disable hidden SDK retries for visibility."""
    original = client.chat.completions.create
    client.max_retries = 0
    def create(*args, **kwargs):
        started = time.monotonic()
        event = dict(type="llm_request", request_id=uuid.uuid4().hex,
                     role=request_role.get() or role, model=kwargs.get("model"), streaming=bool(kwargs.get("stream")),
                     input_tokens=None, output_tokens=None, ttft_s=None,
                     stream_output_s=None, status="error", stream_interrupted=False)
        logical = _logical.get()
        if logical is not None:
            logical["attempt"] += 1
            event.update(logical_call_id=logical["id"], attempt=logical["attempt"])
        emit(dict(event, type="llm_request_start"))
        def usage(value):
            if value is not None:
                event["input_tokens"] = getattr(value, "prompt_tokens", None)
                event["output_tokens"] = getattr(value, "completion_tokens", None)
        def finish():
            event["duration_s"] = time.monotonic() - started
            emit(event)
        try:
            response = original(*args, **kwargs)
        except Exception as exc:
            event["error_type"] = type(exc).__name__
            finish()
            raise
        if not kwargs.get("stream"):
            usage(getattr(response, "usage", None))
            event["status"] = "success"
            finish()
            return response
        def chunks():
            first = None
            terminal = False
            try:
                for chunk in response:
                    usage(getattr(chunk, "usage", None))
                    for choice in getattr(chunk, "choices", []) or []:
                        terminal |= getattr(choice, "finish_reason", None) is not None
                        if getattr(choice, "finish_reason", None) is not None:
                            event["finish_reason"] = choice.finish_reason
                        delta = getattr(choice, "delta", None)
                        if first is None and delta and (getattr(delta, "content", None) or getattr(delta, "reasoning_content", None) or getattr(delta, "tool_calls", None)):
                            first = time.monotonic()
                            event["ttft_s"] = first - started
                    yield chunk
                if not terminal:
                    raise RuntimeError("Incomplete stream ended without finish_reason")
                event["status"] = "success"
            except BaseException as exc:
                event["error_type"] = type(exc).__name__
                event["stream_interrupted"] = True
                raise
            finally:
                if first is not None:
                    event["stream_output_s"] = time.monotonic() - first
                try:
                    response.close()
                finally:
                    finish()
        return chunks()
    client.chat.completions.create = create
    return client

request_role = contextvars.ContextVar("request_role", default=None)
_logical = contextvars.ContextVar("llm_logical", default=None)

def logical_call(method):
    @functools.wraps(method)
    def wrapped(*args, **kwargs):
        token = _logical.set({"id": uuid.uuid4().hex, "attempt": 0})
        try:
            return method(*args, **kwargs)
        finally:
            _logical.reset(token)
    return wrapped

def gemini_post(post, model, *args, **kwargs):
    started = time.monotonic()
    event = dict(type="llm_request", request_id=uuid.uuid4().hex, role="judge", model=model, streaming=False, input_tokens=None, output_tokens=None, ttft_s=None, stream_output_s=None, status="error", stream_interrupted=False)
    logical = _logical.get()
    if logical is not None:
        logical["attempt"] += 1
        event.update(logical_call_id=logical["id"], attempt=logical["attempt"])
    emit(dict(event, type="llm_request_start"))
    try:
        response = post(*args, **kwargs)
        response.raise_for_status()
        usage = response.json().get("usageMetadata", {})
        event.update(status="success", input_tokens=usage.get("promptTokenCount"), output_tokens=usage.get("candidatesTokenCount"))
        return response
    except Exception as exc:
        event["error_type"] = type(exc).__name__
        raise
    finally:
        emit(dict(event, duration_s=time.monotonic()-started))
