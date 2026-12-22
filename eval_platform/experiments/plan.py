"""Build immutable plans without touching the scheduler or calling model APIs."""
from contextvars import ContextVar
import hashlib
import json
import os
from importlib.metadata import version, PackageNotFoundError
from typing import Annotated, Literal
from fastapi import HTTPException
from sqlalchemy import select
from pydantic import BaseModel, ConfigDict, Field
from agent_eval.harness import VERSION, CAPABILITIES
from agent_eval.harness.drivers import LABELS, supported
from agent_eval.harness.context import DEFAULTS
from .coding_cases import SUITES as BUILTINS, preflight
from ..custom_lab import CUSTOM, access
from agent_eval.config import Config
from agent_eval.runner.media_loader import collect_media_references
from .. import db
from ..catalog import PROJECT, verify_bundle
from ..security import freeze_config
from .versions import strategy, STOP_ARMS
from .gates import Limits
from pathlib import Path

DEMO = json.loads((PROJECT/'evaluation_sets/harness_demo/tasks.json').read_text(encoding='utf8'))
REGRESSION = json.loads((PROJECT/'evaluation_sets/regression.json').read_text(encoding='utf8'))
SOURCING = json.loads((PROJECT/'evaluation_sets/sourcing.json').read_text(encoding='utf8'))
PRICES = json.loads(Path(__file__).with_name('prices.json').read_text(encoding='utf8'))

# Scoped to the isolated CLI client. Interactive and historical batches retain USD.
PLAN_PRICES = ContextVar("plan_prices", default=PRICES)


class ContextSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    evolution: bool = False
    length: Literal[1024,2048,4096,8192,16384,32768,65536] = DEFAULTS["length"]
    budget: int = Field(default=DEFAULTS["budget"], ge=128, le=32768)
    position: Literal[0,10,50,90] = DEFAULTS["position"]
    noise: int = Field(default=DEFAULTS["noise"], ge=0, le=100)
    steps: Literal[10,25,50,100] = DEFAULTS["steps"]
    tools: Literal[5,20,50,100] = DEFAULTS["tools"]
    discovery: Literal["all","search"] = DEFAULTS["discovery"]


SUITES = {**BUILTINS, **CUSTOM}
CONTEXT_SIZE = len(SUITES["context"]["cases"])


class Plan(BaseModel):
    model_config = ConfigDict(extra='forbid')
    limits: Limits | None = None
    name: str = Field(min_length=1, max_length=80)
    mode: Literal['model','harness','matrix','ablation','optimization']
    factor: Literal['prompt','skill','transport','allocation','allocation_2x2','adaptive_stop','stop_ablation','memory','horizon','team','coding','swe','retention','journey','coordination','context','custom_context','custom_harness']='prompt'
    execution_guard: bool = Field(default=False,strict=True)
    cross_models: bool = Field(default=False, strict=True)
    policies: list[str] | None = Field(default=None,min_length=1,max_length=8)
    context: ContextSettings | None = None
    probe_runners: list[str] | None = Field(default=None,min_length=2,max_length=3)
    scenario_seed: int = Field(default=42,ge=0,le=2147483647)
    context_cases: list[Annotated[int, Field(strict=True, ge=1, le=CONTEXT_SIZE)]] | None = Field(default=None, min_length=1, max_length=CONTEXT_SIZE)
    probe_cases: list[Annotated[int, Field(strict=True, ge=1)]] | None = Field(default=None, min_length=1, max_length=1000)
    fixed_context: bool = Field(default=False, strict=True)
    fault: Literal['fixture','clean','timeout','updated','uncertain']='fixture'
    model_ids: list[str] = Field(min_length=1,max_length=6)
    task_set_id: str
    framework: Literal['native','langgraph','planact'] = 'native'
    todo: bool = False
    compact: bool = False
    threshold: float = Field(default=.7, ge=.01, le=1)
    keep_recent: int = Field(default=3, ge=1, le=100)
    variants: list[Literal['base','todo','compact','both']] = Field(
        default_factory=lambda:['base','todo','compact','both'],min_length=2,max_length=4)
    trials: int = Field(default=3,ge=1,le=10)
    concurrency: int = Field(default=2,ge=1,le=16)
    timeout: int = Field(default=900,ge=30,le=7200)
    max_turns: int = Field(default=30,ge=1,le=200)
    sandbox: bool = False


