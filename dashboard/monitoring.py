"""Run-level resource sampling and evidence/telemetry summaries."""
import json
import math
import threading
import time
from pathlib import Path
from collections import Counter


def read_events(path):
    try:
        with Path(path).open(encoding="utf-8") as source:
            for line in source:
                try:
                    yield json.loads(line)
                except ValueError:
                    continue
    except OSError:
        return


def sample_resources(proc, folder, run_id, sandbox, done):
    import psutil
    tracked = {}
    docker_client = None
    if sandbox:
        try:
            import docker
            docker_client = docker.from_env(timeout=2)
        except Exception:
            pass
    try:
        while not done.is_set() and proc.poll() is None:
            sample = dict(type="resource", timestamp=time.time(), cpu_percent=None, rss_bytes=None, containers=[])
            try:
                root = psutil.Process(proc.pid)
                processes = [root] + root.children(recursive=True)
                cpu = rss = 0
                for process in processes:
                    try:
                        key = (process.pid, process.create_time())
                        current = tracked.setdefault(key, process)
                        cpu += current.cpu_percent()
                        rss += current.memory_info().rss
                    except psutil.Error:
                        continue
                sample.update(cpu_percent=cpu, rss_bytes=rss)
            except psutil.Error:
                sample["process_status"] = "unavailable"
            if docker_client:
                try:
                    for container in docker_client.containers.list(filters={"label": "ui_run_id=" + run_id}):
                        stats = container.stats(stream=False)
                        cur, prev = stats.get("cpu_stats", {}), stats.get("precpu_stats", {})
                        delta = cur.get("cpu_usage", {}).get("total_usage", 0) - prev.get("cpu_usage", {}).get("total_usage", 0)
                        system = cur.get("system_cpu_usage", 0) - prev.get("system_cpu_usage", 0)
                        sample["containers"].append(dict(id=container.short_id, memory_bytes=stats.get("memory_stats", {}).get("usage"), cpu_percent=100*delta/system*cur.get("online_cpus", 1) if system > 0 else None))
                except Exception:
                    sample["docker_status"] = "unavailable"
            with (folder / "resources.jsonl").open("a", encoding="utf-8") as out:
                out.write(json.dumps(sample) + "\n")
            done.wait(2)
    finally:
        if docker_client:
            docker_client.close()


def percentile(values, fraction):
    values = sorted(v for v in values if v is not None)
    return values[max(0, math.ceil(len(values)*fraction)-1)] if values else None


def tool_failed(event):
    body = event.get("response_body")
    body = body if isinstance(body, dict) else {}
    return event.get("response_status", 200) >= 400 or bool(body.get("is_error")) or body.get("exit_code", 0) not in (0, None)


def summarize(folder):
    requests = list(read_events(folder / "telemetry.jsonl"))
    completed = [e for e in requests if e.get("type") == "llm_request"]
    starts = [e for e in requests if e.get("type") == "llm_request_start"]
    resources = list(read_events(folder / "resources.jsonl"))
    roles = {}
    for role in sorted({e["role"] for e in starts}):
        rows = [e for e in completed if e["role"] == role]
        roles[role] = dict(attempts=sum(e["role"] == role for e in starts), finished=len(rows), retries=sum(e.get("attempt",1)>1 for e in starts if e["role"]==role), errors=sum(e["status"] != "success" for e in rows), input_tokens=sum(e.get("input_tokens") or 0 for e in rows), output_tokens=sum(e.get("output_tokens") or 0 for e in rows), missing_usage=sum(e.get("input_tokens") is None or e.get("output_tokens") is None for e in rows), latency_p50_s=percentile([e["duration_s"] for e in rows], .5), latency_p95_s=percentile([e["duration_s"] for e in rows], .95), ttft_p95_s=percentile([e.get("ttft_s") for e in rows], .95), stream_interruptions=sum(e.get("stream_interrupted", False) for e in rows))
    trials = []
    for path in sorted((folder / "traces").rglob("*.jsonl")):
        events = list(read_events(path))
        end = next((e for e in reversed(events) if e.get("type") == "trace_end"), {})
        tools = [e for e in events if e.get("type") == "tool_dispatch"]
        signatures = Counter(json.dumps([e.get("tool_name"),e.get("request_body")],sort_keys=True) for e in tools)
        failures = sum(tool_failed(e) for e in tools)
        trials.append(dict(file=path.name, turns=end.get("total_turns"), termination=end.get("termination_reason", "unknown_legacy"), tool_calls=len(tools), tool_failures=failures, tool_failure_rate=failures/len(tools) if tools else None, repeated_identical_calls=sum(n-1 for n in signatures.values()), evidence=dict(Counter(e.get("type","unknown") for e in events))))
    return dict(available=bool(starts or resources), roles=roles, trials=trials, resource_samples=len(resources), cpu_peak_percent=percentile([e.get("cpu_percent") for e in resources],1), rss_peak_bytes=percentile([e.get("rss_bytes") for e in resources],1), latest_resources=resources[-1] if resources else None, prefill_decode="not_available_from_client", circuit_breaker="not_configured", redis_qdrant="not_connected")
