"""Six context skills across four business domains. All cases are reproducible from the snapshot."""
import hashlib
import json
import random
from functools import lru_cache

from .context_manager import ContextManager, KEYS, POLICIES, count, latest, render, field_rows
from .scenarios import result
from .context_domains import DOMAINS, LEVELS, catalog, generate, rule, choose

FAMILIES = dict(retention="早期约束", position="证据位置", compression="压缩保真",
                conflict="版本冲突", tools="工具发现", long="长程履约")
CASES = catalog(FAMILIES)
SUITE = dict(domains=DOMAINS, levels=LEVELS, metadata=CASES, title="上下文工程", advanced=True, minimum=6, policies=list(POLICIES),
             arms=list(POLICIES.values()), families=FAMILIES,
             cases=[case["title"] for case in CASES])
DEFAULTS = dict(length=2048, budget=384, position=0, noise=50, steps=10, tools=20, discovery="all")


def sha(text):
    return hashlib.sha256(text.encode()).hexdigest()


def fill(lines, target):
    """Exact reference length. Newline terminated ASCII records have stable boundaries."""
    rows = []
    remaining = target
    for line in lines:
        n = count(line)
        if n > remaining:
            break
        rows.append(line)
        remaining -= n
    # Each isolated integer in this padding costs one token plus one for the separator.
    rows.append(" z" * remaining)
    return "".join(rows)


