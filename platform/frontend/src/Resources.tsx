import React, {useState} from 'react';
import './resources.css';

type Row = Record<string, any>;
type API = (path:string, method?:string, body?:unknown) => Promise<any>;
type Props = {
  api: API; admin:boolean; refresh:()=>Promise<void>; notify:(message:string)=>void;
};

export async function taskLibrary(api:API) {
  const tasks:Row[]=[];
  for (;;) {
    const page=await api('/tasks?limit=500&offset='+tasks.length);
    tasks.push(...page);
    if (page.length<500) return tasks;
  }
}

function useAction(){
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState('');
  async function act(fn:()=>Promise<void>){
    if (busy) return;
    setBusy(true);
    setError('');
    try { await fn(); }
    catch (e) { setError((e as Error).message); }
    finally { setBusy(false); }
  }
  return {busy,act,error};
}

const special=(s:Row)=> !['published','draft'].includes(s.status);
export function newest(rows:Row[]) {
  const latest=new Map<string,Row>();
  for(const t of rows) if(!latest.has(t.task_key) || latest.get(t.task_key)!.created<t.created) latest.set(t.task_key,t);
  return [...latest.values()];
}

export const matches=(t:Row,q:string,f:Row={})=>
  (!f.scene || t.scene===f.scene) && (!f.ability || t.abilities?.includes(f.ability)) &&
  (!f.level || t.difficulty===f.level) &&
  [t.name,t.task_key,t.category,t.digest,t.scene,t.difficulty,...(t.abilities||[])]
    .join(' ').toLowerCase().includes(q.trim().toLowerCase());

export function Categories({rows,value,change}:{rows:Row[],value:Row,change:(v:Row)=>void}){
  const options=(field:string)=>[...new Set<string>(rows.flatMap(t=>t[field]||[]))].sort((a,b)=>a.localeCompare(b,'zh'));
  const dropdown=(key:string,label:string,choices:string[])=>
    <label>{label}<select value={value[key]||''} onChange={e=>change({...value,[key]:e.target.value})}>
      <option value="">全部</option>
      {choices.map(v=><option key={v} value={v}>{v}</option>)}
    </select></label>;
  return <div className="task-filters">
    {dropdown('scene','业务场景',options('scene'))}
    {dropdown('ability','考察能力',options('abilities'))}
    {dropdown('level','难度',['简单','中等','困难','专家','待分级'].filter(v=>rows.some(t=>t.difficulty===v)))}
    <button type="button" className="secondary" onClick={()=>change({})}>重置分类</button>
  </div>;
}

export function Labels({task:t}:{task:Row}){
  return t.scene ? <div className="task-labels">
    <b>{t.scene}</b>
    <span data-level={t.difficulty}>{t.difficulty}{t.difficulty_source==='人工估级'?' · 估计':''}</span>
    <div>{t.abilities.map((a:string)=><span key={a}>{a}</span>)}</div>
  </div> : null;
}

