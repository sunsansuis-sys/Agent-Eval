"""Author and publish private or shared, data-only laboratory suites."""
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated, Literal

import yaml
from fastapi import Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from sqlalchemy import select

from . import db
from .catalog import snapshot_engine, snapshot_files, verify_bundle
from .custom_trial import Trial, count

CUSTOM = {
    'custom_context': dict(custom=True, advanced=True, title='自定义上下文', minimum=1, cases=[],
                           arms=['完整材料','保留末尾','保留首尾'], policies=['full','tail','edges']),
    'custom_harness': dict(custom=True, advanced=True, title='自定义工具任务', minimum=2, cases=[],
                           arms=['自主执行','写入前核查'], policies=['direct','verify']),
}
LABELS = dict(name='名称', prompt='任务目标', history='原始上下文', reference='参考答案',
              required='必答要点', forbidden='禁用内容', budget='压缩预算', tools='模拟工具',
              params='参数名', description='工具说明', initial='初始状态', expected='预期状态',
              effects='写入字段', actions='参考操作', max_writes='写入上限')
Short = Annotated[str, Field(min_length=1, max_length=120)]
Name = Annotated[str, Field(pattern=r'^[a-zA-Z_][a-zA-Z0-9_]{0,39}$')]
Value = Annotated[str, Field(min_length=1, max_length=500)]


class Input(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True, strict=True)


class ContextCase(Input):
    name: Short
    prompt: Annotated[str, Field(min_length=1, max_length=4000)]
    history: Annotated[str, Field(min_length=1, max_length=100000)]
    noise: str = Field(default='', max_length=20000)
    updates: str = Field(default='', max_length=20000)
    revise: bool = False
    budget: int = Field(ge=8, le=65536)
    match: Literal['exact','contains']
    reference: str = Field(min_length=1, max_length=3000)
    required: list[Value] = Field(default_factory=list, max_length=30)
    forbidden: list[Value] = Field(default_factory=list, max_length=30)

    @model_validator(mode='after')
    def check(self):
        if self.revise and not self.updates:
            raise ValueError('分轮下发需要填写最新要求')
        if self.match == 'contains' and not self.required:
            raise ValueError('包含要点模式至少需要一个必答要点')
        if any(v not in self.reference for v in self.required) or any(v in self.reference for v in self.forbidden):
            raise ValueError('参考答案需包含全部必答要点，且不含禁用内容')
        return self


class Tool(Input):
    name: Name
    description: Value
    params: list[Name] = Field(default_factory=list, max_length=12)
    response: str = Field(default='', max_length=2000)
    effects: dict[Short, Value] = Field(default_factory=dict, max_length=20)
    required: bool = False

    @model_validator(mode='after')
    def validate_tool(self):
        if self.name in ('inspect','finish') or 'action' in self.params or len(set(self.params)) != len(self.params):
            raise ValueError('工具名、参数重复或占用 inspect、finish、action 保留字')
        if any(v.startswith('$') and v[1:] not in self.params for v in self.effects.values()):
            raise ValueError('写入值中的 $参数 必须在该工具中声明')
        return self


class ToolCase(Input):
    name: Short
    prompt: str = Field(min_length=1, max_length=4000)
    initial: dict[Short, Value] = Field(max_length=30)
    expected: dict[Short, Value] = Field(min_length=1, max_length=30)
    tools: list[Tool] = Field(min_length=1, max_length=16)
    fault: Literal['none','timeout','lost','conflict'] = 'none'
    conflict: dict[Short, Value] = Field(default_factory=dict, max_length=20)
    max_writes: int = Field(ge=1, le=20)
    actions: list[dict[Name, Value]] = Field(min_length=1, max_length=50)

    @model_validator(mode='after')
    def validate_flow(self):
        if len({t.name for t in self.tools}) != len(self.tools):
            raise ValueError('工具名称不能重复')
        if self.fault == 'conflict' and (not self.conflict or self.initial | self.conflict == self.initial):
            raise ValueError('版本冲突需要指定发生变化的状态')
        if not any(self.initial.get(k) != v and any(k in t.effects for t in self.tools)
                   for k, v in self.expected.items()):
            raise ValueError('至少有一个预期字段要通过写入工具改变')
        return self


