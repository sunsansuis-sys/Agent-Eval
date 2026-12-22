import React, {useEffect,useState} from 'react';
import {Icon} from './Visuals';
import {Verification} from './Verification';
import './quality.css';

type Row = Record<string,any>;
type API = (path:string,method?:string,body?:unknown)=>Promise<any>;
const causes:Record<string,string>={
  model:'模型判断',tool:'工具调用',environment:'执行环境',grader:'评分异常',
  data:'数据缺失',label:'参考答案',question:'题意歧义',rubric:'评分规则',unknown:'待定位'
};
const issues:Record<string,string>={data:'数据缺失',label:'参考答案',question:'题意歧义',rubric:'评分规则',other:'其他问题'};
const states:Record<string,string>={pending:'待复核',confirmed:'已确认问题',cleared:'未发现问题',unchecked:'未检查'};
const kinds=(dict:Record<string,string>)=>Object.entries(dict).map(([k,v])=><option key={k} value={k}>{v}</option>);
const source=(e:Row)=>e.source==='manual'?'人工记录 · '+e.actor:e.source==='evidence'?'执行证据复算':'自动提示';
const date=(s:string)=>new Date(s).toLocaleString();
const pct=(n:number|null)=>n==null?'—':(100*n).toFixed(1)+'%';
const text=(v:any)=>typeof v==='string'?(v||'空字符串'):JSON.stringify(v);
const message=(e:unknown)=>(e as Error).message;
const seq=(r:Row)=>Number((r.name.match(/#(\d+)/)||[])[1]??1e8);
function Pill({name}:{name:string}){
  return <span className={'qa-pill qa-'+name}>{states[name]||causes[name]||issues[name]||name}</span>
}
function History({rows}:{rows:Row[]}){
  return rows.length>0?<details className="qa-history"><summary>查看记录 · {rows.length} 次</summary>
    {rows.map(r=><article key={r.revision}>
      <small>第 {r.revision} 版　{source(r)}　{date(r.created)}</small>
      <p>{r.status&&states[r.status]+' · '}{causes[r.kind]||issues[r.kind]}　{r.reason}</p>
      {r.suggestion&&<p>建议　{r.suggestion}</p>}
    </article>)}</details>:null
}
type FormProps={api:API;path:string;base:Row;quality?:boolean;admin?:boolean;report?:boolean;
  done:()=>Promise<void>;cancel:()=>void};
function Editor({api,path,base,quality=false,admin=false,report=false,done,cancel}:FormProps){
  const [kind,setKind]=useState(base.kind||'other');
  const [status,setStatus]=useState('pending');
  const [reason,setReason]=useState(quality?'':base.reason||'');
  const [suggest,setSuggest]=useState(quality?'':base.suggestion||'');
  const [busy,setBusy]=useState(false),[err,setErr]=useState('');
  return <form className="qa-editor" onSubmit={async e=>{
    e.preventDefault(); if(busy)return;setBusy(true);setErr('');
    try{
      const data={revision:base.revision||0,kind,reason,suggestion:suggest,
        ...(quality?{status,run_id:base.run_id}:{attempt:base.attempt})};
      await api(path,'POST',data);await done()
    }catch(e){setErr(message(e))}finally{setBusy(false)}
  }}>
    <div className="qa-controls">
      <label>{quality?'问题类型':'主要原因'}<select value={kind} onChange={e=>setKind(e.target.value)}>{kinds(quality?issues:causes)}</select></label>
      {quality&&admin&&!report&&<label>复核结论<select value={status} onChange={e=>setStatus(e.target.value)}>
        <option value="pending">待复核</option><option value="confirmed">确认存在问题</option><option value="cleared">未发现问题</option></select></label>}
    </div>
    {quality&&<small>复核说明在评测集中公开，请勿粘贴私有日志或密钥。结论不更改原始分数。</small>}
    <label>{quality?'复核说明':'判断依据'}<textarea required rows={3} maxLength={1500} value={reason}
      onChange={e=>setReason(e.target.value)} placeholder={quality?'说明问题及可复查的数据依据':'记录实际行为与预期的差异'}/></label>
    <label>处理建议（可选）<textarea rows={2} maxLength={1000} value={suggest} onChange={e=>setSuggest(e.target.value)} placeholder="可填写更正建议、复现步骤或建议核对的字段"/></label>
    {err&&<p className="error" role="alert">{err}</p>}
    <div className="qa-controls"><button disabled={busy||!reason.trim()}>{quality?(report?'提交复核':'保存复核记录'):'保存归因'}</button>
      <button type="button" disabled={busy} className="secondary" onClick={cancel}>取消</button></div>
  </form>
}
function Failure({api,r,batch,refresh,view}:{api:API;r:Row;batch:Row;refresh:()=>Promise<void>;view?:(r:Row)=>void}){
  const [show,setShow]=useState(false),[edit,setEdit]=useState(''),[note,setNote]=useState('');
  const d=r.diagnosis;
  const failed=(r.result?.criteria||[]).filter((x:Row)=>x.passed===false);
  const url='#quality/'+batch.snapshot.task_set_id+'/'+r.task_id;
  return <article className="qa-card">
    <div className="qa-title">
      <Pill name={d.kind}/><strong>{r.name}</strong>
      {batch.snapshot.trials>1&&<small>第 {r.trial+1} 次</small>}
      {r.quality&&<a href={url}><Pill name={r.quality.status}/></a>}
      <small className="qa-right">{source(d)} · {r.status==='completed'?'评分未通过':'未取得评分'}</small>
    </div>
    <p>{d.reason}</p>
    {r.verification&&<p className="qa-tip"><b>复验</b>{r.verification.reason} {r.verification.reference?.reason}</p>}
    {d.suggestion&&<div className="qa-tip"><b>建议</b> {d.suggestion}</div>}
    <div className="qa-controls">
      <button className="text-button" aria-expanded={show} onClick={()=>setShow(!show)}>{show?'收起依据':'查看依据'}</button>
      <button className="text-button" onClick={()=>setEdit('diagnosis')}>修订归因</button>
      {r.reviewable&&(r.quality?<a href={url}>查看质量复核 →</a>:<button className="text-button" onClick={()=>setEdit('report')}>提请质量复核</button>)}
      {view&&<button className="text-button" onClick={()=>view(r)}>打开执行记录 →</button>}
    </div>
    {show&&<div className="qa-proof">
      {r.result?.answer!==undefined&&<div><small>实际返回</small><pre>{text(r.result.answer)}</pre></div>}
      {failed.map((c:Row,i:number)=><div key={i}><small>未通过项 · {c.name} · 预期要求</small><pre>{text(c.value)}{c.reason?'\n'+c.reason:''}</pre></div>)}
      {d.evidence.map((line:string,i:number)=><pre key={i}>{line}</pre>)}
      {!failed.length&&!d.evidence.length&&<p>可从批次详情打开试验记录，核对日志及执行附件。</p>}
      <History rows={d.history}/>
    </div>}
    {edit&&<Editor api={api} key={edit} report={edit==='report'} quality={edit==='report'}
      path={edit==='report'?'/quality/'+batch.snapshot.task_set_id+'/'+r.task_id:'/runs/'+r.id+'/diagnosis'}
      base={edit==='report'?{kind:issues[d.kind]?d.kind:'other',run_id:r.id}:d} cancel={()=>setEdit('')}
      done={async()=>{await refresh();setNote(edit==='report'?'已加入质量复核队列':'归因已更新');setEdit('')}}/>}
    {note&&!edit&&<small role="status">{note}</small>}
  </article>
}

export function Failures({api,batch,refresh,view,standalone=false}:{api:API;batch:Row;refresh:()=>Promise<void>;view?:(r:Row)=>void;standalone?:boolean}){
  const [filter,pick]=useState(''),[limit,more]=useState(8);
  const rows:Row[]=batch.runs.filter((r:Row)=>r.diagnosis).sort((a:Row,b:Row)=>seq(a)-seq(b));
  if(!rows.length)return standalone?<section className="empty">当前批次没有未通过或出错的试验。</section>:null;
  const count=(name:string)=>rows.filter(x=>x.diagnosis.kind===name).length;
  const shown=rows.filter((r:Row)=>!filter||r.diagnosis.kind===filter);
  const pending=new Set(rows.filter(x=>x.quality?.status==='pending').map(x=>x.task_id)).size;
  return <section className="qa qa-panel">
    <div className="qa-title"><h2>失败归因</h2><small>评分未通过 {rows.filter(r=>r.status==='completed').length} 次　执行或评分错误 {rows.filter(r=>r.status!=='completed').length} 次</small>
      {rows.some(r=>r.reviewable)&&<a className="qa-right" href={'#quality/'+batch.snapshot.task_set_id}>评测集质量复核{pending?' · '+pending+' 题待复核':''} →</a>}
    </div>
    <div className="qa-chips">{['',...Object.keys(causes).filter(k=>count(k)>0)].map(k=>
      <button key={k} className="secondary" aria-pressed={filter===k} onClick={()=>{pick(k);more(8)}}>{causes[k]||'全部'} {k?count(k):rows.length}</button>)}</div>
    {shown.slice(0,limit).map(r=><Failure key={r.id+r.diagnosis.attempt} r={r} api={api} batch={batch} refresh={refresh} view={view}/>)}
    {!shown.length&&<p>此分类暂无记录，请选择全部。</p>}
    {shown.length>limit&&<button className="secondary" onClick={()=>more(limit+12)}>显示更多 · 剩余 {shown.length-limit} 条</button>}
  </section>
}

export function FailurePage({api,id,batches,open}:{api:API;id:string;batches:Row[];open:(bid:string,rid?:string)=>void}){
  const [data,setData]=useState<Row|null>(null),[error,fail]=useState('');
  const bid=id||batches.find(b=>b.errors||b.valid&&b.pass_rate<1)?.id||batches[0]?.id;
  const read=async()=>api('/evaluations/'+bid);
  useEffect(()=>{
    let live=true;fail('');setData(null);
    if(bid)read().then(r=>{if(live)setData(r)}).catch(e=>{if(live)fail(message(e))});
    return ()=>{live=false}
  },[bid]);
  return <div className="qa">
    <section>
      <div className="qa-controls">
        <label className="qa-wide">选择评测批次<select value={bid||''} onChange={e=>{location.hash='failures/'+e.target.value}}>
          {!bid&&<option value="">暂无评测批次</option>}
          {bid&&!batches.some(x=>x.id===bid)&&<option value={bid}>{data?.name||bid}</option>}
          {batches.map(x=><option key={x.id} value={x.id}>{x.name} · {x.id.slice(0,6)}</option>)}
        </select></label>
        <button className="secondary" disabled={!bid} onClick={()=>read().then(setData).catch(e=>fail(message(e)))}>刷新</button>
        <button disabled={!data} onClick={()=>open(bid)}>查看批次详情</button>
      </div>
      {error&&<p className="error" role="alert">{error}</p>}
      {data&&<p>{data.snapshot.model_name}　·　已评分 {data.valid} / {data.total}　·　原始通过率 {pct(data.pass_rate)}</p>}
      <small>归因与质量复核独立记录。自动提示基于错误日志和评分项，可按执行证据修订。</small>
    </section>
    {data&&data.id===bid&&<Verification key={'v'+bid} api={api} batch={data} refresh={async()=>setData(await read())}/>}
    {data&&data.id===bid&&<Failures key={bid} api={api} batch={data} standalone refresh={async()=>setData(await read())} view={r=>open(bid,r.id)}/>}
  </div>
}

function Case({api,row,admin,refresh}:{api:API;row:Row;admin:boolean;refresh:()=>Promise<void>}){
  const [editing,edit]=useState(false),[saved,notify]=useState(false);
  const current=row.history[0], status=current?.status||'unchecked';
  const linked=row.history.find((e:Row)=>e.batch)?.batch;
  return <article className="qa-card">
    <div className="qa-title"><Pill name={status}/><strong>{row.name}</strong>
      {current&&<small>{issues[current.kind]} · {source(current)}</small>}<small className="qa-right">版本 {row.digest.slice(0,8)}</small></div>
    <small>{row.sets.map((s:Row)=>s.name).join(' / ')}</small>
    {current&&<><p>{current.reason}</p>{current.suggestion&&<div className="qa-tip"><b>建议</b> {current.suggestion}</div>}</>}
    <div className="qa-controls">
      {(admin||!current||status==='cleared')&&!editing&&<button className="secondary" onClick={()=>{edit(true);notify(false)}}>{admin?'填写复核结论':'报告质量问题'}</button>}
      {linked&&<a href={'#failures/'+linked.id}>查看来源批次 →</a>}
      {saved&&<span role="status">已保存，原始成绩不变</span>}
    </div>
    {editing&&<Editor api={api} admin={admin} quality report={!admin} path={'/quality/'+row.sets[0].id+'/'+row.task_id}
      base={current||{}} cancel={()=>edit(false)} done={async()=>{await refresh();edit(false);notify(true)}}/>}
    <details><summary>题目与版本</summary><p>{row.task_key}</p><pre>{row.prompt}</pre></details>
    <History rows={row.history}/>
  </article>
}
export function QualityPage({api,id,tid,sets,admin}:{api:API;id:string;tid:string;sets:Row[];admin:boolean}){
  const [rows,setRows]=useState<Row[]>([]),[filter,pick]=useState(''),[q,search]=useState('');
  const [error,fail]=useState(''),[loaded,ready]=useState(false),[limit,more]=useState(12);
  const url='/quality'+(id?'?sid='+id:'');
  const refresh=async()=>{setRows(await api(url));fail('')};
  useEffect(()=>{let live=true;api(url).then(r=>{if(live){setRows(r);ready(true)}}).catch(e=>{if(live)fail(message(e))});return()=>{live=false}},[url]);
  const status=(r:Row)=>r.history[0]?.status||'unchecked';
  const published=sets.filter(s=>s.status==='published');
  const order=['pending','confirmed','cleared','unchecked'];
  const shown=rows.filter(r=>(!tid||r.task_id===tid)&&(!filter||status(r)===filter)&&
    [r.name,r.task_key,r.history[0]?.reason,...r.sets.map((s:Row)=>s.name)].join(' ').toLowerCase().includes(q.trim().toLowerCase()))
    .sort((a,b)=>order.indexOf(status(a))-order.indexOf(status(b))||seq(a)-seq(b));
  return <div className="qa">
    <section className="qa-panel">
      <div className="qa-title"><h2>{tid?'单题复核':id?'评测集检查':'质量复核队列'}</h2>
        {tid&&<a className="qa-right" href={'#quality/'+id}>查看整个评测集 →</a>}
        {!tid&&<a className="qa-right" href="#sets">管理评测集 →</a>}</div>
      <p>按任务版本记录。选择评测集可检查尚未报告问题的题目。确认问题后可在评测集管理中编辑为新版本，历史评分保持不变。</p>
      <div className="qa-controls"><label className="qa-wide">评测集<select value={id} onChange={e=>{location.hash='quality'+(e.target.value?'/'+e.target.value:'')}}>
        <option value="">全部已提交记录</option>
        {published.map(s=><option key={s.id} value={s.id}>{s.name} · {s.task_ids.length} 题</option>)}</select></label>
        <label className="qa-wide">搜索<input type="search" value={q} onChange={e=>{search(e.target.value);more(12)}} placeholder="搜索任务、评测集或问题说明"/></label>
        <button className="secondary" onClick={()=>refresh().then(()=>ready(true)).catch(e=>fail(message(e)))}><Icon name="refresh"/>刷新</button></div>
      {!tid&&<div className="qa-chips">{['',...order.filter(k=>k!=='unchecked'||id)].map(k=>
        <button key={k} className="secondary" aria-pressed={filter===k} onClick={()=>{pick(k);more(12)}}>{states[k]||'全部'} {k?rows.filter(r=>status(r)===k).length:rows.length}</button>)}</div>}
      {error&&<p role="alert" className="error">{error}</p>}
      {!loaded&&!error&&<p>正在读取复核记录…</p>}
      {loaded&&!shown.length&&<p className="empty">{tid?'该题不在此评测集中':'暂无匹配的复核记录'}</p>}
      {shown.slice(0,limit).map(r=><Case key={r.task_id} row={r} api={api} admin={admin} refresh={refresh}/>)}
      {shown.length>limit&&<button className="secondary" onClick={()=>more(limit+12)}>显示更多 · 剩余 {shown.length-limit} 题</button>}
    </section>
  </div>
}
