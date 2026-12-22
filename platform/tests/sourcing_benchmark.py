"""Paid procurement runs. Each command uses a fresh isolated database."""
import argparse
import json
import os
import time
from pathlib import Path
from tempfile import mkdtemp
from regression import connect
from eval_platform import db
from eval_platform.scheduler import Scheduler
from eval_platform.security import load_env
from eval_platform.experiments.plan import SOURCING, Plan, build, digest
from eval_platform.experiments.report import sourcing_effects, detailed_run
from sqlalchemy import select


def execute(c, params, pilot, factorial=False):
    if pilot:
        resp=c.post('/api/evaluations',json=params,headers={'Idempotency-Key':db.uid()})
    else:
        params.update(mode='optimization',factor='allocation_2x2' if factorial else 'allocation')
        pre=c.post('/api/experiments/preview',json=params)
        assert pre.is_success,pre.text
        if factorial:
            preview=pre.json()
            a,b,c_stop,d=preview['cells']
            assert preview['count']==72
            assert a['strategy']==b['strategy'] and c_stop['strategy']==d['strategy']
            assert c_stop['strategy']['prompt']=='quote-stop-v2' and not a['strategy']['text']
            assert [v['harness'].get('allocation') for v in preview['cells']]==[None,'dp-v1',None,'dp-v1']
        resp=c.post('/api/experiments',json=params,headers={
            'Idempotency-Key':db.uid(),'Preview-Hash':pre.json()['fingerprint']})
    assert resp.is_success,resp.text
    return resp.json()['id']


def schedule():
    scheduler=Scheduler()
    last=None
    deadline=time.monotonic()+3600
    try:
        while True:
            scheduler.tick()
            active=tuple(a[1] for a in scheduler.active.values())
            if active!=last:
                with db.transaction() as s:
                    rows=list(s.scalars(select(db.Run)))
                    errors=[a for a in s.scalars(select(db.Attempt)) if a.error]
                    print('Completed',sum(r.status=='completed' for r in rows),'/',len(rows),
                          'passed',sum(bool((r.result or {}).get('passed')) for r in rows),flush=True)
                    if errors and not active:
                        raise RuntimeError([(a.kind,a.error[:240]) for a in errors])
                last=active
            if not active:
                break
            if time.monotonic()>deadline:
                raise TimeoutError
            time.sleep(.4)
    finally:
        for sid,(_,aid,token,*_) in list(scheduler.active.items()):
            scheduler.finish(sid,aid,token,cancelled=True)


def save_reports(client,root,eid):
    path='/api/experiments/'+eid
    batches=client.get(path).json()['batch_ids']
    reports=[]
    assert len(batches) in (3,4)
    factorial=len(batches)==4
    additional=['calculator','stop'] if factorial else ['calculator']
    arms=['baseline',*additional,'candidate']
    for index,label in enumerate([*additional,'final'],start=1):
        response=client.get(path+'/report',params=dict(baseline=batches[0],candidate=batches[index]))
        assert response.is_success,response.text
        report=response.json()
        reports.append(report)
        assert report['paired']==6*report['plan']['trials'] and report['unpaired']==0
        (root/(label+'.json')).write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
        print(label,report['paired'],report['improved'],report['regressed'],report['mean_delta'])
    final=reports[-1]
    for label,comparison in zip(additional,reports[:-1]):
        rows={entry['key']:entry for entry in comparison['entries']}
        assert comparison['baseline']==final['baseline']
        final[label]=comparison['candidate']
        final[label+'_delta']=comparison['mean_delta']
        for row in final['entries']:
            match=rows[row['key']]
            assert match['baseline']==row['baseline']
            row[label]=match['candidate']
    for row in final['entries']:
        order=row['baseline']['business']['order']
        row['split']=SOURCING[order]['split']
        for side in arms:
            record=row[side]
            assert record['business']['order']==order
            with db.transaction() as s:
                attempt=s.get(db.Attempt,record['attempt'])
                events=Path(attempt.folder)/'telemetry.jsonl'
            calls=[json.loads(line) for line in events.read_text(encoding='utf8').splitlines()]
            record['finishes']=[e.get('finish_reason') for e in calls if e['type']=='llm_request']
    final['entries'].sort(key=lambda entry:(entry['baseline']['business']['order'],entry['baseline']['trial']))
    final['settings']={'model':'deepseek-flash','temperature':0,'thinking':False,'max_tokens':4096,
                       'grading':'exhaustive search + audit','ordered_arms':arms}
    name='sourcing-2x2-deepseek-flash.json' if factorial else 'sourcing-deepseek-flash.json'
    if factorial:
        final['factorial']=sourcing_effects(final['entries'])
    (root/name).write_text(json.dumps(final,ensure_ascii=False,indent=2),encoding='utf8')


