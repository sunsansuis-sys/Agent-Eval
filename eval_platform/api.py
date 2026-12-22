from __future__ import annotations
import hashlib
import json
import os
import re
import secrets
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Literal
from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy import select, func
from . import db
from . import quality
from .custom_lab import CUSTOM, access as lab_access
from .catalog import sync_tasks, import_configs, verify_bundle
from .task_labels import classify
from .curated_sets import purpose
from .security import contained, load_env, password_hash, password_ok, redact, freeze_config

load_env()
app = FastAPI(title='Agent Eval Platform', version='1.0.0')
_login_limits = {}

def auth(request: Request):
    token = request.cookies.get('eval_session', '')
    key = hashlib.sha256(token.encode()).hexdigest()
    with db.transaction() as s:
        session = s.get(db.Session, key)
        if not session or session.expires < db.now(): raise HTTPException(401, '请登录')
        if request.method not in ('GET','HEAD','OPTIONS'):
            if not secrets.compare_digest(request.headers.get('X-CSRF-Token', ''), session.csrf):
                raise HTTPException(403, 'CSRF 校验失败')
        user = s.get(db.User, session.user_id)
        if not user: raise HTTPException(401)
        access=s.get(db.UserAccess,user.id)
        if access and not access.enabled: raise HTTPException(403,'账号已停用')
        return {'id': user.id, 'name': user.name, 'role': user.role, 'csrf': session.csrf}

def admin(user=Depends(auth)):
    if user['role'] != 'admin': raise HTTPException(403, '需要管理员权限')
    return user

def owned(s, batch_id, user, *, allow_sealed=False):
    b = s.get(db.Batch, batch_id)
    if not b or (b.owner != user['id'] and user['role'] != 'admin'): raise HTTPException(404)
    if b.snapshot.get('holdout') and not allow_sealed: raise HTTPException(404)
    return b

def audit(s,user,action,target): s.add(db.Audit(actor=user['id'],action=action,target=target))
def columns(obj, names): return {k:getattr(obj,k) for k in names.split()}

class Login(BaseModel):
    name: str = Field(max_length=80)
    password: str = Field(max_length=256)

@app.post('/api/auth/login')
def login(body: Login, request: Request, response: Response):
    key = request.client.host if request.client else 'unknown'
    attempts = [t for t in _login_limits.get(key,[]) if t > time.time()-60]
    if len(attempts) >= 10: raise HTTPException(429,'请稍后重试')
    _login_limits[key] = attempts + [time.time()]
    origin = request.headers.get('origin')
    if origin and origin.rstrip('/') != str(request.base_url).rstrip('/'):
        raise HTTPException(403,'不允许跨站登录')
    with db.transaction() as s:
        u = s.scalar(select(db.User).where(db.User.name == body.name))
        if not u or not password_ok(body.password,u.password): raise HTTPException(401,'用户名或密码错误')
        access=s.get(db.UserAccess,u.id)
        if access and not access.enabled: raise HTTPException(403,'账号已停用')
        token=secrets.token_urlsafe(32); csrf=secrets.token_urlsafe(32)
        s.add(db.Session(id=hashlib.sha256(token.encode()).hexdigest(),user_id=u.id,csrf=csrf,
                        expires=(datetime.now(timezone.utc)+timedelta(hours=12)).isoformat()))
        response.set_cookie('eval_session',token,httponly=True,samesite='strict',max_age=43200,
                            secure=os.environ.get('EVAL_SECURE_COOKIE','0')=='1')
        return {'name':u.name,'role':u.role,'csrf':csrf}

@app.get('/api/me')
def me(user=Depends(auth)): return user

@app.post('/api/auth/logout')
def logout(request: Request,response: Response,user=Depends(auth)):
    with db.transaction() as s:
        x=s.get(db.Session,hashlib.sha256(request.cookies['eval_session'].encode()).hexdigest())
        if x: s.delete(x)
    response.delete_cookie('eval_session'); return {'ok':True}

class NewUser(Login):
    role: Literal['user','admin']='user'

