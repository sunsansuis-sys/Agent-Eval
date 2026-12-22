import {useState} from 'react';
import './quality.css';

type Row = Record<string,any>;
const rate=(n:number|null)=>n==null?'—':(100*n).toFixed(1)+'%';
const labels:Record<string,string>={matched:'评分一致',mismatch:'评分不一致',partial:'部分复验',unavailable:'无法复验',
  ok:'通过',error:'异常',warning:'提醒',conflict:'参考答案冲突'};
function Tag({state,reference=false}:{state:string;reference?:boolean}){
  const color=['ok','matched'].includes(state)?'cleared':['error','mismatch','conflict'].includes(state)?'confirmed':'pending';
  return <span className={'qa-pill qa-'+color}>{reference&&state==='ok'?'参考答案一致':labels[state]}</span>
}
export function Preflight({report}:{report:Row}){
  return <div className="qa qa-checks" role="status">
    <div className="qa-title"><strong>{report.ready?'自检完成':'自检未通过'}</strong>
      <small>{new Date(report.created).toLocaleString()} · 仅检查服务连接，不验证推理、鉴权或工具实际运行</small></div>
    {report.checks.map((x:Row,i:number)=><div key={i} className="qa-check">
      <Tag state={x.status}/><b>{x.name}</b><span>{x.reason}</span>
    </div>)}
  </div>
}
export function Verification({batch,api,refresh}:{batch:Row;api:(path:string,method?:string)=>Promise<any>;refresh:()=>Promise<void>}){
  const [busy,setBusy]=useState(false),[error,setError]=useState(''),[expanded,toggle]=useState(false);
  const d=batch.scorecard;
  if(!d)return null;
  const snap=batch.snapshot, external=snap.protocol==='external-v1';
  const rows:Row[]=[...batch.runs].sort((a,b)=>a.name.localeCompare(b.name,'zh',{numeric:true})||a.trial-b.trial);
  const checked=rows.filter(r=>r.verification);
  const changed=checked.filter(r=>r.verification.status==='mismatch').length;
  const verify=async()=>{
    setBusy(true);setError('');
    try{
      await api('/external/evaluations/'+batch.id+'/verify','POST');
      await refresh();toggle(true);
    }catch(e){setError((e as Error).message)}finally{setBusy(false)}
  };
  return <section className="qa qa-panel">
    <div className="qa-title"><h2>双口径成绩</h2>
      <small>{batch.valid+batch.errors<batch.total?'按当前已评分记录统计':'按已评分记录统计'}</small>
      {rows.some(r=>r.reviewable)&&<a className="qa-right" href={'#quality/'+snap.task_set_id}>评测集质量复核 →</a>}
    </div>
    <div className="qa-scores">
      <div>原始通过率<strong>{rate(batch.pass_rate)}</strong><small>通过 {d.raw_passed} / 已评分 {batch.valid}</small></div>
      <div>有效通过率<strong>{d.pending?'待复核':rate(d.pass_rate)}</strong>
        <small>{d.pending?d.pending+' 次涉及待复核题目':d.counted?'通过 '+d.passed+' / 纳入 '+d.counted+' · 平均得分 '+d.avg_score.toFixed(3):'暂无可纳入成绩'}</small></div>
      <div>确认问题已排除<strong>{d.excluded} 次</strong><small>未评分 {batch.total-batch.valid} 次，两种口径均不计入</small></div>
    </div>
    <small>按任务版本的最新复核结论排除所有相关试验，包括通过记录。撤销确认后自动恢复，原分数保留。</small>
    {snap.preflight&&<details className="qa-audit"><summary>启动时自检与评分器自测</summary><Preflight report={snap.preflight}/></details>}
    {external&&<div className="qa-title qa-audit">
      <strong>证据复验</strong><small>评分一致 {checked.filter(r=>r.verification.status==='matched').length} 次 · 不一致 {changed} 次</small>
      <button className="secondary qa-right" disabled={busy||!batch.valid} onClick={verify}>{busy?'复验中…':'离线复验已评分记录'}</button>
    </div>}
    {external&&<small>失败后自动回放确定性规则。手动复验也会运行评分器正反例，不调用模型或重复远端操作。</small>}
    {error&&<p className="error" role="alert">{error}</p>}
    {(checked.length>0||d.excluded>0||d.pending>0)&&<details className="qa-audit" open={expanded} onToggle={e=>toggle(e.currentTarget.open)}>
      <summary>逐题核对依据与纳入情况 · {rows.length} 次</summary>
      {rows.map(r=>{
        const v=r.verification,ref=v?.reference;
        return <div className="qa-checkrow" key={r.id}>
          <div className="qa-title"><b>{r.name}{snap.trials>1?' · 第 '+(r.trial+1)+' 次':''}</b>
            <small>{r.status!=='completed'?'未评分':(r.result?.passed?'通过':'未通过')+' · '+(r.quality?.status==='confirmed'?'排除':r.quality?.status==='pending'?'待复核':'纳入')}</small>
            {v&&<Tag state={v.status}/>}
            {r.quality&&<a href={'#quality/'+snap.task_set_id+'/'+r.task_id}>复核记录 →</a>}
          </div>
          {v&&<div>{v.reason} {v.created&&<small>{new Date(v.created).toLocaleString()}</small>}</div>}
          {v?.controls&&<small>评分器自测通过 {v.controls.tested} 项 · 异常 {v.controls.faults.length} 项 · 未覆盖 {v.controls.skipped} 项</small>}
          {ref&&<div><Tag state={ref.status} reference/> {ref.reason}</div>}
        </div>
      })}
    </details>}
  </section>
}
