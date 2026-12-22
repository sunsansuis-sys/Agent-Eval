"""Local evaluation dashboard. Run with the workspace virtual environment."""
from __future__ import annotations

import json
import os
import re
import signal
import socket
import subprocess
import sys
import threading
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path

import yaml
try:
    from dashboard.monitoring import sample_resources, summarize
except ModuleNotFoundError:
    from monitoring import sample_resources, summarize
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

ROOT = Path(__file__).resolve().parents[1]
PROJECT = ROOT / 'agent_eval'
DATA = ROOT / '.dashboard'
ACTIVE = {'running', 'stopping'}


def now():
    return datetime.now(timezone.utc).isoformat()


def environment():
    env = dict(os.environ)
    path = ROOT / '.env'
    if path.exists():
        for line in path.read_text(encoding='utf-8-sig').splitlines():
            line = line.strip()
            if not line or line.startswith('#'):
                continue
            match = re.fullmatch(r'([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)', line)
            if not match:
                raise ValueError('Invalid .env entry; use KEY=value')
            key, value = match.groups()
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in '\"\'':
                value = value[1:-1]
            if not env.get(key):
                env[key] = value
    env.update(PYTHONUTF8='1', PYTHONIOENCODING='utf-8', PYTHONUNBUFFERED='1',
               NO_PROXY='localhost,127.0.0.1', no_proxy='localhost,127.0.0.1')
    return env


def redact(text, env=None):
    for key, value in (env or environment()).items():
        if any(word in key.upper() for word in ('KEY', 'TOKEN', 'SECRET', 'PASSWORD')) and len(value) >= 8:
            text = text.replace(value, '[REDACTED]')
    return re.sub(r'sk-[A-Za-z0-9_-]{8,}', '[REDACTED]', text)


def tasks():
    result = []
    for path in sorted((PROJECT / 'tasks').glob('*/task.yaml')):
        task = yaml.safe_load(path.read_text(encoding='utf-8'))
        files = task.get('sandbox_files', []) + task.get('sandbox_grader_files', [])
        missing = [f for f in files if not (path.parent / f).is_file() and not (PROJECT / f).is_file()]
        result.append(dict(id=path.parent.name, name=task['task_name'], category=task['category'],
                           tags=task.get('tags', []), difficulty=task.get('difficulty', ''),
                           prompt=task['prompt']['text'], missing=missing,
                           services=[s['name'] for s in task.get('services', [])]))
    return result


def trace_summary(path):
    start, end, grade = {}, {}, None
    events = []
    with path.open(encoding='utf-8', errors='replace') as handle:
        for line in handle:
            try:
                event = json.loads(line)
            except ValueError:
                continue  # last line may still be in flight
            kind = event.get('type')
            if kind == 'trace_start': start = event
            if kind == 'trace_end': end = event
            if kind == 'grading_result': grade = event
            if kind in ('message', 'tool_dispatch', 'media_load', 'audit_snapshot', 'grading_result'):
                if kind == 'message':
                    msg = event.get('message', {})
                    value = {'role': msg.get('role'), 'content': msg.get('content')}
                elif kind == 'tool_dispatch':
                    value = {k: event.get(k) for k in ('tool_name', 'response_status', 'latency_ms', 'request_body', 'response_body')}
                else:
                    value = event
                events.append({'type': kind, 'text': redact(json.dumps(value, ensure_ascii=False))[:6000]})
    return dict(file=path.name, task_id=start.get('task_id'), model=start.get('model'),
                score=grade.get('task_score') if grade else None,
                passed=grade.get('passed') if grade else None,
                scores=grade.get('scores', {}) if grade else {},
                tokens=end.get('total_tokens', 0), seconds=end.get('wall_time_s', 0),
                events=events[-150:])


class RunRequest(BaseModel):
    task_id: str
    trials: int = Field(default=1, ge=1, le=3)
    sandbox: bool = False


