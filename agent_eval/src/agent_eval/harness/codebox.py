"""Run untrusted candidates only in an ephemeral, resource-limited Docker container."""
import base64
import json
import os
import re
import time

MAX_SOURCE = 8192
MAX_OUTPUT = 16384
IMAGE = r"sha256:[a-f0-9]{64}"

# No oracle or test assertions are present inside this process. Its entire
# stdout is untrusted, including claims of success and exception categories.
RUNNER = r"""
import sys, os, json, base64
src, calls = json.loads(base64.b64decode(sys.argv.pop()))
os.chdir('/tmp')
os.mkdir('app')
for path, code in src.items():
    with open(path, 'x', encoding='utf8') as f:
        f.write(code)
sys.path.insert(0, '/tmp')
out = sys.stdout
sys.stdout = sys.stderr = open(os.devnull, 'w')
try:
    from app.api import solve
except SyntaxError:
    result = [{'error':'syntax'}] * len(calls)
except BaseException:
    result = [{'error':'import'}] * len(calls)
else:
    result = []
    for arg in calls:
        try:
            value = json.dumps(solve(arg), allow_nan=False)
            result.append({'value':json.loads(value)} if len(value)<=2048 else {'error':'output'})
        except BaseException:
            result.append({'error':'runtime'})
out.write(json.dumps(result, allow_nan=False))
"""


def execute(image, files, calls, seconds=5):
    import docker
    from docker.types import Ulimit, LogConfig
    if not re.fullmatch(IMAGE, image) or set(files) != {"app/api.py","app/logic.py"}:
        raise ValueError("非法镜像或文件集合")
    if sum(len(s.encode()) for s in files.values()) > MAX_SOURCE:
        raise ValueError("源码过长")
    payload = base64.b64encode(json.dumps([files, calls], ensure_ascii=False).encode()).decode()
    if len(payload) > 64000:
        raise ValueError("执行载荷过长")
    client = docker.from_env(timeout=10)
    box = None
    try:
        box = client.containers.create(
            image, entrypoint=["python","-I","-S","-B","-c",RUNNER], command=[payload],
            labels={"ui_run_id":os.environ.get("AGENT_EVAL_UI_RUN","local"),"eval.coding":"1"},
            user="65534:65534", read_only=True, network_mode="none", cap_drop=["ALL"],
            security_opt=["no-new-privileges:true"], use_config_proxy=False,
            tmpfs={"/tmp":"rw,nosuid,noexec,nodev,size=8m,mode=1777"}, pids_limit=16,
            mem_limit="96m", memswap_limit="96m", nano_cpus=500000000,
            ulimits=[Ulimit(name=n,soft=v,hard=v) for n,v in
                     (("cpu",2),("core",0),("nofile",64),("fsize",1048576))],
            log_config=LogConfig(type="json-file",config={"max-size":"64k","max-file":"1"}))
        box.start()
        deadline = time.monotonic()+seconds
        while True:
            box.reload()
            state = box.attrs["State"]
            if not state["Running"]:
                break
            if time.monotonic() >= deadline:
                return None, "timeout"
            time.sleep(.08)
        if state["OOMKilled"]:
            return None, "memory"
        if state["ExitCode"] != 0:
            return None, "timeout" if state["ExitCode"] in (137,152) else "runtime"
        output = bytearray()
        for block in box.logs(stream=True,stderr=False):
            output.extend(block)
            if len(output)>MAX_OUTPUT:
                return None, "output"
        return bytes(output), None
    finally:
        try:
            if box is not None:
                box.remove(force=True, v=True)
        finally:
            client.close()


def canonical(value):
    return json.dumps(value, sort_keys=True, allow_nan=False)


def check(image, files, groups):
    """Expose per-example diagnostics exclusively for public-only runs."""
    calls = [x for vectors in groups.values() for x, _ in vectors]
    sources = {k:v for k,v in files.items() if k.startswith("app/")}
    raw, failure = execute(image, sources, calls)
    try:
        results = json.loads(raw) if raw else None
        if type(results) is not list or len(results)!=len(calls):
            raise ValueError
        canonical(results)
    except (ValueError, RecursionError, OverflowError):
        results = [{"error":failure or "output"}]*len(calls)
    stats = {}
    stream = iter(results)
    for group, vectors in groups.items():
        passed = 0
        errors = []
        examples = []
        for number, (_, expected) in enumerate(vectors, 1):
            row = next(stream)
            if isinstance(row, dict) and set(row)=={"value"}:
                if canonical(row["value"]) == canonical(expected):
                    passed += 1
                    continue
                else:
                    errors.append("wrong_answer")
            else:
                error = row.get("error") if isinstance(row,dict) else None
                errors.append(error if error in ("syntax","runtime","import","output","timeout","memory") else "output")
            if list(groups)==["public"]:
                # Never include arbitrary stdout, exceptions, or private outputs.
                examples.append(dict(example=number,error=errors[-1],
                                     actual=canonical(row["value"])[:256] if errors[-1]=="wrong_answer" else None))
        stats[group] = dict(passed=passed,total=len(vectors),error=next(iter(errors),None))
        if examples:
            stats[group]["failed_examples"] = examples
    return stats

