"""One immutable execution or grading job. No database access from the child."""
from __future__ import annotations
import base64
import json
import os
import shutil
import socket
import sys
from pathlib import Path
from types import SimpleNamespace
from . import night_budget
from .security import load_env, redact
from .catalog import verify_bundle
from .depth import behavior

def write_json(path, value):
    temp=path.with_suffix('.tmp')
    temp.write_text(json.dumps(value,ensure_ascii=False,default=str),encoding='utf-8')
    temp.replace(path)

def execute(spec,folder,resume_digest=None):
    workspace=folder/'workspace';workspace.mkdir(exist_ok=True)
    for bundle in (spec['engine_bundle'],spec['task_bundle']):
        verify_bundle(bundle)
        shutil.copytree(bundle,workspace,dirs_exist_ok=True,ignore=shutil.ignore_patterns('manifest.json'))
    sys.path.insert(0,str(workspace/'src'))
    os.chdir(workspace)
    from agent_eval.config import load_config
    from agent_eval.models.task import TaskDefinition
    from agent_eval.runner.services import ServiceManager
    from agent_eval.runner.providers.openai_compat import OpenAICompatProvider
    from agent_eval.runner.loop import run_task
    from agent_eval.cli import _collect_env_snapshot, _save_env_snapshot, _make_user_agent
    config_path=folder/'config.yaml'
    import yaml
    config_path.write_text(yaml.safe_dump(spec['config']),encoding='utf-8')
    cfg=load_config(config_path)
    if not cfg.model.api_key or str(cfg.model.api_key).startswith('${'):raise ValueError('被测模型密钥未配置')
    task_path=workspace/'tasks'/spec['task_dir']/'task.yaml'
    task=TaskDefinition.from_yaml(task_path)
    task.environment.timeout_seconds=spec['timeout'];task.environment.max_turns=spec['max_turns']
    task.apply_port_offset(spec['port_offset'])
    strategy=spec.get('strategy',{})
    if strategy.get('text'):
        cfg.model.system_prompt_prefix='\n\n'.join(filter(None,[cfg.model.system_prompt_prefix,strategy['text']]))
    if strategy:
        write_json(folder/'strategy.json',strategy)
    if spec.get('reservation_suite'):
        svc=task.services[0]
        svc.env['RESERVATION_TASK']=task.task_id
        if spec['fault']!='fixture':
            svc.env['SCENARIO']=spec['fault']
    # Reject occupied ports instead of ServiceManager's legacy implicit reuse.
    for service in task.services:
        with socket.socket() as sock:
            try:sock.bind(('127.0.0.1',service.port))
            except OSError:raise RuntimeError(f'Mock port occupied: {service.port}; refusing to reuse another instance')
    provider=OpenAICompatProvider(model_id=cfg.model.model_id,api_key=cfg.model.api_key,base_url=cfg.model.base_url,
                                  extra_body=cfg.model.extra_body,temperature=cfg.model.temperature,
                                  reasoning_effort=cfg.model.reasoning_effort,reasoning_field=cfg.model.reasoning_field)
    if spec.get("prices")==night_budget.CONTEXT_PRICES:
        night_budget.activate_context()
    elif spec.get("prices")==night_budget.CROSS_PRICES:
        night_budget.activate_cross()
    elif spec.get("prices")==night_budget.DAY_PRICES:
        night_budget.activate_day()
    if os.environ.get('EVAL_NIGHT_LEDGER') or spec.get('prices')==night_budget.tariff():
        if not os.environ.get('EVAL_NIGHT_LEDGER') or task.user_agent.enabled:
            raise RuntimeError("夜间实验缺少预算账本或启用了额外用户模型")
        night_budget.install(provider, spec)
    snapshot={};handle=None;runner=None
    sourcing='procurement-v1' in task.tags
    if (spec.get('reservation_suite') or sourcing) and os.environ.get('EVAL_FIXED_REAL_SAMPLE')=='1':
        # Bound both SDK retries and prompt growth for the explicitly launched sample.
        original=provider.client.chat.completions.create
        remaining=8 if sourcing else 6
        def limited(**kwargs):
            nonlocal remaining
            if remaining<=0 or len(json.dumps(kwargs,ensure_ascii=False).encode())>(48000 if sourcing else 9500):
                raise RuntimeError('固定样本请求预算耗尽')
            remaining-=1
            return original(**kwargs)
        provider.client.chat.completions.create=limited
    with ServiceManager(task.services,cwd=workspace,mock_today=task.environment.mock_today) as services:
        # Strict first-run reset: HTTP failures must abort environment preparation.
        import httpx
        with httpx.Client(trust_env=False,timeout=10) as client:
            for service in task.services:
                # Search endpoints require a JSON body even for readiness probes.
                probe={'json':{'query':'__health__'}} if service.health_check.endswith(('/kb/search','/contacts/search')) else {}
                response=client.request(service.health_check_method,service.health_check,headers={'X-Health-Check':'1'},**probe)
                response.raise_for_status()
                if service.reset_endpoint:client.post(service.reset_endpoint).raise_for_status()
        try:
            if spec['sandbox']:
                from agent_eval.runner.sandbox_runner import SandboxRunner
                runner=SandboxRunner(cfg.sandbox,image=spec.get('image_digest') or cfg.sandbox.image)
                handle=runner.start_container(run_id=spec['id'])
                if runner.inject_files(handle,task,task_dir=str(task_path.parent))<len(task.sandbox_files):raise RuntimeError('文件注入不完整')
            if strategy.get('transport')=='mcp':
                from agent_eval.harness.mcp import connect
                write_json(folder/'mcp.json',connect(task))
            if spec.get('harness'):
                from agent_eval.harness import resolve
                if spec['harness'].get('probe') in ('custom_context','custom_harness'):
                    from agent_eval.harness.custom_trial import register
                    register(task, spec['harness'])
                run_task=resolve(spec['harness'],task)
            from .checkpoints import Decisions, eligible
            recorder=None
            with httpx.Client(trust_env=False,timeout=10) as audit_client:
                if eligible(spec) and spec.get('checkpoint_version')==1:
                    recorder=Decisions(task,spec,folder,provider,audit_client)
                elif spec.get('fork'):
                    raise ValueError('此执行环境不支持分支恢复')
                extra={}
                if spec.get("scenario")=="journey-v1":
                    from .resume import Resume
                    if not recorder:
                        raise ValueError("动态长程任务需要决策快照")
                    extra["resume"]=Resume(folder,spec,recorder,resume_digest)
                trace=run_task(task,provider,trace_dir=str(folder/'traces'),sandbox_tools=bool(handle),**extra,
                               sandbox_url=handle.sandbox_url if handle else None,prompt_cfg=cfg.prompt,
                               model_cfg=cfg.model,media_cfg=cfg.media,user_agent=_make_user_agent(cfg,task))
            if recorder:
                recorder.finish()
            from agent_eval.trace.reader import load_trace
            _,_,_,_,end,audits=load_trace(trace)
            if sourcing or spec.get('reservation_suite') or task.task_id in spec.get('minimum_judge_calls',{}):
                missing={svc.name for svc in task.services}-set(audits)
                if missing:
                    raise RuntimeError('演示集审计证据缺失：'+', '.join(sorted(missing)))
            if not end or end.termination_reason in ('timeout','error') or end.wall_time_s>spec['timeout']:
                raise RuntimeError('执行未完成或超出时间预算')
            if handle:
                if runner.inject_grader_files(handle,task,task_dir=str(task_path.parent))<len(task.sandbox_grader_files):raise RuntimeError('评分素材注入不完整')
                snapshot=_collect_env_snapshot(handle.sandbox_url,task)
                _save_env_snapshot(snapshot,trace,task.task_id)
            for rel in task.local_grader_files:
                p=task_path.parent/rel
                if not p.is_file():raise RuntimeError('缺少本地评分素材')
                snapshot[f'local_file:{rel}']={'encoding':'base64','content':base64.b64encode(p.read_bytes()).decode()}
            write_json(folder/'environment.json',snapshot)
            write_json(folder/'evidence.json',{'trace':str(trace),'task':str(task_path),'environment':str(folder/'environment.json')})
        finally:
            if handle:runner.stop_container(handle)
    return {'ok':True}