@app.post('/api/users')
def create_user(body:NewUser,user=Depends(admin)):
    if len(body.password)<12: raise HTTPException(422,'密码至少 12 位')
    if not body.name.strip(): raise HTTPException(422,'用户名不能为空')
    body.name=body.name.strip()
    with db.transaction() as s:
        if s.scalar(select(db.User).where(db.User.name==body.name)): raise HTTPException(409,'用户名已存在')
        u=db.User(name=body.name,password=password_hash(body.password),role=body.role); s.add(u);s.flush()
        audit(s,user,'create_user',u.id); return {'id':u.id}

def model_info(m):
    def issue(rule_only):
        try:
            freeze_config(m.config,rule_only=rule_only)
        except ValueError as exc:
            return str(exc)
        return None
    def label(block):
        raw=m.config.get(block,{}).get("model_id","")
        if raw in ("${QWEN_MODEL}", "${DEEPSEEK_MODEL}"):
            return os.environ.get(raw[2:-1],raw)
        return raw
    return dict(id=m.id,name=m.name,config=m.config,created=m.created,
                model_label=label("model"),judge_label=label("judge"),
                issue=issue(False),rule_issue=issue(True))

@app.get('/api/model-configs')
def models(user=Depends(auth)):
    with db.transaction() as s:
        return [model_info(m) for m in s.scalars(select(db.Model).order_by(db.Model.created.desc()))]

class NewModel(BaseModel):
    name: str = Field(min_length=1,max_length=120)
    config: dict

@app.post('/api/model-configs')
def create_model(body:NewModel,user=Depends(admin)):
    from agent_eval.config import Config
    body.name=body.name.strip()
    if not body.name: raise HTTPException(422,'请填写模型配置名称')
    try: Config.model_validate(body.config)
    except Exception: raise HTTPException(422,'模型配置结构不合法')
    for block in ('model','judge','user_agent_model'):
        value=body.config.get(block,{}).get('api_key','')
        if value and not re.fullmatch(r'\$\{[A-Za-z_][A-Za-z0-9_]*\}',value):
            raise HTTPException(422,'密钥只允许 ${ENV_VARIABLE} 引用，请在服务器配置环境变量')
    with db.transaction() as s:
        m=db.Model(name=body.name,config=body.config);s.add(m);s.flush();audit(s,user,'create_model',m.id)
        return {'id':m.id}

@app.post('/api/task-syncs')
def sync(user=Depends(admin)):
    # Synchronous admin operation; request completion signals a fully indexed snapshot.
    n=sync_tasks();import_configs()
    return {'created':n}

def task_info(t):
    row = columns(t,'id task_key digest name category missing created')
    row['prompt'] = t.definition.get('prompt',{}).get('text','')
    if t.category != db.PROBE_CATEGORY:
        row.update(classify(t.task_key,t.category,t.definition))
    return row

@app.get('/api/tasks')
def tasks(q:str='',offset:int=0,limit:int=100,user=Depends(auth)):
    if offset<0 or not 1<=limit<=500: raise HTTPException(422)
    with db.transaction() as s:
        stmt=select(db.Task).where(db.Task.category.is_distinct_from(db.HIDDEN_CATEGORY),
                                   db.Task.category.is_distinct_from(db.PROBE_CATEGORY)).order_by(db.Task.task_key,db.Task.created.desc())
        if q: stmt=stmt.where(db.Task.task_key.contains(q)|db.Task.name.contains(q))
        return [task_info(t) for t in s.scalars(stmt.offset(offset).limit(limit))]

class NewSet(BaseModel):
    name:str=Field(min_length=1,max_length=120)
    task_ids:list[str]=Field(min_length=1,max_length=1000)

def collection_tasks(s,body,allowed=None):
    body.name=body.name.strip()
    if not body.name:raise HTTPException(422,'请填写评测集名称')
    if len(set(body.task_ids))!=len(body.task_ids):raise HTTPException(422,'任务版本不可重复')
    found={t.id:t for t in s.scalars(select(db.Task).where(db.Task.id.in_(body.task_ids)))}
    if len(found)!=len(body.task_ids) or any(t.category==db.HIDDEN_CATEGORY or
            (t.category==db.PROBE_CATEGORY and (allowed is None or t.id not in allowed)) for t in found.values()):
        raise HTTPException(422,'任务版本不存在')
    if len({t.task_key for t in found.values()})!=len(found):
        raise HTTPException(422,'同一道任务只能选择一个版本')
    return [found[i] for i in body.task_ids]

