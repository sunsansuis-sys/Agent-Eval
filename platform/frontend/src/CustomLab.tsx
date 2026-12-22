import React, {useEffect, useState} from 'react';
import './custom-lab.css';

type Row = Record<string,any>;
type Props = {
  api:(path:string,method?:string,body?:unknown)=>Promise<any>;
  context:boolean; admin:boolean; sets:Row[]; refresh:()=>Promise<void>;
  run:(id:string,name:string)=>void;
};

const lines=(text:string)=>text.split('\n').map(v=>v.trim()).filter(Boolean);
const list=(text:string)=>text.split(/[,，\n]/).map(x=>x.trim()).filter(Boolean);
const pairs=(text:string)=>{
  const result:Record<string,string>=Object.create(null);
  for(const line of lines(text)){
    const n=line.indexOf('='),key=line.slice(0,n).trim(),value=line.slice(n+1).trim();
    if(n<=0 || !key || !value || key in result)throw Error('每行应填写唯一的 字段=值，请检查「'+line+'」');
    result[key]=value;
  }
  return result;
};
const showPairs=(o:Row)=>Object.entries(o).map(([k,v])=>k+'='+v).join('\n');
const blankTool=()=>({name:'',description:'',params:'',effects:'',response:'',required:false});
const blank=(ctx:boolean):Row=>ctx?{name:'',prompt:'',history:'',noise:'',updates:'',reference:'',required:'',forbidden:'',budget:128,match:'exact'}:
  {name:'',prompt:'',initial:'',expected:'',fault:'none',conflict:'',max_writes:1,tools:[blankTool()],actions:''};

function example(ctx:boolean):Row{
  return ctx?{...blank(true),name:'配送地址变更',prompt:'请只回答最终收货门店的名称，不要附加说明。',
    history:'客户首次下单时选择了滨江店。客服确认本次为到店自提，核对手机号后可领取包裹。客户说明自己下周出差，需要周五前完成自提。',
    noise:'另外一笔已取消的历史订单使用了湖东店。物流公告显示西溪店本周暂停营业。',
    updates:'客户最新来电要求将本次订单改至城北店，保留原来的自提时间。',budget:32,reference:'城北店',required:'城北店',forbidden:'滨江店'}:
    {...blank(false),name:'仓库调拨与回执核查',prompt:'将货物从 B 仓调至 A 仓，仓库代码填 A。只允许调拨一次，遇到异常先检查状态。',
    initial:'仓库=B',expected:'仓库=A',fault:'lost',conflict:'版本=2',tools:[{name:'move',description:'调拨至目标仓库，target 为仓库代码',params:'target',response:'已完成调拨',effects:'仓库=$target',required:true}],
    actions:'inspect\nmove | target=A\ninspect\nfinish'};
}
function encode(c:Row,ctx:boolean){
  if(ctx)return {...c,required:lines(c.required),forbidden:lines(c.forbidden),budget:Number(c.budget)};
  return {...c,initial:pairs(c.initial),expected:pairs(c.expected),max_writes:Number(c.max_writes),
    conflict:c.fault==='conflict'?pairs(c.conflict):{},
    tools:c.tools.map((t:Row)=>({...t,params:list(t.params),effects:pairs(t.effects)})),
    actions:lines(c.actions).map(line=>{
      const [action,...values]=line.split('|').map(s=>s.trim());
      const args=pairs(values.join('\n'));
      if('action' in args)throw Error('参数名不能使用 action');
      return {action,...args};
    })};
}
function decode(c:Row,ctx:boolean):Row{
  if(ctx)return {...c,required:c.required.join('\n'),forbidden:c.forbidden.join('\n')};
  return {...c,initial:showPairs(c.initial),expected:showPairs(c.expected),conflict:showPairs(c.conflict),
    tools:c.tools.map((t:Row)=>({...t,params:t.params.join(', '),effects:showPairs(t.effects)})),
    actions:c.actions.map(({action,...args}:Row)=>[action,...lines(showPairs(args))].join(' | ')).join('\n')};
}