class Manager:
    def __init__(self, data=DATA):
        self.data = data
        data.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.proc = None
        self.thread = None
        self.current = None

    def recover(self):
        for item in self.list():
            if item['status'] in ACTIVE:
                item.update(status='interrupted', finished=now(), error='管理服务曾中断，请检查残留进程后重新运行。')
                self.save(item)

    def save(self, item):
        folder = self.data / item['id']
        folder.mkdir(exist_ok=True)
        temp = folder / 'run.tmp'
        temp.write_text(json.dumps(item, ensure_ascii=False, indent=2), encoding='utf-8')
        temp.replace(folder / 'run.json')

    def list(self):
        result = []
        for path in self.data.glob('*/run.json'):
            try: result.append(json.loads(path.read_text(encoding='utf-8')))
            except (ValueError, OSError): continue
        return sorted(result, key=lambda x: x['created'], reverse=True)

    def get(self, run_id):
        if not re.fullmatch(r'[0-9a-f]{32}', run_id): raise HTTPException(404, '运行不存在')
        try: return json.loads((self.data / run_id / 'run.json').read_text(encoding='utf-8'))
        except FileNotFoundError: raise HTTPException(404, '运行不存在')

    def start(self, request):
        with self.lock:
            if self.current: raise HTTPException(409, '已有测评运行中，请等待或停止后再启动。')
            catalog = {t['id']: t for t in tasks()}
            if request.task_id not in catalog: raise HTTPException(404, '任务不存在')
            task = catalog[request.task_id]
            if task['missing']: raise HTTPException(400, '任务素材缺失，请先补齐 fixtures。')
            if 'multimodal' in task['tags'] and not request.sandbox:
                raise HTTPException(400, '多模态任务请启用 Docker，并确认模型支持相应输入。')
            env = environment()
            required = ('DASHSCOPE_API_KEY', 'DEEPSEEK_API_KEY', 'QWEN_MODEL', 'DEEPSEEK_MODEL', 'QWEN_BASE_URL', 'DEEPSEEK_BASE_URL')
            absent = [k for k in required if not env.get(k)]
            if absent or 'YOUR_WORKSPACE_ID' in env.get('QWEN_BASE_URL', ''):
                raise HTTPException(400, '请先在根目录 .env 填写密钥、模型及有效的官方接口地址。')
            raw = yaml.safe_load((PROJECT / 'tasks' / request.task_id / 'task.yaml').read_text(encoding='utf-8'))
            offset = None
            # Reserve-check all service ports, never reuse an unrelated live service.
            for candidate in range(20000, 40000, 100):
                probes = []
                try:
                    for svc in raw.get('services', []):
                        probe = socket.socket()
                        probes.append(probe)
                        probe.bind(('0.0.0.0', svc['port'] + candidate))
                    offset = candidate
                    break
                except OSError: pass
                finally:
                    for probe in probes: probe.close()
            if offset is None: raise HTTPException(409, '没有可用的模拟服务端口')
            if request.sandbox:
                try:
                    import docker
                    with docker.from_env(timeout=5) as client:
                        client.images.get('agent_eval-agent:latest')
                except Exception:
                    raise HTTPException(400, 'Docker 不可用或 agent_eval-agent:latest 镜像不存在。')
            run_id = uuid.uuid4().hex
            item = dict(id=run_id, task_id=request.task_id, name=task['name'], trials=request.trials,
                        sandbox=request.sandbox, status='running', created=now(), finished=None,
                        model=env['QWEN_MODEL'], judge=env['DEEPSEEK_MODEL'], port_offset=offset)
            self.save(item)
            cmd = [sys.executable, '-X', 'utf8', '-u', '-m', 'agent_eval.cli', 'run',
                   '--config', 'config_official.yaml', '--task', 'tasks/' + request.task_id,
                   '--trials', str(request.trials), '--port-offset', str(offset),
                   '--trace-dir', str(self.data / run_id / 'traces')]
            if request.sandbox: cmd.append('--sandbox')
            env['AGENT_EVAL_UI_RUN'] = run_id
            env['AGENT_EVAL_TELEMETRY'] = str(self.data / run_id / 'telemetry.jsonl')
            try:
                self.proc = subprocess.Popen(cmd, cwd=PROJECT, env=env, stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT, text=True, encoding='utf-8', errors='replace',
                    creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0,
                    start_new_session=os.name != 'nt')
            except Exception:
                item.update(status='failed', finished=now(), error='无法创建测评进程')
                self.save(item)
                raise HTTPException(500, item['error'])
            self.current = run_id
            self.thread = threading.Thread(target=self.watch, args=(run_id, self.proc, env), daemon=True)
            self.thread.start()
            return item

    def cleanup(self, run_id, sandbox):
        if not sandbox: return None
        try:
            import docker
            with docker.from_env(timeout=10) as client:
                for container in client.containers.list(all=True, filters={'label': 'ui_run_id=' + run_id}):
                    container.remove(force=True)
        except Exception:
            return '容器清理失败，请检查 Docker 中带本次 ui_run_id 标签的容器。'

    def watch(self, run_id, proc, env):
        done = threading.Event()
        sampler = threading.Thread(target=sample_resources, args=(proc, self.data / run_id, run_id, self.get(run_id)['sandbox'], done), daemon=True)
        sampler.start()
        with (self.data / run_id / 'output.log').open('w', encoding='utf-8') as log:
            for line in proc.stdout:
                log.write(redact(line, env))
                log.flush()
        code = proc.wait()
        done.set()
        sampler.join(timeout=5)
        proc.stdout.close()
        with self.lock:
            item = self.get(run_id)
            warning = self.cleanup(run_id, item['sandbox'])
            try:
                graded = sum(trace_summary(p)['score'] is not None for p in (self.data / run_id / 'traces').rglob('*.jsonl'))
            except Exception:
                graded = 0
                warning = '读取评分文件失败，请检查执行日志和原始轨迹。'
            status = 'stopped' if item['status'] == 'stopping' else ('completed' if code == 0 and graded == item['trials'] else 'failed')
            item.update(status=status, finished=now(), exit_code=code)
            if warning: item['error'] = warning
            self.save(item)
            self.current, self.proc = None, None

    def stop(self, run_id):
        with self.lock:
            item = self.get(run_id)
            if self.current != run_id or not self.proc or self.proc.poll() is not None:
                raise HTTPException(409, '该测评当前未在运行')
            item['status'] = 'stopping'
            self.save(item)
            if os.name == 'nt':
                result = subprocess.run(['taskkill', '/PID', str(self.proc.pid), '/T', '/F'],
                               capture_output=True, timeout=15, creationflags=subprocess.CREATE_NO_WINDOW)
                if result.returncode and self.proc.poll() is None:
                    item['status'] = 'running'
                    self.save(item)
                    raise HTTPException(500, '停止进程失败，请重试。')
            else: os.killpg(self.proc.pid, signal.SIGTERM)
            return item


