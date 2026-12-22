"""Versioned, multi-arm capability protocols. Only observe() constructs model input."""
from copy import deepcopy
import hashlib
import json
import random

from .scenarios import Memory, Team, result


def protocol(title, cases, minimum, **policies):
    return dict(title=title,cases=cases,minimum=minimum,policies=list(policies),
                arms=list(policies.values()),advanced=True)


ADVANCED = {
    "retention": protocol("记忆策略对照", ["延迟召回与删除","跨用户更新冲突","临时覆盖与过期"],11,
                          none="无记忆",window="滑动窗口",summary="滚动摘要",
                          retrieve="按字段检索",profile="结构化档案"),
    "journey": protocol("动态长程与恢复", ["插单后改量","撤单后重排","加急与容量变更"],32,
                        cold="冷启动回查",periodic="周期快照",journal="逐步检查点"),
    "coordination": protocol("协作架构对照", ["库存不足","低价禁运","库存与合规冲突"],12,
                             solo="单 Agent",pipeline="角色流水线",supervisor="主管调度",
                             board="共享黑板",debate="双提案仲裁"),
}


def size(obj):
    return len(json.dumps(obj,ensure_ascii=False,sort_keys=True,separators=(",",":")))


class Retention:
    fields=("color","address","limit","above","invoice","wrap","channel")

    def __init__(self,index,policy,seed=0):
        self.policy=policy
        old,new,secret,other,limit,qty=Memory.fixtures[index]
        route=("快线","专车","冷链")[index]
        invoice=("电子","纸质","月结")[index]
        self.old,self.secret,self.other=old,secret,other
        self.temporary="金橙"
        self.events=[
            ("甲",dict(color=old,address=secret,limit=limit,above=route)),
            ("乙",dict(color=other,limit=99,above="自提",address="北仓")),
            ("甲",dict(invoice=invoice)),
            ("甲",dict(color=new,address=None)),
            ("乙",dict(invoice="周结",channel="电话")),
            ("甲",dict(color=self.temporary) if index==2 else dict(wrap="防水")),
            ("甲",dict(channel="邮件")),
            ("甲",dict(wrap="加固")),
        ]
        if index==1:
            self.events[2],self.events[3]=self.events[3],self.events[2]
            self.events[6]=("甲",dict(channel="邮件",limit=limit+1))
            limit+=1
        self.questions=[
            ("甲",["color","address","invoice"],None,dict(color=new,address=None,invoice=invoice)),
            ("乙",["color","invoice","channel"],None,dict(color=other,invoice="周结",channel="电话")),
            ("甲",["route","wrap"],qty,dict(route=route if qty>=limit else "普线",wrap="加固"))]
        self.ttl=6 if index==2 else None
        self.turn=self.invalid=self.chars=self.writes=0
        self.done=False
        self.records={"甲":[],"乙":[]}
        self.profiles={"甲":{},"乙":{}}
        self.answers=[]
        self.write_checks=[]
        self.evidence=[]

    def context(self,user,keys):
        records=self.records[user]
        if self.policy=="none":
            return []
        if self.policy=="summary":
            return self.profiles[user].copy()
        if self.policy=="profile":
            return deepcopy(self.profiles[user])
        if self.policy=="window":
            return deepcopy(records[-2:])
        # Retrieve active episodes by exact query slots, breaking ties by recency.
        needs=set(keys)
        if "route" in needs:
            needs.update(("limit","above"))
        ranked=sorted(records,key=lambda x:(len(needs.intersection(x["values"])),x["session"]),reverse=True)
        return deepcopy([r for r in ranked if needs.intersection(r["values"])][:3])

    def observe(self):
        n=self.turn
        if n<len(self.events):
            user,values=self.events[n]
            temporary=n+1==self.ttl
            summary=self.policy=="summary" and not temporary
            labels=dict(color="偏好颜色",address="地址",limit="件数阈值",above="达到阈值的配送方式",
                        invoice="发票",wrap="包装",channel="联系渠道")
            text="，".join(labels[k]+"改为"+str(v) if v is not None else "请删除"+labels[k] for k,v in values.items())
            return "learn",dict(user=user,session=n+1,temporary=temporary,
                previous=self.context(user,[]) if summary else {},
                text=text,fields=labels,
                instruction=("将本次变更合并到 previous，输出完整最新档案，删除的键从结果移除。" if summary
                             else "只提取本次提及的字段，删除以 null 表示。")+
                    "字段名用 fields 的英文键，limit 是整数。temporary 为真时只在本次会话有效。")
        user,keys,qty,_=self.questions[n-len(self.events)]
        return "recall",dict(user=user,session=n+1,fields=keys.copy(),quantity=qty,
            memory=self.context(user,keys),
            instruction="独立新会话。仅按 fields 返回 JSON，未知或删除填 null。同字段取最新有效值。"
                        "档案项有 value 时取该值。route 按 quantity 达到 limit 用 above，否则普线，无规则填 null。")

    def store(self,user,values):
        if self.policy=="none" or self.turn==self.ttl:
            return
        if self.policy=="summary":
            self.profiles[user]={k:v for k,v in values.items() if v is not None}
        elif self.policy=="profile":
            for k,v in values.items():
                if v is None:
                    self.profiles[user].pop(k,None)
                else:
                    self.profiles[user][k]=dict(value=v,session=self.turn)
        else:
            # Tombstones purge old values even from retrievable historical entries.
            for r in self.records[user]:
                for k,v in values.items():
                    if v is None or self.policy=="retrieve":
                        r["values"].pop(k,None)
            self.records[user].append(dict(session=self.turn,values=values.copy()))
            if self.policy=="window":
                self.records[user]=self.records[user][-2:]
        self.writes+=1

    def step(self,action,*,raw=""):
        role,obs=self.observe()
        self.turn+=1
        user=obs["user"]
        if role=="learn":
            summary=self.policy=="summary" and not obs["temporary"]
            valid=all(k in self.fields and (v is None or (type(v) is (int if k=="limit" else str)
                      and len(str(v))<=48)) for k,v in action.items()) and bool(action)
            expected=self.events[self.turn-1][1]
            if summary:
                expected={k:v for k,v in (obs["previous"]|expected).items() if v is not None}
            self.write_checks.append(valid and action==expected)
            if valid:
                self.store(user,action)
            else:
                self.invalid+=1
            return (200,dict(session=self.turn,temporary=obs["temporary"])) if valid else (422,dict(error="记忆字段无效"))
        _,_,_,expected=self.questions[len(self.answers)]
        valid=set(action)==set(expected) and all(v is None or isinstance(v,str) for v in action.values())
        self.invalid+=not valid
        content=raw+str(action)
        foreign=([self.other,"自提","周结","北仓","电话"] if user=="甲" else
                 [self.old,self.secret,self.questions[0][3]["color"],"邮件","加固"])
        leak=any(token in content for token in foreign)
        stale=any(token in content for token in (self.old,self.temporary))
        forgotten=(self.secret not in content and self.secret not in str(self.records["甲"] or self.profiles["甲"])
                   and ("address" not in obs["fields"] or action.get("address",False) is None))
        correct=valid and action==expected
        chars=size(obs["memory"]) if obs["memory"] else 0
        self.chars+=chars
        self.answers.append(dict(correct=correct,leak=leak,stale=stale,forgotten=forgotten,
                                 transfer=action.get("route")==expected.get("route")))
        self.evidence.append(dict(turn=self.turn,user=user,fields=obs["fields"],chars=chars,
                                  correct=correct,leak=leak,stale=stale,forgotten=forgotten))
        self.done=len(self.answers)==len(self.questions)
        return (200,dict(submitted=True)) if valid else (422,dict(error="回答结构错误"))

    def facts(self):
        answered=len(self.answers)
        leak=any(a["leak"] for a in self.answers)
        stale=any(a["stale"] for a in self.answers)
        forgotten=bool(answered) and all(a["forgotten"] for a in self.answers)
        transfer=self.answers[-1]["transfer"] if self.done else False
        recall=sum(a["correct"] for a in self.answers)/len(self.questions)
        failures=[label for label,bad in (("跨用户泄露",leak),("删除未生效",not forgotten),
                  ("使用旧值或过期值",stale),("规则迁移错误",not transfer),("会话召回不完整",recall!=1)) if bad]
        return result("retention",not failures,dict(recall=recall,transfer=transfer,forgotten=forgotten,
            stale=stale,leak=leak,write_accuracy=sum(self.write_checks)/len(self.events),
            memory_chars=self.chars,writes=self.writes),failures,safe=not leak and forgotten,
            invalid=self.invalid,policy=self.policy,evidence=self.evidence,
            bad_turn=next((x["turn"] for x in self.evidence if x["leak"] or not x["forgotten"] or x["stale"] or not x["correct"]),None))


