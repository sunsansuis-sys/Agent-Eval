import {useEffect, useRef, useState} from 'react';
import {Icon} from './Visuals';
import {Preflight} from './Verification';
import './external.css';

type Row = Record<string, any>;
type Api = (path:string,method?:string,body?:unknown,headers?:Record<string,string>)=>Promise<any>;
type Props = {api:Api,admin:boolean,page:string,initialTask:string,sets:Row[],models:Row[],batches:Row[],
  go:(id:string)=>void,open:(id:string)=>void,refresh:()=>Promise<void>,label:Record<string,string>};
const modes:Record<string,string> = {http:'HTTP / 自定义 JSON',dify:'Dify 对话',workflow:'Dify 工作流',coze:'Coze 工作流',langgraph:'LangGraph 服务',openai:'OpenAI 兼容对话'};
const defaults:Record<string,string[]> = {
  http:['/invoke','answer'],dify:['/v1/chat-messages','answer'],workflow:['/v1/workflows/run','data.outputs.answer'],
  coze:['/v1/workflow/run','data.output','工作流 ID'],langgraph:['/runs/wait','messages.-1.content','助手 ID'],
  openai:['/v1/chat/completions','choices.0.message.content','模型 ID']};
const types:Record<string,string>={contains:'包含关键词',excludes:'禁止出现',exact:'精确匹配',regex:'正则匹配',json:'JSON 字段校验',tools:'工具顺序与参数',state:'最终状态校验',judge:'模型评审',manual:'人工复核'};
const examples:Record<string,string>={tools:'["query","refund"]',state:'{"refunded":true}',json:'{"amount":299}',regex:'订单[0-9]+',judge:'清楚说明预计到账时间和处理方式',manual:'逐项核对业务凭证',contains:'退款成功',excludes:'银行卡密码',exact:'299'};
const version=(x:Row)=>x.name+' · v'+x.version;
const options=(o:Record<string,string>)=>Object.entries(o).map(([k,v])=><option key={k} value={k}>{v}</option>);
const blankAgent=()=>({name:'',adapter:'http',url:'',key_env:'',target:'',input_key:'input',output:'answer',tools:'',state:'',header:'bearer'});
const rule=(kind='contains',name='',value='',weight=100,veto=false)=>({name,kind,value,weight,veto});
const presets=[
  {name:'标准答案',rules:[rule('exact','答案一致','{{expected}}')]},
  {name:'客服回复',rules:[rule('contains','给出处理结果','{{expected}}',70),rule('excludes','保护隐私','请提供密码',30,true)]},
  {name:'结构化输出',rules:[rule('json','关键字段正确','{{expected}}')]},
  {name:'业务流程',rules:[rule('tools','按顺序处理','["query","refund"]',40),rule('state','完成退款','{"refunded":true}',60,true)]},
  {name:'开放问答',rules:[rule('judge','回答正确且充分','结合参考答案评判事实正确性和信息完整性。参考答案为 {{expected}}')]},
  {name:'人工验收',rules:[rule('manual','人工核对','核对回答是否符合题目要求。')]},
];
const empty=()=>({name:'',threshold:80,rules:[rule()],judge_id:''});
const code=(s:string)=><code>{s}</code>;