def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,allow_nan=False).encode()).hexdigest()


def dependency(name):
    try:
        return version(name)
    except PackageNotFoundError:
        return None


def catalog():
    return [dict(id=k,version=VERSION,capabilities=v,dependency=dependency(k) if k=='langgraph' else None)
            for k,v in CAPABILITIES.items()]


def probe_profiles(body, suite):
    runners = body.probe_runners or [body.framework]
    allowed = supported(body.factor)
    if len(set(runners)) != len(runners) or set(runners)-set(allowed):
        raise HTTPException(422, "执行器重复或不支持本协议")
    choices = dict(zip(suite.get("policies", ["base","active"]),suite["arms"]))
    selected = body.policies or list(choices)
    if body.factor=="context":
        choices.update(adaptive="自适应保护",validated="结构化状态 + 提交校验")
    if body.factor=="swe":
        choices["guarded"]="测试驱动 + 参数校验与收尾"
    if len(set(selected))!=len(selected) or set(selected)-set(choices):
        raise HTTPException(422, "策略重复或与评测协议不匹配")
    if (len(runners)>1) != (len(selected)==1):
        raise HTTPException(422, "固定一个执行器对照多个策略，或固定一项策略对照多个执行器")
    rows = []
    for runner in runners:
        dep = dependency("langgraph") if runner=="langgraph" else None
        if runner=="langgraph" and not dep:
            raise HTTPException(422,"缺少 LangGraph 依赖")
        for key in selected:
            label = choices[key] if runner=="native" and len(runners)==1 else LABELS[runner]+" · "+choices[key]
            row = dict(id=runner, version=VERSION, probe=body.factor, label=label,
                       todo=False, compact=False, dependency=dep)
            if suite.get("advanced"):
                row["policy"]=key
                if suite.get("custom"):
                    row["enabled"]=key in ("verify", "tail", "edges")
            else:
                row["enabled"]=key in ("active","guarded")
                if key=="guarded":
                    row["coding_guard"]=True
            if body.factor=="context":
                row["context"]=(body.context or ContextSettings()).model_dump()
            rows.append(row)
    return rows


def profiles(body):
    if body.mode=='optimization':
        if body.factor in SUITES:
            return probe_profiles(body, SUITES[body.factor])
        rows=[(body.framework,body.todo,body.compact)]*2
    elif body.mode=='ablation':
        if len(set(body.variants))!=len(body.variants):
            raise HTTPException(422,'消融方案不能重复')
        rows=[('native',v in ('todo','both'),v in ('compact','both')) for v in body.variants]
    elif body.mode=='model':
        rows=[(body.framework,body.todo,body.compact)]
    else:
        rows=[('native',body.todo,body.compact),('langgraph',False,False)]
    out=[]
    for key,todo,compact in rows:
        dep=dependency('langgraph') if key=='langgraph' else None
        if key=='langgraph' and (not dep or todo or compact):
            raise HTTPException(422,'LangGraph 需安装依赖，且不支持 Native 的组件开关')
        name=('Native' if key=='native' else 'LangGraph')+(' + Todo' if todo else '')+(' + Compact' if compact else '')
        out.append(dict(id=key,label=name,version=VERSION,dependency=dep,todo=todo,compact=compact,
                        threshold=body.threshold,keep_recent=body.keep_recent))
    if body.mode=='optimization':
        label=out[0]['label']
        out[0]['label']+=' · 基线'
        if body.factor=='stop_ablation':
            return [dict(out[0],allocation='dp-v1',label=label+' · '+name)
                    for name in ('完整专用规则','移除最优声明','移除单次限制','移除金额条件')]
        if body.factor in ('allocation','allocation_2x2','adaptive_stop'):
            out[1]['label']+=' · 组合计算器'
            out[1]['allocation']='dp-v1'
            if body.factor=='adaptive_stop':
                out.append(dict(out[1],label=label+' · 计算器 + 通用停止'))
                out.append(dict(out[1],label=label+' · 计算器 + 条件停止'))
                if body.execution_guard:
                    for arm in out:
                        arm.update(concise=True,output_limit=1024)
                    out[-1].update(controller=True,label=label+' · 计算器 + 条件停止与状态机')
                return out
            if body.factor=='allocation_2x2':
                out.append(dict(out[0],label=label+' · 仅停止规则'))
            out.append(dict(out[1],label=label+' · 计算器 + 停止规则'))
        else:
            out[1]['label']+=' · '+{'prompt':'Prompt v1','skill':'Skill v1','transport':'MCP'}[body.factor]
    return out


