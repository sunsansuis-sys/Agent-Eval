"""Offline resource editor and model selection regression tests."""
from copy import deepcopy

from sqlalchemy import select

from eval_platform import db
from test_platform import setup


def test_catalog_labels_and_sets():
    from pathlib import Path
    import yaml
    from eval_platform.task_labels import classify
    from eval_platform.curated_sets import COLLECTIONS, purpose
    tasks = {}
    for file in (Path(__file__).resolve().parents[2]/'agent_eval/tasks').glob('*/task.yaml'):
        raw = yaml.safe_load(file.read_text(encoding='utf-8'))
        key = raw['task_id']
        labels = classify(key, raw['category'], raw)
        assert labels['scene'] != '其他业务' and labels['abilities'] != ['任务执行'], key
        assert labels['difficulty'] != '待分级', key
        tasks[key] = labels
    assert tasks['R303']['difficulty_source'] == '人工估级'
    assert tasks['M061_video_snooker_clearance_sequence']['difficulty'] == '专家'
    assert '多轮追问' in tasks['C01zh_mortgage_prepay']['abilities']
    seen = set()
    for group in COLLECTIONS:
        keys = [next(k for k in tasks if k.startswith(p)) for p in group.prefixes]
        assert not seen.intersection(keys) and len(keys)==len(set(keys))
        seen.update(keys)
        assert purpose(group.name, keys)['goal'] == group.goal
        assert not purpose(group.name, keys[:-1])


def test_task_labels_consistent(setup):
    c,ids,_ = setup
    with db.transaction() as s:
        t=s.get(db.Task,ids["task_id"])
        t.task_key="T111zh_expense_email_check"
        t.definition={"difficulty":"medium","tags":["multi_service"]}
    listed=c.get("/api/tasks").json()[0]
    member=c.get("/api/task-sets/"+ids["task_set_id"]).json()[0]
    assert listed==member
    assert listed["scene"]=="财务管理" and listed["difficulty"]=="中等"
    assert "账目核对" in listed["abilities"] and "跨系统查询" in listed["abilities"]


def test_versioned_sets(setup):
    c, ids, root = setup
    a = ids["task_id"]
    # The fixture's first version deliberately has no runnable bundle.
    with db.transaction() as s:
        t = db.Task(task_key="T2", digest="two", name="another", definition={"prompt":{"text":"hello"}},
                    missing=[], bundle=str(root/"bundle2"))
        s.add(t)
        s.flush()
        b = t.id
    original = ids["task_set_id"]
    changed = dict(name="edited",task_ids=[b,a])
    assert c.put("/api/task-sets/"+original,json=changed).status_code == 409
    draft = c.post("/api/task-sets",json=changed).json()["id"]
    url = "/api/task-sets/"+draft
    assert c.get(url).json()[0]["prompt"] == "hello"
    for bad in [dict(task_ids=[a,a]),dict(name=" "),dict(task_ids=[]),dict(task_ids=["missing"])]:
        assert c.put(url,json=dict(changed,**bad)).status_code == 422
    assert c.put(url,json=dict(name="revised",task_ids=[b])).is_success
    assert [t["id"] for t in c.get(url).json()] == [b]
    assert [t["id"] for t in c.get("/api/task-sets/"+original).json()] == [a]
    with db.transaction() as s:
        s.get(db.TaskSet,draft).status="sealed"
    assert c.get(url).status_code == 404
    assert c.put(url,json=changed).status_code == 404
    assert c.post(url+"/subset",json=changed).status_code == 404


def test_non_contiguous_context_subset(setup):
    c, ids, _ = setup
    source=c.post("/api/experiments/probes/context?size=6").json()["id"]
    path="/api/task-sets/"+source
    tasks=c.get(path).json()
    assert len(tasks)==6
    assert c.post(path+"/subset",json=dict(name="bad",task_ids=[ids["task_id"]])).status_code==422
    chosen=[tasks[5]["id"],tasks[2]["id"]]
    copy=c.post(path+"/subset",json=dict(name="two",task_ids=chosen)).json()["id"]
    byid={r["id"]:r for r in c.get("/api/task-sets").json()}
    assert byid[copy]["case_ids"]==[6,3] and byid[copy]["status"]=="context"
    assert byid[source]["case_ids"]==list(range(1,7))
    body=dict(name="subset",mode="optimization",factor="context",context_cases=[6,3],
              task_set_id=copy,model_ids=[ids["model_id"]],policies=["window","structured"],trials=1)
    assert c.post("/api/experiments/preview",json=body).json()["count"]==4
    assert c.post("/api/experiments/preview",json=dict(body,context_cases=[1])).status_code==422


def test_model_readiness_and_prompt_matrix(setup,monkeypatch):
    c, ids, _ = setup
    monkeypatch.delenv("OPENROUTER_API_KEY",raising=False)
    first=c.get("/api/model-configs").json()[0]
    cfg=deepcopy(first["config"])
    cfg["model"]["model_id"]="second"
    second=c.post("/api/model-configs",json=dict(name="second",config=cfg)).json()["id"]
    cfg["model"]["api_key"]="${OPENROUTER_API_KEY}"
    c.post("/api/model-configs",json=dict(name="unavailable",config=cfg)).raise_for_status()
    res=c.get("/api/model-configs")
    assert "local-test-secret" not in res.text
    byname={r["name"]:r for r in res.json()}
    assert "OPENROUTER_API_KEY" in byname["unavailable"]["issue"]
    assert not byname["second"]["issue"] and not byname["second"]["rule_issue"]
    ts=c.post("/api/experiments/sourcing").json()["id"]
    assert next(s for s in c.get("/api/task-sets").json() if s["id"]==ts)["rule_only"]
    plan=dict(mode="optimization",name="preview",task_set_id=ts,factor="prompt",trials=1,
              cross_models=True,model_ids=[ids["model_id"],second])
    preview=c.post("/api/experiments/preview",json=plan)
    assert preview.is_success,preview.text
    assert preview.json()["count"]==24 and len(preview.json()["cells"])==4
    assert c.post("/api/experiments/preview",json=dict(plan,cross_models=False)).status_code==422
    with db.transaction() as s:
        assert s.scalar(select(db.Run)) is None