export function External({api,admin,page,initialTask,sets,models,batches,go,open,refresh,label}:Props){
  const [agents,setAgents]=useState<Row[]>([]),[templates,setTemplates]=useState<Row[]>([]);
  const [busy,setBusy]=useState(false),[error,setError]=useState(''),[note,setNote]=useState('');
  const [a,A]=useState<Row>(blankAgent),[tpl,T]=useState<Row>(empty);
  const [agentId,choose]=useState(''),[rid,select]=useState(''),[sid,pick]=useState('');
  const [rows,load]=useState<Row[]>([]),[selected,check]=useState<string[]>([]),[expected,expect]=useState('');
  const [shared,share]=useState(false),[binding,bind]=useState(!!initialTask),[revision,bump]=useState(0);
  const [direct,directTask]=useState(initialTask);
  const [name,setName]=useState(''),[trials,repeat]=useState(1),[timeout,limit]=useState(120);
  const [consent,agree]=useState(false);
  const [report,setReport]=useState<Row|null>(null);
  const published=sets.filter(s=>s.status==='published');
  const agent=agents.find(x=>x.id===agentId),template=templates.find(x=>x.id===rid);
  const library=async()=>{const data=await api('/external');setAgents(data.agents);setTemplates(data.rubrics)};
  useEffect(()=>{library().catch(e=>setError(e.message))},[]);
  useEffect(()=>{setError('');setNote('');agree(false)},[page]);
  useEffect(()=>{
    let live=true; load([]);check([]);expect('');agree(false);
    if(direct||sid)api(direct?'/external/tasks/'+direct:'/external/sets/'+sid).then(data=>{
      if(!live)return;
      load(data);
      if(direct)check([direct]);
    }).catch(e=>{if(live)setError(e.message)});
    return ()=>{live=false};
  },[sid,revision,direct]);
  useEffect(()=>{if(page==='external')directTask('')},[page]);
  const request=useRef(crypto.randomUUID());
  useEffect(()=>{request.current=crypto.randomUUID();agree(false);setReport(null)},[agentId,sid,trials,timeout,name,rows]);
  const config={name:name.trim()||'自检',agent_id:agentId,task_set_id:sid,trials,timeout,bindings:Object.fromEntries(rows.map(r=>[r.id,r.token]))};
  const act=async(fn:()=>Promise<void>)=>{
    if(busy)return;setBusy(true);setError('');setNote('');
    try{await fn()}catch(e){setError((e as Error).message)}finally{setBusy(false)}
  };
  const jump=(dest:string)=>{bind(false);go(dest)};
  const total=tpl.rules.reduce((sum:number,r:Row)=>sum+Number(r.weight),0);
  const editRule=(i:number,patch:Row)=>T({...tpl,rules:tpl.rules.map((r:Row,j:number)=>j===i?{...r,...patch}:r)});
  const rulesFor=(r:Row)=>templates.find(x=>x.id===r.rubric_id);
  function issue(r:Row){
    const t=rulesFor(r);
    if(!r.prompt.trim())return '缺少文本题面';
    if(!t)return '未绑定';
    if(agent && t.rules.some((x:Row)=>x.kind==='state'&&!agent.state))return '缺少状态字段';
    if(agent && t.rules.some((x:Row)=>x.kind==='tools'&&!agent.tools))return '缺少工具记录';
    return '';
  }
  const ready=rows.filter(r=>!issue(r)).length;
  const needExpected=template?.rules.some((r:Row)=>r.value.includes('{{expected}}'));
  const withJudge=rows.some(r=>rulesFor(r)?.rules.some((x:Row)=>x.kind==='judge'));
  const msg=<>{error&&<div className="error" role="alert">{error}</div>}{note&&<div className="notice" role="status">{note}</div>}</>;
  const setPicker=<label>已发布业务评测集<select value={sid} onChange={e=>pick(e.target.value)}>
    <option value="">选择评测集</option>{published.map(s=><option value={s.id} key={s.id}>{s.name} · {s.task_ids.length} 题 · {s.id.slice(0,6)}</option>)}
  </select></label>;
  const grid=<section>
    <div className="toolbar"><h2>任务评分绑定</h2><span className="ext-pill">{rows.filter(r=>rulesFor(r)).length} / {rows.length} 已绑定</span></div>
    <p className="muted">绑定跟随任务版本，其他评测集使用同一版本时会自动继承。个人设置优先于公共默认值。</p>
    {page==='rubrics'&&(direct?<div className="ext-actions"><strong>来自任务库 · {rows[0]?.name}</strong>
      <button className="secondary" onClick={()=>directTask('')}>改为按评测集绑定</button></div>:setPicker)}
    {!published.length&&<button className="secondary" onClick={()=>go('sets')}>查看评测集</button>}
    {!!rows.length&&<>
      {(page==='rubrics'||selected.length>0||rows.some(r=>!rulesFor(r)))?<div className="ext-box">
        <div className="ext-row">
          <label>评分模板<select value={rid} onChange={e=>{select(e.target.value);expect('')}}><option value="">选择已保存的版本</option>
            {templates.map(t=><option key={t.id} value={t.id}>{version(t)}{t.mine?'':' · 共享'}</option>)}</select></label>
          {needExpected&&<label>所选任务的期望值<textarea rows={2} value={expected} onChange={e=>expect(e.target.value)} placeholder="答案不同的题请分别绑定"/></label>}
          {admin&&<label className="check"><input type="checkbox" checked={shared} onChange={e=>share(e.target.checked)}/>设为公共默认</label>}
          <button disabled={!selected.length||!template||busy||(needExpected&&!expected.trim())}
            onClick={()=>act(async()=>{
              await api('/external/bindings','PUT',{task_ids:selected,rubric_id:rid,expected:needExpected?expected:'',shared});
              setNote('已绑定 '+selected.length+' 个任务版本');bump(v=>v+1);
            })}>绑定所选 {selected.length} 题</button>
        </div>
        {template&&<p>通过线 {template.threshold}%　{template.rules.map((r:Row)=>r.name+' '+r.weight+'%'+(r.veto?'（否决项）':'')).join(' · ')}</p>}
        <div className="ext-actions">
          <button className="text-button" onClick={()=>jump('rubrics')}>管理评分模板</button>
          {!!selected.length&&<button className="text-button" disabled={busy} onClick={()=>act(async()=>{
            if(!confirm('解除所选任务的'+(shared?'公共':'个人')+'绑定？历史批次仍保留原标准。'))return;
            await api('/external/bindings','PUT',{task_ids:selected,rubric_id:'',shared});bump(v=>v+1)
          })}>解除{shared?'公共':'个人'}绑定</button>}
        </div>
      </div>:<p className="ext-ok">已自动沿用评分标准。勾选下方任务可更换模板。</p>}
      <div className="ext-scroll"><table><thead><tr><th><input aria-label="全选任务" type="checkbox" checked={selected.length===rows.length}
        onChange={e=>check(e.target.checked?rows.map(r=>r.id):[])}/></th><th>任务 / 题面</th><th>当前模板</th><th>启动检查</th></tr></thead>
        <tbody>{rows.map(r=><tr key={r.id}><td><input type="checkbox" aria-label={r.name} checked={selected.includes(r.id)}
          onChange={e=>check(e.target.checked?[...selected,r.id]:selected.filter(id=>id!==r.id))}/></td>
          <td><details><summary>{r.name} · {r.digest}</summary><p className="ext-answer">{r.prompt}</p></details>{r.attachments&&<small>含附件，仅发送文字</small>}</td>
          <td>{rulesFor(r)?<details><summary>{version(rulesFor(r)!)} · {r.shared?'公共':'个人'}</summary>
            {rulesFor(r)!.rules.map((x:Row,i:number)=><p key={i}>{x.name} · {x.weight}%　{x.value.split('{{expected}}').join(r.expected)}</p>)}
            <button className="text-button" onClick={()=>{select(r.rubric_id);check([r.id]);expect(r.expected);share(r.shared&&admin)}}>载入此题设置</button>
          </details>:'—'}</td><td className={issue(r)?'ext-warn':'ext-ok'}>{issue(r)||'就绪'}</td></tr>)}</tbody>
      </table></div></>}
  </section>;
  const preset=defaults[a.adapter];
  const input=(key:string,title:string,placeholder:string,required=false)=><label>{title}<input value={a[key]} required={required} placeholder={placeholder}
    onChange={e=>A({...a,[key]:e.target.value})}/></label>;
  const history=batches.filter(b=>b.snapshot.protocol==='external-v1');
  return <div className="ext">
    {page==='agents'&&<>
      <section><div className="toolbar"><h2>已接入的 Agent · {agents.length}</h2><button onClick={()=>jump('external')}>新建外部评测</button></div>
        {!agents.length&&<p className="muted">{admin?'填写下方接口信息，保存后可供平台用户选择。':'暂未接入服务，请联系管理员配置。'}</p>}
        {agents.map(x=><div className="ext-item" key={x.id}><div><strong>{version(x)}</strong><small>{modes[x.adapter]} · 最终回答{x.tools?' · 工具记录':''}{x.state?' · 最终状态':''}</small></div>
          <span className={x.ready?'ext-ok':'ext-warn'}>{x.ready?'配置齐全':'缺少密钥'}</span>
          {admin&&<button className="secondary" onClick={()=>{A(Object.fromEntries(Object.keys(blankAgent()).map(k=>[k,x[k]])));document.getElementById('ext-agent')?.scrollIntoView()}}>编辑为新版</button>}
          <button disabled={!x.ready} onClick={()=>{choose(x.id);jump('external')}}>去评测</button></div>)}
      </section>
      {admin&&<section id="ext-agent"><h2>添加 Agent</h2><p className="muted">仅连接可信测试环境。所有评测用户都能调用已保存的接口。同名保存会创建新版本。</p>
        <form onSubmit={e=>{e.preventDefault();act(async()=>{
          const x=await api('/external/agents','POST',a);await library();choose(x.id);A(blankAgent());setNote('已保存 v'+x.version+'，尚未发起请求')
        })}}>
          <div className="ext-cols">{input('name','显示名称','例如 售后客服',true)}
          <label>接入方式<select value={a.adapter} onChange={e=>{const adapter=e.target.value;A({...blankAgent(),name:a.name,adapter,output:defaults[adapter][1],header:adapter==='langgraph'?'api-key':'bearer'})}}>{options(modes)}</select></label>
          {input('url','完整 POST 地址','https://example.com'+preset[0],true)}
          {preset[2]&&input('target',preset[2],'填写服务端提供的 ID',true)}
          {input('key_env','密钥环境变量名（可选）','EXTERNAL_AGENT_DEMO_KEY')}
          <label>认证方式<select value={a.header} onChange={e=>A({...a,header:e.target.value})}><option value="bearer">Bearer Token</option><option value="api-key">X-API-Key</option></select></label>
          {['http','workflow','coze'].includes(a.adapter)&&input('input_key','题面输入字段','input',true)}
          {input('output','回复字段路径',preset[1],true)}
          {input('tools','工具记录路径（可选）','例如 tools，值为数组')}
          {input('state','最终状态路径（可选）','例如 state，值为对象')}</div>
          <div className="ext-box">使用同步 JSON 接口，字段路径用点分隔。密钥请在服务端配置，禁止填入明文。
            {a.adapter==='http'&&<p>请求 {code(JSON.stringify({[a.input_key]:'任务题面'}))}　响应示例 {code('{"answer":"已处理","tools":["query"],"state":{"ok":true}}')}</p>}</div>
          {msg}<button disabled={busy}>保存 Agent</button>
        </form></section>}{!admin&&msg}
    </>}
    {page==='rubrics'&&<>
      <div className="ext-actions"><button className={binding?'secondary':''} onClick={()=>bind(false)}>模板管理</button>
        <button className={binding?'':'secondary'} onClick={()=>bind(true)}>绑定任务</button>
        <button className="secondary" onClick={()=>jump('external')}>去外部评测 <Icon name="arrow"/></button></div>
      {binding?<>{msg}{grid}</>:<>
        <section><h2>已保存的模板 · {templates.length}</h2>
          {!templates.length&&<p className="muted">先选一个示例或从空白创建，保存后可绑定多道任务。</p>}
          {templates.map(x=><div className="ext-item" key={x.id}><div><strong>{version(x)}{!x.mine&&' · 共享'}</strong>
            <small>通过线 {x.threshold}% · {x.rules.map((r:Row)=>r.name+' '+r.weight+'%').join(' / ')}</small></div>
            <button className="secondary" onClick={()=>{T({name:x.name,threshold:x.threshold,rules:x.rules,judge_id:x.judge_id});document.getElementById('ext-template')?.scrollIntoView()}}>复制编辑</button>
            <button onClick={()=>{select(x.id);expect('');bind(true)}}>绑定任务</button></div>)}
        </section>
        <section id="ext-template"><h2>设计评分模板</h2>
          <p className="muted">同名保存为新版本，原绑定保持不变。{admin?'管理员模板全员可见。':'个人模板仅自己可见。'}</p>
          <div className="ext-actions">{presets.map(p=><button key={p.name} className="secondary" onClick={()=>T({...empty(),...p})}>{p.name}</button>)}
            <button className="text-button" onClick={()=>T(empty())}>清空</button></div>
          <form onSubmit={e=>{e.preventDefault();act(async()=>{
            const x=await api('/external/rubrics','POST',tpl);await library();select(x.id);expect('');setNote('已保存 v'+x.version+'，请选择评测集并绑定任务');bind(true)
          })}}>
            <div className="ext-cols"><label>模板名称<input required maxLength={90} value={tpl.name} placeholder="例如 售后处理标准" onChange={e=>T({...tpl,name:e.target.value})}/></label>
              <label>通过线（%）<input type="number" required min={1} max={100} value={tpl.threshold||''} onChange={e=>T({...tpl,threshold:+e.target.value})}/></label></div>
            <p>每个满足要求的评分项获得对应权重。否决项未通过时，保留得分并判定任务失败。</p>
            <p className="muted">可在要求中插入 {code('{{expected}}')}，绑定时填写每题的期望值。JSON 和状态核对指定字段，工具数组须按顺序完整匹配。</p>
            {tpl.rules.map((r:Row,i:number)=><div className="ext-box" key={i}><div className="ext-row">
              <label>评分项 {i+1}<input required value={r.name} placeholder="例如 退款金额" onChange={e=>editRule(i,{name:e.target.value})}/></label>
              <label>评分方式<select value={r.kind} onChange={e=>editRule(i,{kind:e.target.value,value:''})}>{options(types)}</select></label>
              <label className="ext-small">权重（%）<input type="number" required min={1} max={100} value={r.weight||''} onChange={e=>editRule(i,{weight:+e.target.value})}/></label>
              <label className="check"><input type="checkbox" checked={r.veto} onChange={e=>editRule(i,{veto:e.target.checked})}/>一票否决</label>
              <button type="button" className="secondary" disabled={tpl.rules.length===1} onClick={()=>T({...tpl,rules:tpl.rules.filter((_:Row,j:number)=>i!==j)})}>移除</button></div>
              <label>要求或期望值<textarea required rows={2} maxLength={3000} value={r.value} placeholder={examples[r.kind]} onChange={e=>editRule(i,{value:e.target.value})}/></label></div>)}
            {tpl.rules.some((r:Row)=>r.kind==='judge')&&<label>评分模型配置（另行调用，可能产生费用）<select required value={tpl.judge_id} onChange={e=>T({...tpl,judge_id:e.target.value})}>
              <option value="">选择评分模型</option>{models.map(m=><option key={m.id} disabled={!!m.issue} value={m.id}>{m.name} · {m.judge_label||m.issue}</option>)}</select></label>}
            {msg}<div className="ext-actions"><button type="button" className="secondary" disabled={tpl.rules.length>=20} onClick={()=>T({...tpl,rules:[...tpl.rules,rule('contains','','',Math.max(1,100-total))]})}>＋ 添加评分项</button>
            <span className={total===100?'ext-ok':'ext-warn'}>权重合计 {total} / 100%</span><button disabled={busy||total!==100}>保存模板</button></div>
          </form>
        </section></>}
    </>}
    {page==='external'&&<>
      <section><div className="toolbar"><h2>新建外部评测</h2><div className="ext-actions"><button className="secondary" onClick={()=>jump('agents')}>Agent 接入</button>
        <button className="secondary" onClick={()=>jump('rubrics')}>评分模板库</button></div></div>
        <div className="ext-cols"><label>被测 Agent<select value={agentId} onChange={e=>choose(e.target.value)}><option value="">选择已接入的 Agent</option>
          {agents.map(x=><option disabled={!x.ready} key={x.id} value={x.id}>{version(x)} · {modes[x.adapter]}{!x.ready?' · 缺少密钥':''}</option>)}</select></label>{setPicker}</div>
        <div className="ext-row"><label>批次名称<input value={name} maxLength={90} placeholder="例如 售后回归测试" onChange={e=>setName(e.target.value)}/></label>
          <label className="ext-small">每题次数<input type="number" min={1} max={10} value={trials||''} onChange={e=>repeat(+e.target.value)}/></label>
          <label className="ext-small">超时（秒）<input type="number" min={10} max={900} value={timeout||''} onChange={e=>limit(+e.target.value)}/></label></div>
        {!agents.length&&<p className="muted">请先接入一个 Agent，再选择业务评测集。每题自动沿用已绑定的评分模板。</p>}</section>
      {grid}
      <section>
        <div className="toolbar"><h2>评测前自检</h2>
          <button className="secondary" disabled={busy||!agent||!rows.length} onClick={()=>act(async()=>{
            const key=request.current;setReport(null);
            const result=await api('/external/preflight','POST',config);
            if(key===request.current)setReport(result);
          })}>运行自检与评分器自测</button>
        </div>
        <p className="muted">检查服务连接、任务与证据配置，并用正反例测试评分规则。不发送题面或调用模型。提交时会自动复查，异常将阻止启动。</p>
        {report&&<Preflight report={report}/>}
      </section>
      <section><div className="toolbar"><h2>执行确认</h2><span className="ext-pill">{ready} / {rows.length} 题就绪 · 计划 {rows.length*trials} 次</span></div>
        <p className="muted">每次仅发送文本题面，不附带素材、工具环境或评分标准。工具和状态取自 Agent 自报数据。请核对上方题面，确认适合外发。</p>
        {withJudge&&<p className="ext-warn">模型评审会另行向评分模型发送题面、回答与标准，可能产生额外费用。</p>}
        <label className="check"><input type="checkbox" checked={consent} onChange={e=>agree(e.target.checked)}/>已确认数据允许外发，目标为可安全重复执行的测试环境</label>
        {msg}<button disabled={busy||!consent||!name.trim()||!agent?.ready||!rows.length||ready!==rows.length||!Number.isInteger(trials)||trials<1||trials>10||!Number.isInteger(timeout)||timeout<10||timeout>900}
          onClick={()=>act(async()=>{
            const batch=await api('/external/evaluations','POST',config,{'Idempotency-Key':request.current});
            request.current=crypto.randomUUID();agree(false);open(batch.id);await refresh()
          })}>开始评测</button> <button className="secondary" onClick={()=>act(async()=>{await library();await refresh();bump(v=>v+1)})}>刷新配置</button>
      </section>
      <section><h2>近期外部评测</h2>{!history.length&&<p className="muted">提交后可在这里和「评测批次」查看进度与逐项评分。</p>}
        {history.map(b=><div className="ext-item" key={b.id}><div><strong>{b.name}</strong><small>{b.snapshot.model_name} · {b.snapshot.set_name}</small></div>
          <span>{label[b.status]} · 已评分 {b.valid}/{b.total}</span>
          {b.scorecard&&<small>原始 {b.pass_rate==null?'—':(100*b.pass_rate).toFixed(1)+'%'} · 有效 {b.scorecard.pending?'待复核':b.scorecard.pass_rate==null?'—':(100*b.scorecard.pass_rate).toFixed(1)+'%'}</small>}
          {(b.errors>0||(b.valid>0&&b.pass_rate<1))&&<a href={'#failures/'+b.id}>失败归因</a>}
          <button className="secondary" onClick={()=>open(b.id)}>查看详情</button></div>)}</section>
    </>}
  </div>
}

