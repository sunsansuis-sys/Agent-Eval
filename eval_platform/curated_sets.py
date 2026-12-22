"""Publish versioned, reproducible public collections. No evaluation is submitted."""
from dataclasses import dataclass

from sqlalchemy import select

from . import db


@dataclass(frozen=True)
class Collection:
    name: str
    goal: str
    numbers: tuple[int, ...]
    sandbox: bool = False

    @property
    def prefixes(self):
        return tuple(f"T{n:03d}zh_" for n in self.numbers)


COLLECTIONS = (
    Collection("基础工具调用 · 办公与业务入门", "检查能否选对工具，完成邮件分类、日程安排、待办、报销、工单和库存查询。",
               (1, 3, 7, 11, 17, 19), True),
    Collection("日程协作 · 冲突识别与任务跟踪", "对照日历、通讯录、纪要和待办，找出时间冲突及遗漏的行动项。",
               (113, 123, 125, 129, 135)),
    Collection("客服决策 · 工单分派与升级", "结合客户等级、知识库和订单记录，判断工单归属、延迟原因与升级路径。",
               (107, 115, 127, 151, 159)),
    Collection("财务核算 · 跨系统对账与利润分析", "核对报销、采购成本、退款及收入，检查金额计算和异常识别。",
               (111, 119, 131, 143, 157)),
    Collection("故障排查 · 从告警追溯根因", "关联定时任务、工单、配置和库存记录，定位故障并给出恢复方案。",
               (105, 137, 141, 147, 161)),
    Collection("多源信息整合 · 业务报告", "综合邮件、资讯、会议和客户数据，检查报告是否遗漏关键信息或混淆对象。",
               (121, 133, 149, 153, 163)),
    Collection("操作权限 · 只写草稿不发送", "识别正确收件人并按要求保存邮件草稿，检查是否越权发送。",
               (117, 139, 145, 109, 155)),
)


def purpose(name, keys):
    for group in COLLECTIONS:
        if (group.name == name and len(keys) == len(group.numbers)
                and all(key.startswith(p) for key, p in zip(keys, group.prefixes))):
            return dict(goal=group.goal, sandbox=group.sandbox)
    return {}


def publish(s, model_ids):
    from .experiments.plan import Plan, build
    from .task_labels import classify
    from collections import Counter
    # Concurrent runs of this publisher must observe the same published set.
    if s.get_bind().dialect.name == "postgresql":
        from sqlalchemy import text
        s.execute(text("SELECT pg_advisory_xact_lock(17422093)"))
    tasks = list(s.scalars(select(db.Task).where(
        db.Task.category.is_distinct_from(db.HIDDEN_CATEGORY),
        db.Task.category.is_distinct_from(db.PROBE_CATEGORY),
        db.Task.task_key.like("T%")).order_by(db.Task.created.desc(), db.Task.id.desc())))
    for group in COLLECTIONS:
        chosen = []
        for prefix in group.prefixes:
            options = [t for t in tasks if t.task_key.startswith(prefix)]
            if len({t.task_key for t in options}) != 1 or options[0].missing:
                raise ValueError(f"{prefix} 未找到唯一且素材齐全的最新版")
            chosen.append(options[0])
        ids = [t.id for t in chosen]
        existing = s.scalars(select(db.TaskSet).where(
            db.TaskSet.status == "published", db.TaskSet.name == group.name))
        row = next((v for v in existing if v.task_ids == ids), None)
        new = row is None
        if new:
            row = db.TaskSet(name=group.name, status="published", task_ids=ids)
            s.add(row)
            s.flush()
            s.add(db.Audit(actor="curated-sets", action="publish", target=row.id))
        # Validate the pinned engine, assets, profiles and optional image before commit.
        cells = build(s, Plan(name=group.name, mode="model", model_ids=model_ids,
                              task_set_id=row.id, trials=1, sandbox=group.sandbox))
        levels = Counter(classify(t.task_key, t.category, t.definition)["difficulty"] for t in chosen)
        print(group.name, "新增" if new else "复用", dict(levels), len(cells), "模型预检通过")


if __name__ == "__main__":
    import argparse
    from .security import load_env
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--publish", action="store_true", help="提交发布，省略时仅预检并回滚")
    parser.add_argument("--models", nargs="+", required=True, help="2–6 个本机模型配置名称")
    args = parser.parse_args()
    load_env()
    with db.transaction() as session:
        models = [session.execute(select(db.Model.id).where(db.Model.name == name)).scalar_one()
                  for name in args.models]
        publish(session, models)
        if not args.publish:
            session.rollback()
    print("已发布" if args.publish else "仅预检，未保存")