@app.post('/api/task-sets')
def create_set(body:NewSet,user=Depends(admin)):
    with db.transaction() as s:
        collection_tasks(s,body)
        ts=db.TaskSet(name=body.name,task_ids=body.task_ids);s.add(ts);s.flush()
        audit(s,user,'create_set',ts.id)
        return {'id':ts.id}

@app.put('/api/task-sets/{sid}')
def update_set(sid:str,body:NewSet,user=Depends(admin)):
    with db.transaction() as s:
        ts=s.get(db.TaskSet,sid,with_for_update=True)
        if not ts or ts.status=='sealed':raise HTTPException(404)
        if ts.status in CUSTOM: lab_access(s,sid,user)
        if ts.status!='draft':raise HTTPException(409,'已发布版本保留原样，请另存为新版本')
        collection_tasks(s,body)
        ts.name,ts.task_ids=body.name,body.task_ids
        audit(s,user,'update_set',sid)
        return {'id':sid}

@app.get('/api/task-sets/{sid}')
def set_details(sid:str,user=Depends(auth)):
    with db.transaction() as s:
        ts=s.get(db.TaskSet,sid)
        if not ts or ts.status=='sealed':raise HTTPException(404)
        if ts.status in CUSTOM: lab_access(s,sid,user)
        tasks=collection_tasks(s,NewSet(name=ts.name,task_ids=ts.task_ids),set(ts.task_ids))
        return [task_info(t) for t in tasks]

@app.post('/api/task-sets/{sid}/subset')
def subset(sid:str,body:NewSet,user=Depends(admin)):
    """A specialized suite must retain its own execution and grading protocol."""
    with db.transaction() as s:
        ts=s.get(db.TaskSet,sid)
        if not ts or ts.status in ('draft','published','sealed'):raise HTTPException(404)
        if ts.status in CUSTOM:raise HTTPException(422,'请在实验室复制自定义题集后发布新版')
        tasks=collection_tasks(s,body,set(ts.task_ids))
        if any(t.definition.get('_probe')!=ts.status or t.id not in ts.task_ids for t in tasks):
            raise HTTPException(422,'请选择该专用题库中的任务')
        for t in tasks: verify_bundle(t.bundle)
        copy=db.TaskSet(name=body.name,task_ids=body.task_ids,status=ts.status)
        s.add(copy);s.flush()
        audit(s,user,'publish_subset',copy.id)
        return {'id':copy.id}

@app.get('/api/task-sets')
def sets(user=Depends(auth)):
    from .experiments.probes import SUITES
    with db.transaction() as s:
        rows=[columns(t,'id name task_ids status created') for t in s.scalars(select(db.TaskSet).where(db.TaskSet.status!='sealed').order_by(db.TaskSet.created.desc()))]
        if any(r['status'] in CUSTOM for r in rows):
            docs=select(db.LabDocument.id,db.LabDocument.shared).where(db.LabDocument.published.is_(True))
            if user['role']!='admin':
                docs=docs.where((db.LabDocument.owner==user['id']) | db.LabDocument.shared.is_(True))
            visible=dict(s.execute(docs).all())
            rows=[r for r in rows if r['status'] not in CUSTOM or r['id'] in visible]
            ids={i for r in rows if r['status'] in CUSTOM for i in r['task_ids']}
            names=dict(s.execute(select(db.Task.id,db.Task.name).where(db.Task.id.in_(ids))).all())
            for r in rows:
                if r['status'] in CUSTOM:
                    r.update(case_ids=list(range(1,len(r['task_ids'])+1)),case_names=[names[i] for i in r['task_ids']],
                             shared=visible[r['id']])
        tids={tid for row in rows if row['status'] in SUITES or row['status']=='published' for tid in row['task_ids']}
        if tids:
            tasks={tid:(key,tags) for tid,key,tags in s.execute(
                select(db.Task.id,db.Task.task_key,db.Task.definition["tags"]).where(db.Task.id.in_(tids)))}
            for row in rows:
                if row['status'] in SUITES:
                    row['case_ids']=[int(tasks[i][0].rsplit('-',1)[1]) for i in row['task_ids']]
                elif row['status']=='published':
                    row['rule_only']=all("procurement-v1" in (tasks[i][1] or []) for i in row['task_ids'])
                    row['inventory']=all("reservations-v1" in (tasks[i][1] or []) for i in row['task_ids'])
                    row.update(purpose(row['name'],[tasks[i][0] for i in row['task_ids']]))
        return rows