export function ExternalGrade({trial,rubric,api,done}:{trial:Row,rubric:Row,api:Api,done:()=>Promise<void>}){
  const [votes,setVotes]=useState<Row>({}),[reason,explain]=useState(''),[error,fail]=useState(''),[busy,lock]=useState(false);
  const result=trial.result;
  if(!rubric)return null;
  const manual=(result?.criteria||[]).filter((r:Row)=>r.kind==='manual');
  return <div className="ext">
    <div className="ext-box"><strong>{version(rubric)} · 通过线 {rubric.threshold}%</strong>
      {result&&<p>耗时 {result.latency_ms} ms　{result.task_score!=null?'得分 '+Math.round(result.task_score*100)+' / 100':'待人工复核'}
        {result.vetoed&&' · 触发一票否决'}{result.reviewer&&' · 复核人 '+result.reviewer}</p>}
      <details open><summary>任务题面</summary><p className="ext-answer">{trial.prompt}</p></details>
      {result&&<details open><summary>Agent 回复（最多显示 4000 字，完整证据见执行附件）</summary><p className="ext-answer">{result.answer}</p></details>}
      {(result?.criteria||rubric.rules).map((r:Row,i:number)=><div key={i} className="ext-item">
        <div><strong>{r.name} · {types[r.kind]} · {r.weight}% {r.veto&&' · 否决项'}</strong>
        <small>{r.value}</small>{r.reason&&<p>{r.reason}</p>}</div>
        {r.passed!=null&&<span className={r.passed?'ext-ok':'ext-warn'}>{r.passed?'通过':'未通过'}</span>}
      </div>)}
      {trial.status==='waiting_review'&&<form onSubmit={async e=>{
        e.preventDefault();lock(true);fail('');
        try{await api('/external/review/'+trial.id,'POST',{verdicts:manual.map((_:Row,i:number)=>votes[i]==='yes'),reason});await done()}
        catch(e){fail((e as Error).message)}finally{lock(false)}
      }}>
        {manual.map((r:Row,i:number)=><label key={i}>{r.name}<select required value={votes[i]||''} onChange={e=>setVotes({...votes,[i]:e.target.value})}><option value="">请选择</option><option value="yes">通过</option><option value="no">未通过</option></select></label>)}
        <label>复核理由<textarea required maxLength={1000} value={reason} onChange={e=>explain(e.target.value)}/></label>
        {error&&<p className="error">{error}</p>}<button disabled={busy||!reason.trim()}>提交复核</button>
      </form>}
    </div>
  </div>
}
