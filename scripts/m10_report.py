"""Build the local Markdown appendix from completed paired runs. No network access."""
from contextlib import closing
from pathlib import Path
import json
import sqlite3

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / ".local-tmp" / "n10"
MODELS = {"qwen3.8-flash": "Qwen", "deepseek-v4.1-flash-1214": "DeepSeek"}
STAGES = {"x_context": ("动态上下文", 6, 3), "x_purchase": ("压力采购", 12, 2),
          "x_coding": ("历史 Issue", 13, 2)}


def read(path):
    return json.loads(path.read_bytes())


def check(test, reason):
    if not test:
        raise ValueError(reason)


def label(cell):
    return cell["harness"]["label"].removeprefix("Native · ")


def pct(x):
    return f"{x*100:+.1f}" if x else "0.0"


def effect(interval):
    return f"{pct(interval['point'])} [{pct(interval['low'])}, {pct(interval['high'])}]"


def count(cell, keys):
    return f"{sum(cell['runs'][k]['passed'] for k in keys)}/{len(keys)}"


def validate(stage, data):
    _, size, width = STAGES[stage]
    cells = data["cells"]
    keys = sorted(cells[0]["runs"])
    check(len(keys) == size and len(cells) == width*2, stage+" 数量不匹配")
    check(len({k.rsplit(':', 1)[0] for k in keys}) == size, "任务重复")
    for i, c in enumerate(cells):
        check(c["model"] == list(MODELS)[i//width] and c["harness"] == cells[i%width]["harness"],
              stage+" 模型或对照策略不匹配")
        check(sorted(c["runs"]) == keys and c["valid"] == size and
              all(type(r["passed"]) is bool for r in c["runs"].values()), stage+" 缺少可配对结果")
    return keys


def metered_usage(stage, cell):
    """Count only metered requests for the final execution, including failed grades."""
    rates = cell["prices"]["rates"][cell["model"]]
    inputs = outputs = 0
    with closing(sqlite3.connect((DATA/"budget.sqlite").as_uri()+"?mode=ro", uri=True)) as db:
        for run in cell["runs"].values():
            i, o = db.execute("""SELECT sum(inputs), sum(outputs) FROM calls
                WHERE worker=? AND model=? AND stage=? AND state='paid'""",
                (run["attempt"], cell["model"], stage)).fetchone()
            check(i and o and run["tokens"] in (None, i+o), "执行用量与账本不一致")
            inputs += i
            outputs += o
    return inputs+outputs, (inputs*rates["input"]+outputs*rates["output"])/1e6


def comparison(stage, data):
    keys = validate(stage, data)
    cells = data["cells"]
    out = [f"## {STAGES[stage][0]}", "",
           f"[原始分组及配对结果](../.local-tmp/n10/reports/{stage}.json)", "",
           "| 模型 | 策略 | 通过 | Token | 估算元 | 每次通过耗费元 |",
           "|---|---|---:|---:|---:|---:|"]
    for c in cells:
        n = sum(r["passed"] for r in c["runs"].values())
        tokens, cost = metered_usage(stage, c)
        per = f"{cost/n:.5f}" if n else "—"
        total = f"{cost:.5f}"
        out.append(f"| {MODELS[c['model']]} | {label(c)} | {count(c, keys)} | {tokens:,} | {total} | {per} |")
    out.extend(["", "| 策略变化 | Qwen 改善/退化 | Qwen 变化 | DeepSeek 改善/退化 | DeepSeek 变化 | 两模型变化之差 |",
                "|---|---:|---:|---:|---:|---:|"])
    for t in data["transfer"]:
        a, b = t["models"]
        change = (t["before"]+" → "+t["after"]).replace("Native · ", "")
        out.append(f"| {change} | {a['wins']}/{a['losses']} | {effect(a['interval'])} | "
                   f"{b['wins']}/{b['losses']} | {effect(b['interval'])} | {effect(t['first_minus_second'])} |")
    out.append("")
    if stage == "x_context":
        out += ["| 场景 | Qwen 滑窗 / 结构 / 校验 | DeepSeek 滑窗 / 结构 / 校验 |", "|---|---|---|"]
        for k in sorted(keys, key=lambda k: cells[0]["runs"][k]["business"]["family"]):
            family = cells[0]["runs"][k]["business"]["family"]
            marks = ["过" if c["runs"][k]["passed"] else "未过" for c in cells]
            out.append(f"| {family} | {' / '.join(marks[:3])} | {' / '.join(marks[3:])} |")
    if stage == "x_purchase":
        out += ["| 模型 | 策略 | 有解 | 无解 | 已回查 |", "|---|---|---:|---:|---:|"]
        feasible = {k for k in keys if cells[0]["runs"][k]["business"]["feasible_count"]}
        for c in cells:
            check(feasible == {k for k in keys if c["runs"][k]["business"]["feasible_count"]}, "采购可行性不一致")
            verified = sum(bool(v["business"]["verified"]) for v in c["runs"].values())
            out.append(f"| {MODELS[c['model']]} | {label(c)} | {count(c, feasible)} | "
                       f"{count(c, set(keys)-feasible)} | {verified}/{len(keys)} |")
    if stage == "x_coding":
        out += coding(cells, keys)
    return out+[""]


def coding(cells, keys):
    def history(c, k):
        return c["runs"][k]["business"]["historical"]
    old = read(DATA.parent/"n9/reports/swe.json")["cells"][0]
    seen = {history(old, k)["id"] for k in old["runs"]}
    prior = {k for k in keys if history(cells[0], k)["id"] in seen}
    check(len(seen) == len(prior) == 3 and len({history(cells[0], k)["issue"] for k in keys}) == 13, "历史样本不匹配")
    out = ["| 模型 | 策略 | 复测 3 题 | 新增 10 题 | 显式提交 | 非法动作次数 |",
           "|---|---|---:|---:|---:|---:|"]
    for c in cells:
        biz = [x["business"] for x in c["runs"].values()]
        out.append(f"| {MODELS[c['model']]} | {label(c)} | {count(c, prior)} | {count(c, set(keys)-prior)} | "
                   f"{sum(bool(x['submitted']) for x in biz)}/13 | {sum(x['invalid'] for x in biz)} |")
    out += ["", "按原始 Issue 链接核对。失败格展示诊断代码，可能有多个原因。", "",
            "| 来源 | Issue | Qwen 原策略 | Qwen 加校验及提示 | DeepSeek 原策略 | DeepSeek 加校验及提示 |",
            "|---|---|---|---|---|---|"]
    for k in sorted(keys, key=lambda k: (k not in prior, history(cells[0], k)["id"])):
        h = history(cells[0], k)
        row = ["复测" if k in prior else "新增", f"[{h['repo']} #{h['issue'].split('/')[-1]}]({h['issue']})"]
        for c in cells:
            check(history(c, k)["id"] == h["id"], "题目错配")
            run = c["runs"][k]
            x = run["business"]
            reason = ", ".join(dict.fromkeys(f["code"] for f in x["findings"]))
            row.append("通过" if run["passed"] else ("未提交" if not x["submitted"] else "未过") + (" · "+reason if reason else ""))
        out.append("| "+" | ".join(row)+" |")
    return out


def ledger():
    with closing(sqlite3.connect((DATA/"budget.sqlite").as_uri()+"?mode=ro", uri=True)) as db:
        cap, = db.execute("SELECT cap FROM campaign").fetchone()
        prior, = db.execute("SELECT prior FROM circuit").fetchone()
        check(not db.execute("SELECT 1 FROM calls WHERE state='pending'").fetchone(), "尚有未结算请求")
        rows = db.execute("""SELECT model, SUM(state='paid' and inputs>0), SUM(inputs), SUM(outputs),
            SUM(CASE WHEN state='paid' THEN amount ELSE 0 END), SUM(CASE WHEN state!='paid' THEN amount ELSE 0 END)
            FROM calls GROUP BY model""").fetchall()
        retries = db.execute("""SELECT COUNT(*), COUNT(next.finished), MAX(next.finished-a.finished)
            FROM calls a LEFT JOIN calls next ON next.id=(SELECT MIN(id) FROM calls
            WHERE worker=a.worker AND state='paid' AND inputs>0 AND id>a.id) WHERE a.state='offline'""").fetchone()
    used = sum(row[4]+row[5] for row in rows)
    out = ["## 账本核对", "", "| 被测模型 | 返回用量的请求 | 输入 Token | 输出 Token | 估算元 | 额外预留元 |",
           "|---|---:|---:|---:|---:|---:|"]
    for m,n,i,o,paid,held in rows:
        out.append(f"| {m} | {n:,} | {i:,} | {o:,} | {paid/1e6:.6f} | {held/1e6:.6f} |")
    n, ok, delay = retries
    out += ["", f"前两轮占用 {prior/1e6:.6f} 元，本轮占用 {used/1e6:.6f} 元，"
            f"累计 {(prior+used)/1e6:.6f} 元，余额 {(cap-prior-used)/1e6:.6f} 元。费用以百炼账单为准。",
            "", f"建立连接失败 {n} 次，随后在同一次执行中取得用量记录 {ok} 次。"
            + (f"最长间隔 {delay:.1f} 秒，含请求响应时间。" if delay else "")
            + "多次连接失败可能属于同一段断网。", ""]
    return out, used


def archive(stage, data):
    """Allow-list public fields. Never include prompts, private tests or endpoints."""
    keys = validate(stage, data)
    cells = data["cells"]
    old = read(DATA.parent/"n9/reports/swe.json")["cells"][0]
    seen = {v["business"]["historical"]["id"] for v in old["runs"].values()}
    tasks = []
    for num, key in enumerate(keys, 1):
        x = cells[0]["runs"][key]["business"]
        url = ""
        if stage == "x_coding":
            h = x["historical"]
            url = h["issue"]
            check(url.startswith(("https://code.djangoproject.com/ticket/", "https://github.com/")), "Issue 地址异常")
            name = h["repo"]+" #"+url.split("/")[-1]
            group = "复测" if h["id"] in seen else "新增"
        elif stage == "x_purchase":
            name = x["order"]
            group = "有解" if x["feasible_count"] else "无解"
        else:
            name = x["family"]
            group = "动态修订"
        tasks.append(dict(name=name, group=group, url=url,
                          passed=[c["runs"][key]["passed"] for c in cells]))
    arms = []
    for c in cells:
        tokens, cost = metered_usage(stage, c)
        arms.append(dict(model=MODELS[c["model"]], label=label(c), tokens=tokens, cost=cost,
                         submitted=sum(bool(x["business"].get("submitted")) for x in c["runs"].values()),
                         invalid=sum(x["business"].get("invalid", 0) for x in c["runs"].values())))
    return dict(title=STAGES[stage][0], tasks=sorted(tasks, key=lambda x: (x["group"], x["name"])),
                arms=arms, width=STAGES[stage][2],
                effects=[dict(before=x["before"].replace("Native · ", ""), after=x["after"].replace("Native · ", ""),
                              intervals=[effect(m["interval"]) for m in x["models"]]) for x in data["transfer"]])


def main():
    out = ["# M10 双模型配对实验明细", "",
           "每个任务在每个组合执行一次。通过率变化和区间均以百分点计，差值按 Qwen 减 DeepSeek 计算。"
           "按任务做 2,000 次配对 Bootstrap，差值全部相同时使用保守的 Hoeffding 界。"
           "区间为单项 95% 区间，未校正多重比较。分组成本按最终执行 ID 关联请求账本，用有计量记录的 Token 和统一价表核算，账本包括重试和预留。", ""]
    public = {}
    total = 0
    for stage in STAGES:
        data = read(DATA/"reports"/f"{stage}.json")
        out += comparison(stage, data)
        public[stage] = archive(stage, data)
        total += round(data["budget_with_retries_cny"]*1e6)
    account, used = ledger()
    check(total == used, "阶段账本之和不匹配")
    target = ROOT/"docs"/"M10双模型实验明细.md"
    target.write_text("\n".join(out+account), encoding="utf8")
    (target.parent/"M10-public.json").write_text(
        json.dumps(public, ensure_ascii=False, indent=2)+"\n", encoding="utf8")
    print(target)


if __name__ == "__main__":
    main()

