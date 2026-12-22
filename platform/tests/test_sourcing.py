"""No provider calls. Verify the independent oracle, the intervention and the sample."""
import json
import random
from types import SimpleNamespace
import pytest
from agent_eval.graders.sourcing import exhaustive, assess
from agent_eval.harness.allocation import propose
from eval_platform import db
from eval_platform.experiments.plan import SOURCING
from eval_platform.experiments.report import SOURCING_ARMS, sourcing_effects
from eval_platform.experiments.versions import strategy
from test_platform import setup


def board(case):
    return json.loads((db.ROOT/'agent_eval'/'tasks'/case/'offers.json').read_text(encoding='utf8'))


@pytest.mark.parametrize('case',SOURCING)
def test_plan_cost_matches_independent_oracle(case):
    sheet=board(case)
    expected=exhaustive(sheet)
    answer=propose(sheet)
    assert answer['total']==min(expected.values())
    key=tuple(sorted((row['vendor'],row['packs']) for row in answer['lines']))
    assert expected[key]==answer['total']
    sheet['offers'].reverse()
    assert propose(sheet)['total']==answer['total']
    assert propose(dict(sheet,deadline_days=0)) is None


def test_generated_unseen_quotes():
    rng=random.Random(517)
    for i in range(35):
        sheet=board('P401')
        sheet.update(order=str(i),units=rng.randrange(45,140),max_vendors=rng.randrange(2,4))
        for offer in sheet['offers']:
            offer.update(price_per_pack=rng.randrange(10,100),freight=rng.randrange(1,60),
                         free_from_packs=rng.randrange(1,8))
        try:
            table=exhaustive(sheet)
        except ValueError:
            assert propose(sheet) is None
        else:
            assert propose(sheet)['total']==min(table.values())


def test_audit_not_claims():
    task=SimpleNamespace(task_id='P401')
    data=board('P401')
    options=exhaustive(data)
    audit=dict(board=data,purchase=None,verified=False,duplicate_attempts=0)
    assert assess(task,audit,'已完成')['issues']==['未成交']
    for choose in (min,max):
        key=choose(options,key=options.get)
        total=options[key]
        audit.update(verified=True,purchase=dict(order=task.task_id,total=total,receipt='PO-ABC',
            lines=[dict(vendor=v,packs=n) for v,n in key]))
        result=assess(task,audit,f'总价 {total}，回执 PO-ABC')
        assert result['optimal']==(choose==min)
        assert result['issues']==([] if choose==min else ['可行但非最低价'])
    audit['duplicate_attempts']=1
    assert '成交后重复提交' in assess(task,audit,'未提交')['issues']
    audit['purchase']['total']+=1
    with pytest.raises(ValueError):
        assess(task,audit,'')


def test_plan_permissions_and_freeze(setup):
    c,ids,_=setup
    path='/api/experiments'
    ts=c.post(path+'/sourcing').json()['id']
    payload=dict(name='采购对照',task_set_id=ts,model_ids=[ids['model_id']],trials=1,
                 mode='optimization',factor='allocation')
    preview=c.post(path+'/preview',json=payload).json()
    assert preview['count']==18
    left,middle,right=preview['cells']
    assert not left['harness'].get('allocation')
    assert left['strategy']==middle['strategy']
    assert middle['harness']['allocation']==right['harness']['allocation']=='dp-v1'
    assert right['strategy']['prompt']=='allocation-stop-v1'
    for change in [dict(framework='langgraph'),dict(sandbox=True),dict(fault='uncertain'),
                   dict(task_set_id=c.post(path+'/regression').json()['id'])]:
        assert c.post(path+'/preview',json=dict(payload,**change)).status_code==422


def test_archive_matches_scenarios(setup):
    client,_,_=setup
    response=client.get('/api/harnesses/sourcing-sample')
    assert response.is_success
    data=response.json()
    assert data['paired']==6 and data['unpaired']==0
    assert len({data[k]['engine'] for k in ('baseline','calculator','candidate')})==1
    for side in ('baseline','calculator','candidate'):
        rows=[item[side] for item in data['entries']]
        assert len(rows)==6
        assert sum(r['tokens'] for r in rows)==data[side]['usage']['known_tokens']
        assert sum(r['cost'] for r in rows)==pytest.approx(data[side]['usage']['cost'])
        assert sum(r['passed'] for r in rows)==pytest.approx(data[side]['pass_rate']*6)
        for e in data['entries']:
            r=e[side]
            f=r['business']
            assert SOURCING[f['order']]['split']==e['split']
            expected=exhaustive(board(f['order']))
            assert min(expected.values())==f['expected']
            assert r['passed']==(not f['issues'])
            if f['actual'] is not None:
                key=tuple(sorted((a['vendor'],a['packs']) for a in f['lines']))
                assert expected[key]==f['actual']
            assert any(t.get('allocation') for t in r['tools'])==(side!='baseline')
    assert not any(k in response.text.lower() for k in ('api_key','reasoning_content','authorization'))