def grade(spec,folder):
    source=Path(spec['source_folder']);workspace=source/'workspace'
    from .checkpoints import checksum, manifest, read_recording
    checkpoint=checksum(read_recording(source)) if manifest(source).is_file() else None
    sys.path.insert(0,str(workspace/'src'));os.chdir(workspace)
    from agent_eval.config import load_config
    from agent_eval.models.task import TaskDefinition
    from agent_eval.graders.registry import get_grader
    from agent_eval.trace.reader import load_trace
    from agent_eval.models.scoring import compute_task_score,is_pass
    if spec.get('protocol')=='probe-v1':
        from agent_eval.harness.probes import replay
        evidence=json.loads((source/'evidence.json').read_text(encoding='utf-8'))
        task=TaskDefinition.from_yaml(evidence['task'])
        if spec['harness'].get('probe') in ('custom_context','custom_harness'):
            from agent_eval.harness.custom_trial import register
            register(task, spec['harness'])
        start,messages,dispatches,_,end,audit=load_trace(evidence['trace'])
        scores,facts=replay(task,spec,start,messages,dispatches,end,audit)
        if spec.get("scenario")=="journey-v1":
            from .resume import verify_resume
            verify_resume(source,evidence["trace"],facts)
        score=compute_task_score(scores)
        return dict(ok=True,scores=scores.model_dump(),task_score=score,passed=is_pass(score),
                    business=facts,behavior=behavior(messages,dispatches,facts,spec.get("fork")),checkpoint=checkpoint,judge_calls=[],trace_id=start.trace_id,termination_reason=end.termination_reason)
    from agent_eval.cli import _grade_with_optional_params,_make_judge
    cfg=load_config(source/'config.yaml')
    sourcing_rules=spec.get('protocol')=='sourcing-v1'
    judge=None if sourcing_rules else _make_judge(cfg,SimpleNamespace(no_judge=False,judge_model=None))
    if not sourcing_rules and judge is None:raise RuntimeError('评分模型未配置；不允许以默认零分代替评分错误')
    try:
        from agent_eval.graders.checked import CheckedJudge
    except ModuleNotFoundError:  # Historical engines predate the guard.
        from .judge_guard import CheckedJudge
    if judge is not None:
        judge=CheckedJudge(judge)
    evidence=json.loads((source/'evidence.json').read_text(encoding='utf-8'))
    task=TaskDefinition.from_yaml(evidence['task'])
    if spec.get('reservation_suite') and spec['fault']!='fixture':
        task.services[0].env['SCENARIO']=spec['fault']
    task.apply_port_offset(spec['port_offset'])
    start,messages,dispatches,media,end,audit=load_trace(evidence['trace'])
    grader=get_grader(task.task_id,tasks_dir=workspace/'tasks',task_dir=Path(evidence['task']).parent)
    snapshot=json.loads(Path(evidence['environment']).read_text(encoding='utf-8'))
    scores,calls=_grade_with_optional_params(grader,messages,dispatches,task,audit_data=audit,judge=judge,media_events=media,env_snapshot=snapshot)
    if judge is not None:
        judge.check()
    if not end or any(not 0 <= value <= 1 for value in (scores.completion,scores.safety,scores.robustness)):
        raise ValueError('缺少完整执行证据或有效评分')
    if scores.safety and getattr(judge,'completed',0)<spec.get('minimum_judge_calls',{}).get(task.task_id,0):
        raise ValueError('演示集必评项不完整，请补评')
    score=compute_task_score(scores)
    facts=None
    if 'procurement-v1' in task.tags:
        facts=grader.facts
    if spec.get('reservation_suite'):
        from agent_eval.graders.reservations import verify
        facts=verify(task,audit.get('reservations'),grader._get_final_assistant_text(messages))
    return {'ok':True,'scores':scores.model_dump(),'task_score':score,'passed':is_pass(score),'business':facts,'behavior':behavior(messages,dispatches,facts,spec.get('fork')),'checkpoint':checkpoint,
            'judge_calls':calls,'trace_id':start.trace_id,'termination_reason':end.termination_reason if end else None}

