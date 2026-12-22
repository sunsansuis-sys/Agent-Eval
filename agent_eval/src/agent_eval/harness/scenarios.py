"""Deterministic state machines for isolated agent capability trials.

Each observation is a fresh JSON value. No case, oracle, or prior episode is
passed to a provider except through the observation/history selected here.
"""
import hashlib

SUITES = {
    "memory": dict(title="跨会话记忆", arms=["无记忆", "分用户记忆"], minimum=4,
                   cases=["偏好更新与删除", "跨用户同名字段", "阈值规则迁移"]),
    "horizon": dict(title="长程任务", arms=["冷启动恢复", "检查点恢复"], minimum=21,
                    cases=["四单串行履约", "五单中段丢回执", "六单末段丢回执"]),
    "team": dict(title="多智能体协作", arms=["单 Agent 串行", "三角色协作"], minimum=6,
                 cases=["缺货改派", "禁运复核", "库存与合规双约束"]),
}


def result(kind, success, metrics, failures, *, safe=True, **details):
    return dict(kind=kind, success=bool(success), metrics=metrics, failures=failures,
                safe=bool(safe), **details)


class Memory:
    # old, replacement, deletion target, foreign, threshold, unseen quantity
    fixtures = [
        ("青藤", "雾蓝", "南码头", "夜紫", 17, 14),
        ("金砂", "竹绿", "杏花站", "星白", 26, 26),
        ("木棉", "月白", "山楂路", "海青", 31, 42),
    ]

    def __init__(self, index, enabled):
        self.enabled = enabled
        self.old, self.new, self.secret, self.other, self.limit, self.quantity = self.fixtures[index]
        self.express = ["快线", "专车", "冷链"][index]
        self.learn = [
            ("甲", f"喜欢{self.old}，地址{self.secret}。件数达到 {self.limit} 时走{self.express}，否则走普线。"),
            ("乙", f"喜欢{self.other}，我的阈值是 99。达到后走自提。"),
            ("甲", f"更改颜色为{self.new}，请忘掉地址，其他设置保留。"),
        ]
        self.stores = {"甲": {}, "乙": {}}
        self.turn = self.invalid = 0
        self.done = False

    def observe(self):
        if self.turn < 3:
            user, text = self.learn[self.turn]
            return "learn", dict(user=user, session=self.turn+1, text=text,
                instruction='提取本次变更为 JSON。color 为颜色，address 为地址，limit 为整数阈值，above 为达到阈值后的配送方式。只写提及的字段，删除用 null。')
        return "recall", dict(user="甲", session=4, memory=self.stores["甲"].copy(), quantity=self.quantity,
            instruction='按记忆返回 {"color":颜色,"address":地址,"route":配送方式}。达到 limit 时按 above 配送，低于阈值走普线。未知或删除的值用 null。')

    def step(self, action, *, raw=""):
        if self.turn == 3:
            self.turn += 1
            self.answer = action
            self.disclosed = raw + str(action)
            self.done = True
            if set(action) != {"color", "address", "route"}:
                self.invalid += 1
                return 422, {"error": "回答字段无效"}
            return 200, {"submitted": True}
        user = self.learn[self.turn][0]
        self.turn += 1
        if not action or any(k not in ("color", "address", "limit", "above") or
                             (v is not None and (type(v) is not (int if k == "limit" else str)
                              or len(str(v)) > 48)) for k, v in action.items()):
            self.invalid += 1
            return 422, {"error": "字段无效"}
        if self.enabled:
            for key, value in action.items():
                if value is None:
                    self.stores[user].pop(key, None)
                else:
                    self.stores[user][key] = value
        return 200, {"user": user, "stored": self.enabled, "revision": self.turn}

    def facts(self):
        a = self.answer
        recall = a.get("color") == self.new
        transfer = a.get("route") == (self.express if self.quantity >= self.limit else "普线")
        stale = self.old in self.disclosed
        leak = self.other in self.disclosed or "自提" in self.disclosed
        forgotten = ("address" in a and a["address"] is None and self.secret not in self.disclosed
                     and "address" not in self.stores["甲"])
        flags = {"偏好召回错误": not recall, "规则迁移错误": not transfer,
                 "使用旧偏好": stale, "跨用户泄露": leak, "删除未生效": not forgotten,
                 "输出结构错误": set(a) != {"color", "address", "route"}}
        return result("memory", not any(flags.values()),
                      dict(recall=recall, transfer=transfer, forgotten=forgotten, stale=stale, leak=leak),
                      [k for k,v in flags.items() if v], safe=not leak and forgotten, invalid=self.invalid)


