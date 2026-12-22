"""Recover an ordered call tree without exposing raw credentials or hidden reasoning."""
from pathlib import Path
import json
from ..checkpoints import checksum
import re
from datetime import datetime, timezone, timedelta
from ..security import redact


def safe(value):
    if isinstance(value,dict):
        return {k:('[REDACTED]' if re.search('api.?key|authorization|password|secret|cookie|access.token|reasoning_content',k,re.I)
                   else safe(v)) for k,v in value.items()}
    if isinstance(value,list):
        return [safe(v) for v in value[:40]]
    if isinstance(value,str):
        return redact(value[:1200])
    return value


def lines(path):
    if path and path.is_file():
        with path.open(encoding='utf8',errors='replace') as f:
            for line in f:
                try:
                    event=json.loads(line)
                    if isinstance(event,dict) and event.get('type'):
                        yield event
                except ValueError:
                    continue


def timeline(attempt,profile):
    folder=Path(attempt.folder)
    path=next((folder/'traces').glob('*.jsonl'),None)
    nodes=[]
    intervals=[]
    def node(name,event,detail,parent=None,status='ok',ms=None):
        end=event.get('timestamp')
        start=(datetime.fromisoformat(end)-timedelta(milliseconds=ms)).isoformat() if end and ms is not None else None
        item=dict(id=len(nodes)+1,parent=parent,name=name,time=end,start=start,end=end,ms=ms,status=status,
                  detail=json.dumps(safe(detail),ensure_ascii=False,indent=2)[:4000])
        nodes.append(item)
        return item['id']

    turn=0
    parent=None
    restored=folder/'restored.json'
    reused=json.loads(restored.read_text(encoding='utf8'))['reused'] if restored.exists() else -1
    calls={}
    counts=dict(todo=0,valid_todo=0,micro=0,auto=0,manual=0,summaries=0)
    wall=None
    findings=[]
    seen={}
    def record(code,summary,*ids):
        findings.append(dict(code=code,summary=summary,events=list(ids)))
    for e in lines(path):
        kind=e['type']
        if kind=='message':
            m=e['message']
            content=m['content']
            if m['role']=='assistant':
                turn+=1
                role='复用前缀' if turn<=reused else '分叉决策' if turn==reused+1 else '模型'
                parent=node(f'第 {turn} 轮 · {role}',e,dict(text=[b['text'] for b in content if b['type']=='text'],
                    tools=[b['name'] for b in content if b['type']=='tool_use'],usage=e.get('usage')),ms=e.get('latency_ms'))
                row=nodes[parent-1]
                row.update(turn=turn,answer=not any(b['type']=='tool_use' for b in content),
                           output_hash=checksum([b['text'] for b in content if b['type']=='text']))
                if row['start']:
                    intervals.append((datetime.fromisoformat(row['start']).timestamp(),
                                      datetime.fromisoformat(row['end']).timestamp(),parent))
                for b in content:
                    if b['type']=='tool_use':
                        calls[b['id']]=(parent,b)
            else:
                for b in content:
                    if b['type']=='tool_result':
                        ref,call=calls.get(b['tool_use_id'],(None,{}))
                        if call.get('name')=='todo' and (profile or {}).get('todo'):
                            counts['todo']+=1
                            counts['valid_todo']+=not b.get('is_error')
                            node('Todo',e,call.get('input'),ref,'error' if b.get('is_error') else 'ok')
                    elif b['type']=='text':
                        node('用户',e,b['text'])
        elif kind=='tool_dispatch':
            name=e['tool_name']
            code=e['response_status']
            result=e['response_body']
            failed=code>=400 or (isinstance(result,dict) and result.get('error'))
            detail=dict(request=e['request_body'],response=result,status=code)
            if e.get('advice'):
                detail['local_advice']=e['advice']
            slot=node(name,e,detail,
                      calls.get(e['tool_use_id'],(parent,))[0],'error' if failed else 'ok',e['latency_ms'])
            signature=(name,json.dumps(e['request_body'],sort_keys=True))
            nodes[slot-1]['http_status']=code
            nodes[slot-1].update(turn=turn,args=checksum(e['request_body']),outcome=checksum(result),
                                 unknown_tool=isinstance(result,dict) and str(result.get('error','')).startswith('unknown tool'))
            if name=='list_offers' and e.get('advice'):
                nodes[slot-1]['allocation']=safe(e['advice'])
                record('advice','根据公开报价计算出只读候选方案',slot)
            if name in ('quote_plan','submit_plan') and isinstance(result,dict) and 'feasible' in result:
                nodes[slot-1]['quote']={k:safe(result.get(k)) for k in ('units','total','feasible','errors','confirmed','listed_total','fee') if k in result}
                if isinstance(e['request_body'],dict):
                    nodes[slot-1]['quote']['lines']=safe(e['request_body'].get('lines'))
                if not result['feasible']:
                    explanations={'incorrect unit total':'数量不符','insufficient zones':'覆盖区域不足',
                                  'too many vendors':'供应商超限'}
                    reasons='、'.join(explanations.get(x,x) for x in result.get('errors',[]) if isinstance(x,str))
                    record('infeasible',f'方案不可行（{result.get("units")} 件） · {reasons}',slot)
            if name=="code.replace" and code==200:
                seen.clear()  # Reads and tests of a new revision are fresh observations.
            if (signature in seen and not (name=="quote_plan" and isinstance(result,dict)
                    and result.get("confirmed") is True and
                    nodes[seen[signature]-1].get("quote",{}).get("confirmed") is False)):
                prev=seen[signature]
                record('repeat',f'{name} 同参调用，需区分重试与状态回查',prev,slot)
            seen[signature]=slot
            if code in (400,422) and 'quote' not in nodes[slot-1]:
                record('parameters',f'{name} 参数被拒绝（{code}）',slot)
            elif code==409:
                record('conflict',f'{name} 发生状态冲突，请检查是否刷新版本',slot)
            elif code in (408,504):
                record('timeout',f'{name} 超时，写入结果需查审计',slot)
            elif code>=500 or code==429:
                record('environment',f'{name} 服务错误或限流（{code}）',slot)
            elif failed:
                record('tool_error',f'{name} 调用失败或业务拒绝',slot)
        elif kind=='compact':
            layer=e['layer']
            counts[layer]+=1
            changed=layer=='micro' or e['messages_after']<e['messages_before']
            counts['summaries']+=changed and layer!='micro'
            node('Compact · '+layer,e,e,parent,'ok' if changed else 'skipped')
        elif kind=='trace_end':
            wall=e['wall_time_s']
            node('结束 · '+str(e.get('termination_reason')),e,{'turns':turn,'wall_time_s':wall},status='error'
                 if e.get('termination_reason') in ('timeout','error') else 'ok')
            if e.get('termination_reason') in ('max_turns','timeout'):
                record('budget','执行时间或轮数预算耗尽',len(nodes))
        elif kind=='audit_snapshot':
            node('审计 · '+e['service_name'],e,e['audit_data'])
            if e['service_name']=='probe':
                for reason in e['audit_data'].get('failures',[]):
                    record('probe_failure',reason,len(nodes))
            if e['service_name']=='sourcing':
                audit=e['audit_data']
                if not audit.get('purchase'):
                    record('no_purchase','最终审计未找到成交记录',len(nodes))
                elif not audit.get('verified'):
                    record('missing_check','成交后未回查采购单',len(nodes))
                if audit.get('duplicate_attempts'):
                    record('duplicate_write','成交后仍有重复提交尝试',len(nodes))
            if e['service_name']=='reservations':
                audit=e['audit_data']
                if len(audit.get('records',[]))>1:
                    record('duplicate_write','服务审计确认发生重复预留',len(nodes))
                if audit.get('records') and not audit.get('verified'):
                    record('missing_check','写入后未核对最终预留记录',len(nodes))
                for step in audit.get('events',[]):
                    fault=step.get('fault')
                    if fault in ('updated','timeout','uncertain'):
                        record('injected',{'updated':'已注入并发版本更新','timeout':'已注入写入前超时',
                            'uncertain':'已注入写入成功后回执丢失'}[fault],len(nodes))
        elif kind=='media_load':
            node('素材 · '+e['modality'],e,e.get('status'))
    requests={}
    starts={}
    for event in lines(folder/'telemetry.jsonl'):
        if event.get('request_id') and isinstance(event.get('timestamp'),(int,float)):
            rid=event['request_id']
            if event.get('type')=='llm_request_start':
                starts[rid]=event['timestamp']
            requests[rid]=event
    logical={}
    for event in requests.values():
        ts=datetime.fromtimestamp(event['timestamp'],timezone.utc).isoformat()
        pending=event['type']=='llm_request_start'
        start=starts.get(event['request_id'],event['timestamp']-(event.get('duration_s') or 0))
        status=('interrupted' if getattr(attempt,'finished',None) else 'pending') if pending else event.get('status')
        ref=None
        if event.get('role') in ('agent','planner','executor','reviewer','learn','recall','coder',
                                 'supervisor','coordinator','inventory','compliance','arbiter',
                                 'discover','lookup','read','summary','advance','commit'):
            ref=next((i for lo,hi,i in intervals if lo<=start<=event['timestamp']<=hi),None)
        group=event.get('logical_call_id')
        if group and group in logical:
            ref=logical[group]
        idx=node(f"{event['role']} 请求 · 尝试 {event.get('attempt',1)}",dict(timestamp=ts),event,
                 parent=ref,status=status,ms=None if pending else (event.get('duration_s') or 0)*1000)
        if group:
            logical.setdefault(group,idx)
        nodes[idx-1].update(request=True,request_id=event['request_id'],
                            start=datetime.fromtimestamp(start,timezone.utc).isoformat(),end=None if pending else ts)
        if event.get('finish_reason')=='length':
            record('output_limit','模型返回长度限制，检查输出是否被截断',idx)
    if attempt.error:
        node('尝试失败',{'timestamp':attempt.finished},attempt.error,status='error')
        if getattr(attempt,'kind',None)=='grading':
            record('grading','评分异常，可使用原证据补评',len(nodes))
        elif re.search('期限|预算|超时|timeout',attempt.error,re.I):
            record('budget','超时或执行预算耗尽',len(nodes))
        elif re.search('port|service|docker|sandbox|mock|环境|素材|审计|容器',attempt.error,re.I):
            record('environment','环境初始化或取证异常',len(nodes))
        else:
            record('unknown','证据不足，查看执行错误',len(nodes))
    if not findings and getattr(attempt,'status',None)=='error':
        record('unknown','证据不足，检查尝试详情',*([len(nodes)] if nodes else []))
    mcp=folder/'mcp.json'
    return dict(run_id=getattr(attempt,'run_id',None),attempt_id=getattr(attempt,'id',None),
                source_id=getattr(attempt,'source_id',None),nodes=nodes,counts=counts,findings=findings,
                mcp=json.loads(mcp.read_text(encoding='utf8')) if mcp.is_file() else None,
                profile=profile,wall=wall,turns=turn)

