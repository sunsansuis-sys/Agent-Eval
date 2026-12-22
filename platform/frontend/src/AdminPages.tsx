import React,{useEffect,useState} from 'react';
import {taskLibrary, newest, matches} from './Resources';
type Row=Record<string,any>;
type Props={api:(path:string,method?:string,body?:unknown)=>Promise<any>};

export function Users({api,currentName,onOwnChange}:Props&{currentName:string,onOwnChange:()=>void}){
 const [users,setUsers]=useState<Row[]>([]),[error,setError]=useState(''),[notice,setNotice]=useState(''),[busy,setBusy]=useState(false),[editing,setEditing]=useState<Row|null>(null);
 async function refresh(){setUsers(await api('/users'))}
 async function act(fn:()=>Promise<void>){setBusy(true);setError('');setNotice('');try{await fn()}catch(e){setError((e as Error).message)}finally{setBusy(false)}}
 useEffect(()=>{void act(refresh)},[]);
 return <><p>普通用户也可在登录页自行注册。管理员可创建账号并管理权限；修改账号后，该账号需重新登录。</p>{error&&<div role="alert" className="error">{error}</div>}{notice&&<div role="status" className="notice">{notice}</div>}
 <section className="user-list"><h2>用户列表 · {users.length}</h2><table><thead><tr><th>用户名</th><th>角色</th><th>状态</th><th>操作</th></tr></thead><tbody>{users.map(u=><tr key={u.id}><td>{u.name}</td><td>{u.role==='admin'?'管理员':'普通用户'}</td><td>{u.enabled?'正常':'已停用'}</td><td><button className="secondary" onClick={()=>setEditing({...u,password:''})}>管理账号</button></td></tr>)}</tbody></table></section>
 {editing&&<section className="form-panel"><h2>管理账号 · {editing.name}</h2><form onSubmit={e=>{e.preventDefault();void act(async()=>{await api('/users/'+editing.id,'PATCH',{role:editing.role,enabled:editing.enabled,...(editing.password?{password:editing.password}:{})});if(editing.name===currentName){onOwnChange();return}setEditing(null);await refresh();setNotice('账号已更新，原有登录会话已失效。')})}}><label>角色<select value={editing.role} onChange={e=>setEditing({...editing,role:e.target.value})}><option value="user">普通用户</option><option value="admin">管理员</option></select></label><label className="check"><input type="checkbox" checked={editing.enabled} onChange={e=>setEditing({...editing,enabled:e.target.checked})}/>启用账号</label><label>重置密码（留空则不修改）<input type="password" autoComplete="new-password" minLength={12} maxLength={256} value={editing.password} onChange={e=>setEditing({...editing,password:e.target.value})}/></label><div className="actions"><button disabled={busy}>保存变更</button><button type="button" className="secondary" onClick={()=>setEditing(null)}>取消</button></div></form></section>}
 <section className="form-panel"><h2>创建用户</h2><form onSubmit={e=>{e.preventDefault();const form=e.currentTarget;const data=Object.fromEntries(new FormData(form));void act(async()=>{await api('/users','POST',data);form.reset();await refresh();setNotice('用户已创建，可使用此账号登录。')})}}><div className="grid2"><label>用户名<input name="name" required maxLength={80} autoComplete="off"/></label><label>角色<select name="role"><option value="user">普通用户</option><option value="admin">管理员</option></select></label></div><label>初始密码（至少 12 位）<input name="password" type="password" required minLength={12} maxLength={256} autoComplete="new-password"/></label><button disabled={busy}>创建账号</button></form></section></>;
}

const blank={template_id:'',task_key:'WEB_',name:'',prompt:'',judge_rubric:'',reference_solution:'',
  scene:'其他业务',ability:'文本分析',difficulty:'medium',revision:0};

