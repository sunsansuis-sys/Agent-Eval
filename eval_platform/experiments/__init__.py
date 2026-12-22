"""Experiment management. All combinations commit together or none do."""
import json
from datetime import datetime
from fastapi import Depends, HTTPException, Header, Query
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from .. import db
from ..catalog import sync_tasks
from ..metrics import usage_summary
from .plan import build, Plan, digest, check_comparable, DEMO, REGRESSION, SOURCING, PRICES, catalog
from .versions import PROMPTS, SKILLS
from .timeline import timeline
from .reviews import install_reviews
from .generation import install_generation
from .forks import install_forks
from .gates import Limits
from .diagnosis import analyse
from .probes import SUITES, publish_probes, preview_context
from .. import custom_lab
from .plan import ContextSettings
from .intervals import intervals
from .report import comparison, business_summary, SOURCING_ARMS, sourcing_effects, context_frontier
from fastapi.responses import JSONResponse
from fastapi.responses import FileResponse


from ..depth import depth, branches


def generalization(s, exp, cells):
    """Only compare a completed, earlier development experiment with matching frozen settings."""
    g = s.scalar(select(db.Generation).where(db.Generation.experiment==exp.id))
    if not g or not all(c["depth"]["complete"]==c["depth"]["tasks"] for c in cells):
        return None
    keys = ("config","engine_digest","harness","strategy","dependencies","protocol","trials",
            "timeout","max_turns","concurrency","sandbox","factor","fault","threshold")
    def fingerprint(bid):
        snap = s.get(db.Batch,bid).snapshot
        return digest([snap.get(k) for k in keys])
    previous = s.scalars(select(db.Experiment).where(db.Experiment.owner==exp.owner,
        db.Experiment.created<exp.created).order_by(db.Experiment.created.desc()))
    for dev in previous:
        if dev.plan.get("task_set_id")!=g.development or len(dev.batch_ids)!=len(cells):
            continue
        compatible = {fingerprint(bid):bid for bid in dev.batch_ids}
        rows = []
        for cell in cells:
            bid = compatible.get(fingerprint(cell["id"]))
            if not bid:
                break
            runs = list(s.scalars(select(db.Run).where(db.Run.batch_id==bid)))
            if not runs or any(r.status!="completed" or type((r.result or {}).get("passed")) is not bool for r in runs):
                break
            rate = sum(r.result["passed"] for r in runs)/len(runs)
            hidden = cell["depth"]["curve"][0]["any"]
            rows.append(dict(label=cell["harness"]["label"],development=rate,holdout=hidden,
                             gap=hidden-rate,dev_n=len(runs),test_n=len(cell["runs"])))
        if len(rows)==len(cells):
            return dict(experiment=dev.id, rows=rows)
    return None


def title(exp):
    return dict(id=exp.id,name=exp.name,created=exp.created,plan=exp.plan,batch_ids=exp.batch_ids)


def available(s,eid,user):
    exp=s.get(db.Experiment,eid)
    if not exp or (exp.owner!=user['id'] and user['role']!='admin'):
        raise HTTPException(404)
    return exp