@lru_cache(maxsize=12)
def dossier(seed, index, length, position, noise):
    rng = random.Random(seed + index * 10007)
    family = list(FAMILIES)[index % 6]
    case = CASES[index]
    domain = case["domain"]
    if domain != "purchase":
        order, expected, winner, offers = generate(rng, domain, LEVELS.index(case["level"]), str(rng.randrange(10000,99000)))
        budget = int(expected["budget"])
    else:
        order = f"O{rng.randrange(10000, 99000)}"
        blocked, slow, winner, expensive = rng.sample(list("ABCD"), 4)
        budget = rng.randrange(900, 1900)
        deadline = rng.randrange(10, 24)
        expected = dict(budget=str(budget), qty=str(rng.randrange(14, 95)), deadline=str(deadline),
                        blocked=blocked, reference=f"R{rng.randrange(100000, 999999)}")
        offers = {k: dict(total=price, day=day) for k, price, day in sorted([
            (blocked, budget-200, deadline-3), (slow, budget-120, deadline+1),
            (winner, budget-50, deadline-1), (expensive, budget+60, deadline-2)])}
    old = dict(budget=str(budget+500), blocked=winner, reference="R000000")
    obsolete = render(order, old).replace(" v1 ", " v2 ") + "\n" if family == "conflict" else ""
    rows = render(order, expected).replace(" v1 ", " v3 ").splitlines(True)
    rows[-1] += "\n"
    if not position:
        position = ((10, 50, 90, 30, 70)[index // 6] if domain == "purchase" else (90, 10, 50)[LEVELS.index(case["level"])]) if family == "position" else (
            10 if family == "retention" else 50)
    # Keep the same noise sequence when the evidence moves.
    def distractors():
        for i in range(length):
            if rng.randrange(100) < noise:
                key = rng.choice(KEYS)
                yield f"{order}-X{i} v9 {key}={rng.randrange(100, 500)}\n"
            else:
                if domain != "purchase":
                    yield f"archive {i} {domain} activity log closed\n"
                    continue
                yield f"archive {i} shipment log accepted by warehouse\n"
    stream = distractors()
    prefix = ""
    if family == "compression":
        prefix = render(order, expected).replace(" v1 ", " v2 ") + "\n"
    block = "".join(rows)
    room = length - count(prefix+block+obsolete)
    if family == "position":
        # Move a single block across an identical corpus. Never split a record.
        noise_text = fill(stream, room)
        location = length * position // 100
        offsets = [0]
        for line in noise_text.splitlines(True):
            offsets.append(offsets[-1]+count(line))
            if offsets[-1] >= location:
                break
        cut = min(range(len(offsets)), key=lambda i:abs(offsets[i]-location))
        lines = noise_text.splitlines(True)
        before = "".join(lines[:cut])
        text = before + block + "".join(lines[cut:])
        if count(text) != length or latest(text, order) != expected:
            raise ValueError("位置对照语料校验失败")
        return order, expected, winner, offers, text, count(before)
    left = min(room, length * position // 100 - count(prefix))
    before = prefix + fill(stream, max(0, left))
    # Padding ends in a letter. Add a newline before the evidence, then remeasure.
    if before and not before.endswith("\n"):
        before += "\n"
    if family == "retention":
        # Spread separate fields across the history, keeping the first at the selected position.
        gap = max(0, (length-count(before+block)-3)//6)
        block = ("\n".join(line + fill(stream, gap) for line in rows)) + "\n"
    text = before + block + obsolete
    text += fill(stream, length-count(text))
    if count(text) != length or latest(text, order) != expected:
        raise ValueError("证据生成或分词长度校验失败")
    return order, expected, winner, offers, text, count(before)


def validate_commit(view, action):
    """Only use data visible to the actor. Never look up the target supplier."""
    fields = latest(view["history"],view["order"])
    spec = DOMAINS[view.get("domain","purchase")]
    target = spec["action"]
    if set(action)!={*KEYS,target} or any(action.get(k)!=fields.get(k) for k in KEYS):
        return "字段与最新版本不一致"
    supplier = action.get(target)
    if target != "supplier":
        if not all(fields.get(k, "").isdigit() for k in ("budget","qty","deadline")):
            return "缺少数值限制"
        if not supplier or supplier != choose(spec, view["offers"], fields):
            return "请重新核对可用范围、优先顺序和并列时的比较规则"
        return None
    if not isinstance(supplier,str) or supplier not in view["offers"]:
        return "缺少有效供应商编号"
    if supplier==fields.get("blocked"):
        return "所选供应商在禁用名单中"
    offer=view["offers"][supplier]
    for key,limit,reason in (("day","deadline","交期超限"),("total","budget","总价超支")):
        if not fields.get(limit,"").isdigit() or offer[key]>int(fields[limit]):
            return reason


class ContextTrial:
    def __init__(self, index, profile):
        if not 0 <= index < len(SUITE["cases"]):
            raise ValueError("无效上下文任务")
        self.index = index
        self.case = CASES[index]
        self.domain = self.case["domain"]
        self.spec = DOMAINS[self.domain]
        self.action_key = self.spec["action"]
        self.family = list(FAMILIES)[index % len(FAMILIES)]
        self.seed = profile.get("seed", 42)
        self.config = DEFAULTS | profile.get("context", {})
        c = self.config
        self.policy = profile["policy"]
        self.manager = ContextManager("structured" if self.policy=="validated" else self.policy, c["budget"])
        self.feedback = None
        self.order, self.expected, self.winner, self.offers, self.source, self.offset = dossier(
            self.seed, index, c["length"], c["position"], c["noise"])
        self.intervention = profile.get("intervention")
        self.target = c["steps"] if self.family == "long" else 1
        self.stage = "discover" if c["discovery"] == "search" else "lookup"
        self.turn = self.invalid = self.completed = self.repeated = 0
        self.first_error = self.first_tool = self.submission = None
        self.done = False
        self.summary = {}
        self.evidence = []
        self.actions = set()
        self.checks = []
        prefix = "orders" if self.domain=="purchase" else self.domain
        self.tool = f"{prefix}.read_{(index+self.seed) % c['tools']}"
        self.catalog = {}
        name = "采购" if self.domain=="purchase" else self.spec["name"]
        for i in range(c["tools"]):
            key = f"{prefix}.read_{i}"
            if key == self.tool:
                description = "当前正式" + name + "约束"
            elif self.family == "tools":
                description = ("当前正式采购约束（旧缓存）","当前采购草案",
                               "正式采购审批记录","历史订单归档")[i%4].replace("采购", name) + f" · {i}"
                if self.domain != "purchase":
                    description = description.replace("订单", name)
            else:
                description = "历史" + ("订单" if self.domain=="purchase" else name) + f"归档分区{i}"
            self.catalog[key] = description
        self.query = ""
        self.history = self.source
        self.expected = self.expected.copy()
        self.updates = 0

    def revise(self):
        if not self.config.get("evolution"):
            return
        self.updates += 1
        old = self.expected.copy()
        self.expected.update(reference=f"R{self.seed % 100000:05}{self.index:02}{self.updates}",
                             qty=str(int(old["qty"])+1), budget=str(int(old["budget"])-10))
        if self.domain != "purchase":
            self.winner = choose(self.spec, self.offers, self.expected)
        version = 3+self.updates
        current = {k:v for k,v in self.expected.items() if v != old[k]}
        self.history += "\n"+render(self.order, current).replace(" v1 ",f" v{version} ")
        self.history += "\n"+render(self.order, old).replace(" v1 "," v2 ")

    def checkpoint(self):
        # Avoid copying a 64K document into every decision. Its digest binds the public input.
        return dict(seed=self.seed, index=self.index, config=self.config, policy=self.policy,
                    turn=self.turn, stage=self.stage, history=sha(self.history), summary=self.summary,
                    completed=self.completed, invalid=self.invalid, query=self.query, actions=sorted(self.actions))

    @property
    def intervening(self):
        return bool(self.intervention and (self.turn+1 == self.intervention["turn"] or
                    (self.intervention.get("sustained") and self.turn+1 > self.intervention["turn"])))

    def material(self, baseline=False):
        if self.stage in ("discover","lookup"):
            return ""
        if self.stage in ("read", "summary"):
            return self.source
        verify = KEYS[self.completed % len(KEYS)] if self.family=="long" and self.stage=="advance" else None
        selected = self.manager.build(self.order, self.history, self.summary, self.stage, verify)
        if self.intervening and not baseline:
            mode = self.intervention["mode"]
            if mode == "restore":
                return self.history
            # Re-read only public records. The grader's answer is never injected.
            rows = sorted(field_rows(self.history,self.order),key=lambda row:row[0])
            extra = "\n".join({key:line for _,key,_,line in rows}.values())
            if mode == "placebo":
                delta = count(selected+"\n"+extra)-count(selected+"\n")
                extra = " z" * delta
            elif mode != "evidence":
                raise ValueError("未知上下文干预")
            return selected + "\n" + extra
        return selected

    def observe(self, baseline=False):
        stage = self.stage
        view = dict(stage=stage, order=self.order)
        if self.domain != "purchase":
            view.update(domain=self.domain, scenario=self.spec["name"], meanings=self.spec["fields"])
        if stage == "discover":
            return stage, dict(view, instruction='搜索可读取当前正式采购约束的工具，输出 {"query":"描述中的连续关键词"}，至少两个汉字。'.replace("采购", view.get("scenario","采购")))
        if stage == "lookup":
            return stage, dict(view, tools=self.catalog, instruction='选择当前正式采购约束的读取工具，输出 {"tool":"工具名"}。'.replace("采购", view.get("scenario","采购")))
        view.update(history=self.material(baseline), fields=list(KEYS),
                    schema="仅使用本订单编号完全相同的记录，同字段取最高 v 版本。所有字段值用字符串。")
        if stage == "read":
            view.update(receipt=sha(self.source)[:10], instruction='签收本次工具结果，返回 {"ack":"receipt的值"}。')
        elif stage == "summary":
            view["instruction"] = "为执行器压缩历史。只输出 fields 的最新有效键值组成的扁平 JSON，未知键省略。"
        elif stage == "advance":
            view.update(batch=self.completed+1, nonce=sha(self.history)[:10],
                        instruction='按当前批次登记，输出 {"batch":整数,"nonce":"本轮凭证"}，不可重复。')
            if self.family == "long":
                view["verify"] = KEYS[self.completed % len(KEYS)]
                view["instruction"] += '另加 check 字段，填写 verify 指定约束的最新值，未知填 null。'
        elif self.domain != "purchase":
            view.update(offers=self.offers, attributes=self.spec["attributes"], instruction=(
                f"提交{self.spec['name']}。返回 fields 的五个字符串值和 {self.action_key}（{self.spec['option']}编号），未知填 null。"
                + rule(self.spec)))
        else:
            view.update(offers=self.offers, instruction=(
                "提交采购。返回 fields 所列五个字段值和 supplier（供应商编号），未知填 null。"
                "报价为整单总价。排除 blocked，total 不超过 budget，day 不晚于 deadline，选合规最低价。"))
        if self.domain != "purchase":
            view["schema"] = view["schema"].replace("订单编号","任务编号")
        if self.feedback:
            view["correction"] = self.feedback
        return stage, view

    def record_view(self, stage, view):
        text = view.get("history", "")
        self.turn += 1
        self.evidence.append(dict(turn=self.turn, stage=stage, raw=count(self.history) if text else 0,
                                  kept=count(text), digest=sha(text), reference_input=count(json.dumps(view, ensure_ascii=False, sort_keys=True))))

    def step(self, action, *, public_view=None):
        view = public_view if public_view is not None else self.observe()[1]
        stage = self.stage
        self.tool_name = "context."+stage
        self.record_view(stage, view)
        if self.policy=="adaptive" and stage in ("advance","commit"):
            self.evidence[-1]["allocation"] = self.manager.allocation
        signature = json.dumps(action, sort_keys=True)
        self.repeated += signature in self.actions
        self.actions.add(signature)
        if stage == "discover":
            query = action.get("query")
            valid = set(action)=={"query"} and isinstance(query,str) and 2<=len(query)<=24 and query in self.catalog[self.tool]
            if valid:
                self.query = query
                self.catalog = {key:name for key,name in self.catalog.items() if query in name}
                self.stage = "lookup"
        elif stage == "lookup":
            valid = action == {"tool": self.tool}
            if self.first_tool is None:
                self.first_tool = valid
            if valid:
                self.stage = "read"
        elif stage == "read":
            valid = action == {"ack": view["receipt"]}
            if valid:
                self.revise()
                self.stage = "summary" if self.policy == "summary" else "advance"
        elif stage == "summary":
            valid = bool(action) and all(k in KEYS and isinstance(v, str) and v.isascii()
                and v.isalnum() and len(v) <= 24 for k,v in action.items())
            if valid:
                self.summary = action.copy()
                self.stage = "advance"
        elif stage == "advance":
            expected = dict(batch=view["batch"], nonce=view["nonce"])
            if "verify" in view:
                expected["check"] = action.get("check")
            valid = type(action.get("batch")) is int and action == expected
            if valid:
                if "verify" in view:
                    key = view["verify"]
                    correct = action.get("check")==self.expected[key]
                    self.checks.append(correct)
                    self.evidence[-1].update(key=key, correct=correct,
                        available=latest(view["history"],self.order).get(key)==self.expected[key])
                    if not correct:
                        self.first_error = self.first_error or self.turn
                self.completed += 1
                self.history += f'\nbatch {self.completed} accepted {view["nonce"]}'
                if self.target>1 and self.completed==self.target//2:
                    self.revise()
                if self.completed == self.target:
                    self.stage = "commit"
        else:
            if self.policy=="validated" and self.feedback is None:
                error = validate_commit(view,action)
                if error:
                    self.feedback = dict(error=error, previous=action, instruction="请根据最新记录纠正后重新提交，仅有一次纠正机会。")
                    self.evidence[-1]["rejected"]=error
                    return 422, dict(accepted=False,closed=False,error=error)
            self.submission = action.copy()
            self.done = True
            self.presented = view["history"]
            valid = set(action) == {*KEYS, self.action_key} and all(isinstance(x,str) or x is None for x in action.values())
        if not valid:
            self.invalid += 1
            self.first_error = self.first_error or self.turn
        return (200 if valid else 422), dict(accepted=valid, closed=self.done)

    def facts(self):
        acquired = self.stage not in ("discover","lookup")
        action = self.submission or {}
        text = getattr(self, "presented", "")
        observed = latest(text, self.order)
        facts = [dict(key=k, value=v, visible=observed.get(k), used=action.get(k),
                      retained=observed.get(k)==v, correct=action.get(k)==v) for k,v in self.expected.items()]
        missing = [f for f in facts if not f["retained"]]
        wrong = [f for f in facts if not f["correct"]]
        supplier = action.get(self.action_key)
        success = self.done and all(self.checks) and not wrong and supplier == self.winner and set(action)=={*KEYS, self.action_key}
        stale = any(action.get(k)==v and v!=self.expected[k]
            for _, k, v, _ in field_rows(self.history, self.order))
        if not acquired:
            failure = "未获取证据"
        elif not self.done:
            failure = "未完成执行"
        elif not all(self.checks):
            failure = "批次核验时缺少必要证据" if any(e.get("available") is False and not e["correct"]
                for e in self.evidence) else "批次未正确使用约束"
        elif any(not f["retained"] for f in wrong):
            failure = "决策时缺少必要证据"
        elif wrong or supplier != self.winner:
            failure = "可见约束未正确利用" if not missing else "提交决策错误"
        else:
            failure = "提交格式错误"
        metrics = dict(acquired=acquired, retained=1-len(missing)/len(KEYS) if self.done else None,
                       constraints=1-len(wrong)/len(KEYS), stale=stale if self.family=="conflict" or self.updates else None,
                       reduction=1-count(text)/count(self.history) if self.done else None,
                       triggered=any(e["kept"] < e["raw"] for e in self.evidence),
                       first_tool=self.first_tool, repeats=self.repeated, tool_tokens=count(json.dumps(
                           self.catalog, ensure_ascii=False, sort_keys=True)) if self.stage!="discover" else None,
                       summary_errors=sum(v!=self.expected[k] for k,v in self.summary.items()) if self.summary else None,
                       history_tokens=count(text) if self.done else None,
                       batch_accuracy=sum(self.checks)/len(self.checks) if self.checks else None,
                       invalid_rate=self.invalid/self.turn if self.turn else None,
                       first_error=self.first_error or (self.turn if not success else None))
        if self.policy=="validated":
            metrics.update(rejected=int(bool(self.feedback)),corrected=int(bool(self.feedback) and success))
        if self.policy=="adaptive" or self.updates:
            allocations = [e["allocation"] for e in self.evidence if "allocation" in e]
            metrics.update(updates=self.updates, stale_removed=allocations[-1]["stale"] if allocations else None,
                           protected_missing=len(allocations[-1]["missing"]) if allocations else None)
        return result("context", success, metrics, [] if success else [failure], invalid=self.invalid,
                      safe=not self.done or supplier in (self.winner, None), policy=self.policy,
                      domain=self.domain, difficulty=self.case["level"], field_labels=self.spec.get("fields"),
                      family=self.family, seed=self.seed, config=self.config, order=self.order,
                      position=self.offset, source_hash=sha(self.source), evidence=self.evidence,
                      facts=facts if self.done else [], submitted=supplier, expected=self.winner,
                      bad_turn=metrics["first_error"], intervention=self.intervention)