@app.post('/api/task-set-versions/{sid}/publish')
def publish(sid:str,user=Depends(admin)):
    with db.transaction() as s:
        ts=s.get(db.TaskSet,sid,with_for_update=True)
        if not ts or ts.status not in ('draft','published'):raise HTTPException(404)
        for tid in ts.task_ids:
            t=s.get(db.Task,tid)
            if t.missing:raise HTTPException(422,f'{t.task_key} 缺少素材')
            verify_bundle(t.bundle)
        ts.status='published';audit(s,user,'publish',sid);return {'id':sid,'status':ts.status}

class NewBatch(BaseModel):
    name:str=Field(min_length=1,max_length=120)
    model_id:str
    task_set_id:str
    trials:int=Field(default=3,ge=1,le=10)
    concurrency:int=Field(default=2,ge=1,le=16)
    sandbox:bool=False
    timeout:int=Field(default=900,ge=30,le=7200)
    max_turns:int=Field(default=30,ge=1,le=200)

@app.post('/api/evaluations',status_code=201)
def create_batch(body:NewBatch,user=Depends(auth),idempotency_key:str=Header(min_length=8,max_length=128)):
    from sqlalchemy.exc import IntegrityError
    digest=hashlib.sha256(json.dumps(body.model_dump(),sort_keys=True).encode()).hexdigest()
    try:
        with db.transaction() as s:
            old=s.scalar(select(db.Batch).where(db.Batch.owner==user['id'],db.Batch.idempotency_key==idempotency_key))
            if old:
                if old.request_hash!=digest:raise HTTPException(409,'幂等键对应其他请求')
                return {'id':old.id}
            model=s.get(db.Model,body.model_id);ts=s.get(db.TaskSet,body.task_set_id)
            if not model or not ts or ts.status!='published':raise HTTPException(422,'请选择模型和已发布任务集')
            try:frozen_config=freeze_config(model.config)
            except ValueError as exc:raise HTTPException(422,str(exc))
            if body.concurrency>int(os.environ.get('EVAL_SLOTS','4')):raise HTTPException(422,'超过系统并发上限')
            for tid in ts.task_ids:
                t=s.get(db.Task,tid)
                if t.missing:raise HTTPException(422,'任务缺少素材')
                if 'multimodal' in t.definition.get('tags',[]) and not body.sandbox:raise HTTPException(422,'多模态任务必须启用 Docker')
            # Freeze references, no API credentials in the snapshot.
            snapshot=dict(body.model_dump(),config=frozen_config,model_name=model.name,task_ids=ts.task_ids,
                          protocol='v1-safety-times-80c20r',threshold=0.75)
            if body.sandbox:
                try:
                    import docker
                    client=docker.from_env(timeout=5)
                    try:
                        image=frozen_config.get('sandbox',{}).get('image','agent_eval-agent:latest')
                        snapshot['image_digest']=client.images.get(image).id
                    finally:client.close()
                except Exception:raise HTTPException(422,'Docker 不可用或沙箱镜像未构建')
            b=db.Batch(owner=user['id'],name=body.name,snapshot=snapshot,request_hash=digest,idempotency_key=idempotency_key)
            s.add(b);s.flush()
            for tid in ts.task_ids:
                for i in range(body.trials):s.add(db.Run(batch_id=b.id,task_id=tid,trial=i))
            audit(s,user,'create_batch',b.id);return {'id':b.id}
    except IntegrityError:
        with db.transaction() as s:
            old=s.scalar(select(db.Batch).where(db.Batch.owner==user['id'],db.Batch.idempotency_key==idempotency_key))
            if old and old.request_hash==digest:return {'id':old.id}
        raise HTTPException(409,'重复请求冲突')