def install_experiments(app,auth,admin,audit,summary,attempt_access):
    custom_lab.install(app,auth,audit)
    install_forks(app,auth,audit,title)
    install_reviews(app, auth, audit, available)
    install_generation(app, admin, audit)
    @app.get('/api/harnesses')
    def harnesses(user=Depends(auth)):
        return dict(items=catalog(),demo=DEMO,regression=REGRESSION,prices=PRICES,prompts=PROMPTS,skills=SKILLS,probes={**SUITES,**custom_lab.CUSTOM})

    @app.post('/api/harnesses/context-preview')
    def context_preview(config: ContextSettings, domain: str = "purchase", family: int = Query(ge=1, le=len(SUITES["context"]["families"])),
                        seed: int = Query(default=42, ge=0, le=2147483647), user=Depends(auth)):
        return preview_context(family, seed, config.model_dump(), domain)

    @app.post('/api/experiments/probes/{kind}')
    def probes(kind:str,size:int|None=None,user=Depends(admin)):
        return publish_probes(kind,user,audit,size)

    @app.post('/api/experiments/builtins/{kind}')
    def builtin(kind: str, user=Depends(auth)):
        # Only the immutable, server-defined full suite. No user-supplied tasks or scripts.
        return publish_probes(kind, user, audit, builtin=True)

    @app.get('/api/harnesses/sample')
    def sample(download:bool=False,user=Depends(auth)):
        path=db.ROOT/'docs'/'experiments'/'deepseek-flash-20261217.json'
        if not path.exists():
            raise HTTPException(404,'实测案例文件未安装')
        return FileResponse(path,media_type='application/json',filename=path.name if download else None)

    @app.get('/api/harnesses/diagnosis')
    def archived_diagnosis(user=Depends(auth)):
        path=db.ROOT/'docs'/'experiments'/'sourcing-2x2-deepseek-flash.json'
        if not path.is_file():
            raise HTTPException(404,'缺少归档')
        rows=json.loads(path.read_text(encoding='utf8'))['entries']
        entries=[dict(key=r['key'],baseline=r['calculator'],candidate=r['reference']) for r in rows]
        return dict(entries=entries,diagnostics=analyse(entries))

    @app.get('/api/harnesses/sourcing-sample')
    def sourcing_sample(download:bool=False,factorial:bool=False,user=Depends(auth)):
        name='sourcing-2x2-deepseek-flash.json' if factorial else 'sourcing-deepseek-flash.json'
        path=db.ROOT/'docs'/'experiments'/name
        if not path.exists():
            raise HTTPException(404,'采购实测案例文件未安装')
        if factorial:
            data=json.loads(path.read_text(encoding='utf8'))
            def rows(arm):
                return {e['key']:e[arm] for e in data['entries']}
            n=data['plan']['trials']
            data['confidence']={arm:intervals(rows(arm),n) for arm in (*SOURCING_ARMS,'reference')}
            data['stop_comparison']=intervals(rows('baseline'),n,rows('stop'))
            headers={'Content-Disposition':f'attachment; filename="{path.name}"'} if download else {}
            return JSONResponse(data,headers=headers)
        return FileResponse(path,media_type='application/json',filename=path.name if download else None)

    @app.post('/api/experiments/demo')
    def demo(user=Depends(admin)):
        return publish(DEMO,'Harness Demo',user)

    @app.post('/api/experiments/regression')
    def regression(user=Depends(admin)):
        return publish(REGRESSION,'库存回归集',user)

    @app.post('/api/experiments/sourcing')
    def sourcing(user=Depends(admin)):
        return publish(SOURCING,'多供应商采购',user)

    def publish(tasks,label,user):
        selected={}
        sync_tasks(only=tasks,selected=selected)
        if set(selected)!=set(tasks):
            raise HTTPException(422,'演示集文件不完整')
        ids=[selected[k] for k in tasks]
        with db.transaction() as s:
            if any(s.get(db.Task,key).missing for key in ids):
                raise HTTPException(422,'演示集缺少素材')
            name=label+' · '+digest(ids)[:8]
            for old in s.scalars(select(db.TaskSet).where(db.TaskSet.name==name)):
                if old.task_ids==ids and old.status=='published':
                    return {'id':old.id}
            ts=db.TaskSet(name=name,task_ids=ids,status='published')
            s.add(ts)
            s.flush()
            audit(s,user,'publish_demo',ts.id)
            return {'id':ts.id}

    @app.post('/api/experiments/preview')
    def preview(body:Plan,user=Depends(auth)):
        with db.transaction() as s:
            rows=build(s,body,allow_sealed=user['role']=='admin',user=user)
            n=len(rows[0]['task_ids'])*body.trials
            return dict(count=len(rows)*n,per_cell=n,fingerprint=digest(rows),holdout=rows[0].get('holdout'),
                        engine=rows[0]['engine_digest'],cells=[dict(model=r['model_name'],harness=r['harness'],strategy=r['strategy']) for r in rows])

    @app.post('/api/experiments',status_code=201)
    def submit(body:Plan,user=Depends(auth),idempotency_key:str=Header(min_length=8,max_length=128),
               preview_hash:str=Header(min_length=64,max_length=64)):
        key=digest([body.model_dump(),preview_hash])
        def previous(s):
            old=s.scalar(select(db.Experiment).where(db.Experiment.owner==user['id'],
                                                       db.Experiment.idempotency_key==idempotency_key))
            if old and old.request_hash!=key:
                raise HTTPException(409,'幂等键已用于其他实验')
            return old
        try:
            with db.transaction() as s:
                old=previous(s)
                if old:
                    return title(old)
                snapshots=build(s,body,allow_sealed=user['role']=='admin',user=user)
                if digest(snapshots)!=preview_hash:
                    raise HTTPException(409,'预检后配置发生变化，请重新预检')
                eid=db.uid()
                if snapshots[0].get('holdout'):
                    claim=s.execute(update(db.Generation).where(db.Generation.holdout==body.task_set_id,
                                    db.Generation.experiment.is_(None)).values(experiment=eid))
                    if claim.rowcount!=1:
                        raise HTTPException(409,'隐藏集已经绑定其他实验')
                    audit(s,user,'consume_holdout',eid)
                ids=[db.uid() for _ in snapshots]
                exp=db.Experiment(id=eid,owner=user['id'],name=body.name,plan=body.model_dump(),batch_ids=ids,
                                  request_hash=key,idempotency_key=idempotency_key)
                s.add(exp)
                s.flush()
                for bid,snap in zip(ids,snapshots):
                    snap['experiment_id']=eid
                    s.add(db.Batch(id=bid,owner=user['id'],name=snap['name'],snapshot=snap,
                                   request_hash=digest(snap),idempotency_key='exp-'+bid))
                    s.flush()
                    s.add_all(db.Run(batch_id=bid,task_id=tid,trial=i)
                              for tid in snap['task_ids'] for i in range(body.trials))
                audit(s,user,'create_experiment',eid)
                return title(exp)
        except IntegrityError:
            with db.transaction() as s:
                old=previous(s)
                if old:
                    return title(old)
            raise HTTPException(409,'实验提交冲突')

    @app.get('/api/experiments')
    def experiments(user=Depends(auth)):
        with db.transaction() as s:
            query=select(db.Experiment).order_by(db.Experiment.created.desc())
            if user['role']!='admin':
                query=query.where(db.Experiment.owner==user['id'])
            private=set(s.scalars(select(db.Generation.experiment).where(db.Generation.experiment.is_not(None))))
            return [dict(title(e),sealed=e.id in private) for e in s.scalars(query)]

    def experiment_data(eid,user):
        with db.transaction() as s:
            exp=available(s,eid,user)
            cells=[]
            tasks={}
            for bid in exp.batch_ids:
                b=s.get(db.Batch,bid)
                runs=list(s.scalars(select(db.Run).where(db.Run.batch_id==bid).order_by(db.Run.task_id,db.Run.trial)))
                attempts=list(s.scalars(select(db.Attempt).join(db.Run).where(db.Run.batch_id==bid)))
                ids={a.run_id:a.id for a in sorted(attempts,key=lambda a:a.number) if a.kind=='execution'}
                grades={a.source_id:a.id for a in sorted(attempts,key=lambda a:a.number) if a.kind=='grading'}
                for t in b.snapshot['task_ids']:
                    if t not in tasks:
                        tasks[t]=s.get(db.Task,t).name
                times=[(datetime.fromisoformat(a.finished)-datetime.fromisoformat(a.started)).total_seconds()
                       for a in attempts if a.finished and a.kind=='execution']
                row=summary(b,runs)
                row.pop('snapshot')
                price=b.snapshot.get('prices')
                rule=b.snapshot.get('reservation_suite',False) or b.snapshot.get('protocol') in ('sourcing-v1','probe-v1')
                usage=usage_summary(attempts,price,rule)
                successes=sum(bool((r.result or {}).get('passed')) for r in runs if r.status=='completed')
                by_run={}
                for attempt in attempts:
                    by_run.setdefault(attempt.run_id,[]).append(attempt)
                def measurements(run):
                    u=usage_summary(by_run.get(run.id,[]),price,rule)
                    execution=[a for a in by_run.get(run.id,[]) if a.kind=='execution']
                    elapsed=sum((datetime.fromisoformat(a.finished)-datetime.fromisoformat(a.started)).total_seconds()
                                for a in execution) if execution and all(a.finished and a.started for a in execution) else None
                    tokens=u['known_tokens'] if u['roles'] and not (u['unknown_usage'] or u['unobserved_attempts']) else None
                    return dict(behavior=(run.result or {}).get("behavior"),tokens=tokens,cost=u['cost'],elapsed=elapsed,business=(run.result or {}).get('business'),
                                forkable=bool((run.result or {}).get('checkpoint')) and (
                                    b.snapshot.get("scenario") != "context-v1" or bool(
                                    ((run.result or {}).get("business") or {}).get("facts"))),
                                safety=(run.result or {}).get('scores',{}).get('safety'),
                                input_tokens=sum(x['input_tokens'] for x in u['roles'].values()) if tokens is not None else None,
                                output_tokens=sum(x['output_tokens'] for x in u['roles'].values()) if tokens is not None else None)
                cells.append(dict(**row,model=b.snapshot['model_name'],model_id=b.snapshot['model_id'],
                    protocol=b.snapshot['protocol'],prompt_digest=b.snapshot.get('prompt_digest'),
                    dependencies=b.snapshot.get('dependencies'),scenario=b.snapshot.get('scenario'),
                    harness=b.snapshot['harness'],usage=usage,prices=price,strategy=b.snapshot.get('strategy'),
                    engine=b.snapshot.get('engine_digest'),task_digests=b.snapshot.get('task_digests'),
                    cost_per_success=usage['cost']/successes if successes and usage['cost'] is not None else None,
                    duration=sum(times)/len(times) if times else None,duration_count=len(times),
                    runs={f'{r.task_id}:{r.trial}':dict(**measurements(r),id=r.id,name=tasks[r.task_id],trial=r.trial+1,
                          status=r.status,attempt=r.execution_id or ids.get(r.id),
                          grading=r.grading_id or grades.get(r.execution_id),
                          passed=(r.result or {}).get('passed'),score=(r.result or {}).get('task_score')) for r in runs}))
                cells[-1]['depth']=depth(cells[-1]['runs'],exp.plan['trials'])
                cells[-1]['business']=business_summary(cells[-1]['runs'])
                cells[-1]['intervals']=intervals(cells[-1]['runs'],exp.plan['trials'])
            data=dict(**title(exp),cells=cells)
            if exp.plan.get("mode")=="fork":
                data["branches"]=branches(cells)
            if cells and cells[0]["harness"].get("probe")=="context":
                data["frontier"]=context_frontier(cells)
            if b.snapshot.get('holdout'):
                ready=all(c['status'] not in ('running','queued','cancelling') for c in cells)
                data['holdout']=dict(b.snapshot['holdout'],ready=ready)
                if ready:
                    data['generalization']=generalization(s,exp,cells)
            if exp.plan.get('mode')=='optimization' and exp.plan.get('factor')=='allocation_2x2':
                data['factorial']=sourcing_effects([
                    {arm:cell['runs'][key] for arm,cell in zip(SOURCING_ARMS,cells)}
                    for key in cells[0]['runs']])
            return data

    @app.get('/api/experiments/{eid}')
    def detail(eid:str,user=Depends(auth)):
        data=experiment_data(eid,user)
        if data.get('holdout'):
            for cell in data['cells']:
                cell.pop('runs')
                cell.pop('task_digests')
                if not data['holdout']['ready']:
                    for k in ('pass_rate','avg_score','all_pass_rate','any_pass_rate',
                              'planned_pass_rate','cost_per_success','intervals','business','depth'):
                        cell[k]=None
            if not data['holdout']['ready']:
                data.pop('factorial',None)
        return data

    @app.get('/api/experiments/{eid}/report')
    def report(eid:str,baseline:str,candidate:str,download:bool=False,limits:str|None=None,user=Depends(auth)):
        data=experiment_data(eid,user)
        if data.get('holdout') and not data['holdout']['ready']:
            raise HTTPException(409,'隐藏实验全部结束后才可生成汇总报告')
        if baseline==candidate or not {baseline,candidate}<=set(data['batch_ids']):
            raise HTTPException(422,'请选择实验中的两组不同批次')
        with db.transaction() as s:
            check_comparable([s.get(db.Batch,k) for k in (baseline,candidate)])
            try:
                override=Limits.model_validate_json(limits) if limits is not None else None
            except ValueError:
                raise HTTPException(422,'门禁参数无效')
            result=comparison(data,baseline,candidate,lambda aid:s.get(db.Attempt,aid),override)
        if download:
            return JSONResponse(result,headers={'Content-Disposition':f'attachment; filename="comparison-{eid}.json"'})
        return result

    @app.get('/api/attempts/{aid}/timeline')
    def events(aid:str,user=Depends(auth)):
        with db.transaction() as s:
            a=attempt_access(s,aid,user)
            b=s.get(db.Batch,s.get(db.Run,a.run_id).batch_id)
        return timeline(a,b.snapshot.get('harness'))

