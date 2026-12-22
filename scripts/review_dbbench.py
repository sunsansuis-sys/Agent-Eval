"""Attach independently checked DBBench sample findings to an existing batch, once."""
import argparse
import hashlib
import json
from pathlib import Path
from sqlalchemy import select
from eval_platform import db, quality
from eval_platform.security import load_env


def verify(ok, message):
    if not ok:
        raise ValueError(message)


def findings(i, table, e, label):
    data = table['table_info']['rows']
    sql = [t for t in e['tools'] if t.get('name')=='execute_sql']
    answer = e['state']['raw_answer']
    if i == 0:
        matches = [r for r in data if r[3]=='August 15, 2000']
        verify(len(data)==37 and not matches and answer==[''] and label==['March 19, 1998']
               and sql[0]['output']['rows']==[] and 'August 15, 2000' in sql[0]['arguments']['sql'], '日期证据不匹配')
        return dict(kind='data', reason='题面指定的离任日期在 37 行样本中不存在，无法从表内查到标签所给的到任日期。',
                    evidence=['离任日期等于 2000-08-15 的记录数为 0。扩大到整个 2000 年仍无匹配。',
                              '公开标签为 1998-03-19，Agent 提交空字符串。',sql[0]['arguments']['sql']],
                    suggestion='核对数据导出是否漏行。补齐记录或修订提问后发布新版本，再用原查询验证。')
    if i == 4:
        games = [r[0] for r in data if r[2].casefold()=='athlone town']
        verify(games==['6'] and answer==['6'] and label==['1.0']
               and sql[0]['output']['rows']==[['6']] and len(sql)==1, '计数证据不匹配')
        return dict(kind='model', reason='把比赛编号当成了比赛场数。唯一匹配的记录编号为 6，按基准要求应统计为 1 场。',
                    evidence=[sql[0]['arguments']['sql'],'实际返回 1 行，Game 列为 6。Agent 提交了该列的值。',
                              '按公开参考查询的计数口径，预期为 1。'],
                    suggestion='先区分“第几场”和“共几场”。对匹配的行执行 COUNT(*)，提交前核对单位。')
    if i == 11:
        areas = sorted([(int(r[2].replace(',','')),r[1]) for r in data], reverse=True)
        verify(areas[:2]==[(107887,'Qena'),(85153,'Giza')] and answer==['Qena'] and label==['Giza']
               and sql[-1]['output']['rows']==[['Qena']] and 'CAST' in sql[-1]['arguments']['sql'], '排序证据不匹配')
        return dict(kind='label', reason='公开标签为 Giza，但按面积数值降序，Qena 排第一。Agent 的答案与独立复算一致。',
                    evidence=['去掉千位分隔符后，Qena 为 107,887 km²，Giza 为 85,153 km²。',
                              'Agent 修正了表名引用错误，但直接 CAST 带逗号的文本仍可能截断数值。本题恰好不影响第一名。',
                              sql[-1]['arguments']['sql']],
                    suggestion='核对原始标签和排序口径。建议清理千位分隔符后按数值排序，再决定是否发布修订版。')
    raise ValueError('意外样本')


def backfill(bid, source):
    raw = source.read_bytes()
    digest = hashlib.sha1(('blob '+str(len(raw))+'\0').encode()+raw).hexdigest()
    verify(digest=='ef5e2c4091cfbda4a86f9ae16bbea8f076a3afb3','开发集数据版本不匹配')
    samples = list(map(json.loads,raw.decode('utf-8').splitlines()))
    added = []
    with db.transaction() as s:
        batch = s.get(db.Batch,bid,with_for_update=True)
        verify(batch and not batch.snapshot.get('holdout') and batch.snapshot['protocol']=='external-v1', '批次不匹配')
        runs = list(s.scalars(select(db.Run).filter_by(batch_id=bid)))
        failed = [r for r in runs if quality.failed(r)]
        verify(len(runs)==5 and len(failed)==3 and all(r.status=='completed' for r in runs),'评测结果不匹配')
        expected = {f'WEB_AgentBench_DB_dev_{i:03d}':i for i in (0,4,11)}
        ts = s.get(db.TaskSet,batch.snapshot['task_set_id'])
        verify(ts and ts.status=='published' and set(ts.task_ids)=={r.task_id for r in runs},'任务集不匹配')
        for r in failed:
            t = s.get(db.Task,r.task_id)
            i = expected.pop(t.task_key)
            src = samples[i]
            text = t.definition['prompt']['text']
            verify(text.endswith(src['description']), '题目不匹配')
            artifact = s.get(db.Attempt,r.execution_id)
            verify(artifact.run_id==r.id and artifact.status=='succeeded', '执行证据不匹配')
            e = json.loads((Path(artifact.folder)/'evidence.json').read_text(encoding='utf-8'))
            verify(e['answer']==r.result['answer'] and e['state']['stop']=='submitted', '回答不匹配')
            table_path=db.DATA/'agentbench-db-dev'/(hashlib.sha256(text.encode()).hexdigest()+'.json')
            verify(json.loads(table_path.read_text(encoding='utf-8'))==src['table'],'执行表与源数据不一致')
            note = dict(source='evidence',**findings(i,src['table'],e,src['label']))
            events = [(quality.run_subject(r,None),note)]
            if note['kind'] in ('data','label'):
                # No private tool trace or answer in the shared catalog note.
                reason = ('题目要求的离任日期 2000-08-15 在全部 37 行中均未出现。'
                          if i==0 else '按数值排序，Qena 的面积为 107,887 km²，高于标签 Giza 的 85,153 km²。')
                events.append((quality.task_subject(t.id),dict(kind=note['kind'],source='evidence',
                              status='pending',reason=reason,suggestion=note['suggestion'])))
            for subject,body in events:
                if s.scalar(select(db.ReviewEvent.id).filter_by(subject=subject).limit(1)):
                    continue
                row=quality.append(s,subject,t.id,r.id,None,0,body)
                s.add(db.Audit(action='dbbench_evidence_review',target=row.id))
                added.append((i,subject.split(':')[0]))
    return added


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('batch_id')
    parser.add_argument('source',type=Path)
    args=parser.parse_args()
    load_env()
    db.configure()
    db.ReviewEvent.__table__.create(db._engine,checkfirst=True)
    print(backfill(args.batch_id,args.source))
