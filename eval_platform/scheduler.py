from __future__ import annotations
import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
import psutil
from sqlalchemy import select,func,text
from . import db
from .security import load_env,redact
from .worker import write_json

def terminate(pid,started):
    if not pid:return
    try:
        p=psutil.Process(pid)
        if started and abs(p.create_time()-float(started))>0.01:return
        descendants=p.children(recursive=True)
        # Stop children first; stale processes are never identified by PID alone.
        for child in descendants:
            try:child.terminate()
            except psutil.NoSuchProcess:pass
        p.terminate()
        _,alive=psutil.wait_procs(descendants+[p],timeout=5)
        for child in alive:
            try:child.kill()
            except psutil.NoSuchProcess:pass
        _,alive=psutil.wait_procs(alive,timeout=5)
        if alive:raise RuntimeError('无法确认进程树已经退出')
    except psutil.NoSuchProcess:pass

def cleanup(a):
    terminate(a.pid,a.process_started)
    children_file=Path(a.folder)/'children.json'
    if children_file.exists():
        for child in json.loads(children_file.read_text(encoding='utf-8')):
            terminate(child['pid'],child['started'])
    spec=json.loads((Path(a.folder)/'spec.json').read_text(encoding='utf-8')) if (Path(a.folder)/'spec.json').exists() else {}
    if (spec.get('sandbox') and a.kind=='execution') or spec.get('scenario') in ('coding-v1','swe-v1'):
        import docker
        client=docker.from_env()
        try:
            for c in client.containers.list(all=True,filters={'label':f'ui_run_id={a.id}'}):c.remove(force=True)
        finally:client.close()

