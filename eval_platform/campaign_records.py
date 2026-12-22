"""Read-only projections of the two local, non-holdout model campaigns."""
from contextlib import closing
import json
import sqlite3

from . import db


SOURCES = {
    "n10": {
        "transfer-01-x_context": "上下文保留策略",
        "transfer-01-x_purchase": "采购下单策略",
        "transfer-01-x_coding": "开源项目修复",
    },
    "n11": {
        "context84-v1-survey": "上下文工程 · 8 种策略首测",
        "context84-v1-repeat43": "上下文工程 · 第一次复测",
        "context84-v1-repeat44": "上下文工程 · 第二次复测",
    },
}


def read_campaign(folder, titles, selected=None):
    path = folder / "runs.sqlite"
    if not path.is_file():
        return []
    paused = (folder / "STOP").exists()
    records = []
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=1)) as conn:
        conn.execute("BEGIN")
        for eid, key, created, ids, factor in conn.execute(
            "SELECT id, name, created, batch_ids, json_extract(plan,'$.factor') FROM harness_experiments"
        ):
            if key not in titles:
                continue
            cells = []
            for bid in json.loads(ids):
                if selected and selected != bid:
                    continue
                stamp, model, policy = conn.execute(
                    """SELECT created, json_extract(snapshot,'$.model_name'),
                              json_extract(snapshot,'$.harness.label')
                       FROM evaluation_batches WHERE id=? AND NOT coalesce(json_extract(snapshot,'$.holdout'),0)""",
                    (bid,),
                ).fetchone()
                rows = conn.execute(
                    """SELECT t.name, t.task_key, r.status, json_type(r.result,'$.passed'),
                              json_extract(r.result,'$.task_score'), json_extract(r.result,'$.business.failures')
                       FROM evaluation_runs r JOIN task_versions t ON t.id=r.task_id
                       WHERE r.batch_id=? ORDER BY length(t.task_key), t.task_key, r.trial""", (bid,)
                ).fetchall()
                scored = [r for r in rows if r[2] == 'completed' and r[3] in ('true', 'false')]
                passed = sum(r[3] == 'true' for r in scored)
                errors = sum(r[2] in ('execution_error', 'grading_error') for r in rows)
                status = ('completed' if rows and len(scored) == len(rows) else
                          'paused' if paused else 'running' if any(r[2] != 'queued' for r in rows) else 'queued')
                cell = dict(id=bid, name=titles[key] + " · " + policy.removeprefix("Native · "),
                            snapshot=dict(model_name=model), policy=policy, campaign=folder.name,
                            created=stamp, status=status, total=len(rows), valid=len(scored), passed=passed,
                            errors=errors, pass_rate=passed/len(scored) if scored else None)
                if selected:
                    cell["tasks"] = [
                        dict(name=name or task, key=task, status=state,
                             passed=(flag == 'true') if state == 'completed' and flag in ('true','false') else None,
                             score=score if state == 'completed' else None,
                             failures=json.loads(failures or "[]") if state == 'completed' else [])
                        for name,task,state,flag,score,failures in rows
                    ]
                cells.append(cell)
            if cells:
                records.append(dict(id=eid, name=titles[key], created=created, factor=factor,
                                    campaign=folder.name, cells=cells))
    return records


def records(selected=None):
    result, unavailable = [], []
    for source, titles in SOURCES.items():
        try:
            result.extend(read_campaign(db.ROOT / ".local-tmp" / source, titles, selected))
        except (sqlite3.Error, ValueError, TypeError, OSError):
            unavailable.append(source)
    return dict(experiments=sorted(result, key=lambda r:r["created"], reverse=True), unavailable=unavailable)