class Document(Input):
    title: Short
    kind: Literal['custom_context','custom_harness']
    cases: list[dict] = Field(min_length=1, max_length=25)


def validate(doc):
    schema = ContextCase if doc.kind == 'custom_context' else ToolCase
    if len(json.dumps(doc.cases,ensure_ascii=False)) > 500000:
        raise HTTPException(422, '每个题集最多 50 万字符')
    data = []
    previews = []
    for i, raw in enumerate(doc.cases, 1):
        try:
            case = schema.model_validate(raw).model_dump()
        except ValidationError as exc:
            issue = exc.errors()[0]
            field = ' / '.join(str(k+1) if isinstance(k,int) else LABELS.get(k,k) for k in issue['loc'])
            message={'string_too_short':'请填写内容','too_short':'至少填写一项',
                     'string_pattern_mismatch':'使用英文字母、数字和下划线，不能以数字开头',
                     'extra_forbidden':'不支持此字段','missing':'必填项未填写',
                     'greater_than_equal':'输入值低于允许下限','less_than_equal':'输入值超过允许上限'
                    }.get(issue['type'],issue['msg'].removeprefix('Value error, '))
            raise HTTPException(422, f"第 {i} 题 {field} · {message}") from exc
        if any(x['name'] == case['name'] for x in data):
            raise HTTPException(422, f'第 {i} 题名称重复')
        data.append(case)
        views=[]
        for policy,label in zip(CUSTOM[doc.kind]['policies'], CUSTOM[doc.kind]['arms']):
            env=Trial(doc.kind,case,policy)
            if doc.kind=='custom_context':
                initial = None
                if case['revise']:
                    initial=env.history
                    env.step({'answer':'第一轮试跑'})
                tokens=count(env.history)
                if policy=='full' and tokens<=case['budget']:
                    raise HTTPException(422,f'第 {i} 题只有 {tokens} Token，请调低压缩预算或补充材料')
                env.step({'answer':case['reference']})
                views.append(dict(label=label, tokens=tokens, history=env.history,initial=initial))
            else:
                for action in case['actions']:
                    if env.done:
                        raise HTTPException(422,f'第 {i} 题 finish 后还有操作')
                    status,_=env.step(action)
                    if status==428:
                        env.step({'action':'inspect'})
                        env.step(action)
                views.append(dict(label=label,log=env.log,state=env.state,writes=len(env.writes)))
            facts=env.facts()
            if not facts['success'] or env.invalid:
                reason='；'.join(facts['failures']) or '存在不合法的工具参数'
                raise HTTPException(422,f'第 {i} 题「{label}」参考操作未通过：{reason}')
        previews.append(dict(name=case['name'],views=views))
    result=dict(title=doc.title,kind=doc.kind,cases=data)
    fingerprint=hashlib.sha256(json.dumps(result,sort_keys=True).encode()).hexdigest()
    return result, dict(cases=previews, fingerprint=fingerprint)


def access(s, sid, user):
    row=s.get(db.LabDocument,sid)
    if not row or not row.published or not (row.shared or row.owner==user['id'] or user['role']=='admin'):
        raise HTTPException(404,'没有可用的自定义题集')
    return row


