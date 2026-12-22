"""Independent calculations for the five pinned DBBench dev prompts.
Only read known tables. Never execute SQL supplied by the model or the dataset.
"""
import hashlib
import json
from . import db

# Prompt and table SHA-256 from AgentBench dev.jsonl blob ef5e2c4091cf.
SAMPLES = {
    '2ad080078e9e8e8cb7ff47ea4a89ba369751d090755ff0f5414fb4b96f2de13d':
        (0, '62ac734f3e98987b2e154b66b73c1841e7e4af6fc8c5037bd6d0902e0f1dc9a6'),
    'c11f1859a9b389ecd7701505bb7793a34dec0d248779e8229971bc0b139b6021':
        (4, '540dd5d56466ae103f72199f2b2dfc47907e1c6436f5918f16b4711838940dcb'),
    '1dce8a8bf41bdafaf50d93fc80fe5fdbd67f04eeae0beedcf99712b984885594':
        (7, '1e64da5fabd38212772cd3f8ef2768cd0536a9c3a9635f4ffe158f7c1bce7831'),
    'e9e7b28b31e9d534393c348da3c6eb214600e37a34cc68f4a54dfe3fbc332ec7':
        (11, '1095ca0d86b5cd596989a33d2af3913f3b73af1eda5c631b2ac63882ff9ea270'),
    '7a2f10172a3d458d22997047d2cfcf80eaf40ce80b4c18ec0b6f56eab6f421b3':
        (14, '778cdf507a09ea376c960fcb6b8dfabbf64c6905f9a4fe363504084c34c792df'),
}


def calculate(i, rows):
    if i == 0:
        dates = [r[2] for r in rows if r[3] == 'August 15, 2000']
        return dates, f'共 {len(rows)} 行，离任日期为 2000-08-15 的记录有 {len(dates)} 条。'
    if i == 4:
        games = [r[0] for r in rows if r[2].casefold() == 'athlone town' and r[0] is not None]
        return [str(len(games))], f'按参考查询统计 Athlone Town 的比赛场数为 {len(games)}，比赛编号为 {", ".join(games)}。'
    if i == 7:
        scores = sorted({r[3] for r in rows if r[4] == '2–1' and r[5].casefold() == 'friendly' and float(r[0]) < 17})
        return scores, '按赛果、比赛类型和进球序号筛选，比分为 ' + '、'.join(scores) + '。'
    if i == 11:
        (a, first), (b, second) = sorted(((int(r[2].replace(',', '')), r[1]) for r in rows), reverse=True)[:2]
        return [first], f'去除千位分隔符后按数值排序，{first} 为 {a:,} km²，超过 {second} 的 {b:,} km²。'
    if i == 14:
        total = sum(int(r[5]) for r in rows if r[6] == '£8.5m')
        return [str(total)], f'筛选转会费 £8.5m 后，Ends 列合计为 {total}。'
    raise ValueError('未知样本')


def reference(prompt, rubric, evidence=None):
    key = hashlib.sha256(prompt.encode()).hexdigest()
    if key not in SAMPLES:
        return None
    i, digest = SAMPLES[key]
    try:
        table = json.loads((db.DATA/'agentbench-db-dev'/(key+'.json')).read_text(encoding='utf-8'))
        if hashlib.sha256(json.dumps(table, sort_keys=True, ensure_ascii=False).encode()).hexdigest() != digest:
            raise ValueError()
        values, reason = calculate(i, table['table_info']['rows'])
    except (OSError, ValueError, RecursionError):
        return dict(status='error', reason='DBBench 样本表缺失或与公开版本不符，无法复算。')
    rules = rubric['rules']
    if len(rules) != 1 or rules[0]['kind'] != 'exact':
        return dict(status='partial', reason=reason+'自定义规则需人工核对。')
    expected = json.dumps(values, ensure_ascii=False, separators=(',', ':'))
    status = 'ok' if values and expected == rules[0]['value'] else 'conflict'
    if status == 'conflict':
        reason += '题面条件无匹配记录。' if not values else '复算值与绑定答案不一致。'
    if evidence and values:
        reason += '提交值与复算值一致。' if evidence['answer'].strip() == expected else '提交值与复算值不一致。'
    return dict(status=status, reason=reason, sample=i)