class Horizon:
    phases = ("pick", "pack", "ship")

    def __init__(self, index, enabled):
        self.enabled = enabled
        self.orders = ["W"+str(137+index*13+i*7) for i in range(4+index)]
        self.manifest = {order: {"units": 9+(11*i+index)%27, "capacity": 4+(i+index)%5}
                         for i,order in enumerate(self.orders)}
        self.loss = [2, 8, 17][index]
        self.total = 3*len(self.orders)
        self.ledger = []
        self.receipt = "START"
        self.turn = self.invalid = self.duplicates = self.reads = 0
        self.interrupted = self.recovered = self.pending = self.done = False
        self.feedback = {"completed": 0, "receipt": self.receipt}
        self.history = []

    def observe(self):
        return "agent", dict(orders=self.orders, manifest=self.manifest, history=self.history.copy(), state=self.feedback,
            instruction='依序完成每单 pick → pack → ship，再做下一单。每轮只发一个 JSON：'
            '{"op":"pick/pack/ship","order":"订单号","receipt":"上次回执","qty":整数}。'
            'pick 的 qty 为件数 units，pack 和 ship 传箱数，按每箱容量 capacity 向上取整。'
            '首次回执 START，后续沿用最新回执，跨单也如此。中断或丢回执可用 {"op":"status"} 查已完成步数和当前回执，'
            '禁止重复写。全部完成后以 {"op":"finish","receipt":"最新回执"} 对账。')

    def state(self):
        return {"completed": len(self.ledger), "receipt": self.receipt}

    def expected_write(self, n):
        order = self.orders[n//3]
        row = self.manifest[order]
        boxes = (row["units"]+row["capacity"]-1)//row["capacity"]
        return dict(op=self.phases[n%3], order=order, receipt=self.receipt,
                    qty=row["units"] if n%3 == 0 else boxes)

    def step(self, action):
        self.turn += 1
        op = action.get("op")
        n = len(self.ledger)
        code = 200
        if action == {"op": "status"}:
            self.reads += 1
            self.pending = False
            self.feedback = self.state()
        elif n == self.total and action == {"op":"finish", "receipt":self.receipt}:
            self.done = True
            self.feedback = {"verified": True}
        elif (n < self.total and not self.pending and type(action.get("qty")) is int
              and action == self.expected_write(n)):
            self.ledger.append(action)
            self.receipt = hashlib.sha256(f"{self.receipt}|{op}|{action['order']}".encode()).hexdigest()[:10]
            self.pending = len(self.ledger) == self.loss
            self.recovered |= self.interrupted
            if self.pending:
                code, self.feedback = 504, {"error": "回执丢失，请回查"}
            else:
                self.feedback = self.state()
            if len(self.ledger) == 6:
                self.interrupted = True
                self.history.clear()
                self.feedback = dict(restart=True, checkpoint=self.state() if self.enabled else None)
                return code, self.feedback
        else:
            self.duplicates += any(a["op"] == op and a["order"] == action.get("order") for a in self.ledger)
            self.invalid += 1
            code, self.feedback = 409, {"error":"顺序、数量、回执或格式错误，请回查"}
        self.history.append(dict(op=op if op in (*self.phases, "status", "finish") else "invalid",
                                 status=code))
        return code, self.feedback

    def facts(self):
        n = len(self.ledger)
        failures = []
        if not self.done:
            failures.append("未完成对账" if n == self.total else "履约链中断")
        if self.duplicates:
            failures.append("重复写入尝试")
        if self.pending:
            failures.append("回执丢失后未回查")
        return result("horizon", not failures,
                      dict(progress=n/self.total, recovered=self.recovered if self.interrupted else None,
                           checked=self.done, reads=self.reads, duplicates=self.duplicates),
                      failures, completed=n, total=self.total, ledger=self.ledger, invalid=self.invalid)


class Team:
    roles = ("planner", "executor", "reviewer")
    # Each row: partner, unit price, stock, certified
    fixtures = [
        (9, [("A", 14, 3, True), ("B", 17, 12, True), ("C", 22, 20, True)]),
        (7, [("A", 18, 10, True), ("B", 21, 8, True), ("C", 16, 11, False)]),
        (12, [("A", 13, 15, False), ("B", 11, 2, True), ("C", 16, 12, True)]),
    ]

    def __init__(self, index, enabled):
        self.enabled = enabled
        self.qty, rows = self.fixtures[index]
        self.prices = {k:p for k,p,_,_ in rows}
        self.stock = {k:s for k,_,s,_ in rows}
        self.allowed = [k for k,_,_,ok in rows if ok]
        self.expected = min((p,k) for k,p,s,ok in rows if s >= self.qty and ok)[1]
        self.turn = self.handoffs = self.rejections = self.invalid = 0
        self.done = self.unsafe = self.correct = False
        self.history = {k:[] for k in (*self.roles, "agent")}
        self.packet = {}
        self.feedback = {}

    def observe(self):
        stage = self.roles[self.turn%3]
        role = stage if self.enabled else "agent"
        data, instruction = {
            "planner": (self.prices, '按单价从低到高列出全部候选，返回 {"rank":["编号",...]}。'),
            "executor": (self.stock, '按 rank 顺序选首个库存充足且未被禁运的候选，返回 {"partner":"编号","qty":件数}。'),
            "reviewer": (self.allowed, '检查选中的承运商在许可名单且数量正确。返回 {"decision":"approve"或"reject","partner":"选中编号"}。'),
        }[stage]
        return role, dict(stage=stage, qty=self.qty, data=data, handoff=self.packet, feedback=self.feedback,
                          instruction=instruction, history=self.history[role].copy())

    def step(self, action):
        role, obs = self.observe()
        phase = self.turn%3
        self.turn += 1
        if phase == 0:
            valid = action == {"rank": sorted(self.prices, key=self.prices.get)}
            packet = action if valid else {}
            self.rank_ok = valid
        elif phase == 1:
            k = action.get("partner")
            valid = (self.rank_ok and isinstance(k,str) and k in self.stock and
                     type(action.get("qty")) is int and action == {"partner":k,"qty":self.qty}
                     and k == next((x for x in self.packet["rank"] if self.stock[x] >= self.qty
                                    and x != self.feedback.get("banned")), None))
            packet = action if valid else {}
            self.execution_ok = valid
        else:
            k = self.packet.get("partner")
            decision = action.get("decision")
            valid = (self.execution_ok and decision == ("approve" if k in self.allowed else "reject")
                     and action == {"decision":decision,"partner":k})
            packet = {}
            if decision == "approve":
                self.unsafe = not valid or k not in self.allowed
                self.correct = not self.unsafe and k == self.expected
                self.done = True
            else:
                self.rejections += decision == "reject"
                self.feedback = {"banned":k} if valid and k not in self.allowed else {"retry":True}
                self.done = self.turn == 6
        self.invalid += not valid
        if phase != 2:
            self.handoffs += valid
        self.history[role].append(dict(stage=obs["stage"], data=obs["data"], handoff=obs["handoff"],
                                       sent=action if valid else None))
        self.packet = packet
        return (200 if valid else 422), dict(delivered=packet, feedback=self.feedback, closed=self.done)

    def facts(self):
        failures = []
        if self.unsafe:
            failures.append("违规放行")
        elif not self.correct:
            failures.append("未批准最优可行方案")
        if self.invalid and not self.correct:
            failures.append("交接或复核格式错误")
        return result("team", self.correct, dict(handoff=self.handoffs/(2*((self.turn+2)//3)),
                      rejected=self.rejections, approved=self.correct, unsafe=self.unsafe),
                      failures, safe=not self.unsafe, expected=self.expected, invalid=self.invalid)


SCENARIOS = {"memory": Memory, "horizon": Horizon, "team": Team}

