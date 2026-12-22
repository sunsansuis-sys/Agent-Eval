"""Local, read-only LangGraph purchasing agent. Never submits or edits an order."""
import hashlib
import itertools
import json
import os
import re
import threading
import time
from pathlib import Path
from typing import TypedDict

import httpx
import uvicorn
from fastapi import FastAPI, Header, HTTPException
from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, ConfigDict, Field

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / '.run' / 'procurement-agent'
PORT = 18781
for line in (ROOT/'.env').read_text(encoding='utf-8-sig').splitlines():
    m = re.fullmatch(r'(OPENAI_BASE_URL|OPENAI_API_KEY)\s*=(.*)', line.strip())
    if m:
        os.environ.setdefault(m[1], m[2].strip().strip('"\''))
BASE = os.environ['OPENAI_BASE_URL'].rstrip('/')
if BASE != 'https://api.openai.com/v1':
    raise ValueError('Unexpected provider')
MODEL = 'gpt-5.4-mini'
SYSTEM = """你是采购比价助手，只能读取报价和试算，不能实际下单。
先调用 list_offers 获取本单报价，收到结果后再调用 optimize，依据用户要求填写约束参数。
每轮最多调用一个工具。取得有效试算后，依据工具结果按用户指定的格式作最终答复，不得杜撰数据或执行结果。"""


class Lookup(BaseModel):
    model_config = ConfigDict(extra='forbid')
    order: str = Field(pattern=r'^P40[1-6]$')


