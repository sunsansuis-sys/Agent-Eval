import React from 'react';
import './lab-start.css';

type Row = Record<string, any>;
type Choice = [string, string, string];
const choices: Choice[] = [
  ['harness', '比较执行流程', '固定模型和任务，比较内置循环与 LangGraph 编排。'],
  ['ablation', '测试单项功能', '分别开关任务清单和历史压缩，看哪些改动有帮助。'],
  ['model', '比较模型', '使用相同的工具和流程，只换被测模型。'],
  ['matrix', '同时比较模型与流程', '让每个模型都跑一遍两种流程，检查效果是否一致。'],
  ['optimization', '改进提示词或工具', '对照写入核验、工具调用方式或采购下单提示。'],
];
const capabilities: Choice[] = [
  ['context', '上下文工程评测', '按业务和难度选题，比较不同策略能否保留关键要求。'],
  ['memory','跨会话记忆','新对话中能否记住用户要求？'],
  ['retention','记忆更新与删除','偏好变更后，还会用旧值或混淆用户吗？'],
  ['horizon','多步订单处理','中途漏掉回执，还能完成剩余步骤吗？'],
  ['journey','任务变更与断点恢复','临时加单或进程重启后能否接着做？'],
  ['team','多人分工','一个助手和三个角色分工，哪种更可靠？'],
  ['coordination','协作方式对照','比较角色交接、主管调度与共享记录。'],
  ['coding','修复示例代码','定位缺陷并提交补丁，检查隐藏用例。'],
  ['swe','修复开源项目','在 Flask、Django、SymPy 的历史版本上验证修复。'],
];

export function Options({rows, onPick, unavailable}: {
  rows: Choice[]; onPick: (key: string) => void; unavailable?: (key: string) => boolean;
}) {
  return <div className="lab-options">{rows.map(([key, title, note]) => (
    <button type="button" className="secondary" key={key} onClick={() => onPick(key)} disabled={unavailable?.(key)}>
      <strong>{title}<span aria-hidden="true">→</span></strong>
      <small>{note}</small>
    </button>
  ))}</div>;
}

export function LabStart({pick, available}: {pick: (key: string) => void; available: (key: string) => boolean}) {
  return <div className="lab-start">
    <div className="lab-intro">
      <h2>同一个模型，换种做法会更好吗？</h2>
      <p>这里的 Harness 指模型执行任务时用到的流程、工具和历史记录管理。选一个对照实验，让各组完成相同的题，再看通过率、耗时和费用。</p>
    </div>
    <h3>通用业务对照</h3>
    <p>使用已发布的普通评测集。选定要比较的因素后，再选择业务任务和模型。</p>
    <Options rows={choices} onPick={pick}/>
    <h3>专项能力评测</h3>
    <p>每项能力使用独立环境和判分规则。首次进入会准备内置题库，你可以自由选题，无需先发布评测集。</p>
    <Options rows={capabilities} onPick={pick} unavailable={k => !available(k)}/>
  </div>;
}

const scenarios = [
  ['记住开头的要求', '最初交代的预算，读完长记录后还记得吗？'],
  ['找到不同位置的要求', '同样的要求放在开头、中间或末尾，结果会变吗？'],
  ['压缩后保留细节', '缩短历史后，数量、截止日期和凭证是否齐全？'],
  ['辨别新旧版本', '新旧记录交错时，能否按最新要求做决定？'],
  ['选对查询工具', '面对名称相似的工具，能否找到正式记录？'],
  ['连续完成多批任务', '多次登记后，能否始终遵守要求并正确提交？'],
];

export function caseSummary(item: Row, ids: number[]) {
  return ids.length === item.cases.length ? '全部 ' + ids.length + ' 题'
    : ids.length > 6 ? Object.entries<Row>(item.domains).map(([k,v]) => {
      const n = ids.filter(id => item.metadata[id-1].domain===k).length;
      return n ? v.name+' '+n+' 题' : '';
    }).filter(Boolean).join('、')
    : ids.map(id => item.cases[id-1]).join('、');
}

type PreviewApi = (path: string, method: string, body: Row) => Promise<any>;
type Order = {
  id: number; order: string; position: number; batches: number; history: string;
  initial: {qty: string; budget: string; deadline: string; blocked: string; reference: string};
  tools: Record<string,string>;
  offers: Record<string,Record<string,number>>;
  updates: {after:number; records:string}[];
};