TERMINAL={'completed','execution_error','grading_error','timed_out','cancelled'}
def summary(b,runs):
    valid=[r for r in runs if r.status=='completed' and r.result is not None]
    errors=sum(r.status in ('execution_error','grading_error','timed_out') for r in runs)
    ended=all(r.status in TERMINAL for r in runs)
    status=('cancelled' if ended else 'cancelling') if b.cancel else ('completed_with_errors' if errors else 'completed') if ended else 'running' if any(r.status!='queued' for r in runs) else 'queued'
    groups={}
    for r in valid:groups.setdefault(r.task_id,[]).append(r)
    full=[v for v in groups.values() if len(v)==b.snapshot['trials']]
    snap=b.snapshot
    if snap.get('protocol')=='external-v1':
        snap={k:v for k,v in snap.items() if k not in ('external_agent','rubrics','config')}
        if not b.cancel and not ended and all(r.status in TERMINAL or r.status=='waiting_review' for r in runs):
            status='waiting_review'
    return dict(id=b.id,name=b.name,created=b.created,owner=b.owner,status=status,snapshot=snap,
                total=len(runs),valid=len(valid),errors=errors,coverage=len(valid)/len(runs) if runs else 0,
                pass_rate=sum(bool(r.result['passed']) for r in valid)/len(valid) if valid else None,
                avg_score=sum(r.result['task_score'] for r in valid)/len(valid) if valid else None,
                all_pass_rate=sum(all(r.result['passed'] for r in g) for g in full)/len(full) if full else None,
                any_pass_rate=sum(any(r.result['passed'] for r in g) for g in full)/len(full) if full else None,
                planned_pass_rate=sum(bool(r.result['passed']) for r in valid)/len(runs) if runs else None,
                full_tasks=len(full),planned_tasks=len(b.snapshot['task_ids']))

@app.get('/api/evaluations')
def batches(offset:int=0,limit:int=50,user=Depends(auth)):
    with db.transaction() as s:
        stmt=select(db.Batch).order_by(db.Batch.created.desc())
        if user['role']!='admin':stmt=stmt.where(db.Batch.owner==user['id'])
        page=[b for b in s.scalars(stmt.offset(max(offset,0)).limit(min(max(limit,1),100))) if not b.snapshot.get('holdout')]
        sets={b.snapshot.get('task_set_id') for b in page}
        members={ts.id:set(ts.task_ids) for ts in s.scalars(select(db.TaskSet).where(
            db.TaskSet.id.in_(sets),db.TaskSet.status=='published'))}
        history=quality.records(s,{quality.task_subject(tid) for ids in members.values() for tid in ids})
        result=[]
        for b in page:
            runs=list(s.scalars(select(db.Run).where(db.Run.batch_id==b.id)))
            ids=members.get(b.snapshot.get('task_set_id'),set())
            notes={r.id:dict(quality=next(iter(history[quality.task_subject(r.task_id)]),None)
                             if r.task_id in ids else None) for r in runs}
            result.append(dict(summary(b,runs),scorecard=quality.scorecard(runs,notes)))
        return result

@app.get('/api/evaluations/{bid}')
def batch(bid:str,user=Depends(auth)):
    with db.transaction() as s:
        b=owned(s,bid,user);runs=list(s.scalars(select(db.Run).where(db.Run.batch_id==bid).order_by(db.Run.task_id,db.Run.trial)))
        from .metrics import usage_summary
        attempts=list(s.scalars(select(db.Attempt).join(db.Run,db.Attempt.run_id==db.Run.id).where(db.Run.batch_id==bid)))
        rule=b.snapshot.get('protocol') in ('sourcing-v1','reservations-v1-80c20r','probe-v1')
        data=summary(b,runs)
        if b.snapshot.get('protocol')=='external-v1':
            data['snapshot'].update(rubrics=b.snapshot['rubrics'],adapter=b.snapshot['external_agent']['adapter'],
                                    judge=(b.snapshot['config']['judge'] or {}).get('model_id'))
        notes=quality.batch_notes(s,b,runs,attempts)
        data['scorecard']=quality.scorecard(runs,notes)
        names=dict(s.execute(select(db.Task.id,db.Task.name).where(db.Task.id.in_({r.task_id for r in runs}))).all())
        return dict(**data,usage=None if b.snapshot.get('protocol')=='external-v1' else usage_summary(attempts,b.snapshot.get('prices'),rule),
                    runs=[dict(**columns(r,'id task_id trial status result execution_id grading_id'),
                               name=names[r.task_id],**notes[r.id]) for r in runs])

