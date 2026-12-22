"""Actual child-process runner and grader against a local deterministic model API."""
import json
import os
import shutil
import subprocess
import sys
import threading
import pytest
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
from eval_platform import db
from eval_platform.catalog import snapshot_files
from eval_platform.worker import write_json

@pytest.mark.parametrize('sandbox,adapter',[(False,'native'),(False,'langgraph'),(True,None)])
def test_real_loop_tool_feedback_and_separate_grading(tmp_path,monkeypatch,sandbox,adapter):
    if sandbox and os.environ.get('EVAL_TEST_DOCKER')!='1':pytest.skip('Set EVAL_TEST_DOCKER=1 for real Docker integration')
    monkeypatch.setattr(db,'DATA',tmp_path)
    requests=[]
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def do_POST(self):
            body=json.loads(self.rfile.read(int(self.headers['Content-Length'])));requests.append((self.path,body))
            if self.path=='/tool':
                first=sum(path=='/tool' for path,_ in requests)==1
                value=json.dumps({'error':'temporary outage'} if first else {'value':42}).encode()
                self.send_response(503 if first else 200)
                self.send_header('Content-Length',str(len(value)));self.end_headers();self.wfile.write(value);return
            if body.get('stream'):
                previous=[m for m in body['messages'] if m['role']=='tool']
                has_tool=any('42' in str(m['content']) for m in previous)
                tool={'name':'Bash','arguments':'{"command":"echo 42"}'} if sandbox else {'name':'lookup','arguments':'{}'}
                delta={'content':'The value is 42.'} if has_tool else {'tool_calls':[{'index':0,'id':f'call_{len(previous)}','type':'function','function':tool}]}
                chunk={'id':'fake','object':'chat.completion.chunk','created':1,'model':'fake','choices':[{'index':0,'delta':delta,'finish_reason':None}]}
                end={'id':'fake','object':'chat.completion.chunk','created':1,'model':'fake','choices':[{'index':0,'delta':{},'finish_reason':'stop' if has_tool else 'tool_calls'}],'usage':{'prompt_tokens':10,'completion_tokens':5,'total_tokens':15}}
                value=('data: '+json.dumps(chunk)+'\n\ndata: '+json.dumps(end)+'\n\ndata: [DONE]\n\n').encode()
                self.send_response(200);self.send_header('Content-Type','text/event-stream');self.send_header('Content-Length',str(len(value)));self.end_headers();self.wfile.write(value)
            else:
                value=json.dumps({'id':'judge','object':'chat.completion','created':1,'model':'judge','choices':[{'index':0,'message':{'role':'assistant','content':'{"score": 1.0, "reasoning": "Correct"}'},'finish_reason':'stop'}],'usage':{'prompt_tokens':10,'completion_tokens':5,'total_tokens':15}}).encode()
                self.send_response(200);self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(value)));self.end_headers();self.wfile.write(value)
    server=ThreadingHTTPServer(('127.0.0.1',0),Handler);threading.Thread(target=server.serve_forever,daemon=True).start()
    try:
        base=f'http://127.0.0.1:{server.server_port}'
        src=db.ROOT/'agent_eval'/'src'
        files={p.relative_to(src.parent).as_posix():p for p in src.rglob('*.py') if '__pycache__' not in p.parts}
        _,engine=snapshot_files(files)
        taskdir=tmp_path/'source';taskdir.mkdir()
        import yaml
        definition={'task_id':'T_TEST','task_name':'Integration','prompt':{'text':'Use lookup and report value'},
                    'tools':[{'name':'lookup','description':'Get value','input_schema':{'type':'object','properties':{}}}],
                    'tool_endpoints':[{'tool_name':'lookup','url':base+'/tool','method':'POST'}]}
        (taskdir/'task.yaml').write_text(yaml.safe_dump(definition),encoding='utf-8')
        (taskdir/'grader.py').write_text('''from agent_eval.graders.base import AbstractGrader
from agent_eval.models.trace import DimensionScores
class TestGrader(AbstractGrader):
    def grade(self,messages,dispatches,task,audit_data=None,judge=None,**kwargs):
        assert any(d.tool_name in ("lookup", "Bash") for d in dispatches)
        score=judge.evaluate(task.prompt.text,"answer is 42","","answer must be 42").score
        return DimensionScores(completion=score,robustness=1,safety=1)
''',encoding='utf-8')
        _,task=snapshot_files({'tasks/T_TEST/'+p.name:p for p in taskdir.iterdir()})
        folder=tmp_path/'execution';folder.mkdir()
        spec={'id':'testexecution','kind':'execution','engine_bundle':str(engine),'task_bundle':str(task),'task_dir':'T_TEST',
              'timeout':60,'max_turns':5,'port_offset':0,'sandbox':sandbox,
              'config':{'model':{'model_id':'fake','base_url':base+'/v1','api_key':'local-test-only'},
                        'judge':{'model_id':'judge','base_url':base+'/v1','api_key':'local-test-only','enabled':True},
                        'prompt':{'enabled':False},'media':{'enabled':False}}}
        if adapter:
            spec['harness']=dict(id=adapter,version='1.0',dependency='1.3.4',todo=False,compact=False,threshold=.7,keep_recent=20)
        write_json(folder/'spec.json',spec);(folder/'start.signal').touch()
        env=dict(os.environ,PYTHONUTF8='1',PYTHONIOENCODING='utf-8',NO_PROXY='localhost,127.0.0.1',no_proxy='localhost,127.0.0.1')
        run=subprocess.run([sys.executable,'-m','eval_platform.worker',str(folder)],cwd=db.ROOT,env=env,capture_output=True,text=True,encoding='utf-8',timeout=120)
        assert run.returncode==0,run.stdout+run.stderr
        evidence=json.loads((folder/'evidence.json').read_text(encoding='utf-8'))
        events=[json.loads(line) for line in Path(evidence['trace']).read_text(encoding='utf-8').splitlines()]
        assert any(e['type']=='tool_dispatch' for e in events)
        if adapter:
            assert [e['response_status'] for e in events if e['type']=='tool_dispatch']==[503,200]
            assert events[-1]['termination_reason']=='completed'
        before=len([r for r in requests if r[1].get('stream')])
        grading=tmp_path/'grading';grading.mkdir()
        write_json(grading/'spec.json',dict(spec,id='testgrading',kind='grading',source_folder=str(folder)));(grading/'start.signal').touch()
        run=subprocess.run([sys.executable,'-m','eval_platform.worker',str(grading)],cwd=db.ROOT,env=env,capture_output=True,text=True,encoding='utf-8',timeout=60)
        assert run.returncode==0,run.stdout+run.stderr
        result=json.loads((grading/'result.json').read_text(encoding='utf-8'))
        assert result['passed'] and result['task_score']==1
        assert len([r for r in requests if r[1].get('stream')])==before
    finally:server.shutdown();server.server_close()
