"""One fail-closed request ledger shared by every worker in an isolated campaign."""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import sqlite3
import time

MODEL = "deepseek-v4.1-flash-1214"
OUTPUT = 4096
EXTRA = {"enable_thinking": False, "max_tokens": OUTPUT}
KEY_REF = "${DASHSCOPE_API_KEY}"
BEIJING = timezone(timedelta(hours=8))
# One integer unit is one millionth of a yuan. Never reuse a USD ledger.
CNY = 1_000_000
CAP = 50 * CNY
LIMITS = {"screen": 8*CNY, "dev": 25*CNY, "hidden": CAP}
PRICES = {
    "version": "2026-12-17-bailian-beijing-v1", "currency": "CNY",
    "source": "https://help.aliyun.com/zh/model-studio/model-pricing",
    "basis": "每百万 Token，按北京闲时价比较，未扣缓存和免费额度。跨时段差额单列。",
    "rates": {MODEL: {"input": 1, "output": 4}},
    "peak_rates": {MODEL: {"input": 2, "output": 8}},
}


DAY_PRICES = dict(PRICES,version="2026-12-18-bailian-day-v2",rates=PRICES["peak_rates"],
                  basis="每百万 Token，北京忙时价对比。实际估算按响应时间结算，异常预留单列。")
DAY = False
CROSS = False
CONTEXT = False
CONTEXT_CAP = 20 * CNY
QWEN = "qwen3.8-flash"
CROSS_PRICES = dict(DAY_PRICES,version="2026-12-18-transfer-v1",
    rates={**DAY_PRICES["rates"], QWEN:{"input":0.8,"output":2.7}},
    basis="百炼北京每百万 Token，DeepSeek 按忙时价比较，Qwen 固定单价。账本按实际时段预估，按笔向上取整至微元。")
CONTEXT_PRICES = dict(CROSS_PRICES, version="context84-beijing-2026-v1",
    off_peak_rates={**PRICES["rates"], QWEN:CROSS_PRICES["rates"][QWEN]},
    basis="DeepSeek 按北京时间响应结束时段结算，Qwen 固定单价。账本含重试与异常预留。")

# State Council holiday schedules. Makeup working weekends are also off-peak.
HOLIDAYS = {
    2026: ((101,103),(215,223),(404,406),(501,505),(619,621),(925,927),(1001,1007)),
    2027: ((101,103),(205,213),(403,405),(501,505),(609,609),(915,915),(1001,1007)),
}


def activate_context():
    global CONTEXT
    activate_cross()
    CONTEXT = True
    LIMITS["context84"] = CAP


def activate_cross():
    global CROSS
    activate_day()
    CROSS=True
    LIMITS["transfer"]=CAP


def activate_day():
    # Called only from the separate paid rerun CLI and its isolated workers.
    global DAY
    DAY=True


def tariff():
    if CONTEXT:
        return CONTEXT_PRICES
    if CROSS:
        return CROSS_PRICES
    return DAY_PRICES if DAY else PRICES


class Pause(RuntimeError):
    pass


def endpoint():
    base = os.environ.get("QWEN_BASE_URL","").strip().removesuffix("/")
    if not re.fullmatch(
        r"https://(?:[a-z0-9][a-z0-9-]*\.cn-beijing\.maas\.aliyuncs|dashscope\.aliyuncs)"
        r"\.com/compatible-mode/v1", base
    ):
        raise Pause("请检查 QWEN_BASE_URL，仅允许百炼北京 HTTPS 兼容接口")
    return base


def now():
    return time.time()


def peak(timestamp):
    t = datetime.fromtimestamp(timestamp, BEIJING)
    md = t.month * 100 + t.day
    return (t.weekday() < 5 and (9 <= t.hour < 12 or 14 <= t.hour < 18)
            and not any(lo <= md <= hi for lo, hi in HOLIDAYS.get(t.year, ())))


def window_end(timestamp):
    if CONTEXT:
        if peak(timestamp):
            raise Pause("当前为百炼忙时，请在闲时启动或续跑")
        local = datetime.fromtimestamp(timestamp, BEIJING)
        end = timestamp + 8*3600
        for day in (local, local + timedelta(days=1)):
            for hour in (9,14):
                start = day.replace(hour=hour,minute=0,second=0,microsecond=0).timestamp()
                if start > timestamp and peak(start):
                    end = min(end, start - 300)
        if end <= timestamp:
            raise Pause("即将进入忙时，保留五分钟结算时间")
        return end
    if DAY:
        return timestamp + 8*3600
    local = datetime.fromtimestamp(timestamp, BEIJING)
    cutoff = local.replace(hour=7, minute=55, second=0, microsecond=0)
    if local.hour >= 22:
        cutoff += timedelta(days=1)
    if local >= cutoff:
        raise Pause("仅限北京时间 22:00 至次日 07:55 前启动和发送请求")
    return min(timestamp + 8*3600, cutoff.timestamp())