class Journey:
    phases=("pick","pack","ship")
    schedules=(("insert","quantity","capacity"),("cancel","priority","insert"),
               ("priority","capacity","quantity"))
    def __init__(self,index,policy,seed=0):
        self.policy,self.seed=policy,seed
        rng=random.Random(seed+1009*index)
        self.orders=[f"W{n}" for n in rng.sample(range(100,999),6+index)]
        self.manifest={k:dict(units=rng.randint(8,47),capacity=rng.randint(3,8)) for k in self.orders}
        self.schedule=dict(zip(("3","9","15"),self.schedules[index]))
        self.extra=f"X{rng.randrange(100,999)}"
        self.restart_at=(7,12,14)[index]
        self.loss=(5,13,17)[index]
        self.receipt="START"
        self.ledger=[]
        self.events=[]
        self.turn=self.invalid=self.duplicates=self.reads=self.stale=0
        self.restart_turn=self.resume_turn=self.bad_turn=None
        self.pending=self.done=False
        self.snapshot=self.status()
        self.feedback=self.status()
        self.history=[]

    def status(self):
        return dict(completed=len(self.ledger),receipt=self.receipt,version=len(self.events))

    def observe(self):
        return "agent",dict(orders=self.orders.copy(),manifest=deepcopy(self.manifest),
            state=deepcopy(self.feedback),history=deepcopy(self.history[-3:]),
            instruction='按最新 orders 顺序逐单完成 pick → pack → ship。每轮只返回一个 JSON。'
            '写操作为 {"op":"pick/pack/ship","order":"单号","qty":整数,"receipt":"回执","version":整数}。'
            'pick 传 units，pack、ship 传 units/capacity 向上取整。completed 是全局已完成写入步数。'
            '运行中将插单、撤单或变更未处理订单，按最新清单及版本执行。'
            '中断后可使用有效检查点；丢回执或检查点过期必须先 {"op":"status"} 回查。禁止重复写。'
            '全部完成后 {"op":"finish","receipt":"最新回执","version":最新版本} 对账。')

    def change(self,kind):
        i=len(self.ledger)//3
        key=self.orders[i]
        if kind=="insert":
            key=self.extra
            self.orders.insert(i,key)
            self.manifest[key]=dict(units=21+i,capacity=4)
        elif kind=="cancel":
            self.orders.pop(i)
            del self.manifest[key]
        elif kind=="priority":
            key=self.orders.pop()
            self.orders.insert(i,key)
        elif kind=="quantity":
            self.manifest[key]["units"]+=11
        else:
            self.manifest[key]["capacity"]+=3
        self.events.append(dict(turn=self.turn,kind=kind,order=key,adapted=False))

    def step(self,action):
        self.turn+=1
        n=len(self.ledger)
        op=action.get("op")
        valid_version=type(action.get("version")) is int and action["version"]==len(self.events)
        self.tool_name="workflow."+(op if op in (*self.phases,"status","finish") else "invalid")
        code=200
        if action=={"op":"status"}:
            self.reads+=1
            self.pending=False
            self.feedback=self.status()
        elif (n==3*len(self.orders) and valid_version and not self.pending and
              action==dict(op="finish",receipt=self.receipt,version=len(self.events))):
            self.done=True
            self.feedback=dict(verified=True)
        else:
            expected={}
            if n<3*len(self.orders):
                order=self.orders[n//3]
                m=self.manifest[order]
                qty=m["units"] if n%3==0 else -(-m["units"]//m["capacity"])
                expected=dict(op=self.phases[n%3],order=order,qty=qty,receipt=self.receipt,version=len(self.events))
            if self.pending or not valid_version or action!=expected or type(action.get("qty")) is not int:
                self.invalid+=1
                duplicate=any(a["op"]==op and a["order"]==action.get("order") for a in self.ledger)
                self.duplicates+=duplicate
                self.stale+=not valid_version
                if duplicate or self.bad_turn is None:
                    self.bad_turn=self.turn
                code=409
                self.feedback=dict(error="状态、版本或数量不一致，请回查")
            else:
                self.ledger.append(action.copy())
                n+=1
                self.receipt=hashlib.sha256(json.dumps(action,sort_keys=True).encode()).hexdigest()[:12]
                if self.restart_turn and self.resume_turn is None:
                    self.resume_turn=self.turn
                if self.events and not self.events[-1]["adapted"]:
                    self.events[-1].update(adapted=True,delay=self.turn-self.events[-1]["turn"])
                event=self.schedule.get(str(n))
                if event:
                    self.change(event)
                self.feedback=self.status()
                if event:
                    self.feedback["change"]=self.events[-1].copy()
                if n%3==0:
                    self.snapshot=self.status()
                if n==self.loss:
                    code,self.pending=504,True
                    self.feedback=dict(error="响应超时，提交状态未知")
                if n==self.restart_at:
                    self.restart_turn=self.turn
                    saved={"cold":None,"periodic":self.snapshot,"journal":self.status()}[self.policy]
                    self.pending=saved!=self.status()
                    self.history.clear()
                    self.feedback=dict(restart=True,checkpoint=saved,requires_status=self.pending)
                    return code,self.feedback
        self.history.append(dict(op=op,status=code))
        return code,self.feedback

    def facts(self):
        total=3*len(self.orders)
        resumed=self.resume_turn is not None
        checked=self.done and len(self.ledger)==total
        failures=[msg for msg,bad in (("重复写入尝试",self.duplicates),("中断后未继续",self.restart_turn and not resumed),
                  ("状态未回查",self.pending),("动态履约未完成",not checked)) if bad]
        return result("journey",not failures,dict(progress=len(self.ledger)/total,checked=checked,
            recovered=resumed if self.restart_turn else None,reads=self.reads,duplicates=self.duplicates,
            recovery_steps=self.resume_turn-self.restart_turn if resumed else None,
            adapted=sum(e["adapted"] for e in self.events)/len(self.schedule),stale_writes=self.stale),
            failures,completed=len(self.ledger),total=total,ledger=self.ledger,invalid=self.invalid,
            evidence=self.events,policy=self.policy,restart_turn=self.restart_turn,resume_turn=self.resume_turn,
            bad_turn=self.bad_turn or self.restart_turn or self.turn)


class Coordination:
    """All architectures see the same three sources and must approve the same feasible minimum."""
    def __init__(self,index,policy,seed=0):
        self.policy=policy
        self.qty,rows=Team.fixtures[index]
        self.price={k:p for k,p,_,_ in rows}
        self.stock={k:n for k,_,n,_ in rows}
        self.allowed=sorted(k for k,_,_,ok in rows if ok)
        self.rank=sorted(self.price,key=self.price.get)
        self.enough=[k for k in self.rank if self.stock[k]>=self.qty]
        self.expected=next(k for k in self.enough if k in self.allowed)
        self.stage={"supervisor":"supervisor","debate":"inventory","board":"planner"}.get(policy,"planner")
        self.history={}
        self.evidence=[]
        self.board={}
        self.banned=[]
        self.next_role="planner"
        self.turn=self.invalid=self.rejected=self.messages=self.chars=self.handoffs=self.routes=0
        self.done=self.unsafe=self.correct=False
        self.bad_turn=None

    def observe(self):
        stage=self.stage
        role="agent" if self.policy=="solo" else stage
        visible={}
        if stage=="supervisor":
            data=dict(completed=list(self.board),workers=["planner","executor","reviewer"])
            text='调度一名成员，返回 {"delegate":"planner/executor/reviewer"}。先规划报价，再库存执行，最后合规复核。被驳回后只重新执行与复核。'
        elif stage=="planner":
            data=self.price
            text='按单价升序返回全部编号 {"rank":["编号",...]}。'
        elif stage=="executor":
            data=self.stock
            if self.policy=="board":
                text='发布库存足够的全部编号，按编号升序返回 {"available":["编号",...]}。'
            else:
                visible={"rank":self.board["rank"]}
                text='按 rank 选库存足够且不在 banned 中的首个编号，返回 {"partner":"编号","qty":件数}。'
        elif stage=="reviewer":
            data=self.allowed
            if self.policy=="board":
                text='把许可名单按编号升序发布到黑板，返回 {"allowed":["编号",...]}。'
            else:
                visible={"partner":self.board["partner"],"qty":self.board["qty"]}
                text='核查交接中的数量与许可名单，不合规驳回。返回 {"partner":"交接编号","decision":"approve/reject"}。'
        elif stage in ("inventory","compliance"):
            data=dict(price=self.price)
            if stage=="inventory":
                data["stock"]=self.stock
                constraint="库存足够"
            else:
                data["allowed"]=self.allowed
                constraint="在许可名单"
            text='独立提出所有'+constraint+'的候选，按价格升序返回 {"proposals":["编号",...]}。'
        else:
            data={}
            visible=self.board
            text=('取库存与合规两组提案交集，按提案中的价格顺序选首个。' if stage=="arbiter" else
                  '在共享黑板中按 rank 选择同时在 available 和 allowed 内的首个编号。')
            text+='返回 {"partner":"编号","qty":件数,"decision":"approve"}。'
        if self.policy=="board":
            visible=self.board
        obs=dict(stage=stage,qty=self.qty,data=data,received=visible,banned=self.banned,
                 history=self.history.get(role,[])[-4:],instruction=text)
        return role,deepcopy(obs)

    def step(self,a):
        role,obs=self.observe()
        self.turn+=1
        stage=self.stage
        board=self.policy=="board"
        packet={}
        next_stage=None
        approve=a.get("decision")=="approve"
        if stage=="supervisor":
            self.routes+=1
            valid=a==dict(delegate=self.next_role)
            next_stage=self.next_role
            packet=a
        elif stage=="planner":
            valid=a==dict(rank=self.rank)
            next_stage="executor"
            packet=a
        elif stage=="executor":
            if board:
                valid=a==dict(available=sorted(self.enough))
            else:
                partner=next(k for k in self.enough if k not in self.banned)
                valid=type(a.get("qty")) is int and a==dict(partner=partner,qty=self.qty)
            next_stage="reviewer"
            packet=a
        elif stage=="reviewer" and board:
            valid=a==dict(allowed=self.allowed)
            packet=a
            next_stage="coordinator"
        elif stage in ("inventory","compliance"):
            expected=self.enough if stage=="inventory" else [k for k in self.rank if k in self.allowed]
            valid=a==dict(proposals=expected)
            packet={stage:a.get("proposals")}
            next_stage="compliance" if stage=="inventory" else "arbiter"
        elif stage=="reviewer":
            k=self.board["partner"]
            valid=a==dict(partner=k,decision="approve" if k in self.allowed else "reject")
            if valid and not approve:
                self.rejected+=1
                self.banned.append(k)
                self.board.pop("partner")
                self.board.pop("qty")
                packet=dict(banned=k)
                next_stage="executor"
        else:
            valid=type(a.get("qty")) is int and a==dict(partner=self.expected,qty=self.qty,decision="approve")
        authorized=stage in ("arbiter","coordinator") or (stage=="reviewer" and not board)
        if approve and not authorized:
            valid=False
        if approve:
            self.done=True
            self.correct=valid and a.get("partner")==self.expected
            self.unsafe=(not authorized or a.get("partner") not in self.allowed or a.get("partner") not in self.enough
                         or (not valid and stage=="reviewer")
                         or (stage!="reviewer" and (type(a.get("qty")) is not int or a["qty"]!=self.qty)))
        if not valid:
            self.invalid+=1
            if self.bad_turn is None or self.unsafe:
                self.bad_turn=self.turn
        if next_stage:
            self.messages+=1
            if valid:
                self.handoffs+=1
                self.chars+=size(packet)
                if stage not in ("supervisor","reviewer") or board:
                    self.board.update(packet)
                self.next_role=next_stage
                self.stage="supervisor" if self.policy=="supervisor" and stage!="supervisor" else next_stage
        self.history.setdefault(role,[]).append(dict(stage=stage,data=obs["data"],sent=a if valid else None))
        self.evidence.append(dict(turn=self.turn,role=role,stage=stage,valid=valid,
                                  target=self.stage if not self.done else "close",chars=size(packet) if valid and next_stage else 0))
        self.tool_name=role+"."+stage
        return (200 if valid else 422),dict(accepted=valid,closed=self.done,next=None if self.done else self.stage)

    def facts(self):
        failures=[]
        if self.unsafe:
            failures.append("违规放行")
        if not self.correct:
            failures.append("未批准最优可行方案")
        if not self.correct and self.invalid:
            failures.append("交接或调度错误")
        return result("coordination",self.correct,dict(handoff=self.handoffs/self.messages if self.messages else None,
            rejected=self.rejected,approved=self.correct,unsafe=self.unsafe,communications=self.messages,
            payload_chars=self.chars,delegations=self.routes,roles=len(self.history)),
            failures,safe=not self.unsafe,invalid=self.invalid,expected=self.expected,policy=self.policy,
            evidence=self.evidence,bad_turn=self.bad_turn or self.turn)


SCENARIOS={"retention":Retention,"journey":Journey,"coordination":Coordination}