def reference_batch(params):
    """Repeat the original DP + v1 arm, separate from the balanced 2×2."""
    plan=Plan(**params,mode='optimization',factor='allocation')
    eid,bid=db.uid(),db.uid()
    with db.transaction() as s:
        # Use distinct HTTP ports when running alongside the four-arm experiment.
        for slot in s.scalars(select(db.Slot)):
            slot.id+=20
        owner=s.scalar(select(db.User)).id
        snap=build(s,plan)[-1]
        assert snap['strategy']['prompt']=='allocation-stop-v1' and snap['harness']['allocation']=='dp-v1'
        assert len(snap['task_ids'])*plan.trials==18
        snap['experiment_id']=eid
        s.add(db.Experiment(id=eid,name=plan.name,owner=owner,plan=plan.model_dump(),
                            batch_ids=[bid],request_hash=digest(snap),idempotency_key=eid))
        s.add(db.Batch(id=bid,name=snap['name'],owner=owner,snapshot=snap,
                       request_hash=digest(snap),idempotency_key=bid))
        s.flush()
        s.add_all(db.Run(batch_id=bid,task_id=t,trial=i)
                  for t in snap['task_ids'] for i in range(plan.trials))
    return eid


def save_reference(client,root,eid):
    data=client.get('/api/experiments/'+eid).json()
    cell,=data.pop('cells')
    runs=cell.pop('runs')
    assert len(runs)==cell['valid']==18
    entries=[]
    with db.transaction() as s:
        for key,run in runs.items():
            record=detailed_run(run,cell,lambda aid:s.get(db.Attempt,aid))
            events=Path(s.get(db.Attempt,run['attempt']).folder)/'telemetry.jsonl'
            calls=map(json.loads,events.read_text(encoding='utf8').splitlines())
            record['finishes']=[e.get('finish_reason') for e in calls if e['type']=='llm_request']
            entries.append(dict(key=key,reference=record,split=SOURCING[run['business']['order']]['split']))
    entries.sort(key=lambda e:(e['reference']['business']['order'],e['reference']['trial']))
    data.update(reference=cell,entries=entries,settings=dict(model='deepseek-flash',temperature=0,
                thinking=False,max_tokens=4096,grading='exhaustive search + audit',ordered_arms=['reference']))
    (root/'sourcing-v1-reference.json').write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf8')


def run(root,pilot,factorial=False,reference=False):
    os.environ.update(EVAL_SLOTS='8' if factorial else '2' if reference else '4',EVAL_FIXED_REAL_SAMPLE='1',
                      NO_PROXY='localhost,127.0.0.1',no_proxy='localhost,127.0.0.1')
    load_env()
    client=connect(root)
    ts=client.post('/api/experiments/sourcing')
    assert ts.is_success,ts.text
    cfg=dict(base_url='https://api.deepseek.com',api_key='${DEEPSEEK_API_KEY}',model_id='deepseek-flash')
    with db.transaction() as s:
        m=db.Model(name=cfg['model_id'],config=dict(model=dict(cfg,temperature=0.,
            extra_body={'thinking':{'type':'disabled'},'max_tokens':1400 if pilot else 4096}),
            judge=dict(cfg,enabled=True),prompt=dict(enabled=False)))
        s.add(m)
        tset=s.get(db.TaskSet,ts.json()['id'])
        tasks=[s.get(db.Task,tid) for tid in tset.task_ids]
        assert len(tasks)==6
        if pilot:
            tset=db.TaskSet(name='诊断题',status='published',task_ids=[
                t.id for t in tasks if SOURCING[t.task_key]['split']=='discovery'])
            assert len(tset.task_ids)==2
            s.add(tset)
        s.flush()
        params=dict(name='DeepSeek Flash · 多供应商采购',task_set_id=tset.id,concurrency=2,
                    timeout=240 if pilot else 360,max_turns=8,trials=3 if factorial else 1)
        if factorial:
            params['name']='DeepSeek Flash · 采购 2×2 消融'
        if reference:
            params.update(name='DeepSeek Flash · 原始组合规则复测',trials=3)
        params.update({'model_id':m.id} if pilot else {'model_ids':[m.id]})
    eid=reference_batch(params) if reference else execute(client,params,pilot,factorial)
    (root/('batch.txt' if pilot else 'experiment.txt')).write_text(eid)
    schedule()
    if reference:
        save_reference(client,root,eid)
    elif pilot:
        with db.transaction() as s:
            for row in s.scalars(select(db.Run)):
                print(row.result['business'])
    else:
        save_reports(client,root,eid)
    client.close()


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--live',required=True,choices=['pilot','paired','factorial','reference'])
    args=parser.parse_args()
    if not __debug__:
        parser.error('Run with Python assertions enabled for preflight checks')
    base=db.ROOT/'.local-tmp'
    base.mkdir(exist_ok=True)
    root=Path(mkdtemp(prefix='live-sourcing-'+args.live+'-',dir=base))
    print('Evidence:',root,flush=True)
    run(root,args.live=='pilot',args.live=='factorial',args.live=='reference')

