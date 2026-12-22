"""Business rules and stable metadata for the public context suite."""
LEVELS = ("简单", "中等", "困难")
DOMAINS = {
    "purchase": dict(name="采购下单", option="供应商", action="supplier"),
    "meeting": dict(name="会议室预订", option="会议室", action="room", prefix="M",
                    fields=dict(budget="费用上限（元）", qty="参会人数", deadline="最晚开始时刻（小时）",
                                blocked="停用会议室", reference="预约码"),
                    attributes=dict(cost="费用（元）", seats="座位数", start="可开始时刻（小时）"),
                    goal="在可用会议室中选择空座最少的，同座位数选费用最低的。"),
    "support": dict(name="客服派单", option="客服组", action="team", prefix="T",
                    fields=dict(budget="可用工时", qty="工单数量", deadline="响应时限（分钟）",
                                blocked="停班组", reference="工单批号"),
                    attributes=dict(hours="预计工时", capacity="可接单量", response="响应时间（分钟）"),
                    goal="选择响应最快的在岗客服组，响应时间相同选预计工时最少的。"),
    "cloud": dict(name="云资源调度", option="计算节点", action="node", prefix="G",
                  fields=dict(budget="每小时费用上限（元）", qty="所需显存（GB）", deadline="启动时限（分钟）",
                              blocked="维护节点", reference="作业编号"),
                  attributes=dict(rate="每小时费用（元）", memory="显存（GB）", startup="启动时间（分钟）", throughput="吞吐量"),
                  goal="选择吞吐量最高的可用节点，吞吐量相同选每小时费用最低的。"),
}


def catalog(families):
    # Preserve the original 30 task IDs and their reproducible input distributions.
    rows = []
    for domain, spec in DOMAINS.items():
        for variant in range(5 if domain == "purchase" else len(LEVELS)):
            for family, label in families.items():
                if domain == "purchase":
                    level = 2 if family == "long" else int(family in ("conflict", "tools", "compression"))
                    title = f"{label} · {variant+1:02}"
                    reason = ("单次登记，核对五项要求", "存在重复记录、旧版本或相似工具", "连续登记并逐批核对要求")[level]
                else:
                    level = variant
                    title = f"{spec['name']} · {label} · {LEVELS[level]}"
                    reason = ("4 个候选，排除不合规项", "6 个候选，需比较多个可行方案",
                              "8 个候选，最优指标并列，需再次比较成本")[level]
                rows.append(dict(domain=domain, family=family, title=title, level=LEVELS[level], reason=reason))
    return rows


def rule(spec):
    cost, capacity, delay, *_ = spec["attributes"]
    return (f"排除 blocked，要求 {cost} ≤ budget、{capacity} ≥ qty、{delay} ≤ deadline。"
            + spec["goal"])


def choose(spec, offers, values):
    cost, capacity, delay, *_ = spec["attributes"]
    feasible = [k for k, v in offers.items() if k != values["blocked"]
                and v[cost] <= int(values["budget"]) and v[capacity] >= int(values["qty"])
                and v[delay] <= int(values["deadline"])]
    def rank(key):
        v = offers[key]
        metric = -v["throughput"] if "throughput" in v else v["seats"] if "seats" in v else v["response"]
        return metric, v[cost]
    return min(feasible, key=rank, default=None)


def generate(rng, domain, level, number):
    spec = DOMAINS[domain]
    budget, qty, deadline = {
        "meeting": (rng.randrange(180, 500), rng.randrange(6, 32), rng.randrange(11, 18)),
        "support": (rng.randrange(40, 90), rng.randrange(30, 100), rng.randrange(12, 45)),
        "cloud": (rng.randrange(50, 120), rng.choice([16, 24, 32, 48]), rng.randrange(6, 20)),
    }[domain]
    # Two optional revisions may lower the budget by 20 and raise demand by 2.
    # Each invalid candidate fails one condition. Hard cases need the secondary key.
    a, b, c, d = rng.sample(range(21, 36), 4)
    speed = rng.randrange(95, 145)
    candidates = [(budget-38, qty+2, deadline-3, speed+40), (budget-a, qty+3, deadline-1, speed),
                  (budget-30, qty-1, deadline-3, speed+50), (budget-32, qty+2, deadline+1, speed+60)]
    if level >= 1:
        candidates.extend([(budget+1, qty+2, deadline-3, speed+60), (budget-b, qty+6, deadline-2, speed+10)])
    if level == 2:
        candidates.extend([(budget-c, qty+3, deadline-2, speed-5), (budget-d, qty+8, deadline, speed+10)])
    ids = rng.sample(list("ABCDEFGH"[:len(candidates)]), len(candidates))
    offers = {k: dict(zip(spec["attributes"], values)) for k, values in zip(ids, candidates)}
    fields = dict(budget=str(budget), qty=str(qty), deadline=str(deadline), blocked=ids[0],
                  reference=f"{spec['prefix']}{rng.randrange(100000, 999999)}")
    return spec["prefix"] + number, fields, choose(spec, offers, fields), dict(sorted(offers.items()))