export function Collections({api,sets,refresh,admin,notify,status}:Props & {sets:Row[];status:Row}) {
  const [current,setCurrent]=useState<Row|null>(null);
  const [name,setName]=useState('');
  const [editing,edit]=useState(false);
  const [chosen,select]=useState<Row[]>([]);
  const [pool,setPool]=useState<Row[]>([]);
  const [q,search]=useState('');
  const [filter,setFilter]=useState('');
  const [allVersions,showVersions]=useState(false);
  const [filters,setFilters]=useState<Row>({});
  const {busy,act,error}=useAction();

  const open=(s:Row,modify=false)=>act(async()=>{
    const rows=s.id ? await api('/task-sets/'+s.id) : [];
    if(modify) {
      if(special(s)) {
        const full=sets.filter(v=>v.status===s.status).sort((a,b)=>b.task_ids.length-a.task_ids.length)[0];
        const available=full.id===s.id ? rows : await api('/task-sets/'+full.id);
        setPool(available.every((v:Row)=>!s.task_ids.includes(v.id)) ? rows : available);
      } else setPool(await taskLibrary(api));
    }
    select(rows); setCurrent(s); edit(modify); search(''); showVersions(false); setFilters({});
    setName(s.status==='draft' ? s.name : (s.name+' · 修订').slice(0,120));
    window.scrollTo(0,0);
  });
  const publish=(id:string)=>act(async()=>{
    await api('/task-set-versions/'+id+'/publish','POST');
    await refresh(); setCurrent(null); notify('已发布，可用于评测批次和 Harness 通用业务对照。');
  });
  const save=()=>act(async()=>{
    if(!current) return;
    const body={name:name.trim(), task_ids:chosen.map(t=>t.id)};
    if(special(current)) {
      await api('/task-sets/'+target!.id+'/subset','POST',body);
    } else if(current.id && current.status==='draft') {
      await api('/task-sets/'+current.id,'PUT',body);
    } else await api('/task-sets','POST',body);
    await refresh(); setCurrent(null); setFilter('');
    notify(special(current)?'专用评测集已另存并发布':'草稿已保存，可继续编辑或发布');
  });
  const selected=new Set(chosen.map(t=>t.id));
  const source=allVersions?pool:newest(pool);
  const candidates=source.filter(t=>matches(t,q,filters) && !selected.has(t.id));
  const visible=sets.filter(s=>[s.name,s.goal].join(' ').toLowerCase().includes(filter.toLowerCase().trim()));
  const target=current && special(current) ? sets.filter(s=>s.status===current.status && chosen.every(t=>s.task_ids.includes(t.id)))
    .sort((a,b)=>b.task_ids.length-a.task_ids.length)[0] : null;
  function taskInfo(t:Row){
    return <div className="resource-info"><b>{t.name}</b><small>{t.task_key} · {t.digest.slice(0,8)}</small>
      <Labels task={t}/>
      {t.prompt && <details><summary>题目说明</summary><p>{t.prompt}</p></details>}</div>;
  }
  return <div className="resources">
    {error && <div role="alert" className="error">{error}</div>}
    {!current ? <>
      <div className="toolbar">
        <input type="search" aria-label="搜索评测集" placeholder="搜索名称或评测目的" value={filter} onChange={e=>setFilter(e.target.value)}/>
        {admin && <button disabled={busy} onClick={()=>open({name:'',status:'draft'},true)}>新建评测集</button>}
      </div>
      <div className="cards">{visible.map(s=><section key={s.id}>
        <div className="resource-top"><span className={'badge '+s.status}>{status[s.status]||s.status}</span><b>{s.task_ids.length} 题</b></div>
        <h2>{s.name}</h2>
        {s.status==='published' && <small>适用于评测批次和 Harness 通用业务对照</small>}
        {special(s) && <small>{['context','custom_context'].includes(s.status)?'用于上下文工程评测':'用于 Harness 专项能力评测'} · 可在实验中按需选题</small>}
        {s.goal && <p className="set-purpose">{s.goal}</p>}
        {s.sandbox && <small>需要 Docker · 内置执行流程</small>}
        <small>{new Date(s.created).toLocaleString()} · {s.id.slice(0,8)}</small>
        <div className="actions">
          <button className="secondary" disabled={busy} onClick={()=>open(s)}>查看题目</button>
          {s.status==='published'&&<button className="secondary" onClick={()=>{location.hash='quality/'+s.id}}>质量复核</button>}
          {s.status.startsWith('custom_') ? <button className="secondary" onClick={()=>{location.hash=s.status==='custom_context'?'custom-context':'custom-harness'}}>去实验室配置 →</button>
            : admin && <button className="secondary" disabled={busy} onClick={()=>open(s,true)}>{s.status==='draft'?'编辑草稿':'编辑为新版本'}</button>}
          {admin && s.status==='draft' && <button disabled={busy} onClick={()=>publish(s.id)}>发布</button>}
        </div>
      </section>)}</div>
      {!visible.length && <div className="empty">没有匹配的评测集</div>}
    </> : <>
      <div className="toolbar"><h2>{editing ? current.id ? '编辑评测集' : '新建评测集' : current.name}</h2>
        <button disabled={busy} className="secondary" onClick={()=>setCurrent(null)}>返回列表</button></div>
      {current.goal && !editing && <p>{current.goal}</p>}
      {editing && <section>
        <label>评测集名称<input required maxLength={120} value={name} onChange={e=>setName(e.target.value)}/></label>
        <div className="toolbar">
          <small>{current.status==='draft'?'保存后可在列表发布。':'原版本和历史实验保留。'}</small>
          <button disabled={busy||!chosen.length||!name.trim()||!!(special(current)&&!target)} onClick={save}>
            {special(current)?'另存并发布专用评测集':current.status==='draft'?'保存草稿':'另存为新草稿'}</button>
        </div>
      </section>}
      <div className={editing?'resource-split':''}>
        <section><div className="toolbar"><h3>{editing?'已选题目':'题目列表'} · {chosen.length}</h3>
          {!editing && admin && <button className="secondary" onClick={()=>open(current,true)}>编辑评测集</button>}
          {editing && chosen.length>0 && <button className="secondary" onClick={()=>select([])}>清空选择</button>}
        </div>
        {!editing && <input type="search" placeholder="搜索题目" aria-label="搜索题目" value={q} onChange={e=>search(e.target.value)}/>}
        <div className="resource-list">
          {chosen.filter(t=>editing||matches(t,q)).map(t=><div className="resource-row" key={t.id}>
            {taskInfo(t)}
            {editing && <button className="secondary" onClick={()=>select(chosen.filter(v=>v.id!==t.id))}>移除</button>}
          </div>)}
          {!chosen.length && <p>从可选题目中添加任务。</p>}
        </div></section>
        {editing && <section><div className="toolbar"><h3>可选题目 · {candidates.length}</h3>
          {!special(current) && <label className="check"><input type="checkbox" checked={allVersions} onChange={e=>showVersions(e.target.checked)}/>显示历史版本</label>}
        </div>
        {!special(current) && <Categories rows={source} value={filters} change={setFilters}/>}
        <input type="search" placeholder="搜索题目名称、编号或分类" aria-label="搜索可选题目" value={q} onChange={e=>search(e.target.value)}/>
        <div className="resource-list">
          {candidates.map(t=><div key={t.id} className="resource-row">
            {taskInfo(t)}
            <button className="secondary" disabled={!!t.missing.length} onClick={()=>select([...chosen.filter(v=>v.task_key!==t.task_key),t])}>
              {t.missing.length?'缺少素材':chosen.some(v=>v.task_key===t.task_key)?'替换版本':'添加'}</button>
          </div>)}
          {!candidates.length && <p>没有匹配的可选题目。</p>}
        </div></section>}
      </div>
    </>}
  </div>;
}
export function profileName(m:Row) {
  return ({config_official:'百炼 · Qwen',config_general:'OpenRouter · 通用配置',config_user_agent:'OpenRouter · 用户模拟'} as Row)[m.name] || m.name;
}
export function profileIssue(m:Row,ruleOnly=false) {
  return ruleOnly ? m.rule_issue : m.issue;
}