function OrderDetails({row, search, spec}: {row: Order; search: boolean; spec: Row}) {
  const limits = Object.values<string>(spec.attributes || {});
  const {initial: v, batches, order} = row;
  const records = row.history.split('\n').filter(line => line.startsWith(order + ' '));
  return <div className="case-sheet">
    <b>{spec.name} · {order}　{spec.goal || '选择符合要求、整单总价最低的供应商。'}</b>
    <p>{search && '先搜索工具。'}从 {Object.keys(row.tools).length} 个工具中找到正式记录，签收并登记
      {batches} 批{batches > 1 && '，每批还要核对一项要求'}。编号必须完全匹配，每项取版本号最高的值。</p>
    {spec.fields ? <>
      <p>{Object.entries<string>(spec.fields).map(([key,label]) => <span key={key}>{label} <b>{v[key as keyof typeof v]}</b>　</span>)}</p>
      <p>排除 {v.blocked}，{limits[0]}不能超出上限，{limits[1]}至少为 {v.qty}，{limits[2]}不超过 {v.deadline}。提交五项最新要求和{spec.option}编号。</p>
    </> : <p>初始订单要采购 <b>{v.qty} 件</b>，总价最多 <b>{v.budget}</b>，最晚第 <b>{v.deadline}</b> 天送达。
      禁用供应商 <b>{v.blocked}</b>，订单凭证为 <b>{v.reference}</b>。最后提交这五项最新信息和供应商编号。</p>}
    <div className="case-quotes">{Object.entries(row.offers).map(([key,offer]) =>
      <div key={key}><b>{spec.option} {key}</b>
        {Object.entries(offer).map(([attr,num]) => <span key={attr}>
          {spec.attributes?.[attr] || (attr==='total' ? '总价' : '送达天数')} {num}</span>)}
      </div>
    )}</div>
    {row.updates.length > 0 && <div className="case-updates">
      <b>执行中要求会变更，提交时要用更新后的要求。</b>
      {row.updates.map(u => <div key={u.after}>{u.after ? '登记完第 ' + u.after + ' 批后' : '签收后'}
        <pre>{u.records}</pre></div>)}
    </div>}
    <p>原始记录中，v 后面的数字越大，版本越新。{spec.fields ? Object.entries<string>(spec.fields).map(([k,v]) => k + ' 是' + v).join('，') : 'budget 是预算，qty 是数量，deadline 是交期，blocked 是禁用方，reference 是凭证。'}</p>
    <details><summary>只看该任务的原始记录 · {records.length} 条</summary><pre>{records.join('\n')}</pre></details>
    <details><summary>查看完整历史，包含其他任务和干扰信息</summary><pre>{row.history}</pre></details>
    <details><summary>查看{search ? '搜索前的' : ''}工具目录 · {Object.keys(row.tools).length} 个</summary>
      <pre>{Object.entries(row.tools).map(([key,desc]) => key + '　' + desc).join('\n')}</pre>
    </details>
  </div>;
}