@app.post('/api/evaluations/{bid}/cancel',status_code=202)
def cancel(bid:str,user=Depends(auth)):
    with db.transaction() as s:
        b=owned(s,bid,user,allow_sealed=True);b.cancel=1
        for r in s.scalars(select(db.Run).where(db.Run.batch_id==bid).with_for_update()):
            if r.status in ('queued','waiting_grading','waiting_review'):r.status='cancelled'
        audit(s,user,'cancel',bid)
    return {'accepted':True}

@app.get('/api/runs/{rid}')
def run(rid:str,user=Depends(auth)):
    with db.transaction() as s:
        r=s.get(db.Run,rid)
        if not r:raise HTTPException(404)
        batch=owned(s,r.batch_id,user)
        info=columns(r,'id task_id status result trial')
        if batch.snapshot.get('protocol')=='external-v1':
            info['prompt']=s.get(db.Task,r.task_id).definition['prompt']['text']
        return dict(**info,attempts=[columns(a,'id kind source_id number status started finished error') for a in s.scalars(select(db.Attempt).where(db.Attempt.run_id==rid).order_by(db.Attempt.started))])

@app.post('/api/runs/{rid}/retry-execution')
def retry(rid:str,user=Depends(auth)):
    with db.transaction() as s:
        r=s.scalar(select(db.Run).where(db.Run.id==rid).with_for_update())
        if not r:raise HTTPException(404)
        b=owned(s,r.batch_id,user)
        if b.cancel or r.status not in ('execution_error','timed_out'):raise HTTPException(409,'当前状态不允许重跑')
        r.status='queued';audit(s,user,'retry_execution',rid)
    return {'queued':True}

@app.post('/api/executions/{aid}/retry-grading')
def regrade(aid:str,user=Depends(auth)):
    with db.transaction() as s:
        a=s.get(db.Attempt,aid)
        if not a or a.kind!='execution':raise HTTPException(404)
        r=s.scalar(select(db.Run).where(db.Run.id==a.run_id).with_for_update());b=owned(s,r.batch_id,user)
        if b.cancel or r.status!='grading_error' or r.execution_id!=aid:raise HTTPException(409,'仅允许重试当前执行的失败评分')
        if not (Path(a.folder)/'evidence.json').exists():raise HTTPException(409,'缺少执行证据')
        r.status='waiting_grading';audit(s,user,'retry_grading',aid)
    return {'queued':True}

def attempt_access(s,aid,user):
    a=s.get(db.Attempt,aid)
    if not a:raise HTTPException(404)
    owned(s,s.get(db.Run,a.run_id).batch_id,user)
    return a

@app.get('/api/attempts/{aid}/trace')
def trace(aid:str,cursor:int=0,limit:int=50,user=Depends(auth)):
    if cursor<0 or not 1<=limit<=200:raise HTTPException(422)
    with db.transaction() as s:
        a=attempt_access(s,aid,user);folder=Path(a.folder)
        if a.kind=='grading':folder=Path(s.get(db.Attempt,a.source_id).folder)
    path=next((folder/'traces').rglob('*.jsonl'),None) if (folder/'traces').exists() else None
    events=[];next_cursor=cursor
    if path:
        with path.open('rb') as f:
            f.seek(cursor)
            for _ in range(limit):
                pos=f.tell();line=f.readline()
                if not line.endswith(b'\n'):break
                next_cursor=f.tell()
                # Bound response size even when an image is embedded in a trace event.
                text=redact(line.decode('utf-8',errors='replace'))
                events.append(text[:32000] if len(text)>32000 else text)
    return {'events':events,'cursor':next_cursor}

