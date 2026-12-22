"""Disposable UI preview database; not a production bootstrap."""
import os
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from eval_platform import db
from eval_platform.security import password_hash
from sqlalchemy import select
from eval_platform.catalog import snapshot_files
import yaml

db.DATA=db.ROOT/'.local-tmp'/'platform-preview'
db.DATA.mkdir(parents=True,exist_ok=True)
db.configure('sqlite:///'+str(db.DATA/'preview.sqlite'));db.initialize()
with db.transaction() as s:
    if not s.scalar(select(db.User).where(db.User.name=='preview')):
        s.add(db.User(name='preview',password=password_hash('preview-local-only-123'),role='admin'))
    if not s.scalar(select(db.Task).where(db.Task.task_key=='PREVIEW_TEMPLATE')):
        task_dir=db.ROOT/'agent_eval/tasks/T001zh_email_triage'
        raw=yaml.safe_load((task_dir/'task.yaml').read_text(encoding='utf-8'))
        digest,bundle=snapshot_files({f'tasks/T001zh_email_triage/{name}':task_dir/name for name in ('task.yaml','grader.py')})
        engine_digest,_=snapshot_files({'preview-only.txt':task_dir/'task.yaml'})
        s.add(db.Task(task_key='PREVIEW_TEMPLATE',name='邮件分类 · 页面测试模板',digest=digest,category='communication',
                      definition={**raw,'_task_dir':'T001zh_email_triage','_engine_digest':engine_digest},missing=[],bundle=str(bundle)))
import uvicorn
uvicorn.run('eval_platform.api:app',host='127.0.0.1',port=18766)