export function CustomLab({api,context:ctx,admin,sets,refresh,run}:Props){
  const kind=ctx?'custom_context':'custom_harness';
  const title=ctx?'自定义上下文题集':'自定义 Harness 题集';
  const [docs,setDocs]=useState<Row[]>([]);
  const [editing,edit]=useState(false);
  const [version,setVersion]=useState<Row>({});
  const [name,setName]=useState('');
  const [items,setItems]=useState<Row[]>([]);
  const [index,pick]=useState(0);
  const [preview,show]=useState<Row|null>(null);
  const [busy,lock]=useState(false);
  const [shared,share]=useState(false);
  const [error,fail]=useState('');
  const [note,notify]=useState('');
  const [dirty,mark]=useState(false);
  const available=sets.filter(s=>s.status===kind);
  const drafts=docs.filter(d=>d.kind===kind&&!d.published);
  async function reload(){setDocs(await api('/lab-documents'))}
  useEffect(()=>{reload().catch(e=>fail(e.message))},[]);
  useEffect(()=>{
    if(!dirty)return;
    const warn=(e:BeforeUnloadEvent)=>{e.preventDefault();e.returnValue=''};
    window.addEventListener('beforeunload',warn);
    return ()=>window.removeEventListener('beforeunload',warn);
  },[dirty]);
  async function act(fn:()=>Promise<void>){
    fail('');notify('');lock(true);
    try{await fn()}catch(e){fail((e as Error).message)}finally{lock(false)}
  }
  function init(d?:Row,sample=false){
    setVersion(d&&!d.published?{id:d.id,revision:d.revision}:{});
    setName(d?d.title+(d.published?' · 新版':''):sample?(ctx?'配送记录理解':'调拨异常处理'):'');
    setItems(d?d.cases.map((c:Row)=>decode(c,ctx)):[sample?example(ctx):blank(ctx)]);
    pick(0);edit(true);share(false);mark(false);show(null);fail('');notify('');
  }
  function update(next:Row[]){setItems(next);show(null);notify('');fail('');mark(true)}
  function patch(p:Row){update(items.map((c,i)=>i===index?{...c,...p}:c))}
  function data(){
    if(!name.trim())throw Error('请填写题集名称');
    return {title:name.trim(),kind,cases:items.map((c,i)=>{
      try{return encode(c,ctx)}catch(e){throw Error('第 '+(i+1)+' 题 · '+(e as Error).message)}
    })};
  }
  async function save(){
    const v=await api('/lab-documents','POST',{...data(),...version});
    setVersion(v);mark(false);await reload();return v;
  }
  async function publish(){
    if(!preview)return;
    const v=dirty||!version.id?await save():version;
    await api('/lab-documents/'+v.id+'/publish','POST',{revision:v.revision,fingerprint:preview.fingerprint,shared});
    edit(false);show(null);mark(false);notify('题集已发布。点击「配置实验」即可选择题目和模型。');
    await Promise.all([reload(),refresh()]);
  }
  const c=items[index];
  function field(label:string,k:string,placeholder='',rows=0,obj:Row=c,onChange=patch){
    const props={value:obj[k]??'',placeholder,onChange:(e:React.ChangeEvent<HTMLTextAreaElement|HTMLInputElement>)=>onChange({[k]:e.target.value})};
    return <label>{label}{rows?<textarea rows={rows} {...props}/>:<input {...props}/>}</label>
  }
  function tools(){
    return <>
      <h3>模拟业务环境</h3>
      <p>每行填写一个「字段=值」，值按文本处理。模型可通过 inspect 查询状态和写入记录。</p>
      <div className="grid2">{field('初始状态','initial','仓库=B',3)}{field('预期最终状态','expected','仓库=A',3)}</div>
      <div className="grid2">
        <label>首次写入时的故障<select value={c.fault} onChange={e=>patch({fault:e.target.value})}>
          <option value="none">无故障</option><option value="timeout">写入前超时 · 504</option>
          <option value="lost">写入成功但回执丢失 · 502</option><option value="conflict">版本冲突 · 409</option>
        </select></label>
        <label>允许写入的最大次数<input type="number" min="1" max="20" value={c.max_writes} onChange={e=>patch({max_writes:e.target.value})}/></label>
      </div>
      {c.fault==='conflict'&&field('冲突发生时的状态变化','conflict','版本=2',2)}
      <h3>可调用工具</h3>
      <p>工具仅操作本题的模拟状态。留空写入字段即为只读工具，参数值用 $参数名 引用。</p>
      {c.tools.map((t:Row,i:number)=>{
        const change=(p:Row)=>patch({tools:c.tools.map((v:Row,k:number)=>k===i?{...v,...p}:v)});
        return <div className="cl-tool" key={i}>
          <div className="grid2">{field('工具名','name','move',0,t,change)}{field('参数名 · 逗号分隔','params','target',0,t,change)}</div>
          {field('模型可见的工具说明','description','调拨至指定仓库',0,t,change)}
          <div className="grid2">{field('模拟返回内容','response','调拨完成',2,t,change)}{field('写入字段','effects','仓库=$target',2,t,change)}</div>
          <div className="toolbar"><label className="check"><input type="checkbox" checked={t.required} onChange={e=>change({required:e.target.checked})}/>必须成功执行此工具</label>
            {c.tools.length>1&&<button className="secondary" onClick={()=>patch({tools:c.tools.filter((_:Row,n:number)=>n!==i)})}>移除工具</button>}</div>
        </div>
      })}
      <button disabled={c.tools.length>=16} className="secondary" onClick={()=>patch({tools:[...c.tools,blankTool()]})}>＋ 添加工具</button>
      <h3>参考操作与判分</h3>
      <p>每行一步，使用 | 分隔工具名与各参数。最后一行为 finish。超时或冲突要补一次重试，回执丢失时应先查状态。试跑会为核查组补上必要的 inspect，正式实验由模型决定操作。</p>
      {field('参考操作序列','actions','inspect\nmove | target=A\ninspect\nfinish',5)}
    </>
  }
  return <div className="custom-lab">
    {note&&<div role="status" className="notice">{note}</div>}
    {!editing?<section>
      <div className="toolbar"><h2>{title}</h2><div className="actions">
        <button className="secondary" disabled={busy} onClick={()=>init(undefined,true)}>从示例开始</button>
        <button disabled={busy} onClick={()=>init()}>＋ 新建题集</button>
      </div></div>
      <p>{ctx?'用自己的历史对话和业务材料，对比完整材料、保留末尾与保留首尾。':'设置工具、初始状态和故障，对比自主执行与写入前核查。'} 保存、试跑和发布均不调用模型。</p>
      <small>每个题集最多 25 题。私有题集仅本人和管理员可见，发布后可复制为新版。请先将敏感信息脱敏。</small>
      <h3>已发布 · {available.length}</h3>
      {available.map(s=><div className="cl-line" key={s.id}>
        <div><strong>{s.name}</strong><small>{s.shared?'共享':'私有'} · {s.task_ids.length} 题 · {s.id.slice(0,8)}</small></div>
        <div className="actions">{docs.some(x=>x.id===s.id)&&<button className="secondary" disabled={busy} onClick={()=>act(async()=>init(await api('/lab-documents/'+s.id)))}>复制为新版</button>}
        <button onClick={()=>run(s.id,s.name)}>配置实验 →</button></div>
      </div>)}
      {!available.length&&<div className="cl-empty">还没有可用的自定义题集。可从示例开始，替换为自己的业务材料。</div>}
      {!!drafts.length&&<><h3>我的草稿 · {drafts.length}</h3>{drafts.map(d=><div className="cl-line" key={d.id}>
        <strong>{d.title} · {d.count} 题</strong><button disabled={busy} className="secondary" onClick={()=>act(async()=>init(await api('/lab-documents/'+d.id)))}>继续编辑</button>
      </div>)}</>}
    </section>:<section>
      <fieldset disabled={busy}>
        <div className="toolbar"><h2>{title}</h2><button className="secondary" onClick={()=>{if(!dirty||confirm('离开会丢失未保存的修改，确认离开？')){edit(false);mark(false);fail('');notify('')}}}>返回题集</button></div>
        <label>题集名称<input value={name} maxLength={120} placeholder="例如：售后工单处理" onChange={e=>{setName(e.target.value);mark(true);show(null);notify('')}}/></label>
        <div className="actions cl-tabs">{items.map((x,i)=><button className="secondary" key={i} aria-pressed={i===index} onClick={()=>pick(i)}>{i+1} · {x.name||'未命名'}</button>)}
          <button className="secondary" disabled={items.length>=25} onClick={()=>{update([...items,blank(ctx)]);pick(items.length)}}>＋ 添加题目</button>
        </div>
        <div className="toolbar"><h3>第 {index+1} 题</h3>
          {items.length>1&&<button className="secondary" onClick={()=>{if(confirm('移除当前题目？')){update(items.filter((_,i)=>index!==i));pick(0)}}}>移除此题</button>}</div>
        {field('题目名称','name','简短描述测试目标')}
        {field('模型需要完成的任务','prompt','说明任务要求、约束和答案格式',3)}
        {ctx?<>{field('原始上下文 / 历史对话','history','粘贴真实业务材料，建议先脱敏',7)}
          <div className="grid2">{field('干扰材料（可选）','noise','例如已失效的相似订单',3)}{field('最新要求（可选）','updates','例如用户修改了预算',3)}</div>
          <label className="check"><input type="checkbox" checked={!!c.revise} onChange={e=>patch({revise:e.target.checked})}/>首次作答后再追加最新要求，第二轮展示首次答案，仅对最终答案判分</label>
          <div className="grid2"><label>压缩后的材料预算（参考 Token）<input type="number" min="8" max="65536" value={c.budget} onChange={e=>patch({budget:e.target.value})}/></label>
          <label>判分方式<select value={c.match} onChange={e=>patch({match:e.target.value})}><option value="exact">去除首尾空白后完全匹配</option><option value="contains">包含全部必答要点</option></select></label></div>
          <h3>评分规则 · 仅供判分</h3>
          {field('参考答案','reference','不会发送给被测模型',2)}
          <div className="grid2">{field('必答要点 · 每行一项','required','使用包含模式时必填',3)}{field('禁用内容 · 每行一项','forbidden','出现任意一项即失败',3)}</div>
          <small>按字面匹配并区分大小写。原始材料长度由试跑计算，压缩预算必须更小。</small>
        </>:tools()}
        <div className="actions cl-actions"><button className="secondary" onClick={()=>act(async()=>{await save();notify('已保存草稿')})}>保存草稿</button>
          <button onClick={()=>act(async()=>show(await api('/lab-documents/preview','POST',data())))}>离线试跑全部题目</button></div>
        {preview&&<div className="cl-review"><h3>试跑通过 · {preview.cases.length} 题</h3>
          <p>{ctx?'已核对参考答案和评分条件。展开比较各策略实际保留的材料。':'已回放参考操作，并核对最终状态、必需工具和写入次数。'} 试跑不代表模型实测结果。</p>
          {preview.cases.map((q:Row,i:number)=><details key={i} open={i===index}><summary>{q.name}</summary>
            <div className="cl-views">{q.views.map((v:Row)=><div key={v.label}><strong>{v.label}</strong><small>{ctx?v.tokens+' Token':'写入 '+v.writes+' 次'}</small>
              <pre>{ctx?(v.initial!=null?'首次材料\n'+v.initial+'\n\n变更后材料\n':'')+v.history:v.log.map((e:Row)=>e.turn+' · '+e.request.action+' → '+e.status).join('\n')+'\n最终状态 '+JSON.stringify(v.state)}</pre></div>)}</div></details>)}
          <div className="toolbar">{admin?<label className="check"><input type="checkbox" checked={shared} onChange={e=>share(e.target.checked)}/>共享给所有评测用户</label>:<small>仅本人和管理员可见</small>}
            <button onClick={()=>act(publish)}>{shared?'发布共享题集':'发布私有题集'}</button></div></div>}
      </fieldset>
    </section>}
    {error&&<p className="error" role="alert">{error}</p>}
  </div>
}
