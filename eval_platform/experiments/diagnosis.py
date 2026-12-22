"""Evidence-first alignment and rule-based hypotheses. No grader/model calls."""
from collections import Counter, defaultdict
from difflib import SequenceMatcher

FAMILIES = {
    "coding":"代码修复",
    "planning":"规划", "reasoning":"约束与计算", "selection":"工具选择",
    "execution":"工具执行", "memory":"记忆", "context":"上下文",
    "recovery":"异常恢复", "termination":"终止决策", "team":"角色协作",
    "environment":"运行环境", "grading":"评分", "unknown":"证据不足",
}
CODES = {
    "parameters":"execution", "unknown_tool":"selection", "tool_error":"execution",
    "infeasible":"reasoning", "suboptimal":"reasoning", "conflict":"recovery",
    "timeout":"recovery", "repeat":"planning", "missing_check":"planning",
    "duplicate_write":"recovery", "no_purchase":"termination", "budget":"termination",
    "output_limit":"context", "environment":"environment", "grading":"grading",
}


def arguments(step):
    return step.get("args"), (step.get("quote") or {}).get("lines")


def indices(left, right):
    """Min-edit alignment favours matching arguments when a tool repeats."""
    m,n=len(left),len(right)
    if (m+1)*(n+1) <= 90000:
        costs=[list(range(0,2*n+1,2))]
        for i,a in enumerate(left,1):
            row=[2*i]
            for j,b in enumerate(right,1):
                penalty=3 if a["name"]!=b["name"] else int(arguments(a)!=arguments(b))
                row.append(min(costs[-1][j-1]+penalty, costs[-1][j]+2, row[-1]+2))
            costs.append(row)
        i,j=m,n
        path=[]
        while i or j:
            if i and costs[i][j]==costs[i-1][j]+2:
                i-=1
                path.append((left[i],None))
            elif j and costs[i][j]==costs[i][j-1]+2:
                j-=1
                path.append((None,right[j]))
            else:
                i-=1
                j-=1
                path.append((left[i],right[j]))
        yield from reversed(path)
        return
    # Bound memory for exceptionally long traces.
    key=lambda steps:[s["name"] for s in steps]
    matcher=SequenceMatcher(None,key(left),key(right))
    for tag,i,j,k,l in matcher.get_opcodes():
        for off in range(max(j-i,l-k)):
            a=left[i+off] if i+off<j else None
            b=right[k+off] if k+off<l else None
            yield a,b


def align(left, right):
    rows=[]
    for a,b in indices(left,right):
        if not a or not b:
            kind="added" if b else "removed"
        elif a["name"]!=b["name"]:
            kind="action"
        elif arguments(a)!=arguments(b):
            kind="arguments"
        elif any(a.get(f)!=b.get(f) for f in ("status","outcome","quote","allocation")):
            kind="outcome"
        else:
            kind="same"
        rows.append(dict(kind=kind,left=a,right=b))
    return rows


