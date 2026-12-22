"""Publish protocol-specific, content-addressed capability suites."""
from pathlib import Path
from tempfile import TemporaryDirectory

import yaml
from agent_eval.harness.context import ContextTrial, FAMILIES
from agent_eval.harness.context_manager import latest
from fastapi import HTTPException
from sqlalchemy import select, text

from .coding_cases import SUITES, materialize, historical_files
from .. import db
from ..catalog import snapshot_engine, snapshot_files, verify_bundle
from .plan import digest


def preview_context(family, seed, config, domain="purchase"):
    """Only public inputs from the first repetition, without grading or running an agent."""
    if domain not in SUITES["context"]["domains"]:
        raise HTTPException(422, "未知业务场景")
    rows = []
    for index in range(family-1, len(SUITES["context"]["cases"]), len(FAMILIES)):
        if SUITES["context"]["metadata"][index]["domain"] != domain:
            continue
        trial = ContextTrial(index, dict(policy="full", seed=seed, context=config))
        updates = []
        if config["evolution"]:
            for after in ([0, trial.target // 2] if trial.target > 1 else [0]):
                start = len(trial.history)
                trial.revise()
                updates.append(dict(after=after, records=trial.history[start:].strip()))
        rows.append(dict(id=index+1, domain=domain, level=trial.case["level"], order=trial.order, initial=latest(trial.source, trial.order),
                         position=round(100 * trial.offset / config["length"]), batches=trial.target,
                         history=trial.source, tools=trial.catalog, offers=trial.offers, updates=updates))
    return rows


def publish_probes(kind, user, audit, size=None, *, builtin=False):
    if kind not in SUITES:
        raise HTTPException(404)
    suite = SUITES[kind]
    if size is not None and ((kind not in ("coding","swe") and not suite.get("advanced"))
                             or size not in ((1,6,12,30,len(suite["cases"])) if kind=="context" else (1,3,len(suite["cases"])))):
        raise HTTPException(422, "题集规模无效")
    engine = snapshot_engine()
    ids = []
    with db.transaction() as s, TemporaryDirectory(dir=db.DATA) as temp:
        if s.get_bind().dialect.name == 'postgresql':
            s.execute(text("SELECT pg_advisory_xact_lock(hashtext(:key))"), {"key": "probe:"+kind})
        for i, name in enumerate(suite["cases"][:size], 1):
            key = f"probe-{kind}-{i}"
            task = dict(task_id=key, task_name=name, category=db.PROBE_CATEGORY,
                        tags=["probe-v1", kind], prompt={"text": suite["title"]+" · "+name})
            path = Path(temp)/"task.yaml"
            path.write_bytes(yaml.safe_dump(task).encode())
            files = {f"tasks/{key}/task.yaml": path}
            extra = {}
            if kind == "swe":
                public,tests,image=historical_files(i)
                files.update({f"tasks/{key}/{filename}":source for filename,source in public.items()})
                extra.update(_tests=tests,_swe_image=image)
            if kind == "coding":
                repo, tests = materialize(i, Path(temp))
                files[f"tasks/{key}/repository.json"] = repo
                extra["_tests"] = tests
            content, bundle = snapshot_files(files)
            verify_bundle(bundle)
            version = digest([content, engine] + list(extra.values()))
            row = s.scalar(select(db.Task).filter_by(task_key=key, digest=version))
            if not row:
                row = db.Task(task_key=key, digest=version, name=name, category=db.PROBE_CATEGORY,
                              definition=dict(task, _engine_digest=engine, _task_dir=key, _probe=kind, **extra),
                              bundle=str(bundle), missing=[])
                s.add(row)
                s.flush()
            ids.append(row.id)
        for old in s.scalars(select(db.TaskSet).filter_by(status=kind)):
            if old.task_ids == ids:
                return {"id": old.id}
        label = f" · {len(ids)} 题" if kind in ("coding","swe") or suite.get("advanced") else ""
        ts = db.TaskSet(name=suite["title"]+label+" · "+digest(ids)[:8], task_ids=ids, status=kind)
        s.add(ts)
        s.flush()
        audit(s, user, "prepare_builtin" if builtin else "publish_probe", ts.id)
        return {"id": ts.id}

