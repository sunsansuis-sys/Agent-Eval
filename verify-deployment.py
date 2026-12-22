"""Offline deployment check; no model API calls."""
import os
import sys
import uuid
from pathlib import Path

from agent_eval.models.task import TaskDefinition
from agent_eval.graders.registry import get_grader
from agent_eval.runner.services import ServiceManager
import httpx

root = Path(__file__).resolve().parent / 'agent_eval'
os.environ['PYTHONUTF8'] = '1'
os.environ['PYTHONIOENCODING'] = 'utf-8'
os.chdir(root)
tasks = []
for path in sorted((root / 'tasks').glob('*/task.yaml')):
    task = TaskDefinition.from_yaml(path)
    get_grader(task.task_id, root / 'tasks', path.parent)
    tasks.append(task)
print(f'PASS: loaded {len(tasks)} tasks and graders')
task = TaskDefinition.from_yaml(root / 'tasks/T131zh_order_profit_analysis/task.yaml')
task.apply_port_offset(20000)
with ServiceManager(task.services, cwd=root):
    with httpx.Client(trust_env=False, timeout=10) as client:
        for service in task.services:
            response = client.request(service.health_check_method, service.health_check)
            response.raise_for_status()
            assert response.json(), service.name
            print(f'PASS: {service.name} API returned fixture data')
print('PASS: local deployment smoke check complete; no model API used')

if '--sandbox' in sys.argv:
    from agent_eval.config import SandboxConfig
    from agent_eval.runner.sandbox_runner import SandboxRunner

    os.environ['NO_PROXY'] = 'localhost,127.0.0.1'
    os.environ['no_proxy'] = 'localhost,127.0.0.1'
    runner = SandboxRunner(SandboxConfig())
    handle = runner.start_container(run_id='deployment-' + uuid.uuid4().hex[:10])
    try:
        with httpx.Client(base_url=handle.sandbox_url, trust_env=False, timeout=60) as client:
            result = client.post('/exec', json={'command': 'python --version && ffmpeg -version && pdftoppm -v'}).json()
            assert result['exit_code'] == 0, result
            page_path = '/workspace/deployment-check.html'
            result = client.post('/write', json={'path': page_path, 'content': '<html><title>Deployment OK</title><body>Sandbox ready</body></html>'}).json()
            assert 'error' not in result, result
            result = client.post('/read', json={'path': page_path}).json()
            assert 'Sandbox ready' in result['content'], result
            result = client.post('/screenshot', json={'url': 'file://' + page_path, 'frame_count': 1}).json()
            assert result.get('frames') and result['title'] == 'Deployment OK', result.get('error')
            print('PASS: Docker sandbox, media tools, file I/O and Chromium screenshot')
    finally:
        runner.stop_container(handle)