def publish(s, row, data, shared):
    engine=snapshot_engine(custom=True)
    verify_bundle(db.DATA/'bundles'/engine)
    ids=[]
    with TemporaryDirectory(dir=db.DATA) as temp:
        for i,case in enumerate(data['cases'],1):
            key=f"probe-{row.kind}-{i}"
            raw=dict(task_id=key,task_name=case['name'],category=db.PROBE_CATEGORY,
                     tags=['probe-v1',row.kind],prompt={'text':case['prompt']})
            folder=Path(temp)
            (folder/'task.yaml').write_text(yaml.safe_dump(raw,allow_unicode=True),encoding='utf8')
            (folder/'scenario.json').write_text(json.dumps(dict(index=i,kind=row.kind,case=case),ensure_ascii=False),encoding='utf8')
            checksum,bundle=snapshot_files({f'tasks/{key}/{name}':folder/name for name in ('task.yaml','scenario.json')})
            verify_bundle(bundle)
            version=hashlib.sha256((engine+checksum).encode()).hexdigest()
            task=s.scalar(select(db.Task).filter_by(task_key=key,digest=version))
            if not task:
                task=db.Task(task_key=key,digest=version,name=case['name'],category=db.PROBE_CATEGORY,
                    definition=dict(raw,_probe=row.kind,_engine_digest=engine,_task_dir=key,
                                    _custom_turns=2 if case.get('revise') else 1,
                                    _custom_tools=[t['name'] for t in case.get('tools',[])]),
                    missing=[],bundle=str(bundle))
                s.add(task)
                s.flush()
            ids.append(task.id)
    row.published=True
    row.shared=shared
    row.body=data
    row.updated=db.now()
    s.add(db.TaskSet(id=row.id,name=row.body['title'],status=row.kind,task_ids=ids))


class Save(Document):
    id: str | None = None
    revision: int = 0


class Publish(Input):
    revision: int
    fingerprint: str
    shared: bool = False


def install(app,auth,audit):
    @app.get('/api/lab-documents')
    def listing(user=Depends(auth)):
        with db.transaction() as s:
            return [dict(id=d.id,title=d.body['title'],kind=d.kind,count=len(d.body['cases']),
                         published=d.published,revision=d.revision,shared=d.shared)
                    for d in s.scalars(select(db.LabDocument).where(db.LabDocument.owner==user['id'])
                                       .order_by(db.LabDocument.updated.desc()))]

    @app.get('/api/lab-documents/{did}')
    def read(did:str,user=Depends(auth)):
        with db.transaction() as s:
            d=s.get(db.LabDocument,did)
            if not d or d.owner!=user['id']:
                raise HTTPException(404)
            return dict(**d.body,id=d.id,revision=d.revision,published=d.published)

    @app.post('/api/lab-documents')
    def save(body:Save,user=Depends(auth)):
        if len(json.dumps(body.cases,ensure_ascii=False))>500000:
            raise HTTPException(422,'每个题集最多 50 万字符')
        with db.transaction() as s:
            if body.id:
                d=s.get(db.LabDocument,body.id,with_for_update=True)
                if not d or d.owner!=user['id']:
                    raise HTTPException(404)
                if d.published or d.revision!=body.revision or d.kind!=body.kind:
                    raise HTTPException(409,'版本已更新或已发布，请重新打开')
                d.revision+=1
            else:
                d=db.LabDocument(owner=user['id'],kind=body.kind)
                s.add(d)
            d.body=body.model_dump(exclude={'id','revision'})
            d.updated=db.now()
            s.flush()
            audit(s,user,'save_lab_draft',d.id)
            return dict(id=d.id,revision=d.revision)

    @app.post('/api/lab-documents/preview')
    def preview(body:Document,user=Depends(auth)):
        return validate(body)[1]

    @app.post('/api/lab-documents/{did}/publish')
    def release(did:str,body:Publish,user=Depends(auth)):
        if body.shared and user['role']!='admin':
            raise HTTPException(403,'共享题集需管理员发布')
        with db.transaction() as s:
            d=s.get(db.LabDocument,did,with_for_update=True)
            if not d or d.owner!=user['id']:
                raise HTTPException(404)
            if d.revision!=body.revision:
                raise HTTPException(409,'版本已更新，请重新打开')
            data,preview=validate(Document.model_validate(d.body))
            if body.fingerprint!=preview['fingerprint']:
                raise HTTPException(409,'内容变更后需要重新试跑')
            if not d.published:
                publish(s,d,data,body.shared)
                audit(s,user,'publish_lab_document',d.id)
            return dict(id=d.id)