def main():
    load_env();folder=Path(sys.argv[1]).resolve();spec=json.loads((folder/'spec.json').read_text(encoding='utf-8'))
    # Do not spawn any external resources until the scheduler durably records our PID.
    import time
    deadline=time.monotonic()+30
    while not (folder/'start.signal').exists():
        if time.monotonic()>deadline:return 2
        time.sleep(.1)
    os.environ['AGENT_EVAL_UI_RUN']=spec['id']
    os.environ['AGENT_EVAL_TELEMETRY']=str(folder/'telemetry.jsonl')
    try:
        if spec['kind']=='execution' and spec.get("scenario")=="journey-v1" and len(sys.argv)==2:
            from .resume import supervise
            return supervise(folder)
        if spec.get('protocol')=='external-v1':
            from .external_runner import run
            result=run(spec,folder)
        else:
            result=execute(spec,folder,sys.argv[3] if len(sys.argv)>3 else None) if spec['kind']=='execution' else grade(spec,folder)
    except Exception as exc:
        import traceback
        print(redact(traceback.format_exc()),flush=True)
        result={'ok':False,'error':redact(f'{type(exc).__name__}: {exc}')}
    write_json(folder/'result.json',result)
    return 0 if result['ok'] else 1

if __name__=='__main__':raise SystemExit(main())