def charge(inputs, outputs, *, busy=False, model=MODEL):
    if model==QWEN:
        return (8*inputs+27*outputs+9)//10
    if model!=MODEL:
        raise Pause("未定价的模型")
    rate = PRICES["peak_rates" if busy else "rates"][MODEL]
    return rate["input"]*inputs + rate["output"]*outputs


@contextmanager
def write(path):
    conn = sqlite3.connect(path, timeout=15)
    try:
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            yield conn
    finally:
        conn.close()


def init(path, prior=0):
    deadline = window_end(now())
    with write(path) as c:
        c.execute("""CREATE TABLE IF NOT EXISTS calls (
            id INTEGER PRIMARY KEY, stage TEXT NOT NULL, worker TEXT NOT NULL,
            amount INTEGER NOT NULL, inputs INTEGER, outputs INTEGER, state TEXT NOT NULL,
            finished REAL, peak_extra INTEGER NOT NULL DEFAULT 0)""")
        c.execute("CREATE INDEX IF NOT EXISTS workers ON calls(worker)")
        c.execute("CREATE TABLE IF NOT EXISTS network (started REAL, retry_at REAL, probe INTEGER, failures INTEGER)")
        if not c.execute("SELECT 1 FROM network").fetchone():
            c.execute("INSERT INTO network VALUES (0,0,0,0)")
        c.execute("CREATE TABLE IF NOT EXISTS campaign (cap INTEGER NOT NULL, deadline REAL NOT NULL, tariff TEXT NOT NULL)")
        if not c.execute("SELECT 1 FROM campaign").fetchone():
            c.execute("INSERT INTO campaign VALUES (?,?,?)", (CAP, deadline, tariff()["version"]))
            if CROSS:
                c.execute("alter table calls add column model text")
            if DAY:
                c.execute("create table circuit (failures integer, until_time real, prior integer)")
                c.execute("insert into circuit values (0,0,?)",(prior,))


def campaign(c):
    if "tariff" not in {r[1] for r in c.execute("PRAGMA table_info(campaign)")}:
        raise Pause("旧账本不支持百炼人民币计费，禁止混用")
    cap, deadline, version = c.execute("SELECT cap,deadline,tariff FROM campaign").fetchone()
    if cap != CAP or version != tariff()["version"]:
        raise Pause("预算或价表版本不一致")
    return cap, deadline


def status(path):
    with write(path) as c:
        cap, deadline = campaign(c)
        n, cost, held, pending, extra = c.execute("""SELECT count(*),
            coalesce(sum(case when state='paid' then amount else 0 end),0),
            coalesce(sum(case when state!='paid' then amount else 0 end),0),
            count(case when state='pending' then 1 end), coalesce(sum(peak_extra),0) FROM calls""").fetchone()
        prior = c.execute("select prior from circuit").fetchone()[0] if DAY else 0
        net=c.execute("select started,retry_at,probe,failures from network").fetchone() if c.execute(
            "select 1 from sqlite_master where type='table' and name='network'").fetchone() else (0,0,0,0)
        offline=c.execute("select count(*) from calls where state='offline'").fetchone()[0]
        remaining = cap - prior - cost - held
        return dict(network=dict(started=net[0],retry_at=net[1],probe=net[2],failures=net[3],offline_calls=offline),
                    requests=n, currency="CNY", prior=prior/CNY, spent=cost/CNY, held=held/CNY, uncertain=pending,
                    peak_extra=extra/CNY, cap=cap/CNY, remaining=remaining/CNY, deadline=deadline,
                    usable=min(remaining, CONTEXT_CAP-cost-held if CONTEXT else remaining)/CNY,
                    deadline_beijing=datetime.fromtimestamp(deadline,BEIJING).isoformat())


def stop(path, reason):
    try:
        with path.with_name("STOP").open("x", encoding="utf8") as f:
            f.write(reason)
    except FileExistsError:
        pass


