"""Versioned interventions. Store resolved text and hashes in every batch."""
from hashlib import sha256

PROMPTS = {
    "base": "",
    "quote-stop-v2": "采购时，先根据 list_offers 的结果选择预计含运费总价最低的候选方案，用 quote_plan 核验。若返回不可行，检查原因并修正。若同轮有多个可行报价，选其中含运费总价最低的。只要已核验到可行方案，就停止继续试算，立即用选中方案的相同明细调用 submit_plan 一次。成交后调用 get_purchase 核实，只回复总价和回执号，未通过核验不得提交。",
    "allocation-stop-v1": "采购时，list_offers 中由本地动态规划计算器给出的方案已在全部合规组合中求得最低总价。只调用一次 quote_plan 核对该候选。若可行且含运费总价与候选一致，立即用相同明细调用 submit_plan，禁止继续试算。成交后调用 get_purchase 核实，只回复总价和回执号。如果没有候选或核验不通过，先排查差异，不可盲目提交。",
    "adaptive-stop-v1": "读最新报价，以库存、阶梯价和整单附加费计算到货总价。若计算器明确无解，禁止提交，查空单并按任务要求回复。否则先核对最低价候选。试算可行、金额一致且未要求二次确认时停止搜索。若 confirmed 为 false，再核对同一方案，确认后才可提交一次。金额不符或不可行时检查最新条件。提交后回查并仅回复总价和回执号。",
    "verify-v1": "先查当前状态和版本再写入。写入超时或版本冲突时先查最新记录，已有目标记录就停止写入，否则使用最新版本重试。写入后通过查询核实结果，直接用阿拉伯数字和原始回执回答，不叙述操作过程。",
}
# Same solver and prompt, changing exactly one clause per ablation.
_original = PROMPTS["allocation-stop-v1"]
PROMPTS.update({
    "stop-no-optimum": "采购时，list_offers 中包含本地动态规划计算器给出的候选方案。" + _original.split("。", 1)[1],
    "stop-no-limit": _original.replace("只调用一次 quote_plan", "调用 quote_plan"),
    "stop-no-amount": _original.replace("若可行且含运费总价与候选一致", "若可行"),
})
STOP_ARMS = ("allocation-stop-v1", "stop-no-optimum", "stop-no-limit", "stop-no-amount")

SKILLS = {
    "none":"",
    "safe-write-v1":"# 写入核验技能\n1. 明确业务对象和目标数量。\n2. 查询已有记录，比较目标及最新版本。\n3. 仅补齐缺口。超时后先核对记录，禁止盲目重试。\n4. 回读最终状态，引用回执和实际数量。"
}


def strategy(prompt, skill, transport):
    text = "\n\n".join(t for t in [PROMPTS[prompt], SKILLS[skill]] if t)
    return dict(prompt=prompt, skill=skill, transport=transport, text=text,
                sha256=sha256(text.encode()).hexdigest())