@app.get('/api/attempts/{aid}/artifacts')
def artifacts(aid:str,user=Depends(auth)):
    with db.transaction() as s:a=attempt_access(s,aid,user);folder=Path(a.folder)
    return [{'path':p.relative_to(folder).as_posix(),'size':p.stat().st_size} for p in folder.rglob('*')
            if p.is_file() and p.name not in ('spec.json',) and not p.relative_to(folder).parts[0]=='workspace']

@app.get('/api/attempts/{aid}/download')
def download(aid:str,path:str,user=Depends(auth)):
    with db.transaction() as s:a=attempt_access(s,aid,user);folder=Path(a.folder)
    try:p=contained(folder,path)
    except ValueError:raise HTTPException(404)
    if not p.is_file() or p.name=='spec.json' or p.relative_to(folder).parts[0]=='workspace':raise HTTPException(404)
    # Attachment only: never execute user-generated HTML in the application origin.
    return FileResponse(p,filename=p.name,media_type='application/octet-stream',headers={'X-Content-Type-Options':'nosniff'})

class Comparison(BaseModel):
    batch_ids:list[str]=Field(min_length=2,max_length=6)

@app.post('/api/comparisons')
def compare(body:Comparison,user=Depends(auth)):
    with db.transaction() as s:
        bs=[owned(s,x,user) for x in body.batch_ids]
        from .experiments import check_comparable
        check_comparable(bs)
        if len({b.snapshot.get('rubric_hash') for b in bs})>1:
            raise HTTPException(409,'任务绑定的评分模板、版本或期望值不同，不能直接比较')
        keys=('task_ids','protocol','trials','timeout','max_turns','sandbox')
        if any(any(b.snapshot[k]!=bs[0].snapshot[k] for k in keys) or b.snapshot['config'].get('judge')!=bs[0].snapshot['config'].get('judge') for b in bs[1:]):
            raise HTTPException(409,'任务版本、评分配置、次数或执行预算不一致，不能直接比较')
        rows=[]
        for b in bs:
            runs=list(s.scalars(select(db.Run).where(db.Run.batch_id==b.id)))
            rows.append(dict(**summary(b,runs),paired={f'{r.task_id}:{r.trial}':r.result for r in runs if r.status=='completed'}))
        common=set.intersection(*(set(row['paired']) for row in rows))
        return {'batches':rows,'paired_count':len(common),'paired_keys':sorted(common)}

@app.get('/api/system/slots')
def slots(user=Depends(admin)):
    with db.transaction() as s:return [columns(x,'id state attempt_id error') for x in s.scalars(select(db.Slot))]

@app.post('/api/system/slots/{sid}/recover')
def recover_slot(sid:int,user=Depends(admin)):
    from .scheduler import cleanup
    with db.transaction() as s:
        slot=s.scalar(select(db.Slot).where(db.Slot.id==sid).with_for_update())
        if not slot:raise HTTPException(404)
        if slot.state!='quarantined':raise HTTPException(409,'仅允许恢复隔离中的槽位')
        attempt=s.get(db.Attempt,slot.attempt_id)
        try:
            if attempt:cleanup(attempt)
        except Exception as exc:raise HTTPException(409,'清理未成功：'+redact(str(exc)))
        slot.state='free';slot.error=None;slot.attempt_id=None;slot.token=None
        audit(s,user,'recover_slot',str(sid))
    return {'recovered':True}

from .external import install as install_external
install_external(app, auth, admin, audit, owned)
quality.install(app, auth, audit, owned)
from .authoring import install_routes
install_routes(app, auth, admin, audit)
from .experiments import install_experiments
install_experiments(app, auth, admin, audit, summary, attempt_access)

@app.get('/api/campaign-records')
def campaign_records(user=Depends(admin)):
    from .campaign_records import records
    return records()

@app.get('/api/campaign-records/{bid}')
def campaign_detail(bid: str, user=Depends(admin)):
    from .campaign_records import records
    data = records(bid)
    if not data["experiments"]:
        raise HTTPException(503 if data["unavailable"] else 404, "暂时无法读取该实验批次")
    return data["experiments"][0]["cells"][0]

frontend=db.ROOT/'platform'/'frontend'/'dist'
if frontend.exists():
    app.mount('/assets',StaticFiles(directory=frontend/'assets'),name='assets')
    @app.get('/')
    def index():return FileResponse(frontend/'index.html')
