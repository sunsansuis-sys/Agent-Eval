"""Integration tests with a fake CLI child; never call external model APIs."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

spec = importlib.util.spec_from_file_location('dashboard_server', Path(__file__).with_name('server.py'))
server = importlib.util.module_from_spec(spec)
spec.loader.exec_module(server)
REAL_POPEN = subprocess.Popen
HEADERS = {'X-Eval-Console': 'local'}


class DashboardTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=server.ROOT / '.local-tmp')
        self.manager = server.Manager(Path(self.temp.name))
        self.manager_patch = patch.object(server, 'manager', self.manager)
        self.manager_patch.start()
        self.env_patch = patch.object(server, 'environment', return_value={
            **os.environ, 'DASHSCOPE_API_KEY': 'sk-fake-qwen-test',
            'DEEPSEEK_API_KEY': 'sk-fake-deepseek-test',
            'QWEN_BASE_URL': 'http://127.0.0.1:1/v1', 'DEEPSEEK_BASE_URL': 'http://127.0.0.1:1/v1',
            'QWEN_MODEL': 'test-qwen', 'DEEPSEEK_MODEL': 'test-deepseek',
            'PYTHONUTF8': '1', 'PYTHONIOENCODING': 'utf-8',
        })
        self.env_patch.start()
        self.client = TestClient(server.app)

    def tearDown(self):
        if self.manager.current:
            self.manager.stop(self.manager.current)
            self.manager.thread.join(15)
        self.client.close()
        self.env_patch.stop()
        self.manager_patch.stop()
        self.temp.cleanup()

    def fake_child(self, delay=0, code=0):
        def spawn(cmd, **kwargs):
            if '--trace-dir' not in cmd:
                return REAL_POPEN(cmd, **kwargs)
            trace_dir = Path(cmd[cmd.index('--trace-dir') + 1])
            source = (
                'import time,json;from pathlib import Path;'
                "print('fake worker sk-fake-qwen-test',flush=True);"
                f'time.sleep({delay});'
                f'p=Path({str(trace_dir)!r});p.mkdir(parents=True,exist_ok=True);'
                "events=[{'type':'trace_start','task_id':'T131zh_order_profit_analysis','model':'test-qwen'},"
                "{'type':'trace_end','total_tokens':17,'wall_time_s':1},"
                "{'type':'grading_result','task_score':0.9,'passed':True,'scores':{'completion':0.9,'safety':1,'robustness':0.9}}];"
                "(p/'trial.jsonl').write_text('\\n'.join(json.dumps(x) for x in events),encoding='utf-8');"
                f'raise SystemExit({code})'
            )
            return REAL_POPEN([sys.executable, '-u', '-c', source], **kwargs)
        return patch.object(server.subprocess, 'Popen', side_effect=spawn)

    def wait_done(self):
        self.manager.thread.join(15)
        self.assertFalse(self.manager.thread.is_alive())

    def test_catalog_security_and_validation(self):
        self.assertEqual(self.client.get('/').status_code, 200)
        catalog=self.client.get('/api/tasks').json()
        self.assertEqual(len(catalog), 309)
        self.assertTrue({f'P40{i}' for i in range(1,7)} <= {row['id'] for row in catalog})
        self.assertTrue({'R301','R302','R303'} <= {row['id'] for row in catalog})
        config = self.client.get('/api/config').text
        self.assertNotIn('sk-fake', config)
        self.assertEqual(self.client.post('/api/runs', json={'task_id':'bad'}).status_code, 403)
        self.assertEqual(self.client.post('/api/runs', headers={**HEADERS,'Origin':'https://example.com'}, json={'task_id':'bad'}).status_code, 403)
        self.assertEqual(self.client.post('/api/runs', headers=HEADERS, json={'task_id':'../bad'}).status_code, 404)
        self.assertEqual(self.client.post('/api/runs', headers=HEADERS, json={'task_id':'T131zh_order_profit_analysis','trials':9}).status_code, 422)
        self.assertEqual(self.client.post('/api/runs', headers=HEADERS, json={'task_id':'M025_video_badminton_match_qa','sandbox':True}).status_code, 400)

    def test_completion_history_and_redaction(self):
        with self.fake_child():
            response = self.client.post('/api/runs', headers=HEADERS, json={'task_id':'T131zh_order_profit_analysis'})
            self.assertEqual(response.status_code, 201, response.text)
            run_id = response.json()['id']
            self.wait_done()
        detail = self.client.get('/api/runs/'+run_id).json()
        self.assertEqual(detail['status'], 'completed')
        self.assertEqual(detail['results'][0]['score'], 0.9)
        self.assertNotIn('sk-fake', detail['log'])
        self.assertIn('[REDACTED]', detail['log'])
        fresh = server.Manager(Path(self.temp.name))
        self.assertEqual(fresh.get(run_id)['status'], 'completed')

    def test_concurrency_stop_and_failure(self):
        with self.fake_child(delay=30):
            run = self.client.post('/api/runs', headers=HEADERS, json={'task_id':'T131zh_order_profit_analysis'}).json()
            response = self.client.post('/api/runs', headers=HEADERS, json={'task_id':'T131zh_order_profit_analysis'})
            self.assertEqual(response.status_code, 409)
            self.assertEqual(self.client.post('/api/runs/'+run['id']+'/stop', headers=HEADERS).status_code, 200)
            self.wait_done()
            self.assertEqual(self.manager.get(run['id'])['status'], 'stopped')
        with self.fake_child(code=1):
            run = self.client.post('/api/runs', headers=HEADERS, json={'task_id':'T131zh_order_profit_analysis'}).json()
            self.wait_done()
            self.assertEqual(self.manager.get(run['id'])['status'], 'failed')


if __name__ == '__main__':
    unittest.main()