export function TaskEditor({api,refreshSets}:Props & {refreshSets:()=>Promise<void>}){
  const [tasks,setTasks]=useState<Row[]>([]), [drafts,setDrafts]=useState<Row[]>([]);
  const [form,setForm]=useState<Row>({...blank}), [id,setId]=useState(''), [published,setPublished]=useState('');
  const [template,setTemplate]=useState<Row|null>(null), [reviewed,setReviewed]=useState(false);
  const [error,setError]=useState(''), [notice,setNotice]=useState(''), [busy,setBusy]=useState(false);
  const [useTemplate,chooseTemplate]=useState(false), [query,search]=useState(''), [history,showHistory]=useState(false);
  const [setIdCreated,setCreated]=useState(''), [ready,setReady]=useState(false);
  const candidates=(history ? tasks : newest(tasks)).filter(t=>!t.missing.length && matches(t,query));
  if(template && !candidates.some(t=>t.id===template.id)){
    const current=tasks.find(t=>t.id===template.id);
    if(current) candidates.unshift(current);
  }
  async function refresh(){
    const [t,d]=await Promise.all([taskLibrary(api),api('/task-drafts')]);
    setTasks(t); setDrafts(d);
  }
  async function act(fn:()=>Promise<void>){
    if(busy)return;
    setBusy(true); setError(''); setNotice('');
    try{await fn()}catch(e){setError((e as Error).message)}finally{setBusy(false)}
  }
  useEffect(()=>{void act(refresh)},[]);
  function change(key:string,value:unknown){setForm({...form,[key]:value});setReviewed(false)}
  function resetStatus(){setReviewed(false);setCreated('');setReady(false);setNotice('');setError('');search('');showHistory(false)}
  async function open(d?:Row){
    const t=d?.template_id ? await api('/task-templates/'+d.template_id) : null;
    resetStatus(); setTemplate(t); chooseTemplate(!!t); setId(d?.id||''); setPublished(d?.published_id||'');
    setForm(Object.fromEntries(Object.entries(blank).map(([k,v])=>[k,d?.[k]??v])));
  }
  async function save(publish:boolean){
    if(useTemplate && !form.template_id)throw new Error('请选择任务模板，或改用从空白创建。');
    const result=await api(id?'/task-drafts/'+id:'/task-drafts',id?'PUT':'POST',form);
    setId(result.id); setForm({...form,revision:result.revision});
    if(publish){
      const t=await api('/task-drafts/'+result.id+'/publish','POST',{revision:result.revision,grader_reviewed:reviewed});
      setPublished(t.id);setNotice('已发布到任务库。可以直接创建单题评测集，或在评测集中与其他题组合。');
    }else setNotice('草稿已保存，尚未加入任务库。');
    await refresh();
  }
  async function createSet(){
    const sid=setIdCreated || (await api('/task-sets','POST',{name:form.name,task_ids:[published]})).id;
    setCreated(sid);
    await api('/task-set-versions/'+sid+'/publish','POST');
    await refreshSets(); setReady(true); setNotice('已发布单题评测集，可用于普通评测和 Harness 通用对照。');
  }
  return <div className="task-editor">
    <section className="form-panel">
      <div className="toolbar"><h2>新建专项题目</h2>
        <div className="actions">
          <button className="secondary" onClick={()=>{location.hash='custom-context'}}>上下文工程出题 →</button>
          <button className="secondary" onClick={()=>{location.hash='custom-harness'}}>Harness 工具任务出题 →</button>
        </div>
      </div>
      <p className="muted">专项题目在对应实验室配置材料、模拟工具和判分规则。下方编辑器用于普通业务任务。</p>
    </section>
    <div className="toolbar"><h2>题目草稿与已发布题目 · {drafts.length}</h2>
      <button disabled={busy} onClick={()=>void act(()=>open())}>＋ 新题目</button></div>
    {drafts.length>0 && <div className="table-wrap"><table><thead><tr><th>题目</th><th>任务 ID</th><th>状态</th><th>操作</th></tr></thead>
      <tbody>{drafts.map(d=><tr key={d.id}><td>{d.name}<small>{d.template_id?'基于模板':'自定义文本题'}</small></td>
        <td>{d.task_key}</td><td>{d.published_id?'已发布':'草稿'}</td>
        <td><button disabled={busy} className="secondary" onClick={()=>void act(()=>open(d))}>打开</button></td></tr>)}</tbody></table></div>}
    <section className="form-panel"><h2>{published?'已发布题目':id?'编辑草稿':'新建题目'}</h2>
      <form onSubmit={e=>{e.preventDefault();void act(()=>save(false))}}>
        <fieldset disabled={busy||!!published}>
          <div className="editor-methods" role="group" aria-label="创建方式">
            {[false,true].map(mode=><button type="button" key={String(mode)} className="secondary" aria-pressed={useTemplate===mode}
              onClick={()=>{if(mode===useTemplate)return;chooseTemplate(mode);setTemplate(null);change('template_id','')}}>
              <strong>{mode?'基于模板创建':'从空白创建'}</strong>
              <small>{mode?'沿用已有工具、素材和程序评分规则':'自定义文本任务、参考答案和评分标准'}</small>
            </button>)}
          </div>
          {useTemplate ? <>
            <div className="toolbar"><input type="search" aria-label="搜索模板" placeholder="搜索题目名称、编号或分类" value={query} onChange={e=>search(e.target.value)}/>
              <label className="check"><input type="checkbox" checked={history} onChange={e=>showHistory(e.target.checked)}/>显示历史版本</label></div>
            <label>任务模板<select required value={form.template_id} onChange={e=>{
              const tid=e.target.value;if(!tid){setTemplate(null);change('template_id','');return}
              void act(async()=>{
                const t=await api('/task-templates/'+tid);
                setTemplate(t);setReviewed(false);
                setForm({...form,template_id:tid,name:t.name+' · 新题',prompt:t.definition.prompt?.text||'',
                  judge_rubric:t.definition.judge_rubric||'',reference_solution:t.definition.reference_solution||''});
              });
            }}><option value="">{candidates.length?'选择模板以载入题面与评分说明':'没有匹配的模板，可从空白创建'}</option>
              {candidates.map(t=><option key={t.id} value={t.id}>{t.task_key} · {t.name} · {t.digest.slice(0,8)}</option>)}</select></label>
            {template&&<details><summary>查看继承的工具、服务和评分规则</summary>
              <pre>{JSON.stringify({tools:template.definition.tools,services:template.definition.services,scoring_components:template.definition.scoring_components,safety_checks:template.definition.safety_checks,tags:template.definition.tags},null,2)}</pre>
              <p className="muted">编辑评分说明不会改变模板的程序规则。</p></details>}
          </> : <>
            <p className="set-purpose">适合问答、分析、写作等单轮文本任务。将材料写在题面中，参考答案只交给评分模型。需要外部工具或模拟服务时，请使用兼容模板。</p>
            <div className="editor-labels">
              <label>业务场景<input required maxLength={40} value={form.scene} onChange={e=>change('scene',e.target.value)}/></label>
              <label>核心能力<input required maxLength={40} value={form.ability} onChange={e=>change('ability',e.target.value)}/></label>
              <label>难度<select value={form.difficulty} onChange={e=>change('difficulty',e.target.value)}>
                <option value="simple">简单</option><option value="medium">中等</option><option value="hard">困难</option><option value="expert">专家</option>
              </select></label>
            </div>
          </>}
          <div className="grid2">
            <label>新任务 ID<input required pattern="WEB_[A-Za-z0-9_]+" maxLength={68} value={form.task_key} onChange={e=>change('task_key',e.target.value)}/>
              <small>以 WEB_ 开头，后面使用英文、数字、下划线。</small></label>
            <label>题目名称<input required maxLength={120} value={form.name} onChange={e=>change('name',e.target.value)}/></label>
          </div>
          <label>题目内容<textarea required rows={6} maxLength={30000} placeholder="写清任务目标、输入材料、约束条件和输出格式" value={form.prompt} onChange={e=>change('prompt',e.target.value)}/></label>
          <label>给评分模型的判分说明<textarea required rows={4} maxLength={20000} placeholder="说明满分、部分得分和零分的条件，完成度按 0 到 1 评分" value={form.judge_rubric} onChange={e=>change('judge_rubric',e.target.value)}/></label>
          <label>参考答案 / 预期操作<textarea rows={4} maxLength={20000} value={form.reference_solution} onChange={e=>change('reference_solution',e.target.value)}/></label>
          <label className="check"><input type="checkbox" checked={reviewed} onChange={e=>setReviewed(e.target.checked)}/>
            {useTemplate?'已核对新题面与模板的素材、工具和评分规则兼容':'已核对新题面、参考答案和判分说明'}</label>
          <div className="actions"><button className="secondary">保存草稿</button>
            <button type="button" disabled={!reviewed} onClick={e=>{if(e.currentTarget.form?.reportValidity())void act(()=>save(true))}}>保存并发布</button></div>
        </fieldset>
      </form>
      {published&&<div className="actions">
        {!ready && <button disabled={busy} onClick={()=>void act(createSet)}>创建并发布单题评测集</button>}
        <a href="#sets">查看评测集</a>
        <button type="button" className="secondary" disabled={busy} onClick={()=>{resetStatus();setId('');setPublished('');setForm({...form,revision:0});setNotice('已复制为新草稿，保存后保留原发布版本。')}}>复制为新草稿</button>
      </div>}
      {error&&<div role="alert" className="error">{error}</div>}{notice&&<div role="status" className="notice">{notice}</div>}
    </section>
  </div>;
}
