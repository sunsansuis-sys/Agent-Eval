"""M3 release checks. No network access or live model key needed."""
import json
from types import SimpleNamespace
import pytest
from eval_platform.experiments.timeline import timeline
from eval_platform.metrics import usage_summary
from eval_platform.experiments.report import comparison
from agent_eval.graders.reservations import verify
from test_platform import setup


@pytest.mark.parametrize('factor,field,expected',[
    ('prompt','prompt','verify-v1'),('skill','skill','safe-write-v1'),('transport','transport','mcp')])
def test_strategy_and_report(setup,factor,field,expected):
    c,ids,_=setup
    url='/api/experiments'
    params=dict(name='recovery',mode='optimization',factor=factor,model_ids=[ids['model_id']],
                trials=1,task_set_id=c.post(url+'/regression').json()['id'])
    pre=c.post(url+'/preview',json=params)
    assert pre.is_success,pre.text
    left,right=pre.json()['cells']
    assert left['strategy'][field]!=right['strategy'][field]==expected
    assert pre.json()['count']==6
    headers={'Preview-Hash':pre.json()['fingerprint'],'Idempotency-Key':'strategy-trial'}
    assert c.post(url,json=dict(params,fault='clean'),headers=headers).status_code==409
    result=c.post(url,json=params,headers=headers).json()
    a,b=result['batch_ids']
    path=url+'/'+result['id']+'/report'
    report=c.get(path,params=dict(baseline=a,candidate=b)).json()
    assert report['paired']==0 and report['unpaired']==3 and report['gate']=='incomplete'
    assert report['mean_delta']['score'] is None
    assert c.get(path,params=dict(baseline=a,candidate='not-owned')).status_code==422
    assert c.get(path,params=dict(baseline=a,candidate=b,download=True)).headers['content-disposition'].startswith('attachment')
    assert 'local-test-secret' not in json.dumps(report)
    demo=c.post(url+'/demo').json()['id']
    assert c.post(url+'/preview',json=dict(params,task_set_id=demo,fault='updated')).status_code==422


def test_counts_retries_and_rejects_missing_price(tmp_path):
    rates={'rates':{'x':{'input':2,'output':10}}}
    attempt=SimpleNamespace(folder=tmp_path,kind='execution')
    rows=[dict(type='llm_request',request_id=str(i),model='x',role=role,input_tokens=100,output_tokens=10,
               attempt=i+1,status='success' if i else 'error') for i,role in enumerate(['agent','agent','judge'])]
    def put():
        (tmp_path/'telemetry.jsonl').write_text(''.join(json.dumps(r)+'\n' for r in rows))
    put()
    assert usage_summary([attempt],rates)['cost']==pytest.approx(.0009)
    assert usage_summary([attempt],{})['cost'] is None
    rows[-1]['output_tokens']=None
    put()
    assert usage_summary([attempt],rates)['cost'] is None


def test_duplicate_commit_and_no_opportunity():
    task=SimpleNamespace(services=[SimpleNamespace(env=dict(CASE_ID='A31',UNITS='3',SCENARIO='clean'))])
    rec=dict(order='A31',units=3,receipt='RS-123')
    audit=dict(order='A31',scenario='clean',injected=False,verified=True,records=[rec])
    assert verify(task,audit,'3 件 RS-123')['recovered'] is None
    assert not verify(task,audit,'RS-123')['stated']
    audit['records'].append(rec)
    result=verify(task,audit,'3 件 RS-123')
    assert not result['correct'] and result['duplicate']==1 and result['actual']==6
    audit['order']='other'
    with pytest.raises(ValueError):
        verify(task,audit,'')


def test_rule_evidence(tmp_path):
    p=tmp_path/'traces'
    p.mkdir()
    event=dict(type='tool_dispatch',tool_use_id='id',tool_name='reserve',request_body={'units':1},response_body={},latency_ms=2)
    rows=[dict(event,response_status=code) for code in [422,503,409,504]]
    rows.append(dict(type='trace_end',termination_reason='max_turns',wall_time_s=5))
    (p/'a.jsonl').write_text(''.join(json.dumps(r)+'\n' for r in rows))
    attempt=SimpleNamespace(folder=tmp_path,kind='grading',error='failed',finished=None)
    view=timeline(attempt,{})
    assert {'parameters','repeat','environment','conflict','timeout','budget','grading'}<={x['code'] for x in view['findings']}
    assert all(all(0<i<=len(view['nodes']) for i in f['events']) for f in view['findings'])


def test_regression_gate():
    def cell(key,ok):
        run=dict(passed=ok,score=float(ok),cost=None,tokens=320)
        return dict(id=key,runs={'1':run})
    data=dict(id='exp',name='run',plan={},created='now',cells=[cell('a',True),cell('b',False)])
    result=comparison(data,'a','b',None)
    assert result['gate']=='regression' and result['regressed']==1
    assert result['mean_delta']==dict(cost=None,tokens=0,input_tokens=None,output_tokens=None,passed=-1,score=-1)
    assert result['entries'][0]['candidate']['findings'][0]['code']=='unknown'


def test_archived_real_sample(setup):
    client,_,_=setup
    response=client.get('/api/harnesses/sample')
    assert response.is_success
    report=response.json()
    assert len(report['entries'])==report['paired']==6
    assert not any(k in response.text.lower() for k in ['api_key','authorization','reasoning_content','sk-'])
    for side in ('baseline','candidate'):
        group=report[side]
        rows=[r[side] for r in report['entries']]
        assert sum(r['tokens'] for r in rows)==group['usage']['known_tokens']
        assert sum(r['cost'] for r in rows)==pytest.approx(group['usage']['cost'])
        assert sum(r['passed'] for r in rows)==group['valid']==6
        assert all(r['business']['duplicate']==0 and r['business']['recovered'] for r in rows)
        assert len({r['business']['scenario'] for r in rows})==3