def diagnose(run):
    if run.get("passed") is True or run.get("status") in (
            "queued","executing","grading","waiting_grading","cancelled"):
        return None
    tools=run.get("steps",run.get("tools",[]))
    facts=run.get("business") or {}
    by_event={s["event"]:s for s in tools}
    findings=run.get("findings",[])
    def reason(family, code, summary, event=None, refs=None):
        step=by_event.get(event,{})
        return dict(family=family,label=FAMILIES[family],code=code,summary=summary,
                    event=event,turn=step.get("turn"),tool=step.get("name"),evidence=refs or ([event] if event else []))
    if run.get("passed") is None:
        grading=run.get("status")=="grading_error"
        return reason("grading" if grading else "environment",run.get("status") or "missing",
                      "评分异常，需先补评" if grading else "执行未完成，不计为模型失败")
    # A failed run may contain recovered faults. Prefer specific, uncorrected behaviour.
    optimum=None
    for step in tools:
        quote=step.get("quote") or {}
        if (optimum is not None and step["name"] in ("list_offers","quote_plan")
                and facts.get("actual") is None and
                (not step.get("turn") or step["turn"]!=by_event[optimum].get("turn"))):
            return reason("termination","search_after_optimum","已获得最低可行报价，仍继续搜索且未成交",
                          step["event"],[optimum,step["event"]])
        if (optimum is None and facts.get("kind")=="sourcing" and step["name"]=="quote_plan" and quote.get("feasible")
                and quote.get("confirmed") is not False and quote.get("total")==facts.get("expected")):
            optimum=step["event"]
    writes=[s for s in tools if s["name"] in ("reserve","submit_plan")]
    if facts.get("duplicate") and len(writes)>1:
        return reason("recovery","duplicate_write","审计确认重复写入或提交尝试",writes[1]["event"],
                      [w["event"] for w in writes])
    kind=facts.get("kind")
    if kind=="coding" and facts.get("findings"):
        finding=facts["findings"][0]
        step=next((s for s in tools if s.get("turn")==finding["turn"]),{})
        refs=[s["event"] for s in tools if s.get("turn")==finding["turn"]
              or (s.get("turn",0)>finding["turn"] and s["name"] in ("code.test","code.submit"))]
        note="，提交前未复测最终版本" if facts["submitted"] and not facts["checked"] else ""
        return reason("coding",finding["code"],finding["description"]+note,step.get("event"),refs)
    if kind=="context":
        step=next((s for s in tools if s.get("turn")==facts.get("bad_turn")),tools[-1] if tools else {})
        failure=(facts.get("failures") or ["缺少证据"])[0]
        family="selection" if not facts["metrics"]["acquired"] else "context" if "缺少" in failure else "execution"
        return reason(family,failure,failure,step.get("event"))
    if kind in ("retention","journey","coordination"):
        family={"retention":"memory","journey":"recovery","coordination":"team"}[kind]
        failure=(facts.get("failures") or ["预算耗尽"])[0]
        step=next((s for s in tools if s.get("turn")==facts.get("bad_turn")),tools[-1] if tools else {})
        return reason(family,failure,failure,step.get("event"))
    if kind in ("memory","team","horizon"):
        error=next((s for s in tools if s["status"]>=400 and s["status"]!=504),None)
        last=tools[-1] if tools else {}
        failure=(facts.get("failures") or ["未完成任务"])[0]
        family={"memory":"memory","team":"team","horizon":"recovery" if error else "planning"}[kind]
        return reason(family,failure,failure,(error or last).get("event"))
    for i,s in enumerate(tools):
        if s.get("unknown_tool"):
            return reason("selection","unknown_tool","选择了未注册的工具",s["event"])
        if s["name"]=="reserve" and s["status"] in (409,504):
            following=next((t for t in tools[i+1:] if t["name"]!="answer"),None)
            if not following or following["name"]!="check_order":
                return reason("recovery","missed_refresh","写入结果不确定，未先回查订单",
                              (following or s)["event"],[s["event"]]+([following["event"]] if following else []))
    for code in ("suboptimal","missing_check","output_limit","parameters","infeasible","repeat",
                 "no_purchase","budget","environment","conflict","timeout","tool_error","grading"):
        for f in findings:
            if f["code"]!=code:
                continue
            refs=f.get("events",[])
            event=refs[-1] if refs else None
            if code in ("parameters","timeout","conflict","tool_error") and any(
                    x["event"]>(event or 0) and x["name"]==by_event.get(event,{}).get("name")
                    and x["status"]<400 for x in tools):
                continue
            candidate=reason(CODES[code],code,f["summary"],event,refs)
            if f.get("attempt"):
                candidate["attempt"]=f["attempt"]
            return candidate
    return reason("unknown","unknown","未找到足够的行为证据")


def analyse(entries):
    clusters=defaultdict(list)
    families=Counter()
    for entry in entries:
        left,right=entry["baseline"],entry["candidate"]
        rows=align(left.get("steps",left.get("tools",[])),right.get("steps",right.get("tools",[])))
        entry["alignment"]=rows
        entry["first_difference"]=next((i for i,row in enumerate(rows) if row["kind"]!="same"),None)
        for side,run in (("baseline",left),("candidate",right)):
            d=diagnose(run)
            run["diagnosis"]=d
            if not d:
                continue
            families[d["label"]]+=1
            # A deterministic, inspectable cluster signature. No sensitive arguments.
            signature=(d["family"],d["code"],d["tool"])
            clusters[signature].append(dict(key=entry["key"],side=side,event=d["event"]))
    groups=[dict(family=family,label=FAMILIES[family],code=code,tool=tool,count=len(members),members=members)
            for (family,code,tool),members in clusters.items()]
    return dict(count=sum(families.values()),families=dict(families),
                clusters=sorted(groups,key=lambda g:-g["count"]),taxonomy=FAMILIES)


def intervention(pairs, plan):
    failures=sum(not a["passed"] for a,b in pairs)
    passes=len(pairs)-failures
    fixed=sum(not a["passed"] and b["passed"] for a,b in pairs)
    lost=sum(a["passed"] and not b["passed"] for a,b in pairs)
    return dict(reused_turns=plan["source"]["turn"]-1,prefix=plan["source"].get("prefix"),
                paired=len(pairs),fixed=fixed,lost=lost,
                failures=failures,passes=passes,repair_rate=fixed/failures if failures else None,
                regression_rate=lost/passes if passes else None)