def build(s,body,*,allow_sealed=False,user=None):
    if not body.name.strip() or len(set(body.model_ids))!=len(body.model_ids):
        raise HTTPException(422,'实验名称为空或模型重复')
    paired_stop=body.cross_models and body.factor=="adaptive_stop" and body.execution_guard
    if body.cross_models and (body.mode!='optimization' or (body.factor=='adaptive_stop' and not paired_stop)):
        raise HTTPException(422,'跨模型复验需使用策略优化，压力采购还需启用执行控制')
    if (body.cross_models or body.mode in ('model','matrix')) != (len(body.model_ids)>1):
        raise HTTPException(422,'多模型对照需选择 2–6 个模型，单模型实验请选择一个模型')
    if body.concurrency>int(os.environ.get('EVAL_SLOTS','4')):
        raise HTTPException(422,'每批并发超过系统槽位')
    ts=s.get(db.TaskSet,body.task_set_id)
    if ts and ts.status in CUSTOM:
        if not user:
            raise HTTPException(403,'需要实验室账号')
        access(s,ts.id,user)
    sealed = bool(ts and ts.status=='sealed')
    probe=body.factor if body.factor in SUITES else None
    if (body.context_cases is not None or body.fixed_context) and probe != "context":
        raise HTTPException(422, "固定题号和材料仅适用于上下文工程评测")
    if body.probe_cases is not None and (not probe or probe == "context"):
        raise HTTPException(422, "专项选题需要与任务集对应的能力协议")
    if body.context and probe!="context":
        raise HTTPException(422,"上下文参数只能用于上下文协议")
    if not probe and (body.probe_runners or body.framework=="planact"):
        raise HTTPException(422,"此执行器配置仅适用于能力协议")
    if body.policies is not None and probe!='swe' and not SUITES.get(probe,{}).get('advanced') and not body.probe_runners:
        raise HTTPException(422,'仅进阶能力实验支持策略选择')
    if probe:
        if not ts or ts.status!=probe or body.mode!='optimization':
            raise HTTPException(422,'能力评测需要对应的专用任务集与对照策略')
        if body.todo or body.compact or body.sandbox or body.fault!='fixture':
            raise HTTPException(422,'能力评测使用独立环境，不叠加普通任务的组件与故障选项')
        if body.max_turns<SUITES[probe]['minimum']:
            raise HTTPException(422,f"每次试验至少需要 {SUITES[probe]['minimum']} 轮预算")
    if not ts or not ts.task_ids or (not probe and ts.status!='published' and not (sealed and allow_sealed)):
        raise HTTPException(422,'需要已发布且非空的评测集')
    if sealed:
        generation=s.scalar(select(db.Generation).where(db.Generation.holdout==ts.id))
        if not generation or generation.experiment:
            raise HTTPException(409,'隐藏集已使用或不可用，请创建新版本')
    hs=profiles(body)
    if body.execution_guard and (body.factor!="adaptive_stop" or body.mode!="optimization"):
        raise HTTPException(422,"执行控制仅适用于采购条件停止对照")
    graph=any(h['id']=='langgraph' for h in hs)
    if graph and body.sandbox:
        raise HTTPException(422,'LangGraph HTTP 无沙箱工具，请关闭 Docker 并使用纯文本任务集')
    tasks=[s.get(db.Task,tid) for tid in ts.task_ids]
    if any(not t or t.missing for t in tasks):
        raise HTTPException(422,'包含不存在或缺少素材的任务')
    engines={t.definition.get('_engine_digest') for t in tasks}
    if s.scalar(select(db.Generation.id).where(
        (db.Generation.holdout==ts.id) | (db.Generation.development==ts.id),
        db.Generation.config["difficulty"].as_string()=="stress")):
        for h in hs:
            if h.get("allocation"):
                h["allocation"]="dp-v2"
    if any(t.definition.get('_probe')!=probe for t in tasks):
        raise HTTPException(422,'能力评测任务不可混用')
    selected_cases = body.context_cases if probe == 'context' else body.probe_cases
    if selected_cases is not None:
        requested = {f"probe-{probe}-{i}" for i in selected_cases}
        if len(requested) != len(selected_cases):
            raise HTTPException(422, "同一题号不能重复选择")
        tasks = [t for t in tasks if t.task_key in requested]
        if {t.task_key for t in tasks} != requested:
            raise HTTPException(422, "所选题号不在该题库版本中，请重新选题")
    suite=all(t.task_key in REGRESSION and 'reservations-v1' in t.definition.get('tags',[]) for t in tasks)
    if any((t.category==db.HIDDEN_CATEGORY)!=sealed for t in tasks):
        raise HTTPException(422,'隐藏集不可与公开题混用')
    sourcing=all((t.task_key in SOURCING or t.definition.get('_generator')) and
                 'procurement-v1' in t.definition.get('tags',[]) for t in tasks)
    if any(t.task_key in SOURCING or 'procurement-v1' in t.definition.get('tags',[]) for t in tasks) and (not sourcing or body.sandbox):
        raise HTTPException(422,'采购任务需单独使用 HTTP 评测集')
    if not suite and any(t.task_key in REGRESSION for t in tasks):
        raise HTTPException(422,'库存回归任务使用独立评分协议，请单独成集')
    if (body.fault!='fixture' or (body.mode=='optimization' and body.factor=='transport')) and not suite:
        raise HTTPException(422,'故障注入和 MCP 发现需使用库存回归集')
    if suite and body.sandbox:
        raise HTTPException(422,'库存回归集只支持隔离 HTTP 服务')
    if len(engines)!=1 or not all(engines):
        raise HTTPException(422,'请使用同一引擎版本重新发布评测集')
    engine=engines.pop()
    folder=db.DATA/'bundles'/engine
    if probe and (body.probe_runners or body.framework!='native' or probe=='context') and not (
            folder/'src/agent_eval/harness/drivers.py').is_file():
        raise HTTPException(422,"旧引擎不支持该执行器，请重新同步题集")
    if probe=='context':
        cfg=hs[0]["context"]
        if (cfg["evolution"] or any(h["policy"]=="adaptive" for h in hs)) and not (
                folder/'src/agent_eval/harness/adaptive.py').is_file():
            raise HTTPException(422,"请重新发布 M8 题集")
        if cfg["budget"]>=cfg["length"]:
            raise HTTPException(422,"压缩预算必须小于原始历史长度")
        families = list(SUITES["context"]["families"])
        long_task = any(families[(int(t.task_key.rsplit("-", 1)[1])-1) % len(families)] == "long" for t in tasks)
        min_turns=(cfg["steps"] if long_task else 1)+3+int(any(h["policy"]=="summary" for h in hs))+int(any(h["id"]=="planact" for h in hs))
        min_turns+=int(cfg["discovery"]=="search")
        min_turns+=int(any(h["policy"]=="validated" for h in hs))
        if body.max_turns<min_turns:
            raise HTTPException(422,f"所选任务与执行器至少需要 {min_turns} 轮")
    if body.mode=='optimization' and body.factor in ('allocation','allocation_2x2','adaptive_stop','stop_ablation'):
        if not sourcing or graph or not (folder/'src/agent_eval/harness/allocation.py').is_file():
            raise HTTPException(422,'组合计算器要求 Native 和最新的多供应商采购评测集')
    if suite and not (folder/'src/agent_eval/harness/mcp.py').is_file():
        raise HTTPException(422,'请重新同步库存回归集')
    if not (folder/'src/agent_eval/harness/__init__.py').is_file():
        raise HTTPException(422,'旧引擎没有适配器，请同步新任务并重新发布，或使用演示集')
    try:
        verify_bundle(folder)
        for t in tasks:
            verify_bundle(t.bundle)
            d=t.definition
            needs_box='multimodal' in d.get('tags',[]) or any(d.get(k) for k in (
                'sandbox_files','sandbox_grader_files','env_snapshot_files','env_snapshot_commands'))
            if needs_box and not body.sandbox:
                raise HTTPException(422,f'{t.task_key} 需要 Docker，无法作为纯 HTTP 对照')
            prompt=d.get('prompt',{})
            if graph and (collect_media_references(prompt.get('text',''),prompt.get('attachments'))
                          or d.get('user_agent',{}).get('enabled')):
                raise HTTPException(422,f'{t.task_key} 超出 LangGraph 的单轮用户文本能力')
            if any(not svc.get('reset_endpoint') for svc in d.get('services',[])):
                raise HTTPException(422,f'{t.task_key} 存在不可重置的模拟服务')
    except (ValueError,OSError) as exc:
        raise HTTPException(422,'快照损坏或缺失，请重新同步') from exc
    models=[s.get(db.Model,key) for key in body.model_ids]
    if not all(models):
        raise HTTPException(422,'模型不存在')
    try:
        configs=[freeze_config(m.config,rule_only=bool(probe or sourcing)) for m in models]
        for c in configs:
            Config.model_validate(c)
    except ValueError as exc:
        raise HTTPException(422,str(exc) if type(exc) is ValueError else '模型配置不合法') from exc
    if len({digest(c['model']) for c in configs})!=len(models):
        raise HTTPException(422,'模型配置重复，请选择不同模型')
    if len({digest({k:v for k,v in c.items() if k!='model'}) for c in configs})!=1 or len({
        c['model'].get('system_prompt_prefix') for c in configs})!=1:
        raise HTTPException(422,'模型以外的运行配置、提示词、裁判或工具环境不一致')
    common=dict(body.model_dump(include={'task_set_id','trials','timeout','max_turns','sandbox','concurrency'}),
                task_ids=[t.id for t in tasks],engine_digest=engine,threshold=.75,
                protocol='sourcing-v1' if sourcing else 'reservations-v1-80c20r' if suite else 'v2-checked-80c20r',
                task_digests={t.id:t.digest for t in tasks},scenario='procurement-v1' if sourcing else 'reservations-v1' if suite else 'reset-fixtures-v1',
                fault=body.fault,reservation_suite=suite,prices=PLAN_PRICES.get(),
                factor=body.factor if body.mode=='optimization' else None,
                minimum_judge_calls={t.task_key:3 for t in tasks if t.task_key in DEMO},
                tools={t.id:[x['name'] for x in t.definition.get('tools',[])] for t in tasks},
                prompt_digest=digest([configs[0].get('prompt'),configs[0]['model'].get('system_prompt_prefix')]),
                dependencies={k:dependency(k) for k in ('openai','pydantic','httpx','langgraph','langchain-core')})
    if probe:
        common.update(protocol='probe-v1',scenario=probe+'-v1')
    if probe in CUSTOM:
        common['tools'] = {t.id:t.definition['_custom_tools'] for t in tasks}
        if probe=='custom_context':
            if body.max_turns<max(t.definition.get('_custom_turns',1) for t in tasks):
                raise HTTPException(422,'含分轮变更的自定义题至少需要 2 轮')
            common['dependencies']['tiktoken']=dependency('tiktoken')
            if common['dependencies']['tiktoken']!='0.12.0':
                raise HTTPException(422,'请安装 tiktoken==0.12.0')
    if probe in ('journey','context'):
        common['scenario_seed']=body.scenario_seed
    if probe=="context":
        if body.fixed_context:
            common["fixed_context"] = True
        common["dependencies"]["tiktoken"]=dependency("tiktoken")
        if common["dependencies"]["tiktoken"]!="0.12.0":
            raise HTTPException(422,"请安装 tiktoken==0.12.0")
    if probe in ('coding','swe'):
        common['image_digest'] = preflight(tasks)
        common['coding_tests'] = {t.id:t.definition['_tests'] for t in tasks}
        common['dependencies']['docker'] = dependency('docker')
        common['tools'] = {t.id:['code.'+v for v in ('read','search','replace','test','diff','submit')] for t in tasks}
        if probe=='swe':
            for names in common['tools'].values():
                names.append('code.tree')
        for profile in hs:
            profile['image_digest'] = common['image_digest']
    if body.limits:
        common['limits']=body.limits.model_dump(exclude_none=True)
    if (folder/'src/agent_eval/harness/probes.py').is_file() and 'capture_state' in (
            folder/'src/agent_eval/harness/probes.py').read_text(encoding='utf8'):
        common.update(checkpoint_version=1)
    if body.sandbox:
        try:
            import docker
            client=docker.from_env(timeout=5)
            try:
                image=configs[0].get('sandbox',{}).get('image','agent_eval-agent:latest')
                common['image_digest']=client.images.get(image).id
            finally:
                client.close()
        except Exception as exc:
            raise HTTPException(422,'Docker 不可用或镜像缺失') from exc
    if sealed:
        common['holdout']=dict(commitment=generation.commitment,version=generation.config['version'],
                               count=len(tasks),generation=generation.id)
    def version(i):
        if body.mode=='optimization' and body.factor=='stop_ablation':
            return strategy(STOP_ARMS[i],'none','http')
        if body.mode=='optimization' and body.factor=='adaptive_stop' and i>=2:
            return strategy('quote-stop-v2' if i==2 else 'adaptive-stop-v1','none','http')
        if body.mode=='optimization' and body.factor=='allocation_2x2' and i in (2,3):
            return strategy('quote-stop-v2','none','http')
        if body.mode=='optimization' and body.factor=='allocation' and i==2:
            return strategy('allocation-stop-v1','none','http')
        change=body.factor if body.mode=='optimization' and i==1 else None
        return strategy('verify-v1' if change=='prompt' else 'base',
                        'safe-write-v1' if change=='skill' else 'none','mcp' if change=='transport' else 'http')
    indices=(2,3) if paired_stop else range(len(hs))
    return [dict(common,model_id=m.id,model_name=m.name,config=c,harness=h,strategy=version(i),
                 name=f'{body.name} · {m.name} / {h["label"]}')
            for m,c in zip(models,configs) for i in indices for h in (hs[i],)]


def check_comparable(batches):
    snapshots=[b.snapshot for b in batches]
    if not any(x.get('harness') for x in snapshots):
        return  # Historical comparisons retain v1 semantics.
    if not all(x.get('harness') for x in snapshots):
        raise HTTPException(409,'旧批次缺少框架快照，不能参与严格对比')
    keys=('task_ids','task_digests','engine_digest','protocol','threshold','trials','timeout','max_turns',
          'concurrency','sandbox','image_digest','coding_tests','prompt_digest','scenario','scenario_seed','fixed_context','fault','factor','tools','dependencies','minimum_judge_calls')
    if any(s.get('factor') for s in snapshots) and len({s.get('experiment_id') for s in snapshots})>1:
        raise HTTPException(409,'策略优化只允许在同一实验内配对')
    if len({digest([[x.get(k) for k in keys],{k:v for k,v in x['config'].items() if k!='model'}])
            for x in snapshots})>1:
        raise HTTPException(409,'任务、引擎、评分、提示、工具或预算不一致')
    if len({digest(x['config']['model']) for x in snapshots})>1 and len({digest(x['harness']) for x in snapshots})>1:
        raise HTTPException(409,'同时改变了模型和框架，请在矩阵内按行或按列配对')