def reserve(path, stage, phase, worker, turns, size, model=MODEL):
    # UTF-8 payload bytes plus conservative message framing allowance.
    # This controls estimated spend, not the provider's billing system.
    amount = charge(size+4096, OUTPUT, busy=True,model=model)
    with write(path) as c:
        cap, deadline = campaign(c)
        spent = c.execute("SELECT coalesce(sum(amount),0) FROM calls").fetchone()[0]
        if path.with_name("STOP").exists() or now()>=deadline:
            raise Pause("已暂停或超时")
        started,retry_at,probe,failures=c.execute("SELECT * FROM network").fetchone()
        if started:
            if now()-started>=600:
                stop(path,"网络中断超过 10 分钟，保留现场")
                raise Pause("网络未恢复")
            if retry_at>now() or probe:
                raise Cooling(max(.5,retry_at-now()))
        if DAY:
            blocked,prior = c.execute("select until_time,prior from circuit").fetchone()
            if blocked>now():
                raise Cooling(blocked-now())
            if CONTEXT:
                if phase!="context84" or prior < 0:
                    raise Pause("上下文预算或阶段异常")
                cap=min(cap, prior+CONTEXT_CAP)
            spent+=prior
        attempts = c.execute("SELECT count(*) FROM calls WHERE worker=? and state not in ('held','denied','offline')", (worker,)).fetchone()[0]
        if path.with_name("STOP").exists():
            raise Pause("已暂停")
        timestamp = now()
        if timestamp>=deadline or ((CONTEXT or not DAY) and peak(timestamp)) or attempts>=turns or size>131072:
            stop(path, "时间、轮数或请求大小超限")
            raise Pause("时间、轮数或请求大小超限")
        if spent+amount>min(cap,LIMITS[phase]):
            stop(path, "请求预留将超出累计预算")
            raise Pause("预算不足")
        rid=c.execute("INSERT INTO calls(stage,worker,amount,state) VALUES (?,?,?,'pending')",
                      (stage,worker,amount)).lastrowid
        if CROSS:
            c.execute("UPDATE calls SET model=? WHERE id=?",(model,rid))
        if started:
            c.execute("UPDATE network SET probe=?",(rid,))
        return rid


def settle(path, rid, inputs, outputs):
    finished = now()
    if any(type(t) is not int or t<=0 for t in (inputs,outputs)):
        stop(path,"响应缺少有效用量，保留预留额")
        raise Pause("响应缺少有效用量")
    with write(path) as c:
        model=c.execute("select model from calls where id=?",(rid,)).fetchone()[0] if CROSS else MODEL
        cost = charge(inputs,outputs,busy=peak(finished),model=model)
        extra = cost - charge(inputs,outputs,model=model)
        row = c.execute("SELECT amount FROM calls WHERE id=? AND state='pending'",(rid,)).fetchone()
        if not row:
            raise Pause("请求记录缺失或已结算")
        c.execute("UPDATE calls SET amount=?,inputs=?,outputs=?,finished=?,peak_extra=?,state='paid' WHERE id=?",
                  (cost,inputs,outputs,finished,extra,rid))
        c.execute("update network set started=0,retry_at=0,probe=0,failures=0 where probe=?",(rid,))
        if DAY:
            c.execute("update circuit set failures=0")
        if extra and (not DAY or CONTEXT):
            stop(path,"响应进入忙时，已按忙时估算，请核对账单")
        over = cost>row[0] or outputs>OUTPUT
        if over:
            stop(path,"实际用量超过预留")
    if over:
        raise Pause("用量异常")


class Cooling(Exception):
    pass


def connection_failed(exc):
    """Only failures establishing a connection. Never replay a read/write or a TLS verification error."""
    import socket
    import ssl
    import errno
    found=False
    connecting=False
    seen=set()
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        # A TLS EOF under ConnectError is before the HTTP request. A bare EOF,
        # certificate failure or interruption after sending remains ambiguous.
        if type(exc).__name__ == "ConnectError":
            connecting=True
        handshake_eof = connecting and isinstance(exc,ssl.SSLEOFError)
        if (isinstance(exc,ssl.SSLError) and not handshake_eof) or type(exc).__name__ in (
                "ReadTimeout","ReadError","WriteError","WriteTimeout","RemoteProtocolError"):
            return False
        if (isinstance(exc,(socket.gaierror,ConnectionRefusedError)) or
            type(exc).__name__ in ("ConnectError","ConnectTimeout") or
            getattr(exc,"winerror",None) in (10051,10065) or
            getattr(exc,"errno",None) in (errno.ENETUNREACH,errno.EHOSTUNREACH)):
            found=True
        exc=exc.__cause__ or exc.__context__
    return found


def disconnected(path,rid):
    with write(path) as c:
        started,_,probe,failures=c.execute("select * from network").fetchone()
        t=now()
        delay=min(60,3*2**min(failures,5))
        c.execute("update calls set state='offline',amount=0,inputs=0,outputs=0,finished=? where id=? and state='pending'",(t,rid))
        c.execute("update network set started=?,retry_at=?,probe=?,failures=failures+1",
                  (started or t,t+delay,0 if probe==rid else probe))
    print(f"连接建立失败，{delay} 秒后允许一个请求探测恢复",flush=True)