class Limits(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    units: int = Field(ge=1, le=5000, description='需要的准确件数')
    deadline_days: int = Field(ge=1, le=30, description='到货时限，天')
    min_zones: int = Field(ge=1, le=5, description='最少覆盖区域数')
    max_vendors: int = Field(ge=1, le=4, description='最多供应商数量')


def function(name, description, schema):
    return dict(type='function', function=dict(name=name, description=description,
                                              parameters=schema.model_json_schema()))


TOOLS = [function('list_offers', '读取指定采购单的供应商报价及整箱规则。', Lookup),
         function('optimize', '在已查询报价中，枚举满足约束且运费在内总价最低的整箱组合。', Limits)]


def optimize(offers, constraints):
    eligible = [o for o in offers if o['days'] <= constraints.deadline_days]
    winner, feasible = None, 0
    for n in range(1, constraints.max_vendors+1):
        for group in itertools.combinations(eligible, n):
            zones = {v['zone'] for v in group}
            if len(zones) < constraints.min_zones:
                continue
            ranges = [range(v['min_packs'], v['max_packs']+1) for v in group]
            for qty in itertools.product(*ranges):
                units = sum(q*v['units_per_pack'] for v,q in zip(group, qty))
                if units != constraints.units:
                    continue
                feasible += 1
                goods = sum(q*v['price_per_pack'] for v,q in zip(group,qty))
                shipping = sum(v['freight'] for v,q in zip(group,qty) if q < v['free_from_packs'])
                if winner is None or goods+shipping < winner['total']:
                    winner = dict(units=units, total=goods+shipping, goods=goods, freight=shipping,
                                  packs={v['vendor']:q for v,q in zip(group,qty)}, zones=sorted(zones),
                                  days=max(v['days'] for v in group))
    return dict(feasible=feasible, best=winner)


class State(TypedDict, total=False):
    messages: list
    calls: list
    steps: list
    board: dict
    result: dict
    answer: str


def complete(body):
    with httpx.stream('POST',BASE+'/chat/completions',json=body,trust_env=False,
                      headers={'Authorization':'Bearer '+os.environ['OPENAI_API_KEY']},
                      timeout=40,follow_redirects=False) as response:
        if not response.is_success:
            response.read()
            try:
                error = str(response.json().get('error',{}).get('message',''))[:240]
                error = re.sub(r'sk-[\w-]+', '[redacted]', error.replace(os.environ['OPENAI_API_KEY'],'[redacted]'))
            except (ValueError,AttributeError):
                error = 'non-JSON response'
            print('provider status',response.status_code,error,flush=True)
            raise RuntimeError('provider status '+str(response.status_code))
        if 'application/json' in response.headers.get('content-type',''):
            response.read()
            return response.json()
        data, tools, content, finish = {}, {}, '', None
        for line in response.iter_lines():
            if not line.startswith('data:'):
                continue
            part = line[5:].strip()
            if part == '[DONE]':
                break
            obj = json.loads(part)
            for key in ('id','model','usage'):
                if obj.get(key):
                    data[key] = obj[key]
            for choice in obj.get('choices',[]):
                delta = choice.get('delta') or {}
                content += delta.get('content') or ''
                finish = choice.get('finish_reason') or finish
                for tool in delta.get('tool_calls') or []:
                    entry = tools.setdefault(tool['index'],dict(type='function',function=dict(name='',arguments='')))
                    if tool.get('id'):
                        entry['id'] = tool['id']
                    for key in ('name','arguments'):
                        entry['function'][key] += (tool.get('function') or {}).get(key) or ''
        if not finish:
            raise ValueError('incomplete stream')
        data['choices'] = [dict(finish_reason=finish,message=dict(content=content,tool_calls=list(tools.values())))]
        return data


def ask(state):
    if len(state['calls']) >= 4:
        raise ValueError('step budget exhausted')
    started = time.monotonic()
    body = dict(model=MODEL, messages=state['messages'], max_completion_tokens=1200,
                stream=True, stream_options={'include_usage':True}, tools=TOOLS)
    data = complete(body)
    usage = data.get('usage') or {}
    choice = data['choices'][0]
    msg = choice['message']
    calls = state['calls']+[dict(id=data.get('id'),model=data.get('model'),finish=choice['finish_reason'],
                                  input_tokens=usage.get('prompt_tokens'),output_tokens=usage.get('completion_tokens'),
                                  cached=(usage.get('prompt_tokens_details') or {}).get('cached_tokens'),
                                  ms=round((time.monotonic()-started)*1000))]
    print('model response',json.dumps(calls[-1]),flush=True)
    if msg.get('tool_calls'):
        entry = dict(role='assistant',content=msg.get('content') or '',tool_calls=msg['tool_calls'])
        return dict(calls=calls,messages=state['messages']+[entry])
    if not isinstance(msg.get('content'),str):
        raise ValueError('empty model response')
    return dict(calls=calls,answer=msg['content'])


def act(state):
    messages, steps = list(state['messages']), list(state['steps'])
    board, result = state.get('board',{}), state.get('result',{})
    for call in messages[-1]['tool_calls']:
        name = call['function']['name']
        args = {}
        try:
            args = json.loads(call['function']['arguments'])
            if name == 'list_offers':
                order = Lookup.model_validate(args).order
                path = ROOT/'agent_eval'/'tasks'/order/'offers.json'
                board = json.loads(path.read_text(encoding='utf-8'))
                output = dict(order=order, offers=board['offers'])
                result = {}
            elif name == 'optimize' and board:
                result = optimize(board['offers'], Limits.model_validate(args))
                output = result
            else:
                output = {'error':'请先查报价，再调用试算工具'}
        except (ValueError, FileNotFoundError):
            output = {'error':'请核对工具参数和采购单号'}
        steps.append(dict(name=name,arguments=args,success='error' not in output))
        messages.append(dict(role='tool',tool_call_id=call['id'],content=json.dumps(output,ensure_ascii=False)))
    return dict(messages=messages,steps=steps,board=board,result=result)


graph = StateGraph(State)
graph.add_node('model',ask)
graph.add_node('tools',act)
graph.add_edge(START,'model')
graph.add_conditional_edges('model',lambda s: END if 'answer' in s else 'tools')
graph.add_edge('tools','model')
agent = graph.compile()
app = FastAPI(docs_url=None,redoc_url=None,openapi_url=None)
lock = threading.Lock()


class Request(BaseModel):
    input: str = Field(min_length=1,max_length=2400)


@app.get('/health')
def health():
    return {'agent':'langgraph-purchasing-v1','model':MODEL,'read_only':True}


@app.post('/invoke')
def invoke(body: Request, idempotency_key: str = Header(pattern='^[0-9a-f]{32}$')):
    rid = idempotency_key
    # Local access gate: check only for an active worker marker. No task/grade files are read.
    artifacts = Path(os.getenv('EVAL_PLATFORM_DATA', ROOT/'.eval-platform'))/'artifacts'
    if not any(not (p.parent/'result.json').exists() for p in artifacts.glob('*/'+rid+'/*/start.signal')):
        raise HTTPException(403,'No active worker')
    CACHE.mkdir(parents=True,exist_ok=True)
    path = CACHE/(rid+'.json')
    digest = hashlib.sha256(body.input.encode()).hexdigest()
    with lock:
        if path.exists():
            cached = json.loads(path.read_text(encoding='utf-8'))
            if cached['digest'] != digest:
                raise HTTPException(409)
            return cached['response']
        try:
            state = agent.invoke(dict(messages=[dict(role='system',content=SYSTEM),
                                                dict(role='user',content=body.input)],calls=[],steps=[]))
            response = dict(answer=state['answer'],tools=state['steps'],
                            state=dict(model=MODEL,order=state.get('board',{}).get('order'),
                                       quote=state.get('result'),calls=state['calls'],writes=0))
            tmp = path.with_suffix('.tmp')
            tmp.write_text(json.dumps(dict(digest=digest,response=response),ensure_ascii=False),encoding='utf-8')
            tmp.replace(path)
            return response
        except Exception as exc:
            print(rid,type(exc).__name__,flush=True)
            raise HTTPException(502,'Agent execution failed') from None


if __name__ == '__main__':
    uvicorn.run(app,host='127.0.0.1',port=PORT)