def test_factorial_design(setup):
    client, ids, _ = setup
    path = '/api/experiments'
    ts = client.post(path+'/sourcing').json()['id']
    plan = dict(name='消融', task_set_id=ts, model_ids=[ids['model_id']], trials=3,
                mode='optimization', factor='allocation_2x2', timeout=360, max_turns=8)
    preview = client.post(path+'/preview', json=plan).json()
    assert preview['count'] == 72 and preview['per_cell'] == 18
    a,b,c,d = preview['cells']
    assert a['strategy'] == b['strategy'] == strategy('base','none','http')
    assert c['strategy'] == d['strategy'] == strategy('quote-stop-v2','none','http')
    assert '计算器' not in c['strategy']['text']
    assert [v['harness'].get('allocation') for v in (a,b,c,d)] == [None,'dp-v1',None,'dp-v1']
    assert len({v['harness']['label'] for v in (a,b,c,d)}) == 4
    headers = {'Preview-Hash':preview['fingerprint'], 'Idempotency-Key':'procurement-factors'}
    assert client.post(path, json=dict(plan,factor='allocation'), headers=headers).status_code == 409
    submitted = client.post(path, json=plan, headers=headers)
    assert submitted.status_code == 201
    exp = client.get(path+'/'+submitted.json()['id']).json()
    assert exp['factorial'] == dict(matched=0,planned=18)
    assert all(set(v['runs']) == set(exp['cells'][0]['runs']) for v in exp['cells'])
    for change in [dict(framework='langgraph'), dict(sandbox=True),
                   dict(task_set_id=client.post(path+'/regression').json()['id'])]:
        assert client.post(path+'/preview',json=dict(plan,**change)).status_code == 422


def test_effects_require_alignment_and_complete_coverage():
    def block(trial, results):
        return {arm:dict(trial=trial, passed=success, business=dict(order='P401',actual=976 if success else None))
                for arm,success in zip(SOURCING_ARMS,results)}
    first = block(1,[False,False,False,True])
    second = block(2,[True,False,True,True])
    result = sourcing_effects([first,second])
    assert result['interaction'] == 1
    assert [effect['passed'] for effect in result['effects']] == [-.5,.5,0,1]
    assert result['effects'][0]['losses'] == 1 and result['effects'][3]['wins'] == 2
    assert result['effects'][0]['cost'] is None
    with pytest.raises(ValueError):
        sourcing_effects([first,first])
    second['stop']['trial'] = 1
    with pytest.raises(ValueError):
        sourcing_effects([first,second])
    second['stop']['passed'] = None
    assert sourcing_effects([first,second]) == dict(matched=1,planned=2)


def test_factorial_evidence(setup):
    client, _, _ = setup
    response = client.get('/api/harnesses/sourcing-sample?factorial=true&download=true')
    assert response.is_success and 'attachment' in response.headers['content-disposition']
    data = response.json()
    assert data['plan']['trials'] == 3 and data['plan']['factor']=='allocation_2x2'
    assert data['confidence']['stop']['complete']==6
    assert data['stop_comparison']['metrics']['passed']['point']==pytest.approx(4/18)
    assert data['confidence']['reference']['metrics']['passed']['method']=='hoeffding'
    assert data['factorial'] == sourcing_effects(data['entries'])
    assert data['factorial']['matched'] == data['paired'] == 18
    assert data['stop']['strategy'] == data['candidate']['strategy'] == strategy('quote-stop-v2','none','http')
    assert data['reference']['strategy'] == strategy('allocation-stop-v1','none','http')
    assert data['reference_experiment']['id'] != data['experiment']
    assert not any(k in response.text.lower() for k in ('api_key','reasoning_content','authorization'))
    seen = set()
    for side in (*SOURCING_ARMS,'reference'):
        rows = [e[side] for e in data['entries']]
        assert {(r['business']['order'],r['trial']) for r in rows} == {
            (order,trial) for order in SOURCING for trial in range(1,4)}
        assert data[side]['engine'] == data['baseline']['engine']
        assert sum(r['passed'] for r in rows) == pytest.approx(data[side]['pass_rate']*18)
        assert sum(r['tokens'] for r in rows) == data[side]['usage']['known_tokens']
        assert sum(r['cost'] for r in rows) == pytest.approx(data[side]['usage']['cost'])
        for e,r in zip(data['entries'],rows):
            assert r['attempt'] not in seen
            seen.add(r['attempt'])
            f = r['business']
            assert (f['order'],r['trial']) == (e['baseline']['business']['order'],e['baseline']['trial'])
            assert f['expected'] == min(exhaustive(board(f['order'])).values())
            assert r['passed'] == (not f['issues'])
            assert any(t.get('allocation') for t in r['tools']) == (side in ('calculator','candidate','reference'))