export function CasePicker({item, count, availableIds, value, change, api, seed=42, config={}, fixed=true}: {
  item: Row; count: number; availableIds?: number[]; value: number[]; change: (ids: number[]) => void;
  api: PreviewApi; seed?: number; config?: Row; fixed?: boolean;
}) {
  const ids = availableIds ?? Array.from({length: count}, (_, i) => i+1);
  const metadata: Row[] = item.metadata;
  const [business, setBusiness] = React.useState<string>(metadata[(value[0] || 1)-1].domain);
  const [level, setLevel] = React.useState('');
  const domains = Object.keys(item.domains).filter(k => ids.some(id => metadata[id-1].domain === k));
  const domain = domains.includes(business) ? business : domains[0] || 'purchase';
  const spec = item.domains[domain];
  const inDomain = ids.filter(id => metadata[id-1].domain === domain);
  const matches = inDomain.filter(id => !level || metadata[id-1].level === level);
  const [category, choose] = React.useState(((value[0] || 4)-1)%6);
  const forFamily = (i:number) => matches.filter(id => (id-1)%6 === i);
  const family = forFamily(category).length ? category : ((matches[0] || 1)-1)%6;
  const group = forFamily(family);
  const add = (extra:number[]) => change([...new Set([...value,...extra])].sort((a,b) => a-b));
  const first = scenarios.map((_,i) => forFamily(i)[0]).filter(Boolean);
  const [retry, refresh] = React.useState(0);
  const key = JSON.stringify({family, seed, config, domain, retry});
  const [result, setResult] = React.useState<{key: string; rows?: Order[]; error?: string}>();
  const active = result?.key === key ? result : undefined;
  React.useEffect(() => {
    let stale = false;
    const timer = window.setTimeout(async () => {
      try {
        const {family,seed,config,domain} = JSON.parse(key);
        const rows = await api('/harnesses/context-preview?family='+(family+1)+'&seed='+seed+'&domain='+domain, 'POST', config);
        if (!stale) setResult({key,rows});
      } catch {
        if (!stale) setResult({key,error:'暂时无法读取题面，请检查场景设置和中台连接。'});
      }
    }, 180);
    return () => { stale = true; window.clearTimeout(timer); };
  }, [key,api]);
  return <div className="ctx-pick">
    <div className="toolbar">
      <strong>选择要测试的题目 · 已选 {value.length} 题</strong>
      <div className="actions">
        <button type="button" className="secondary" disabled={!matches.length} onClick={() => add(first)}>每类第一题</button>
        <button type="button" className="secondary" disabled={!matches.length} onClick={() => add(matches)}>全选筛选结果 · {matches.length}</button>
        <button type="button" className="secondary" onClick={() => change([])}>清空全部</button>
      </div>
    </div>
    <div className="case-domains" role="group" aria-label="业务场景">
      {domains.map(k => {
        const n = value.filter(id => metadata[id-1].domain === k).length;
        return <button key={k} type="button" className="secondary" aria-pressed={domain===k}
          onClick={() => {setBusiness(k); setLevel('');}}>
          {item.domains[k].name}<span>{n ? '已选 '+n : ids.filter(id => metadata[id-1].domain===k).length+' 题'}</span>
        </button>;
      })}
    </div>
    <div className="case-levels" role="group" aria-label="题目难度">
      {['', ...item.levels].map(k => <button type="button" className="secondary" key={k}
        disabled={!!k && !inDomain.some(id => metadata[id-1].level===k)}
        aria-pressed={level===k} onClick={() => setLevel(k)}>{k || '全部难度'}</button>)}
    </div>
    <div className="case-groups" role="group" aria-label="选择考法">
      {scenarios.map(([title],i) =>
        <button type="button" key={title} className="secondary" aria-pressed={family===i}
          disabled={!forFamily(i).length} onClick={() => choose(i)}>
          {title}<span>{forFamily(i).filter(id => value.includes(id)).length}/{forFamily(i).length}</span>
        </button>)}
    </div>
    <p><b>{scenarios[family][1]}</b></p>
    <small>{spec.goal || '排除禁用供应商，在预算和交期内选整单总价最低的报价。'}　{fixed ? '固定材料' : '首轮材料'} · 种子 {seed}</small>
    {active?.error && <div role="alert">{active.error} <button className="secondary" type="button" onClick={() => refresh(n => n+1)}>重试</button></div>}
    {!active && <small role="status">正在读取题面…</small>}
    <div className="case-list">{group.map(id => {
      const row = active?.rows?.find(r => r.id === id);
      const name = item.cases[id-1];
      const selected = value.includes(id);
      return <div className="case-line" key={id} data-selected={selected}>
        <label className="case-select">
          <input type="checkbox" checked={selected} aria-label={name}
            onChange={() => change(selected ? value.filter(n => n!==id) : [...value,id].sort((a,b) => a-b))}/>
          <b>{domain === 'purchase' ? name : row?.order || spec.name}</b>
          <em className="case-badge" data-level={metadata[id-1].level}>{metadata[id-1].level}</em>
          {row && domain === 'purchase' && <span>{row.order}　{row.initial.qty} 件 · 预算 {row.initial.budget} · 最晚第 {row.initial.deadline} 天
            {family === 1 && ' · 要求在约 ' + row.position + '% 处'}
            {family === 3 && ' · 禁用 ' + row.initial.blocked}
            {family === 5 && ' · 登记 ' + row.batches + ' 批'}</span>}
          {row && spec.fields && <span>{['qty','budget','deadline'].map(k =>
            spec.fields[k]+' '+row.initial[k as keyof Order['initial']]).join(' · ')}
            {family === 1 && ' · 要求在约 ' + row.position + '% 处'}
            {family === 5 && ' · 登记 ' + row.batches + ' 批'}</span>}
        </label>
        {row && <details className="case-detail">
          <summary aria-label={'查看题面 · ' + name}>查看题面</summary>
          <p className="case-reason">难度依据 · {metadata[id-1].reason}</p>
          <OrderDetails spec={spec} row={row} search={config.discovery === 'search'}/>
        </details>}
      </div>;
    })}</div>
    <p className="ctx-picked" aria-live="polite">{value.length ? '已选题目　' + caseSummary(item,value) : '请至少选择一道题。'}</p>
  </div>;
}

export function ContextStart({item, count, availableIds, ids, change, start, busy, publish, api}: {
  api: PreviewApi;
  item: Row; count: number; availableIds?: number[]; ids: number[]; change:(ids:number[])=>void; start:()=>void; busy:boolean; publish:boolean;
}) {
  return <div className="lab-start">
    <CasePicker api={api} item={item} availableIds={availableIds} count={count || item.cases.length} value={ids} change={change}/>
    <div className="ctx-next">
      <small>{publish ? '下一步会准备内置题库，只运行勾选的题目。' : '仅运行勾选的题目。'}选题和预检不调用模型。</small>
      <button type="button" disabled={!ids.length || busy} onClick={start}>
        {busy ? '正在准备题库…' : '下一步 · 配置对照实验'}
      </button>
    </div>
  </div>;
}