def cooldown(path,rid,code,attempt):
    with write(path) as c:
        c.execute("update network set started=0,retry_at=0,probe=0,failures=0 where probe=?",(rid,))
        n=c.execute("select failures from circuit").fetchone()[0]+1
        # Retain full reservations for ambiguous 5xx, including recovered requests.
        if code==429:
            c.execute("update calls set state='denied',amount=0,inputs=0,outputs=0 where id=?",(rid,))
        else:
            c.execute("update calls set state='held' where id=?",(rid,))
        delay=(10 if code==429 else 3)*2**attempt
        c.execute("update circuit set failures=?,until_time=max(until_time,?)",(n,now()+delay))
        if n>=6 or attempt>=2:
            stop(path,f"接口连续异常 HTTP {code}，达到重试上限")
            return False
    return True


def install(provider,spec):
    path = Path(os.environ["EVAL_NIGHT_LEDGER"])
    stage,phase = os.environ["EVAL_NIGHT_STAGE"],os.environ["EVAL_NIGHT_PHASE"]
    cfg = spec["config"]
    base = endpoint()
    model = cfg["model"]["model_id"]
    if CONTEXT and (phase!="context84" or spec.get("scenario")!="context-v1"
                    or not spec.get("fixed_context") or spec.get("trials")!=1
                    or spec.get("harness",{}).get("seed")!=spec.get("scenario_seed")
                    or spec.get("protocol")!="probe-v1"):
        stop(path,"上下文任务、种子或预算阶段不匹配")
        raise Pause("上下文任务、种子或预算阶段不匹配")
    if (spec["protocol"] not in ("probe-v1","sourcing-v1") or cfg["judge"].get("enabled") is not False
            or spec.get("prices")!=tariff() or cfg["model"]["api_key"]!=KEY_REF
            or not os.getenv("DASHSCOPE_API_KEY") or provider.client.api_key!=os.getenv("DASHSCOPE_API_KEY")
            or model not in tariff()["rates"] or cfg["model"]["base_url"]!=base
            or str(provider.client.base_url).rstrip("/")!=base):
        stop(path,"百炼配置或评分协议不符")
        raise Pause("模型或评分协议不符")
    provider.client.max_retries = provider.max_retries = 0
    provider.client.timeout = 90.0
    provider.client._client.follow_redirects = False
    body=EXTRA
    if spec.get("harness",{}).get("concise"):
        if spec["protocol"]!="sourcing-v1" or spec["harness"].get("output_limit")!=1024:
            raise Pause("采购输出预算不符")
        body=dict(EXTRA,max_tokens=1024)
    original = provider.client.chat.completions.create
    def guarded(**kwargs):
        if (kwargs.get("model")!=model or kwargs.get("stream") is not True
            or kwargs.get("stream_options")!={"include_usage":True}
            or set(kwargs)-{"model","messages","temperature","extra_body","tools","stream","stream_options"}
            or kwargs.get("temperature")!=0 or kwargs.get("extra_body")!=body):
            stop(path,"请求参数漂移")
            raise Pause("请求参数漂移")
        size=len(json.dumps(kwargs,ensure_ascii=False).encode())
        attempt=0
        while True:
            while True:
                try:
                    rid=reserve(path,stage,phase,spec["id"],spec["max_turns"],size,model)
                    break
                except Cooling as wait:
                    time.sleep(min(2,max(.05,wait.args[0])))
            received=False
            usage=None
            try:
                for item in original(**kwargs):
                    if getattr(item,"usage",None) is not None:
                        usage=item.usage
                    received=True
                    yield item
                settle(path,rid,getattr(usage,"prompt_tokens",None),getattr(usage,"completion_tokens",None))
                return
            except BaseException as exc:
                code=getattr(exc,"status_code",None)
                if not received and code is None and connection_failed(exc):
                    disconnected(path,rid)
                    continue
                if DAY and not received and code in (429,500,502,503,504):
                    if cooldown(path,rid,code,attempt):
                        attempt+=1
                        print(f"HTTP {code}，按共享冷却时间退避，第 {attempt} 次重试",flush=True)
                        continue
                    raise
                stop(path,f"模型请求中断 {type(exc).__name__} {code or ''}，请对账")
                # Explicit pre-execution HTTP denials can be resumed without a paid replay.
                if not received and code in (400,401,403,404,429) and usage is None:
                    with write(path) as c:
                        c.execute("UPDATE calls SET amount=0,state='paid',inputs=0,outputs=0 WHERE id=? AND state='pending'",(rid,))
                raise
    provider.client.chat.completions.create=guarded
