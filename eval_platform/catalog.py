"""Content-addressed snapshots. Never execute code while synchronizing tasks."""
import hashlib
import json
import os
import re
import shutil
from pathlib import Path
import yaml
from sqlalchemy import select
from . import db
from .security import contained

PROJECT = db.ROOT / 'agent_eval'

def file_hash(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for b in iter(lambda: f.read(1024 * 1024), b''): h.update(b)
    return h.hexdigest()

def snapshot_files(files):
    manifest = {rel: file_hash(path) for rel, path in sorted(files.items())}
    digest = hashlib.sha256(json.dumps(manifest, sort_keys=True).encode()).hexdigest()
    dest = db.DATA / 'bundles' / digest
    if not dest.exists():
        stage = db.DATA / 'bundles' / (digest + '.' + db.uid())
        for rel, source in files.items():
            target = contained(stage, rel)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
        (stage / 'manifest.json').write_text(json.dumps(manifest), encoding='utf-8')
        try: stage.rename(dest)
        except FileExistsError: shutil.rmtree(stage)
    return digest, dest

def verify_bundle(folder):
    folder = Path(folder)
    manifest = json.loads((folder / 'manifest.json').read_text(encoding='utf-8'))
    for rel, expected in manifest.items():
        p = contained(folder, rel)
        if not p.is_file() or file_hash(p) != expected: raise ValueError(f'Version integrity failure: {rel}')

def snapshot_engine(*, custom=False):
    # Snapshot engine + services once per content version, not once per task.
    engine_files = {}
    if custom:
        engine_files['src/agent_eval/harness/custom_trial.py'] = Path(__file__).with_name('custom_trial.py')
    for prefix in ('src', 'mock_services', 'prompts'):
        for p in (PROJECT / prefix).rglob('*'):
            if p.is_file() and '__pycache__' not in p.parts and p.suffix not in ('.pyc',):
                engine_files[p.relative_to(PROJECT).as_posix()] = p
    for p in (PROJECT / 'Dockerfile.agent', PROJECT / 'requirements.txt'):
        if p.exists(): engine_files[p.name] = p
    # English tasks inherit peer graders; their source is part of the engine version.
    for p in (PROJECT / 'tasks').glob('*/grader.py'):
        engine_files[p.relative_to(PROJECT).as_posix()] = p
    return snapshot_files(engine_files)[0]


def sync_tasks(only=None, selected=None):
    engine_digest = snapshot_engine()
    count = 0
    for task_yaml in sorted((PROJECT / 'tasks').glob('*/task.yaml')):
        if only is not None and task_yaml.parent.name not in only: continue
        raw = yaml.safe_load(task_yaml.read_text(encoding='utf-8'))
        files = {}; missing = []
        task_root = task_yaml.parent
        for p in task_root.rglob('*'):
            if p.is_file() and '__pycache__' not in p.parts:
                files[p.relative_to(PROJECT).as_posix()] = p
        refs = (raw.get('sandbox_files', []) + raw.get('sandbox_grader_files', []) + raw.get('local_grader_files', [])
                + raw.get('prompt',{}).get('attachments',[]) + raw.get('environment',{}).get('fixtures',[]))
        # External fixture references are copied into the same project-relative layout.
        for svc in raw.get('services', []):
            refs += [v for k, v in svc.get('env', {}).items() if isinstance(v, str) and ('FIXTURE' in k or 'PAYLOAD' in k)]
        for ref in refs:
            options = [task_root / ref, PROJECT / ref]
            p = next((p.resolve() for p in options if p.exists()), None)
            if p is None: missing.append(ref); continue
            if not p.is_relative_to(PROJECT.resolve()): missing.append(ref); continue
            for f in (p.rglob('*') if p.is_dir() else [p]):
                if f.is_file() and '__pycache__' not in f.parts: files[f.relative_to(PROJECT).as_posix()] = f
        digest, folder = snapshot_files(files)
        definition = dict(raw, _engine_digest=engine_digest, _task_dir=task_root.name)
        version_digest = hashlib.sha256((digest + engine_digest).encode()).hexdigest()
        with db.transaction() as s:
            old = s.scalar(select(db.Task).where(db.Task.task_key == raw['task_id'], db.Task.digest == version_digest))
            if old:
                if selected is not None: selected[raw['task_id']]=old.id
                continue
            s.add(db.Task(task_key=raw['task_id'], digest=version_digest, name=raw['task_name'],
                          category=raw.get('category', ''), definition=definition, missing=missing, bundle=str(folder)))
            if selected is not None:
                s.flush()
                selected[raw['task_id']]=s.scalar(select(db.Task.id).where(db.Task.task_key==raw['task_id'],db.Task.digest==version_digest))
            count += 1
    return count

def import_configs():
    count = 0
    for p in PROJECT.glob('config_*.yaml'):
        raw = yaml.safe_load(p.read_text(encoding='utf-8'))
        if any(isinstance(v, str) and v and not re.fullmatch(r'\$\{[A-Za-z_][A-Za-z0-9_]*\}', v)
               for block in ('model','judge','user_agent_model') for k,v in raw.get(block,{}).items() if k == 'api_key'):
            continue
        with db.transaction() as s:
            if not any(m.config == raw for m in s.scalars(select(db.Model))):
                s.add(db.Model(name=p.stem, config=raw)); count += 1
    return count
