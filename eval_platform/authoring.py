"""Account administration and versioned text or template task authoring."""
import copy
import hashlib
import json
import os
import re
import tempfile
import time
from pathlib import Path

import yaml
from fastapi import Depends, HTTPException, Request
from pydantic import BaseModel, Field, ConfigDict
from sqlalchemy import select, delete
from sqlalchemy.exc import IntegrityError

from . import db
from .security import password_hash, contained
from .catalog import verify_bundle, snapshot_files, snapshot_engine


class Registration(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=False)
    name: str = Field(min_length=1, max_length=80)
    password: str = Field(min_length=12, max_length=256)


class UserUpdate(BaseModel):
    model_config = ConfigDict(extra='forbid')
    role: str = Field(pattern='^(user|admin)$')
    enabled: bool
    password: str | None = Field(default=None, min_length=12, max_length=256)


class DraftInput(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    template_id: str | None = None
    scene: str = Field(default='其他业务', min_length=1, max_length=40)
    ability: str = Field(default='文本分析', min_length=1, max_length=40)
    difficulty: str = Field(default='medium', pattern='^(simple|medium|hard|expert)$')
    task_key: str = Field(pattern=r'^WEB_[A-Za-z0-9_]{1,64}$')
    name: str = Field(min_length=1, max_length=120)
    prompt: str = Field(min_length=1, max_length=30000)
    judge_rubric: str = Field(min_length=1, max_length=20000)
    reference_solution: str = Field(default='', max_length=20000)
    revision: int = Field(default=0, ge=0)


class PublishInput(BaseModel):
    revision: int
    grader_reviewed: bool


def install_routes(app, auth, admin, audit):
    register_limits = {}

    @app.post('/api/auth/register', status_code=201)
    def register(body: Registration, request: Request):
        if os.environ.get('EVAL_ALLOW_REGISTRATION', '1') != '1':
            raise HTTPException(403, '注册已关闭，请联系管理员创建账号')
        origin = request.headers.get('origin')
        if origin and origin.rstrip('/') != str(request.base_url).rstrip('/'):
            raise HTTPException(403, '不允许跨站注册')
        key = request.client.host if request.client else 'unknown'
        recent = [t for t in register_limits.get(key, []) if t > time.time()-60]
        if len(recent) >= 5:
            raise HTTPException(429, '注册请求过于频繁，请稍后重试')
        register_limits[key] = recent + [time.time()]
        name = body.name.strip()
        if not name:
            raise HTTPException(422, '用户名不能为空')
        try:
            with db.transaction() as s:
                u = db.User(name=name, password=password_hash(body.password), role='user')
                s.add(u); s.flush()
                audit(s, {'id': u.id}, 'register', u.id)
        except IntegrityError:
            raise HTTPException(409, '用户名已存在')
        return {'ok': True, 'message': '注册成功，请登录'}

    @app.get('/api/users')
    def users(user=Depends(admin)):
        with db.transaction() as s:
            return [{'id': u.id, 'name': u.name, 'role': u.role,
                     'enabled': a is None or bool(a.enabled)}
                    for u, a in s.execute(select(db.User, db.UserAccess).outerjoin(
                        db.UserAccess, db.User.id == db.UserAccess.user_id).order_by(db.User.name))]

    @app.patch('/api/users/{uid}')
    def update_user(uid: str, body: UserUpdate, user=Depends(admin)):
        with db.transaction() as s:
            # Serialize role changes so two administrators cannot remove each other concurrently.
            all_users = list(s.scalars(select(db.User).order_by(db.User.id).with_for_update()))
            actor = next((u for u in all_users if u.id == user['id']), None)
            actor_access = s.get(db.UserAccess, user['id'])
            if not actor or actor.role != 'admin' or (actor_access and not actor_access.enabled):
                raise HTTPException(403, '需要有效管理员权限')
            u = next((u for u in all_users if u.id == uid), None)
            if not u: raise HTTPException(404, '用户不存在')
            if uid == user['id'] and (body.role != 'admin' or not body.enabled):
                raise HTTPException(409, '不能停用或降级当前管理员账号')
            u.role = body.role
            access = s.get(db.UserAccess, uid)
            if access is None:
                access = db.UserAccess(user_id=uid); s.add(access)
            access.enabled = int(body.enabled)
            if body.password: u.password = password_hash(body.password)
            s.execute(delete(db.Session).where(db.Session.user_id == uid))
            audit(s, user, 'update_user', uid)
        return {'ok': True}

    @app.get('/api/task-templates/{tid}')
    def template(tid: str, user=Depends(admin)):
        with db.transaction() as s:
            t = s.get(db.Task, tid)
            if not t or t.category in (db.HIDDEN_CATEGORY, db.PROBE_CATEGORY): raise HTTPException(404)
            return {'id': t.id, 'name': t.name, 'definition': t.definition, 'missing': t.missing}

    def validate_template(s, body):
        if not body.get('template_id'):
            return None
        t = s.get(db.Task, body['template_id'])
        if not t or t.category in (db.HIDDEN_CATEGORY, db.PROBE_CATEGORY): raise HTTPException(422, '请选择已有任务版本作为模板')
        if t.missing: raise HTTPException(422, '模板缺少素材，请更换模板')
        return t

    @app.get('/api/task-drafts')
    def drafts(user=Depends(admin)):
        with db.transaction() as s:
            return [{'id': d.id, **d.body, 'revision': d.revision,
                     'published_id': d.published_id, 'updated': d.updated}
                    for d in s.scalars(select(db.TaskDraft).order_by(db.TaskDraft.updated.desc()))]

    @app.post('/api/task-drafts', status_code=201)
    def create_draft(body: DraftInput, user=Depends(admin)):
        with db.transaction() as s:
            data = body.model_dump(exclude={'revision'}); validate_template(s, data)
            d = db.TaskDraft(body=data); s.add(d); s.flush()
            audit(s, user, 'create_task_draft', d.id)
            return {'id': d.id, 'revision': d.revision}

    @app.put('/api/task-drafts/{did}')
    def save_draft(did: str, body: DraftInput, user=Depends(admin)):
        with db.transaction() as s:
            d = s.scalar(select(db.TaskDraft).where(db.TaskDraft.id == did).with_for_update())
            if not d: raise HTTPException(404)
            if d.revision != body.revision: raise HTTPException(409, '草稿已更新，请重新打开')
            if d.published_id: raise HTTPException(409, '已发布草稿不能修改，请另存新草稿')
            data = body.model_dump(exclude={'revision'}); validate_template(s, data)
            d.body = data; d.revision += 1; d.updated = db.now()
            audit(s, user, 'save_task_draft', did)
            return {'id': d.id, 'revision': d.revision}

    @app.post('/api/task-drafts/{did}/publish')
    def publish_draft(did: str, body: PublishInput, user=Depends(admin)):
        if not body.grader_reviewed: raise HTTPException(422, '请核对题目内容和评分规则')
        with db.transaction() as s:
            d = s.scalar(select(db.TaskDraft).where(db.TaskDraft.id == did).with_for_update())
            if not d: raise HTTPException(404)
            if d.revision != body.revision: raise HTTPException(409, '草稿已更新，请重新打开')
            if d.published_id: return {'id': d.published_id}
            t = validate_template(s, d.body)
            if t is None:
                definition = dict(_task_dir=d.body['task_key'], _engine_digest=snapshot_engine(),
                                  category='custom_text', difficulty=d.body['difficulty'], prompt={},
                                  _scene=d.body['scene'], _ability=d.body['ability'], tags=['custom-text-v1'])
                files = {f"tasks/{definition['_task_dir']}/grader.py": Path(__file__).with_name('text_grader.py')}
            else:
                verify_bundle(t.bundle)
                definition = copy.deepcopy(t.definition)
                manifest = json.loads((Path(t.bundle)/'manifest.json').read_text(encoding='utf-8'))
                files = {rel: contained(Path(t.bundle), rel) for rel in manifest}
            engine = contained(db.DATA/'bundles', definition['_engine_digest'])
            verify_bundle(engine)
            definition.update(task_id=d.body['task_key'], task_name=d.body['name'],
                              judge_rubric=d.body['judge_rubric'], reference_solution=d.body['reference_solution'])
            definition['prompt']['text'] = d.body['prompt']
            # Preserve the template directory: grader relative paths and media references stay valid.
            task_rel = f"tasks/{definition['_task_dir']}/task.yaml"
            raw = {k: v for k, v in definition.items() if not k.startswith('_')}
            from agent_eval.models.task import TaskDefinition
            TaskDefinition.model_validate(raw)
            with tempfile.TemporaryDirectory(prefix='eval-task-') as temp:
                task_file = Path(temp)/'task.yaml'
                task_file.write_text(yaml.safe_dump(raw, allow_unicode=True, sort_keys=False), encoding='utf-8')
                files[task_rel] = task_file
                digest, folder = snapshot_files(files)
            labels = json.dumps([definition['_scene'], definition['_ability']], ensure_ascii=False) if '_scene' in definition else ''
            version = hashlib.sha256((digest+definition['_engine_digest']+labels).encode()).hexdigest()
            task = s.scalar(select(db.Task).where(db.Task.task_key == raw['task_id'], db.Task.digest == version))
            if task is None:
                task = db.Task(task_key=raw['task_id'], digest=version, name=raw['task_name'],
                               category=raw.get('category',''), definition=definition, missing=[], bundle=str(folder))
                s.add(task); s.flush()
            d.published_id = task.id; d.updated = db.now()
            audit(s, user, 'publish_task_draft', did)
            return {'id': task.id}
