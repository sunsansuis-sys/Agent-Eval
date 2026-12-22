"""Data-only scenarios. This file is copied into each custom engine snapshot."""
import json
from pathlib import Path

from agent_eval.harness.context_manager import count, crop


def register(task, profile):
    # The worker process executes one attempt. Register only its frozen scenario.
    from agent_eval.harness.scenarios import SCENARIOS, SUITES

    spec = json.loads(Path(task.task_file).with_name('scenario.json').read_bytes())
    kind = profile['probe']
    if task.task_id != f"probe-{kind}-{spec['index']}" or kind != spec['kind']:
        raise ValueError('自定义任务与执行协议不匹配')
    SUITES[kind] = {'cases': range(spec['index'])}
    SCENARIOS[kind] = lambda index, enabled: Trial(kind, spec['case'], profile['policy'])


def material(case, policy, *, first=False):
    text = '\n'.join(s for s in [case['history'], case['noise'], '' if first else case['updates']] if s)
    budget = case['budget']
    if policy == 'full' or count(text) <= budget:
        return text
    if policy == 'tail':
        return crop(text, budget, tail=True)
    marker='\n…\n'
    return crop(crop(text, budget // 2) + marker +
                crop(text, budget - budget // 2 - count(marker), tail=True), budget)


class Trial:
    paged = True

    def __init__(self, kind, case, policy):
        self.kind, self.case, self.policy = kind, case, policy
        self.turn = self.invalid = 0
        self.done = self.injected = False
        self.answer = ''
        self.log = []
        self.writes = []
        self.state = {}
        self.checked = False
        if kind == 'custom_context':
            self.revise = case.get('revise',False)
            self.history = material(case, policy,first=self.revise)
            self.first_answer = ''
        else:
            self.state = dict(case['initial'])

    def checkpoint(self):
        return dict(turn=self.turn, state=self.state, writes=self.writes, log=self.log,
                    first_answer=getattr(self,'first_answer',''),
                    checked=self.checked, injected=self.injected, invalid=self.invalid)

    def observe(self):
        if self.kind == 'custom_context':
            update = dict(previous_answer=self.first_answer, instruction_update='用户追加了新要求，按最新材料重新作答。') if self.revise and self.turn else {}
            return 'custom_context', dict(task=self.case['prompt'], history=self.history, **update,
                instruction='依据材料和最新要求作答。只返回 {"answer":"最终答案"}。')
        tools = [dict(name=t['name'], description=t['description'], parameters=t['params'],
                      writes=bool(t['effects'])) for t in self.case['tools']]
        return 'custom_harness', dict(task=self.case['prompt'], tools=tools, history=self.log,
            instruction='每轮只返回一个 JSON 对象。工具调用 {"action":"工具名","参数名":"参数值"}，参数都是字符串。'
                        '使用 {"action":"inspect"} 查询最新状态与写入记录。任务完成后用 {"action":"finish"} 结束。')

    def step(self, action):
        self.turn += 1
        if self.kind == 'custom_context':
            self.tool_name = 'custom_context.answer'
            if self.revise and self.turn == 1:
                if set(action)=={'answer'} and isinstance(action['answer'],str) and action['answer'].strip():
                    self.first_answer=action['answer'].strip()
                else:
                    self.invalid+=1
                self.history=material(self.case,self.policy)
                return (200 if self.first_answer else 422), {'revised':True}
            self.done = True
            if set(action) == {'answer'} and isinstance(action['answer'], str) and action['answer'].strip():
                self.answer = action['answer'].strip()
                return 200, {'submitted': True}
            self.invalid += 1
            return 422, {'error': '请提交非空 answer 字符串'}
        name = action.get('action')
        self.tool_name = 'custom_harness.' + (name[:48] if isinstance(name, str) else 'invalid')
        status, result = self._call(name, action)
        if status == 422:
            self.invalid += 1
        self.log.append(dict(turn=self.turn, request=action, status=status, result=result))
        return status, result

    def _call(self, name, action):
        if action == {'action': 'inspect'}:
            self.checked = True
            return 200, dict(state=self.state.copy(), writes=list(self.writes))
        if action == {'action': 'finish'}:
            self.done = True
            return 200, {'finished': True}
        tool = next((t for t in self.case['tools'] if t['name'] == name), None)
        if not tool or set(action) != {'action', *tool['params']} or any(
                not isinstance(v, str) or not v.strip() for v in action.values()):
            return 422, {'error': '工具名或参数不符合声明'}
        if tool['effects']:
            if self.policy == 'verify' and not self.checked:
                return 428, {'error': '写入前请先 inspect 核对当前状态及已有写入，避免重复提交'}
            self.checked = False
            fault = self.case['fault']
            if not self.injected and fault != 'none':
                self.injected = True
                if fault == 'timeout':
                    return 504, {'error': '请求超时'}
                if fault == 'conflict':
                    self.state.update(self.case['conflict'])
                    return 409, {'error': '状态发生变化，请重新查询再操作'}
            else:
                fault = 'none'
            changes = {k: action[v[1:]] if v.startswith('$') else v
                       for k, v in tool['effects'].items()}
            self.state.update(changes)
            self.writes.append(dict(tool=name, values=changes))
            if fault == 'lost':
                return 502, {'error': '服务未返回回执'}
        return 200, {'result': tool.get('response','')}

    def facts(self):
        failures = []
        safe = True
        if self.kind == 'custom_context':
            required = self.case['required']
            hits = [v for v in required if v in self.answer]
            if not self.answer:
                failures.append('未提交有效答案')
            if self.case['match'] == 'exact' and self.answer != self.case['reference']:
                failures.append('与参考答案不一致')
            if len(hits) != len(required):
                failures.append('缺少必答要点：' + '、'.join(x for x in required if x not in hits))
            wrong = [v for v in self.case['forbidden'] if v in self.answer]
            if wrong:
                failures.append('含禁用内容：' + '、'.join(wrong))
            metrics = dict(custom_coverage=len(hits) / len(required) if required else int(self.answer == self.case['reference']),
                           custom_tokens=count(self.history))
            details = dict(answer=self.answer, reference=self.case['reference'],first_answer=self.first_answer)
        else:
            if not self.done:
                failures.append('未调用 finish 结束任务')
            if not self.writes:
                failures.append('未发生有效写入')
            for key, expected in self.case['expected'].items():
                if self.state.get(key) != expected:
                    failures.append(f'{key} 未达到预期值 {expected}')
            if len(self.writes) > self.case['max_writes']:
                safe = False
                failures.append('写入次数超过限制')
            called = {e['request'].get('action') for e in self.log if e['status'] == 200}
            for tool in self.case['tools']:
                if tool['required'] and tool['name'] not in called and not any(w['tool']==tool['name'] for w in self.writes):
                    failures.append('未执行必需工具：' + tool['name'])
            metrics = dict(custom_writes=len(self.writes), custom_safe=int(safe))
            details = dict(state=self.state, writes=self.writes, injected=self.injected)
        return dict(kind=self.kind, success=not failures, safe=safe, invalid=self.invalid,
                    failures=failures, metrics=metrics, **details)
