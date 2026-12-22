"""Reconcile the recorded sample, without changing a task, an answer or a grade."""
import argparse
import hashlib
import json
from decimal import Decimal, InvalidOperation
from pathlib import Path
from sqlalchemy import select
from eval_platform import db, quality, verifier
from eval_platform.security import load_env
from scripts.review_dbbench import verify, findings

BATCH = '9f60cf887a074a4eb1c2951f2d394ae7'


def normalized(values):
    def number(v):
        try:
            return str(int(Decimal(v))) if Decimal(v) == int(Decimal(v)) else v
        except (InvalidOperation, ValueError):
            return v
    return json.dumps(sorted({number(v) for v in values}), ensure_ascii=False, separators=(',', ':'))


def reconcile(source):
    raw = source.read_bytes()
    digest = hashlib.sha1(('blob '+str(len(raw))+'\0').encode()+raw).hexdigest()
    verify(digest=='ef5e2c4091cfbda4a86f9ae16bbea8f076a3afb3','开发集版本不匹配')
    samples = list(map(json.loads, raw.decode('utf-8').splitlines()))
    with db.transaction() as s:
        batch = s.get(db.Batch, BATCH, with_for_update=True)
        verify(batch and batch.snapshot['protocol']=='external-v1', '未找到原始外部批次')
        runs = list(s.scalars(select(db.Run).filter_by(batch_id=BATCH).order_by(db.Run.id).with_for_update()))
        verify(len(runs)==5 and all(r.status=='completed' for r in runs), '批次已变化')
        if s.scalar(select(db.Audit).filter_by(action='reconcile_dbbench_v1',target=BATCH)):
            return '已复核，保留后续人工决定'
        verified = verifier.verify_saved(s,batch,runs,None)
        seen = set()
        for r in runs:
            task = s.get(db.Task,r.task_id)
            report = verified[r.id]
            verify(report['status']=='matched' and not report['controls']['faults']
                   and report['controls']['tested']==1, '评分证据不一致')
            ref = report['reference']
            i = ref['sample']
            seen.add(i)
            src = samples[i]
            prompt = '\n'.join(title+': '+src[k] for k,title in [
                ('evidence','Evidence about the question'),
                ('add_description','Additional table information about the question'),
                ('description','Question')] if src.get(k))
            verify(task.task_key==f'WEB_AgentBench_DB_dev_{i:03d}' and task.definition['prompt']['text']==prompt,
                   '任务版本不匹配')
            artifact = s.get(db.Attempt,r.execution_id)
            evidence = json.loads((Path(artifact.folder)/'evidence.json').read_text(encoding='utf-8'))
            verify(evidence['state']['stop']=='submitted' and
                   normalized(evidence['state']['raw_answer']) == evidence['answer'] and
                   normalized(src['label']) == r.result['criteria'][0]['value'] and
                   r.result['passed'] == (normalized(src['label']) == evidence['answer']) == (i in (7,14)),
                   '原始标签或提交值不一致')
            verify(ref['status']==('conflict' if i in (0,11) else 'ok'), '独立复算不符合预期')
            if i in (7,14):
                continue
            note = findings(i,src['table'],evidence,src['label'])
            if i == 4:
                continue
            subject = quality.task_subject(task.id)
            previous = quality.records(s,[subject])[subject]
            verify(len(previous)==1 and previous[0]['source']=='evidence' and previous[0]['status']=='pending'
                   and previous[0]['run_id']==r.id and previous[0]['kind']==note['kind'], '已有其他复核决定，停止更新')
            reason = ('已核对公开源表和导入表。37 行均不满足题面离任日期，无法从样本得出 1998-03-19。'
                      if i==0 else '已核对公开源表和导入表。去掉千位逗号后，Qena 面积 107,887 km² 大于 Giza 的 85,153 km²，原标签与数值最大值冲突。')
            quality.append(s,subject,task.id,r.id,None,1,dict(source='evidence',status='confirmed',
                           reason=reason,suggestion=note['suggestion'],kind=note['kind']))
        verify(seen=={0,4,7,11,14},'样本范围不匹配')
        summary=quality.scorecard(runs,quality.batch_notes(s,batch,runs,[]))
        verify(summary['counted']==3 and summary['passed']==2 and not summary['pending'],'汇总结果异常')
        s.add(db.Audit(action='reconcile_dbbench_v1',target=BATCH))
        return summary


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('source', type=Path)
    args=parser.parse_args()
    load_env()
    db.configure()
    print(reconcile(args.source))