manager = Manager()


@asynccontextmanager
async def lifespan(app):
    # Reject a second dashboard instance before accepting any requests.
    lock_file = (DATA / 'server.lock').open('a+b')
    lock_file.seek(0)
    lock_file.write(b'0')
    lock_file.flush()
    lock_file.seek(0)
    if os.name == 'nt':
        import msvcrt
        msvcrt.locking(lock_file.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    manager.recover()
    try:
        yield
    finally:
        if manager.current:
            try: manager.stop(manager.current)
            except HTTPException: pass
            if manager.thread: manager.thread.join(timeout=25)
        lock_file.close()


app = FastAPI(title='Agent Eval · Local Console', lifespan=lifespan)


@app.middleware('http')
async def local_only(request: Request, call_next):
    from starlette.responses import JSONResponse
    host = request.url.hostname
    if host not in ('127.0.0.1', 'localhost', 'testserver'):
        return JSONResponse({'detail': '仅允许本机访问'}, status_code=403)
    if request.method == 'POST':
        origin = request.headers.get('origin')
        if request.headers.get('x-eval-console') != 'local' or (origin and origin != str(request.base_url).rstrip('/')):
            return JSONResponse({'detail': '请求来源无效'}, status_code=403)
    response = await call_next(request)
    response.headers['Cache-Control'] = 'no-store'
    response.headers['X-Content-Type-Options'] = 'nosniff'
    return response


@app.get('/api/config')
def config():
    env = environment()
    return dict(model=env.get('QWEN_MODEL', ''), judge=env.get('DEEPSEEK_MODEL', ''),
                model_ready=bool(env.get('DASHSCOPE_API_KEY')),
                judge_ready=bool(env.get('DEEPSEEK_API_KEY')),
                url_ready=bool(env.get('QWEN_BASE_URL')) and 'YOUR_WORKSPACE_ID' not in env.get('QWEN_BASE_URL', ''),
                active=manager.current)


@app.get('/api/tasks')
def task_list(): return tasks()


@app.get('/api/runs')
def run_list(): return manager.list()


@app.post('/api/runs', status_code=201)
def start_run(body: RunRequest): return manager.start(body)


@app.post('/api/runs/{run_id}/stop')
def stop_run(run_id: str): return manager.stop(run_id)


@app.get('/api/runs/{run_id}')
def run_detail(run_id: str):
    item = manager.get(run_id)
    folder = manager.data / run_id
    log = folder / 'output.log'
    if log.exists():
        with log.open('rb') as handle:
            handle.seek(max(0, log.stat().st_size - 150000))
            item['log'] = redact(handle.read().decode('utf-8', errors='replace'))
    else: item['log'] = ''
    item['monitoring'] = summarize(folder)
    item['results'] = [trace_summary(p) for p in sorted((folder / 'traces').rglob('*.jsonl'))]
    return item


@app.get('/api/archive')
def archive():
    # Existing command-line traces remain read-only and are not mixed into UI runs.
    result = []
    for path in sorted((PROJECT / 'traces').rglob('*.jsonl'), key=lambda p: p.stat().st_mtime, reverse=True)[:50]:
        row = trace_summary(path)
        row.pop('events')
        row['file'] = str(path.relative_to(PROJECT / 'traces'))
        result.append(row)
    return result


@app.get('/')
def index(): return FileResponse(Path(__file__).parent / 'static/index.html')


app.mount('/static', StaticFiles(directory=Path(__file__).parent / 'static'), name='static')

if __name__ == '__main__':
    import uvicorn
    uvicorn.run(app, host='127.0.0.1', port=int(os.environ.get('AGENT_EVAL_UI_PORT', '8765')))