class Scheduler:
    def __init__(self):self.active={};self.guards={};self.stop=False;self.lock_file=None;self.connection=None

    def lock(self):
        if db._engine.dialect.name=='postgresql':
            self.connection=db._engine.connect()
            if not self.connection.scalar(text('SELECT pg_try_advisory_lock(19204871)')):raise RuntimeError('调度器已运行')
        else:
            self.lock_file=open(db.DATA/'scheduler.lock','a+b');self.lock_file.seek(0);self.lock_file.write(b'0');self.lock_file.flush();self.lock_file.seek(0)
            if os.name=='nt':
                import msvcrt
                msvcrt.locking(self.lock_file.fileno(),msvcrt.LK_NBLCK,1)
            else:
                import fcntl
                fcntl.flock(self.lock_file,fcntl.LOCK_EX|fcntl.LOCK_NB)

    def recover(self):
        with db.transaction() as s:ids=list(s.scalars(select(db.Slot.id).where(db.Slot.state=='busy')))
        for sid in ids:
            with db.transaction() as s:
                slot=s.get(db.Slot,sid);a=s.get(db.Attempt,slot.attempt_id)
            if not a:continue
            self.finish(sid,a.id,a.token,forced='调度器恢复：旧执行已中断',cancelled=False)

    def claim(self):
        with db.transaction() as s:
            slot=s.scalar(select(db.Slot).where(db.Slot.state=='free').order_by(db.Slot.id).with_for_update(skip_locked=True))
            if slot is None:return None
            # Oldest least-recently serviced batch, approximated by active counts and creation.
            batches=list(s.scalars(select(db.Batch).where(db.Batch.cancel==0).order_by(db.Batch.created)))
            active_counts={b.id:s.scalar(select(func.count()).select_from(db.Run).where(db.Run.batch_id==b.id,db.Run.status.in_(['executing','grading']))) for b in batches}
            batches.sort(key=lambda b:(active_counts[b.id],b.created))
            for batch in batches:
                if active_counts[batch.id]>=batch.snapshot['concurrency']:continue
                run=s.scalar(select(db.Run).where(db.Run.batch_id==batch.id,db.Run.status.in_(['waiting_grading','queued'])).order_by(db.Run.status.desc(),db.Run.trial).with_for_update(skip_locked=True))
                if run is None:continue
                task=s.get(db.Task,run.task_id);kind='grading' if run.status=='waiting_grading' else 'execution'
                num=s.scalar(select(func.count()).select_from(db.Attempt).where(db.Attempt.run_id==run.id,db.Attempt.kind==kind))+1
                aid=db.uid();folder=db.DATA/'artifacts'/batch.id/run.id/aid
                folder.mkdir(parents=True,exist_ok=True)
                a=db.Attempt(id=aid,run_id=run.id,kind=kind,source_id=run.execution_id if kind=='grading' else None,number=num,folder=str(folder))
                s.add(a);s.flush();slot.state='busy';slot.attempt_id=a.id;slot.token=a.token
                if batch.snapshot.get('protocol')=='external-v1':
                    spec=dict(batch.snapshot,id=aid,kind=kind,run_id=run.id,
                              prompt=task.definition['prompt']['text'],port_offset=0)
                    spec['rubric']=spec.pop('rubrics')[task.id]
                else:
                    spec=dict(batch.snapshot,id=aid,kind=kind,task_bundle=task.bundle,task_dir=task.definition['_task_dir'],
                              engine_bundle=str(db.DATA/'bundles'/task.definition['_engine_digest']),port_offset=20000+slot.id*50)
                if spec.get("scenario") in ("journey-v1","context-v1") and not spec.get("fork"):
                    increment = 0 if spec.get("fixed_context") else run.trial
                    spec["harness"]=dict(spec["harness"],seed=spec["scenario_seed"]+increment)
                if kind=='execution' and spec.get('fork'):
                    origin=s.get(db.Attempt,spec['fork']['attempt'])
                    spec['fork_source']=origin.folder
                if kind=='grading':
                    if spec.get('scenario') in ('coding-v1','swe-v1'):
                        spec['coding_key']=spec['coding_tests'][task.id]
                        spec['coding_dir']=str(db.DATA/'coding-private')
                    source=s.get(db.Attempt,run.execution_id);spec['source_folder']=source.folder
                    original=json.loads((Path(source.folder)/'spec.json').read_text(encoding='utf-8'))
                    spec['port_offset']=original['port_offset']
                write_json(folder/'spec.json',spec)
                run.status='grading' if kind=='grading' else 'executing'
                return slot.id,a.id,a.token,str(folder),batch.snapshot['timeout']
        return None

    def spawn(self,job):
        sid,aid,token,folder,timeout=job
        env=dict(os.environ,PYTHONUTF8='1',PYTHONIOENCODING='utf-8',PYTHONUNBUFFERED='1')
        env['PYTHONPATH']=str(db.ROOT)+os.pathsep+env.get('PYTHONPATH','')
        try:
            proc=subprocess.Popen([sys.executable,'-m','eval_platform.worker',folder],cwd=db.ROOT,env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,
                                  creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
            started=str(psutil.Process(proc.pid).create_time())
            with db.transaction() as s:
                a=s.get(db.Attempt,aid);a.pid=proc.pid;a.process_started=started
            from .process_guard import ProcessGuard
            self.guards[aid]=ProcessGuard(proc.pid)
            (Path(folder)/'start.signal').touch()
            def drain():
                with open(Path(folder)/'output.log','w',encoding='utf-8') as f:
                    for line in iter(proc.stdout.readline,b''):
                        f.write(redact(line.decode('utf-8',errors='replace')));f.flush()
            t=threading.Thread(target=drain,daemon=True);t.start()
            self.active[sid]=(proc,aid,token,time.monotonic(),timeout,t)
        except Exception as exc:self.finish(sid,aid,token,forced=redact(str(exc)))

    def finish(self,sid,aid,token,forced=None,cancelled=False):
        with db.transaction() as s:
            slot=s.get(db.Slot,sid)
            if slot.token!=token or slot.attempt_id!=aid:return
            a=s.get(db.Attempt,aid)
        clean_error=None
        try:cleanup(a)
        except Exception as exc:clean_error=redact(str(exc))
        guard=self.guards.pop(aid,None)
        if guard:guard.close()
        result_path=Path(a.folder)/'result.json'
        try:result=json.loads(result_path.read_text(encoding='utf-8')) if result_path.exists() else {'ok':False,'error':'工作进程退出但没有结果'}
        except Exception:result={'ok':False,'error':'结果文件损坏'}
        with db.transaction() as s:
            slot=s.scalar(select(db.Slot).where(db.Slot.id==sid).with_for_update())
            if slot.token!=token or slot.attempt_id!=aid:return
            a=s.get(db.Attempt,aid);run=s.scalar(select(db.Run).where(db.Run.id==a.run_id).with_for_update());batch=s.get(db.Batch,run.batch_id)
            a.finished=db.now();a.error=forced or result.get('error')
            if cancelled or batch.cancel:a.status='cancelled';run.status='cancelled'
            elif clean_error or forced or not result.get('ok'):
                a.status='error';a.error=clean_error or a.error
                run.status='grading_error' if a.kind=='grading' else 'execution_error'
            elif a.kind=='execution':
                a.status='succeeded';run.execution_id=a.id;run.status='waiting_grading'
            else:
                a.status='succeeded';run.grading_id=a.id;run.result=result
                run.status='waiting_review' if result.get('needs_review') else 'completed'
            slot.state='quarantined' if clean_error else 'free';slot.error=clean_error
            if not clean_error:slot.attempt_id=None;slot.token=None

    def tick(self):
        if self.connection is not None:self.connection.execute(text('SELECT 1'))
        for sid,(proc,aid,token,t0,timeout,thread) in list(self.active.items()):
            with db.transaction() as s:
                a=s.get(db.Attempt,aid);a.heartbeat=db.now();run=s.get(db.Run,a.run_id);cancel=s.get(db.Batch,run.batch_id).cancel
                folder=Path(a.folder)
            try:
                children=[{'pid':p.pid,'started':str(p.create_time())} for p in psutil.Process(proc.pid).children(recursive=True)]
                old=json.loads((folder/'children.json').read_text(encoding='utf-8')) if (folder/'children.json').exists() else []
                merged={(p['pid'],p['started']):p for p in old+children}
                write_json(folder/'children.json',list(merged.values()))
            except psutil.NoSuchProcess:pass
            expired=time.monotonic()-t0>timeout+(120 if a.kind=='grading' else 0) and proc.poll() is None
            if cancel or expired or proc.poll() is not None:
                self.finish(sid,aid,token,forced='执行期限耗尽' if expired else None,cancelled=bool(cancel))
                thread.join(timeout=2);self.active.pop(sid)
        while not self.stop:
            job=self.claim()
            if job is None:break
            self.spawn(job)

    def run(self):
        self.lock();self.recover()
        try:
            while not self.stop:self.tick();time.sleep(1)
        finally:
            try:
                for sid,(_,aid,token,_,_,_) in list(self.active.items()):
                    try:self.finish(sid,aid,token,forced='调度器停止')
                    except Exception as exc:print('Cleanup deferred to recovery:',redact(str(exc)),flush=True)
            finally:
                for guard in self.guards.values():guard.close()
                if self.connection:
                    try:self.connection.execute(text('SELECT pg_advisory_unlock(19204871)'))
                    finally:self.connection.close()
                if self.lock_file:self.lock_file.close()

def main():
    load_env();db.initialize();scheduler=Scheduler()
    signal.signal(signal.SIGINT,lambda *_:setattr(scheduler,'stop',True))
    signal.signal(signal.SIGTERM,lambda *_:setattr(scheduler,'stop',True))
    scheduler.run()

if __name__=='__main__':main()