export function ModelLibrary({api,models,admin,refresh,notify}:Props & {models:Row[]}) {
  const {busy,act,error}=useAction();
  const [source,setSource]=useState('');
  const [name,setName]=useState('');
  const [model,setModel]=useState('');
  const [advanced,setAdvanced]=useState(false);
  const [raw,setRaw]=useState('');
  const template=models.find(m=>m.id===source) || models.find(m=>m.name==='config_official') || models[0];
  const config={...template?.config,model:{...template?.config?.model,model_id:model.trim()}};
  const toggleJson=()=>{
    if(!advanced) setRaw(JSON.stringify(template ? config : {
      model:{model_id:model,base_url:'${QWEN_BASE_URL}',api_key:'${DASHSCOPE_API_KEY}'},
      judge:{enabled:true,model_id:'${DEEPSEEK_MODEL}',base_url:'${DEEPSEEK_BASE_URL}',api_key:'${DEEPSEEK_API_KEY}'}
    },null,2));
    setAdvanced(!advanced);
  };
  return <div className="resources">
    {admin && <section>
      <div className="toolbar"><h2>添加被测模型</h2>
        <button type="button" className="secondary" onClick={toggleJson}>{advanced?'返回快捷添加':'自定义接口与评分模型'}</button>
      </div>
      <form onSubmit={e=>{
        e.preventDefault();
        act(async()=>{
          let body=config;
          if(advanced) {
            try {body=JSON.parse(raw);} catch {throw new Error('配置 JSON 格式有误');}
          }
          if(!body?.model?.model_id?.trim()) throw new Error('请填写模型 ID');
          if(models.some(m=>m.name===name.trim())) throw new Error('此名称已存在，请用新名称区分版本');
          await api('/model-configs','POST',{name:name.trim(),config:body});
          await refresh(); setName('');setModel('');setAdvanced(false);setRaw('');notify('已保存模型配置，可在实验室选择');
        });
      }}>
        <div className="resource-fields">
          <label>显示名称<input required maxLength={120} value={name} placeholder="例如 百炼 · 新模型" onChange={e=>setName(e.target.value)}/></label>
          {!advanced && <>
            <label>沿用接口、密钥引用和评分设置<select required value={template?.id||''} onChange={e=>setSource(e.target.value)}>
              {models.map(m=><option key={m.id} value={m.id}>{profileName(m)}</option>)}
            </select></label>
            <label>模型 ID<input required value={model} placeholder="填写服务商提供的模型 ID" onChange={e=>setModel(e.target.value)}/></label>
          </>}
        </div>
        {advanced && <label>配置 JSON · 密钥只填环境变量引用<textarea required rows={14} value={raw} onChange={e=>setRaw(e.target.value)}/></label>}
        {error && <div className="error" role="alert">{error}</div>}
        <button disabled={busy||!name.trim()||(!advanced&&(!model.trim()||!template))}>保存模型配置</button>
      </form>
    </section>}
    <h2>模型配置 · {models.length}</h2>
    <div className="cards">{models.map(m=><section key={m.id}>
      <span className={'badge '+(m.issue?'queued':'completed')}>{m.issue ? m.rule_issue?'缺少配置':'仅程序判分可用':'配置齐全'}</span>
      <h2>{profileName(m)}</h2>
      <p>被测模型　{m.model_label||m.config.model?.model_id}</p>
      <small>评分模型　{m.judge_label||m.config.judge?.model_id||'未配置'}</small>
      {m.issue && <p className="resource-warning">{m.issue}</p>}
      <details><summary>配置详情</summary><pre>{JSON.stringify(m.config,null,2)}</pre></details>
    </section>)}</div>
  </div>;
}
