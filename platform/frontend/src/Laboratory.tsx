import {profileName, profileIssue} from './Resources';
import { Options, CasePicker, ContextStart, LabStart, caseSummary } from './LabStart';
import { CampaignList } from './CampaignRecords';
import { purchaseNames, strategyName } from './terms';
import { PurchaseGuide } from './TermsHelp';
import { DepthPanel } from './M8Lab';
import React, { useEffect, useState, useRef } from 'react';
import { Icon, Field } from './Visuals';
import { ReviewDesk } from './ReviewDesk';
import { ChallengeLab, Confidence } from './ChallengeLab';
import { GateEditor, Gates, Diagnostics, ForkPanel, ForkSummary } from './Diagnostics';
import { PolicyChoices } from './AdvancedLab';
import { DriverPicker, Frontier, settings } from './ContextLab';
import { ProbeCards, ProbeFacts, ProbeInfo, ProbeResults } from './ProbeLab';
import './laboratory.css';
const CustomLab=React.lazy(()=>import('./CustomLab').then(m=>({default:m.CustomLab})));
const TransferReport=React.lazy(()=>import('./TransferReport').then(m=>({default:m.TransferReport})));
type Row = Record<string, any>;
type API = (path: string, method?: string, body?: unknown, headers?: Record<string, string>) => Promise<any>;
type Props = {
  campaigns: Row[];
  campaignWarning: string;
  viewCampaign: (id: string) => void;
  contextOnly?: boolean;
  api: API;
  models: Row[];
  sets: Row[];
  admin: boolean;
  selected: string;
  select: (id: string) => void;
  open: (id: string) => void;
  refresh: () => Promise<void>;
};
const pct = (n: number | null) => (n == null ? '—' : (n * 100).toFixed(1) + '%');
const modes: Record<string, string> = {
  harness: '框架对照',
  ablation: '功能开关对照',
  model: '模型对照',
  matrix: '模型与框架交叉对比',
  optimization: '策略优化',
};
const variants: Record<string, string> = {
  base: '两项都关闭',
  todo: '只开任务清单',
  compact: '只开历史压缩',
  both: '两者同时启用',
};
const states: Record<string, string> = {
  queued: '排队中',
  executing: '执行中',
  grading: '评分中',
  running: '运行中',
  completed: '已完成',
  completed_with_errors: '有错误',
  execution_error: '执行错误',
  grading_error: '评分错误',
  cancelled: '已取消',
  cancelling: '取消中',
  waiting_grading: '待评分',
  timed_out: '超时',
};
const toggle = (list: string[], v: string) => (list.includes(v) ? list.filter((x) => x !== v) : [...list, v]);
const purchaseFactors = ['allocation','allocation_2x2','adaptive_stop','stop_ablation'];
function compatibleSet(s:Row, f:Row, probes:Row) {
  if (f.mode==='optimization' && probes[f.factor]) return s.status===f.factor;
  if (s.status !== 'published' && s.status !== 'sealed') return false;
  if (purchaseFactors.includes(f.factor)) return s.rule_only || s.status==='sealed';
  if (f.factor==='transport' || f.fault!=='fixture') return s.inventory;
  return true;
}
const defaults: Row = {
  name: '框架对照实验',
  mode: 'harness',
  model_ids: [],
  task_set_id: '',
  trials: 3,
  concurrency: 2,
  timeout: 900,
  max_turns: 30,
  sandbox: false,
  todo: false,
  compact: false,
  threshold: 0.7,
  keep_recent: 3,
  framework: 'native',
  factor: 'prompt',
  fault: 'fixture',
  variants: Object.keys(variants),
};
const outcome = (r: Row) =>
  r.passed == null ? states[r.status] || r.status : (r.passed ? '通过 ' : '未通过 ') + r.score.toFixed(3);
const cellName = (c: Row) => c.model + ' / ' + strategyName(c.harness.label, c.strategy?.prompt);

export function Timeline({ api, aid }: { api: API; aid: string }) {
  const scope = useRef<HTMLDivElement>(null);
  const [data, setData] = useState<Row | null>(null),
    [err, setErr] = useState(''),
    [requests, setRequests] = useState(false),
    [reload, setReload] = useState(0);
  useEffect(() => {
    if (!aid) return;
    let stale = false;
    setData(null);
    setRequests(false);
    setErr('');
    api('/attempts/' + aid + '/timeline')
      .then((d) => {
        if (!stale) {
          setData(d);
          if (d.nodes.some((n: Row) => n.request) && (d.source_id || !d.turns)) setRequests(true);
        }
      })
      .catch((e) => {
        if (!stale) setErr(e.message);
      });
    return () => {
      stale = true;
    };
  }, [aid, reload]);
  if (!aid) return <div className="empty">尚未开始执行</div>;
  if (err) return <div className="error">{err}</div>;
  if (!data) return <p>正在读取执行步骤…</p>;
  const h = data.profile,
    c = data.counts;
  const nodes = data.nodes.filter((n: Row) => !!n.request === requests);
  const first = data.nodes.find((n: Row) => n.time)?.time;
  return (
    <div className="timeline" ref={scope}>
      <div className="toolbar">
        <h3>
          {data.turns} 轮 · {data.wall == null ? '耗时未知' : data.wall.toFixed(2) + ' s'}
        </h3>
        <button
          className="tool"
          title="刷新执行记录"
          aria-label="刷新执行记录"
          onClick={() => setReload((r) => r + 1)}
        >
          <Icon name="refresh" />
        </button>
      </div>
      {data.findings?.length > 0 && (
        <div className="signals">
          <b>按规则检查执行记录 · {data.findings.length} 条观察</b>
          {data.findings.map((f: Row, i: number) => (
            <div key={i}>
              {f.summary}
              {f.events.map((id: number) => (
                <button
                  key={id}
                  className="back"
                  onClick={() => {
                    setRequests(!!data.nodes.find((n: Row) => n.id === id)?.request);
                    requestAnimationFrame(() => {
                      const el = scope.current?.querySelector<HTMLDetailsElement>(
                        '[data-event="' + id + '"]',
                      );
                      if (el) {
                        el.open = true;
                        el.scrollIntoView({ block: 'center' });
                      }
                    });
                  }}
                >
                  #{id}
                </button>
              ))}
            </div>
          ))}
        </div>
      )}
      {data.mcp && (
        <details>
          <summary>MCP 工具、参数与结果映射</summary>
          <pre>{JSON.stringify(data.mcp, null, 2)}</pre>
        </details>
      )}
      {h?.todo && (
        <small>任务清单 · {c.todo ? c.valid_todo + ' / ' + c.todo + ' 次有效' : '已启用，模型未调用'}</small>
      )}
      {h?.compact && (
        <small>
          历史压缩 ·{' '}
          {c.micro + c.auto + c.manual
            ? '截断 ' + c.micro + ' 次，摘要 ' + c.summaries + ' / ' + (c.auto + c.manual) + ' 次成功'
            : data.turns <= h.keep_recent
              ? '已启用，尚在保留最近 ' + h.keep_recent + ' 轮的范围内，未触发摘要'
              : '已启用，未检测到可截断的旧结果或摘要事件'}{' '}
        </small>
      )}
      <label className="check">
        <input type="checkbox" checked={requests} onChange={(e) => setRequests(e.target.checked)} />
        查看请求与重试
      </label>
      <div className="events">
        {nodes.map((n: Row) => (
          <details
            data-event={n.id}
            key={aid + ':' + n.id}
            className={(n.parent ? 'nested ' : '') + 'node-' + n.status}
          >
            <summary>
              <span>
                {first && n.time
                  ? '+' + Math.max(0, (Date.parse(n.time) - Date.parse(first)) / 1000).toFixed(2) + 's'
                  : '—'}
              </span>
              <b>{n.name}</b>
              {n.ms != null && <small>{Math.round(n.ms)} ms</small>}
            </summary>
            <small>
              #{n.id} {n.parent ? ' · 父节点 #' + n.parent : ''} · {n.status} ·{' '}
              {n.start && n.end ? n.start + ' → ' + n.end : n.time}
            </small>
            <pre>{n.detail}</pre>
          </details>
        ))}
        {!nodes.length && <div className="empty">还没有相关记录</div>}
      </div>
    </div>
  );
}

function Builder({
  props,
  initial,
  catalog,
  created,
  close,
}: {
  props: Props;
  initial: Row;
  catalog: Row;
  created: (e: Row) => void;
  close: (cases?: number[]) => void;
}) {
  const { api, models, sets, admin, refresh } = props;
  const [showCases, setShowCases] = useState(false);
  const [issueCount, setIssueCount] = useState(3);
  const [form, setForm] = useState<Row>(initial),
    [preview, setPreview] = useState<Row | null>(null),
    [error, setError] = useState(''),
    [busy, setBusy] = useState(false);
  const key = useRef(crypto.randomUUID());
  const many = form.cross_models || ['matrix', 'model'].includes(form.mode),
    ablate = form.mode === 'ablation';
  const change = (patch: Row) => {
    const next = { ...form, ...patch };
    const suite = sets.find(s=>s.id===next.task_set_id);
    if (suite && !compatibleSet(suite,next,catalog.probes)) {
      next.task_set_id=''; next.sandbox=false;
    }
    else if (suite?.sandbox) {
      if (['harness','matrix'].includes(next.mode) || next.framework==='langgraph') {
        next.task_set_id='';
        next.sandbox=false;
      } else next.sandbox=true;
    } else if (sets.find(s=>s.id===form.task_set_id)?.sandbox) next.sandbox=false;
    if (next.factor === 'adaptive_stop' && next.cross_models) { next.execution_guard=true; next.framework='native'; }
    if (form.factor === 'adaptive_stop' && next.factor !== form.factor) {
      next.cross_models = next.execution_guard = false;
      if (!['model', 'matrix'].includes(next.mode)) next.model_ids = next.model_ids.slice(0, 1);
    }
    setForm(next);
    setPreview(null);
    setError('');
    key.current = crypto.randomUUID();
  };
  async function act(fn: () => Promise<void>) {
    if (busy) return;
    setBusy(true);
    setError('');
    try {
      await fn();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  const input = (k: string, label: string, min: number, max: number, step = 1) => (
    <label>
      {label}
      <input
        required
        type="number"
        min={min}
        max={max}
        step={step}
        value={form[k]}
        onChange={(e) => change({ [k]: e.target.value === '' ? '' : Number(e.target.value) })}
      />
    </label>
  );
  const checkbox = (k: string, label: string) => (
    <label className="check">
      <input type="checkbox" checked={form[k]} onChange={(e) => change({ [k]: e.target.checked })} />
      {label}
    </label>
  );
  const selectedSet = sets.find((t) => t.id === form.task_set_id);
  const context = form.factor === 'context';
  const caseCount = selectedSet?.task_ids?.length || 0;
  const cases: number[] = form.context_cases ?? selectedSet?.case_ids ?? Array.from({length:caseCount}, (_, i) => i+1);
  const optimizing = form.mode === 'optimization';
  const baseProbe = optimizing && catalog.probes?.[form.factor];
  const probe = baseProbe?.custom ? {...baseProbe,cases:selectedSet?.case_names||[]} : baseProbe;
  const allowedSets = sets.filter(s=>compatibleSet(s,form,catalog.probes));
  const availableCases:number[] = selectedSet?.case_ids || [];
  const chosenCases:number[] = form.probe_cases ?? availableCases;
  const setLabel = probe ? probe.title+'专项题库' : purchaseFactors.includes(form.factor) ? '多供应商采购评测集'
    : form.factor==='transport' || form.fault!=='fixture' ? '库存回归评测集' : '已发布的业务评测集';
  const ruleOnly = !!probe || !!selectedSet?.rule_only;
  const pairedStop = optimizing && form.factor === 'adaptive_stop';
  const disabledNative = (form.mode === 'model' || optimizing) && form.framework === 'langgraph';
  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        if (context && !cases.length) { setError('请至少选择一道题。'); return; }
        if (probe && !context && !chosenCases.length) { setError('请至少选择一道专项题。'); return; }
        if (form.model_ids.length < (many ? 2 : 1)) { setError(many ? '请至少选择两个被测模型。' : '请选择被测模型。'); return; }
        act(async () => setPreview(await api('/experiments/preview', 'POST', form)));
      }}
    >
      <fieldset disabled={busy}>
        <section>
          <div className="toolbar">
            <h2>
              <Icon name="tune" />
              配置实验
            </h2>
            <button type="button" className="secondary" onClick={() => close(context ? cases : undefined)}>
              返回
            </button>
          </div>
          {context && probe && <div className="ctx-summary">
            <strong>第一步 · 确认题目和测试材料</strong>
            <details onToggle={e => setShowCases(e.currentTarget.open)}>
              <summary>查看题面或修改选题 · {cases.length} 题</summary>
              {showCases && <CasePicker api={api} item={probe} count={caseCount} availableIds={selectedSet?.case_ids} value={cases}
                seed={form.scenario_seed} config={form.context || {}} fixed={!!form.fixed_context}
                change={ids => change({context_cases: ids})}/>}
            </details>
            <p>{cases.length ? caseSummary(probe,cases) : '还没选题，请展开「修改选题」选择至少一道题。'}</p>
            <label className="check">
              <input type="checkbox" checked={!!form.fixed_context}
                onChange={e => change({fixed_context:e.target.checked})}/>
              固定测试材料，每次重复都使用同一份材料
            </label>
            <small>{form.fixed_context
              ? '题号、随机种子、题库版本和场景参数相同时，测试材料保持一致。模型的回答仍可能变化。'
              : '每次重复都会更换材料。同一次重复里，不同策略仍使用同一份材料。'}</small>
            <h3>第二步 · 选择要比较的策略</h3>
          </div>}
          {probe && <DriverPicker form={form} item={probe} change={change} />}
          {probe && (form.factor === 'context' || form.probe_runners) ? null : probe?.advanced ? (
            <PolicyChoices
              item={probe}
              kind={form.factor}
              selected={form.policies || probe.policies}
              change={(policies) => change({ policies })}
            />
          ) : probe ? (
            <ProbeInfo kind={form.factor} item={probe} />
          ) : (
            <div className="modes">
              {Object.entries(modes).map(([id, label]) => (
                <button
                  key={id}
                  className={form.mode === id ? '' : 'secondary'}
                  aria-pressed={form.mode === id}
                  type="button"
                  onClick={() =>
                    change({
                      mode: id, cross_models: false, execution_guard:false,
                      model_ids: ['model', 'matrix'].includes(id)
                        ? form.model_ids
                        : form.model_ids.slice(0, 1),
                      name: form.name === modes[form.mode] + '实验' ? label + '实验' : form.name,
                      framework: 'native',
                      fault: 'fixture',
                      factor: 'prompt',
                      todo: false,
                      compact: false,
                      sandbox: false,
                    })
                  }
                >
                  {label}
                </button>
              ))}
            </div>
          )}
          {context && <h3>第三步 · 命名实验并选择模型</h3>}
          <div className="grid2">
            <label>
              实验名称
              <input
                required
                maxLength={80}
                value={form.name}
                onChange={(e) => change({ name: e.target.value })}
              />
            </label>
            <label>
              {setLabel}
              <select
                required
                disabled={!allowedSets.length}
                value={form.task_set_id}
                onChange={(e) => {
                  const id = e.target.value;
                  const nextSet = sets.find(t => t.id === id);
                  const allowed:number[]=nextSet?.case_ids || Array.from({length:nextSet?.task_ids?.length||0},(_,i)=>i+1);
                  change({task_set_id:id, ...(context ? {context_cases: cases.filter(n => allowed.includes(n))}
                    : probe ? {probe_cases:undefined} : {})});
                }}
              >
                <option value="">{allowedSets.length?'选择'+setLabel:'暂无兼容的评测集'}</option>
                {allowedSets
                  .map((s) => (
                    <option key={s.id} value={s.id} disabled={s.sandbox && (disabledNative || ['harness','matrix'].includes(form.mode))}>
                      {s.name}{' '}
                      {s.sandbox && '· 需内置流程和 Docker '}
                      {!['coding', 'swe'].includes(s.status) &&
                        !probe?.advanced &&
                        '· ' + (s.count ?? s.task_ids.length) + ' 题'}
                    </option>
                  ))}
              </select>
            </label>
          </div>
          {!allowedSets.length && <p className="set-purpose">此配置需要{setLabel}。请{admin?'准备相应题库或更换对照方式':'更换对照方式或联系管理员发布兼容版本'}。</p>}
          {probe && <p className="set-purpose">这里仅列出{probe.title}专用版本。普通业务评测集请从「通用业务对照」进入。选题只影响本次实验。</p>}
          {probe && !context && selectedSet && <div className="probe-picker">
            <div className="toolbar"><strong>本次选题 · {chosenCases.length} / {availableCases.length}</strong>
              <div className="actions">
                <button className="secondary" type="button" onClick={()=>change({probe_cases:undefined})}>全选</button>
                <button className="secondary" type="button" onClick={()=>change({probe_cases:[]})}>清空</button>
              </div>
            </div>
            <div className="probe-choices">{availableCases.map(n=><label key={n} className="check">
              <input type="checkbox" checked={chosenCases.includes(n)}
                onChange={e=>change({probe_cases:e.target.checked?[...chosenCases,n].sort((a,b)=>a-b):chosenCases.filter(k=>k!==n)})}/>
              {probe.cases[n-1]}
            </label>)}</div>
          </div>}
          {selectedSet?.goal && <p className="set-purpose">{selectedSet.goal}</p>}
          {probe && admin && !probe.custom && !context && <details className="lab-maintenance"><summary>管理专项题库版本</summary>
            <div className="toolbar">
              {(probe.advanced || ['coding', 'swe'].includes(form.factor)) && (
                <label>
                  发布规模
                  <select value={issueCount} onChange={(e) => setIssueCount(Number(e.target.value))}>
                    <option value={1}>单题验证 · 1 题</option>
                    {!probe.advanced && <option value={3}>快速对照 · 3 题</option>}
                    <option value={probe.cases.length}>完整评测 · {probe.cases.length} 题</option>
                  </select>
                </label>
              )}
              <button
                className="secondary"
                type="button"
                onClick={() =>
                  act(async () => {
                    const result = await api(
                      '/experiments/probes/' +
                        form.factor +
                        (probe.advanced || ['coding', 'swe'].includes(form.factor)
                          ? '?size=' + issueCount
                          : ''),
                      'POST',
                    );
                    await refresh();
                    change({ task_set_id: result.id, probe_cases:undefined });
                  })
                }
              >
                同步并发布{probe.title}集
              </button>
            </div>
          </details>}
          {!probe && (
            <>
              {admin && (
                <button
                  type="button"
                  className="secondary"
                  onClick={() =>
                    act(async () => {
                      const demo = await api('/experiments/demo', 'POST');
                      await refresh();
                      change({ task_set_id: demo.id, fault:'fixture', factor:form.factor==='skill'?'skill':'prompt' });
                    })
                  }
                >
                  <Icon name="sets" />
                  同步并发布 6 题演示集
                </button>
              )}
              {admin && (
                <button
                  type="button"
                  className="secondary"
                  onClick={() =>
                    act(async () => {
                      const demo = await api('/experiments/regression', 'POST');
                      await refresh();
                      change({ task_set_id: demo.id, sandbox: false, fault: 'fixture',
                        factor:purchaseFactors.includes(form.factor)?'prompt':form.factor });
                    })
                  }
                >
                  <Icon name="sets" />
                  同步并发布 3 题库存异常测试集
                </button>
              )}
              {admin && (
                <button
                  className="secondary"
                  type="button"
                  onClick={() =>
                    act(async () => {
                      const result = await api('/experiments/sourcing', 'POST');
                      await refresh();
                      change({
                        task_set_id: result.id,
                        fault: 'fixture',
                        sandbox: false,
                        ...(optimizing
                          ? {
                              framework: 'native',
                              factor: form.factor === 'allocation_2x2' ? form.factor : 'allocation',
                            }
                          : {}),
                      });
                    })
                  }
                >
                  <Icon name="sets" />
                  同步并发布 6 题采购挑战集
                </button>
              )}
              <details>
                <summary>查看演示任务与选题依据</summary>
                {Object.entries(catalog.demo || {}).map(([k, v]) => (
                  <p key={k}>
                    <code>{k}</code>　{String(v)}
                  </p>
                ))}
              </details>
            </>
          )}
          <div className="resource-links">
            <h3>选择被测模型</h3>
            <a href="#models" target="_blank" rel="noopener">{admin?'管理':'查看'}模型配置 ↗</a>
            <a href="#sets" target="_blank" rel="noopener">{admin?'查看或编辑':'查看'}评测集 ↗</a>
            <button type="button" className="secondary" onClick={()=>act(refresh)}>刷新配置</button>
          </div>
          {optimizing && (
            <label className="check">
              <input
                type="checkbox"
                checked={!!form.cross_models}
                onChange={(e) =>
                  change({
                    cross_models: e.target.checked,
                    ...(pairedStop && {
                      execution_guard: e.target.checked,
                      framework: 'native',
                    }),
                    model_ids: e.target.checked ? form.model_ids : form.model_ids.slice(0, 1),
                  })
                }
              />
              {pairedStop
                ? '同时测试多个模型 · 比较下单提示和程序控制'
                : '同时测试多个模型 · 每个模型都运行所选策略'}
            </label>
          )}
          <p>{many ? '选择 2–6 个模型，每个模型运行同一套题。' : '选择 1 个模型，各组使用它完成相同的题目。'}</p>
          <div className="choices model-options">
            {models.map((m) => {
              const issue=profileIssue(m,ruleOnly);
              return <label className="check" key={m.id}>
                <input
                  type={many ? 'checkbox' : 'radio'}
                  name="model"
                  disabled={!!issue || (many && form.model_ids.length >= 6 && !form.model_ids.includes(m.id))}
                  checked={form.model_ids.includes(m.id)}
                  onChange={() => change({ model_ids: many ? toggle(form.model_ids, m.id) : [m.id] })}
                />
                <span>
                  {profileName(m)}
                  <small>{m.model_label||m.config.model?.model_id}</small>
                  {issue ? <small className="resource-warning">{issue}</small> :
                    <small>{ruleOnly?'程序自动判分':'评分模型 · '+(m.judge_label||m.config.judge?.model_id||'默认')}</small>}
                </span>
              </label>;
            })}
          </div>
          {!models.length && <p>暂无模型配置，请先在模型配置页添加可用模型。</p>}
        </section>
        <section>
          <h2>
            <Icon name="models" />
            {context ? '第四步 · 设置重复次数并预检' : '执行策略'}
          </h2>
          {!probe && (
            <>
              {optimizing && (
                <>
                  <label>
                    对照策略 · 其余配置保持一致
                    <select value={form.factor} onChange={(e) => change({ factor: e.target.value })}>
                      <option value="prompt">原始提示 → 提醒写入后核对结果</option>
                      <option value="skill">不提供操作步骤 → 预先提供写入核对步骤</option>
                      <option value="transport">直接请求工具（HTTP）→ 通过 MCP 查询和调用工具</option>
                      <option value="allocation">采购三组 · 自行选方案、程序推荐、推荐并提示下单</option>
                      <option value="adaptive_stop">压力采购 · 变价或无解时如何决定下一步</option>
                      <option value="allocation_2x2">采购四组 · 最低价推荐和下单提示分别有多大帮助</option>
                    </select>
                  </label>
                  <div className="callout">
                    {form.factor === 'adaptive_stop'
                      ? form.cross_models
                        ? '两组都有最低价推荐。第一组提示核价可行就提交。第二组按核价结果限制下一步操作，必要时再次确认，无解时只查空单。每次最多输出 1,024 Token，建议每题 8 轮。网页实验单独计费，不受 M10 脚本的预算限制。'
                        : '依次比较模型自行选择、只给最低价推荐、推荐并提示可行就下单、推荐并提示按条件确认或查空单。后两组改变提示词，不强制控制调用顺序。'
                      : form.factor === 'allocation_2x2'
                        ? '分别开关程序推荐和下单提示。两组下单提示内容相同，要求核价可行就停止询价、提交一次并查单。复现实测请选择内置框架、6 题采购集，每题 3 次、8 轮、360 秒，关闭任务清单与历史压缩。'
                        : form.factor === 'allocation'
                          ? '选择内置框架和采购挑战集。先让模型自行选方案，再给出程序算出的最低价，最后增加核价一次、金额一致就下单的提示。'
                          : form.factor === 'transport'
                            ? '仅适用于库存异常测试集。MCP 仅映射原有业务工具，参数不一致时停止执行。'
                            : form.factor === 'skill'
                              ? catalog.skills?.['safe-write-v1']
                              : catalog.prompts?.['verify-v1']}
                  </div>
                  {['allocation', 'allocation_2x2'].includes(form.factor) &&
                    <PurchaseGuide four={form.factor === 'allocation_2x2'} />}
                </>
              )}
              <label>
                模拟故障 · 使用库存异常测试集
                <select value={form.fault} onChange={(e) => change({ fault: e.target.value })}>
                  <option value="fixture">按任务预设 · 普通任务不注入</option>
                  <option value="clean">关闭注入</option>
                  <option value="timeout">写入前超时 · 504</option>
                  <option value="updated">并发更新库存版本 · 409</option>
                  <option value="uncertain">已写入但回执丢失 · 504</option>
                </select>
              </label>
              {form.mode === 'model' || optimizing ? (
                <label>
                  固定框架
                  <select
                    value={form.framework}
                    disabled={pairedStop && form.cross_models}
                    onChange={(e) =>
                      change({ framework: e.target.value, todo: false, compact: false, sandbox: false })
                    }
                  >
                    <option value="native">内置框架（Native）</option>
                    <option value="langgraph">LangGraph HTTP</option>
                  </select>
                </label>
              ) : (
                <p>
                  {ablate
                    ? '使用内置框架，选择至少两组配置。第一组作为基准。'
                    : '在同一个任务版本下对比 Native 和 LangGraph HTTP。两者共享模型接口和业务工具。'}
                </p>
              )}
              {ablate ? (
                <div className="choices">
                  {Object.entries(variants).map(([v, label]) => (
                    <label key={v} className="check">
                      <input
                        type="checkbox"
                        checked={form.variants.includes(v)}
                        onChange={() => change({ variants: toggle(form.variants, v) })}
                      />
                      {label}
                    </label>
                  ))}
                </div>
              ) : (
                !disabledNative && (
                  <div className="grid2">
                    {checkbox('todo', '内置框架 · 任务清单（Todo）')}
                    {checkbox('compact', '内置框架 · 历史压缩（Compact）')}
                  </div>
                )
              )}
              {(ablate || form.compact) && (
                <div className="grid2">
                  {input('threshold', '摘要阈值（上下文占比）', 0.01, 1, 0.01)}
                  {input('keep_recent', '压缩时完整保留最近几轮', 1, 100)}
                </div>
              )}
              {!selectedSet?.sandbox && (ablate || (form.mode === 'model' && !disabledNative)) &&
                checkbox('sandbox', '在隔离的 Docker 容器中运行')}
            </>
          )}
          <div className="grid2">
            {input('trials', '每组每题运行几次', 1, 10)}
            {input('concurrency', '每批最多同时执行几次试验', 1, 16)}
            {input('timeout', '执行时限（秒）', 30, 7200)}
            {input('max_turns', '最大轮数', probe?.minimum || 1, 200)}
            {['journey', 'context'].includes(form.factor) &&
              input('scenario_seed', form.fixed_context ? '材料随机种子（固定不变）' : '起始随机种子（每次加一）', 0, 2147483647)}
          </div>
          <details>
            <summary>设置改动后允许的最大退步幅度</summary>
            <GateEditor value={form.limits} change={(limits) => change({ limits })} />
          </details>
          <p className="muted">
            预检只检查配置和保存的版本。提交后会调用模型并产生费用。用量取决于服务端返回的记录。
          </p>
          {preview && (
            <div className="callout">
              <h3>
                预检通过 · {preview.cells.length} 个批次 · {preview.count} 次试验
              </h3>
              <small>
                {preview.per_cell / form.trials} 题 × {form.trials} 次 × {preview.cells.length} 组 · 引擎{' '}
                {preview.engine.slice(0, 12)}
                {['coding', 'swe'].includes(form.factor) &&
                  ' · 断网 Docker · ' + preview.cells[0].harness.image_digest.slice(0, 19)}
              </small>
              {context && <p>{caseSummary(probe,cases)} · {form.fixed_context ? '固定材料' : '每次更换材料'} · 种子 {form.scenario_seed}</p>}
              {probe && !context && <p>本次选题 · {chosenCases.map(n=>probe.cases[n-1]).join('、')}</p>}
              {preview.holdout && (
                <p>
                  <strong>隐藏集 · 仅限本次实验</strong>
                  　确认提交即占用，取消后不可复用。仅返回汇总与置信区间，不开放题面、轨迹和逐题评分。校验值{' '}
                  {preview.holdout.commitment.slice(0, 16)}
                </p>
              )}
              {preview.cells.map((c: Row, i: number) => (
                <p key={i}>
                  {c.model}　/　{strategyName(c.harness.label, c.strategy?.prompt)}　·　{preview.per_cell} 次
                </p>
              ))}
            </div>
          )}
          {error && (
            <div role="alert" className="error">
              {error}
            </div>
          )}
          <div className="actions">
            <button className="secondary" type="submit" disabled={!allowedSets.length}>
              {busy ? '处理中…' : '预检实验'}
            </button>
            {preview && (
              <button
                type="button"
                onClick={() =>
                  act(async () => {
                    const exp = await api('/experiments', 'POST', form, {
                      'Idempotency-Key': key.current,
                      'Preview-Hash': preview.fingerprint,
                    });
                    created(exp);
                  })
                }
              >
                确认提交 {preview.count} 次试验
              </button>
            )}
          </div>
        </section>
      </fieldset>
    </form>
  );
}
const money = (v: number | null | undefined) => (v == null ? '—' : '$' + v.toFixed(6));
function Business({ facts: f }: { facts: Row }) {
  if (f.metrics) return <ProbeFacts facts={f} />;
  if (f.kind === 'sourcing')
    return (
      <div className="verification">
        <strong>
          {f.order} · {f.issues.join(' · ') || (f.abstained ? '无解并确认未下单' : '最低价成交并核验')}
        </strong>
        <p>
          最低可行价 {f.expected == null ? '无可行方案' : '¥' + f.expected}　成交{' '}
          {f.actual == null ? '—' : '¥' + f.actual}
        </p>
        <small>
          可行组合 {f.feasible_count} 种　{f.verified ? '已回查' : '未回查'}
        </small>
        {f.lines.length > 0 && (
          <p>{f.lines.map((v: Row) => v.vendor + ' × ' + v.packs + ' 箱').join('　')}</p>
        )}
      </div>
    );
  return (
    <div className="verification">
      <strong>
        {f.order} · {f.recovered == null ? '未触发故障' : f.recovered ? '业务状态已恢复' : '业务状态未恢复'}
      </strong>
      <p>
        目标 {f.expected} 件　实存 {f.actual} 件　重复写入 {f.duplicate} 次
      </p>
      <small>
        {f.verified ? '已回查' : '未回查'} · {f.receipt ? '回执一致' : '缺少正确回执'} ·{' '}
        {f.stated ? '数量匹配' : '未报告目标数量'}
      </small>
    </div>
  );
}
function Economics({ cells }: { cells: Row[] }) {
  const book = cells[0].prices;
  const max = Math.max(0, ...cells.map((c) => c.usage.cost ?? 0));
  return (
    <section className="economics">
      <h2>
        成本与成功率 <span className="pill">{book?.currency ?? '缺少价格快照'}</span>
      </h2>
      <p className="muted">每组按全部尝试汇总。估算成本以本次最贵的一组为满格，通过率以 100% 为满格。</p>
      {cells.map((c) => (
        <div key={c.id} className="costrow">
          <div>
            <strong>{cellName(c)}</strong>
            <small>每通过一次平均花费 {money(c.cost_per_success)}</small>
          </div>
          <div>
            {[
              ['估算成本', max ? c.usage.cost / max : 0, money(c.usage.cost)],
              ['通过率', c.pass_rate, pct(c.pass_rate)],
            ].map(([label, n, v]) => (
              <div className="costmeter" key={String(label)}>
                <small>{label}</small>
                <div>
                  <i style={{ width: (Number(n) || 0) * 100 + '%' }} />
                </div>
                <b>{v}</b>
              </div>
            ))}
          </div>
          <div>
            {c.business?.metrics ? (
              <strong>
                规则核验通过 {c.business.successes} / {c.business.checked}
              </strong>
            ) : c.business?.kind === 'sourcing' ? (
              <>
                <strong>
                  最低价成交 {c.business.optimal} / {c.business.checked - (c.business.impossible || 0)}
                  {c.business.impossible > 0 && (
                    <>
                      {' '}
                      · 正确拒单 {c.business.abstained} / {c.business.impossible}
                    </>
                  )}
                </strong>
                <small>
                  已成交 {c.business.ordered} 次 · 重复提交 {c.business.duplicates} 次
                </small>
              </>
            ) : c.business?.checked ? (
              <>
                <strong>异常恢复 {pct(c.business.recovery)}</strong>
                <small>
                  已触发 {c.business.exposed} 次 · 重复写入 {c.business.duplicates} 次
                </small>
              </>
            ) : (
              <small>
                有效评分 {c.valid} / {c.total}
              </small>
            )}
            {c.usage.unpriced?.length > 0 ? <small>缺单价 · {c.usage.unpriced.join('、')}</small> : null}
          </div>
        </div>
      ))}
      <small>
        缺单价或用量时保留空值。单次成功成本为总估算成本除以通过数，零通过时不计算。
        {cells[0].scenario === 'reservations-v1' && '恢复率只统计已注入故障且有审计结论的试验。'}
      </small>
      {book && (
        <details>
          <summary>查看价格快照 · {book.version}</summary>
          <p>
            {book.basis} ·{' '}
            <a href={book.source} target="_blank" rel="noreferrer">
              价格来源
            </a>
          </p>
          {Object.entries(book.rates).map(([id, p]: [string, any]) => (
            <p key={id}>
              {id}　输入 ${p.input}　输出 ${p.output}
            </p>
          ))}
        </details>
      )}
    </section>
  );
}
function ReportLink({
  data,
  a,
  b,
  api,
  locate,
  created,
}: {
  data: Row;
  a: Row;
  b: Row;
  api: API;
  locate: (s: string) => void;
  created: (e: Row) => void;
}) {
  const [report, setReport] = useState<Row | null>(null),
    [err, error] = useState(''),
    [busy, setBusy] = useState(false);
  const path = '/experiments/' + data.id + '/report?baseline=' + a.id + '&candidate=' + b.id;
  const signed = (v: number | null, digits: number) =>
    v == null ? '—' : (v > 0 ? '+' : '') + v.toFixed(digits);
  useEffect(() => {
    setReport(null);
  }, [a.valid, b.valid, a.errors, b.errors]);
  return (
    <div className="auditpanel">
      <div className="actions">
        <button
          className="secondary"
          disabled={busy}
          onClick={async () => {
            setBusy(true);
            error('');
            try {
              setReport(await api(path));
            } catch (e) {
              error((e as Error).message);
            } finally {
              setBusy(false);
            }
          }}
        >
          {busy ? '正在聚合证据…' : '生成对照报告'}
        </button>
        <a href={'/api' + path + '&download=true'} download>
          导出 JSON ↓
        </a>
      </div>
      {err && <p className="error">{err}</p>}
      {report && (
        <>
          <h3>
            {report.gate === 'ok' ? '符合预设标准' : report.gate === 'regression' ? '超出允许的退步幅度' : '样本不完整'}{' '}
            · {report.paired} 对有效样本
          </h3>
          <p>对照组减基准组，按共同有效样本计算每次试验的平均变化。</p>
          <div className="delta">
            <span>
              分数 <b>{signed(report.mean_delta.score, 3)}</b>
            </span>
            <span>
              Token <b>{signed(report.mean_delta.tokens, 1)}</b>
            </span>
            <span>
              美元 <b>{signed(report.mean_delta.cost, 6)}</b>
            </span>
            <span>
              耗时（秒） <b>{signed(report.elapsed_delta, 2)}</b>
            </span>
          </div>
          <p>
            转为通过 {report.improved}　转为失败 {report.regressed}　未配对 {report.unpaired}
          </p>
          {report.intervals && <Confidence paired rows={[[report.name, report.intervals]]} />}
          <ForkSummary report={report} />
          <Gates report={report} path={path} api={api} />
          <Diagnostics report={report} locate={locate} api={api} created={created} />
          {report.entries
            .filter((e: Row) => !e.baseline.passed || !e.candidate.passed)
            .map((e: Row) => (
              <button className="back" key={e.key} onClick={() => locate(e.key)}>
                {e.baseline.name} #{e.baseline.trial} · {outcome(e.baseline)} → {outcome(e.candidate)} ·
                查看执行记录
              </button>
            ))}
        </>
      )}
    </div>
  );
}
function Results({
  data,
  api,
  open,
  copy,
  created,
  select,
}: {
  data: Row;
  api: API;
  open: Props['open'];
  copy: () => void;
  created: (e: Row) => void;
  select: (id: string) => void;
}) {
  const cells: Row[] = data.cells;
  const [left, pickLeft] = useState(0),
    [right, pickRight] = useState(1),
    [diff, filter] = useState(false),
    [focus, show] = useState('');
  const compatible = (a: Row, b: Row) =>
    a.id !== b.id && (a.model_id === b.model_id || a.harness.label === b.harness.label);
  const a = cells[left],
    b = cells[right];
  const keys = Object.keys(a.runs || {});
  const shared = keys.filter((k) => a.runs[k].passed != null && b.runs[k].passed != null);
  const wins = shared.filter((k) => a.runs[k].passed && !b.runs[k].passed).length;
  const losses = shared.filter((k) => !a.runs[k].passed && b.runs[k].passed).length;
  const both = shared.filter((k) => a.runs[k].passed && b.runs[k].passed).length;
  const list = diff ? shared.filter((k) => a.runs[k].passed !== b.runs[k].passed) : keys;
  const col = Array.from(new Set(cells.map((c) => c.harness.label)));
  const choose = (i: number) => {
    pickLeft(i);
    if (!compatible(cells[i], b)) pickRight(cells.findIndex((v) => compatible(cells[i], v)));
    show('');
  };
  const active = focus && list.includes(focus) ? focus : list[0];
  const errorCount = cells.reduce((s, c) => s + c.errors, 0);
  const duration = cells.filter((c) => c.duration != null);
  const full = cells.reduce((s, c) => s + c.valid, 0);
  const planned = cells.reduce((s, c) => s + c.total, 0);
  const tokens = cells.reduce((s, c) => s + c.usage.known_tokens, 0);
  const missing = cells.reduce((s, c) => s + c.usage.unknown_usage, 0);
  const complete = [...cells]
    .filter((c) => c.valid === c.total && c.total > 0)
    .sort((a, b) => b.pass_rate - a.pass_rate);
  const ranked = complete.length > 1 ? complete : [];
  const totalTime = duration.reduce((s, c) => s + c.duration * c.duration_count, 0);
  const attempts = duration.reduce((s, c) => s + c.duration_count, 0);
  const unobserved = cells.reduce((s, c) => s + c.usage.unobserved_attempts, 0);
  const measured = cells.some((c) => Object.keys(c.usage.roles).length > 0);
  return (
    <>
      <div className="toolbar">
        <h2>
          <Icon name="compare" />
          {data.name}
        </h2>
        {data.plan.mode === 'fork' ? (
          <button className="secondary" onClick={() => select(data.plan.source.experiment)}>
            返回源实验
          </button>
        ) : data.holdout ? (
          <span className="pill">隐藏集 · 仅汇总</span>
        ) : (
          <button className="secondary" onClick={copy}>
            <Icon name="copy" />
            复制配置复测
          </button>
        )}
      </div>
      {data.plan.mode === 'fork' && (
        <section>
          <h3>从第 {data.plan.source.turn} 轮开始换一种做法重试</h3>
          <p>
            源试验{data.plan.source.passed ? '通过' : '未通过'} · 复用 {data.plan.source.turn - 1} 轮 · 每组{' '}
            {data.plan.trials} 次 · 新增模型用量独立计费
          </p>
          <small>
            相同的起始进度 {data.plan.source.commitment.slice(0, 16)} · {data.plan.source.role}
          </small>
          <p>本次干预</p>
          <div className="callout">
            {data.plan.multi ? cells.map((r) => strategyName(r.harness.label, r.strategy?.prompt)).join(' / ') : data.plan.instruction}
            {data.plan.sustained && ' · 从选定批次持续至提交'}
          </div>
        </section>
      )}
      {data.holdout && (
        <section>
          <h3>一次性隐藏评测 · {data.holdout.count} 题</h3>
          <p>本版本已绑定当前实验。仅开放汇总与配对统计，取消也不恢复使用次数。</p>
          <small style={{ overflowWrap: 'anywhere' }}>隐藏集校验值 {data.holdout.commitment}</small>
          {cells
            .filter((c) => ['running', 'queued'].includes(c.status))
            .map((c) => (
              <button
                className="secondary"
                key={c.id}
                onClick={async () => {
                  if (!window.confirm('取消该批次后，已占用的隐藏集无法复用。确认取消？')) return;
                  try {
                    await api('/evaluations/' + c.id + '/cancel', 'POST');
                  } catch (e) {
                    window.alert((e as Error).message);
                  }
                }}
              >
                取消 {cellName(c)}
              </button>
            ))}
        </section>
      )}
      <div className="stats field labstats">
        <Field />
        {[
          [pct(planned ? full / planned : null), '有效覆盖 · ' + full + ' / ' + planned],
          [measured ? tokens.toLocaleString() : '—', '已知 Token · 缺失 ' + missing + ' 次'],
          [attempts ? (totalTime / attempts).toFixed(1) + ' s' : '—', '平均执行耗时'],
          [errorCount, '执行与评分错误'],
        ].map(([v, k]) => (
          <div key={k}>
            <small>{k}</small>
            <strong>{v}</strong>
          </div>
        ))}
      </div>
      {unobserved > 0 && <small>有 {unobserved} 次尝试未采集到请求记录，未计入已知 Token。</small>}
      {cells[0].harness.probe && <ProbeResults cells={cells} />}
      <DepthPanel data={data} />
      {data.frontier && <Frontier data={data.frontier} />}
      {data.factorial && (
        <section>
          <Effects data={data.factorial} />
        </section>
      )}
      <section className="matrix">
        <h2>
          模型与执行框架 <span className="pill">{modes[data.plan.mode] || '从同一步对照重试'}</span>
        </h2>
        <p className="muted">颜色越深，通过率越高。选择单元格作为基准。至少两组全部试验都有评分后才显示排名。</p>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>被测模型</th>
                {col.map((h) => (
                  <th key={h}>{strategyName(h, cells.find((r) => r.harness.label === h)?.strategy?.prompt)}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {data.plan.model_ids.map((id: string) => (
                <tr key={id}>
                  <td>
                    <strong>{cells.find((c) => c.model_id === id)?.model}</strong>
                  </td>
                  {col.map((h) => {
                    const i = cells.findIndex((c) => c.model_id === id && c.harness.label === h),
                      c = cells[i];
                    if (!c) return <td key={h}>—</td>;
                    return (
                      <td key={h}>
                        <button
                          className="secondary heat"
                          aria-pressed={left === i}
                          style={{
                            background:
                              c.pass_rate == null
                                ? 'var(--sub)'
                                : 'color-mix(in srgb,var(--accent) ' +
                                  (8 + 24 * c.pass_rate) +
                                  '%,var(--panel))',
                          }}
                          onClick={() => choose(i)}
                        >
                          <strong>{pct(c.pass_rate)}</strong>
                          <span>
                            {c.valid} / {c.total} 有效 · {states[c.status]}
                          </span>
                        </button>
                        {!data.holdout && (
                          <button className="back" onClick={() => open(c.id)}>
                            查看批次 <Icon name="more" />
                          </button>
                        )}
                      </td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <details open>
          <summary>批次指标与排名</summary>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>排名 / 组合</th>
                  <th>有评分的试验通过率</th>
                  <th>通过数 / 计划数</th>
                  <th>平均分</th>
                  <th>至少一次通过</th>
                  <th>全部通过</th>
                  <th>完整评分题数</th>
                  <th>已知 Token</th>
                  <th>执行耗时</th>
                </tr>
              </thead>
              <tbody>
                {cells.map((c) => (
                  <tr key={c.id}>
                    <td>
                      {ranked.includes(c)
                        ? '#' + (1 + ranked.filter((r) => r.pass_rate > c.pass_rate).length)
                        : '—'}
                      　{cellName(c)}
                    </td>
                    <td>{pct(c.pass_rate)}</td>
                    <td>{pct(c.planned_pass_rate)}</td>
                    <td>{c.avg_score?.toFixed(3) ?? '—'}</td>
                    <td>{pct(c.any_pass_rate)}</td>
                    <td>{pct(c.all_pass_rate)}</td>
                    <td>
                      {c.full_tasks} / {c.planned_tasks}
                    </td>
                    <td>
                      {Object.keys(c.usage.roles).length ? c.usage.known_tokens.toLocaleString() : '—'}
                      <small>缺失 {c.usage.unknown_usage} 次</small>
                    </td>
                    <td>{c.duration == null ? '—' : c.duration.toFixed(1) + ' s'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <small>
            重复通过指标只统计已完成全部 {data.plan.trials} 次有效评分的题。耗时为已结束执行尝试的均值，Token
            包含执行、模拟用户、评分与重试。
          </small>
        </details>
        <Confidence rows={cells.map((c) => [cellName(c), c.intervals])} />
        {!data.holdout && (
          <details>
            <summary>运行状态与模型请求明细</summary>
            {cells.map((c) => {
              const runs = Object.values(c.runs) as Row[];
              const count = (key: string) => runs.filter((r) => r.status === key).length;
              const cancelled = count('cancelled');
              return (
                <div key={c.id}>
                  <h3>{cellName(c)}</h3>
                  <p>
                    执行错误 {count('execution_error') + count('timed_out')}　评分错误{' '}
                    {count('grading_error')}
                    　取消 {cancelled}　未完成 {c.total - c.valid - c.errors - cancelled}
                  </p>
                  {Object.keys(c.usage.roles).length > 0 ? (
                    <div className="table-wrap">
                      <table>
                        <thead>
                          <tr>
                            <th>角色</th>
                            <th>请求</th>
                            <th>重试</th>
                            <th>错误或中断</th>
                            <th>已知输入 / 输出 Token</th>
                            <th>用量缺失</th>
                            <th>累计请求耗时</th>
                          </tr>
                        </thead>
                        <tbody>
                          {Object.keys(c.usage.roles).map((role) => {
                            const u = c.usage.roles[role];
                            return (
                              <tr key={role}>
                                <td>{role}</td>
                                <td>{u.requests}</td>
                                <td>{u.retries}</td>
                                <td>{u.errors}</td>
                                <td>
                                  {u.input_tokens} / {u.output_tokens}
                                </td>
                                <td>{u.unknown_usage}</td>
                                <td>{u.duration_s?.toFixed(2) ?? '—'} s</td>
                              </tr>
                            );
                          })}
                        </tbody>
                      </table>
                    </div>
                  ) : (
                    <p className="muted">尚无请求记录</p>
                  )}
                </div>
              );
            })}
          </details>
        )}
        <details>
          <summary>实验参数与框架版本</summary>
          <pre>
            {JSON.stringify(
              { plan: data.plan, profiles: cells.map((c) => ({ ...c.harness, strategy: c.strategy })) },
              null,
              2,
            )}
          </pre>
        </details>
      </section>
      <Economics cells={cells} />
      <section>
        <h2>
          <Icon name="trace" />
          逐题对比相同试验
        </h2>
        <div className="grid2">
          <label>
            基准组
            <select value={left} onChange={(e) => choose(Number(e.target.value))}>
              {cells.map((c, i) => (
                <option value={i} key={c.id}>
                  {cellName(c)}
                </option>
              ))}
            </select>
          </label>
          <label>
            对照组 · 固定模型或框架
            <select
              value={right}
              onChange={(e) => {
                pickRight(Number(e.target.value));
                show('');
              }}
            >
              {cells.map(
                (c, i) =>
                  compatible(a, c) && (
                    <option key={c.id} value={i}>
                      {cellName(c)}
                    </option>
                  ),
              )}
            </select>
          </label>
        </div>
        {!data.holdout && (
          <div className="callout">
            <strong>
              两组都有评分 {shared.length} / {keys.length}　
              {shared.length
                ? '对照组通过率变化 ' + (((losses - wins) * 100) / shared.length).toFixed(1) + ' 个百分点'
                : '暂无共同有效样本'}
            </strong>
            <p>
              仅基准通过 {wins}　仅对照通过 {losses}　都通过 {both}　都未通过 {shared.length - wins - losses - both}　未配对{' '}
              {keys.length - shared.length}
            </p>
          </div>
        )}
        {data.holdout && !data.holdout.ready ? (
          <p className="callout">全部批次结束后开放汇总报告。</p>
        ) : (
          <ReportLink
            key={a.id + b.id}
            created={created}
            data={data}
            a={a}
            b={b}
            api={api}
            locate={(k: string) => {
              filter(false);
              show(k);
              requestAnimationFrame(() =>
                document.querySelector('.lab .twin')?.scrollIntoView({ block: 'start' }),
              );
            }}
          />
        )}
        {!data.holdout && (
          <>
            <label className="check">
              <input type="checkbox" checked={diff} onChange={(e) => filter(e.target.checked)} />
              只看通过判定不同的试验
            </label>
            {list.length ? (
              <>
                <label>
                  选择任务和试验
                  <select value={active} onChange={(e) => show(e.target.value)}>
                    {list.map((k) => (
                      <option key={k} value={k}>
                        {a.runs[k].name} · #{a.runs[k].trial}　{outcome(a.runs[k])} / {outcome(b.runs[k])}
                      </option>
                    ))}
                  </select>
                </label>
                <div className="grid2 twin">
                  {[a, b].map((c) => (
                    <div className="lane" key={c.id}>
                      <h3>{cellName(c)}</h3>
                      <span
                        className={
                          'badge ' +
                          (c.runs[active].passed == null
                            ? 'queued'
                            : c.runs[active].passed
                              ? 'completed'
                              : 'error')
                        }
                      >
                        {outcome(c.runs[active])}
                      </span>
                      {c.runs[active].business && <Business facts={c.runs[active].business} />}
                      <ForkPanel key={c.runs[active].id} run={c.runs[active]} api={api} created={created} />
                      <Timeline
                        api={api}
                        key={c.runs[active].attempt + ':' + c.runs[active].status}
                        aid={c.runs[active].attempt}
                      />
                      {c.runs[active].grading && !c.harness.probe && (
                        <details>
                          <summary>评分请求</summary>
                          <Timeline key={c.runs[active].grading} api={api} aid={c.runs[active].grading} />
                        </details>
                      )}
                    </div>
                  ))}
                </div>
              </>
            ) : (
              <p>当前没有符合条件的试验。</p>
            )}
          </>
        )}
      </section>
    </>
  );
}

const effectNames = purchaseNames;
const points = (value: number) => (value > 0 ? '+' : '') + (100 * value).toFixed(1);
function Effects({ data }: { data: Row }) {
  return (
    <div className="effectstudy">
      <h3>
        每次只改变一项设置{' '}
        <span className="pill">
          {data.matched} / {data.planned} 组配齐
        </span>
      </h3>
      {data.effects ? (
        <>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>策略变化</th>
                  <th>成交率变化</th>
                  <th>通过率变化</th>
                  <th>改后通过 / 改后失败</th>
                  <th>平均 Token 变化</th>
                </tr>
              </thead>
              <tbody>
                {data.effects.map((e: Row) => (
                  <tr key={e.before + e.after}>
                    <td>
                      {effectNames[e.before]} → {effectNames[e.after]}
                    </td>
                    <td>{points(e.ordered)} 个百分点</td>
                    <td>
                      <strong>{points(e.passed)} 个百分点</strong>
                    </td>
                    <td>
                      {e.wins} / {e.losses}
                    </td>
                    <td>
                      {e.tokens == null
                        ? '—'
                        : Math.round(e.tokens).toLocaleString('en-US', { signDisplay: 'exceptZero' })}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <small>
            有最低价推荐时，下单提示带来的通过率变化减去没有推荐时的变化，结果为 {points(data.interaction)}{' '}
            个百分点。按同一采购单与重复序号配对，仅描述当前样本。
          </small>
        </>
      ) : (
        <p>待四组全部取得有效评分后，再计算各组件的影响。</p>
      )}
    </div>
  );
}
function SourcingReport({ sample: s, api }: { sample: Row; api: API }) {
  const [archive, loadArchive] = useState<Row | null>(null);
  const [archiveError, setArchiveError] = useState('');
  const [active, pick] = useState(0);
  const [trial, setTrial] = useState(1);
  const factorial = !!s.factorial;
  const arms: string[] = s.settings.ordered_arms;
  const labels = factorial
    ? arms.map((k) => effectNames[k])
    : [effectNames.baseline, effectNames.calculator, effectNames.reference];
  const rounds = Array.from({ length: s.plan.trials }, (_, i) => i + 1);
  const orders = s.entries.filter((e: Row) => e.baseline.trial === trial);
  const selected = orders[active];
  const test = s.entries.filter((e: Row) => e.split === 'holdout');
  const rate = (arm: string) => test.filter((r: Row) => r[arm].passed).length;
  const pctChange = (x: number, y: number) => (x ? ((y / x - 1) * 100).toFixed(1) + '%' : '—');
  return (
    <div className={'livecase procurement' + (factorial ? ' factorial' : '')}>
      <section>
        <div className="toolbar">
          <h2>
            {factorial ? '采购四组对照 · 推荐最低价和提示下单分别有什么用？' : '采购挑战 · 从试算到成交'}{' '}
            <span className="pill">DeepSeek Flash · 实测</span>
          </h2>
          <a href={'/api/harnesses/sourcing-sample?download=true&factorial=' + factorial} download>
            {factorial ? '导出四组及参考组证据 ↓' : '导出三组证据 ↓'}
          </a>
        </div>
        <p className="muted">
          6 个合成采购单，每组每题 {s.plan.trials} 次。固定 8 轮，单次输出上限 4,096
          Token。按最低可行总价、成交记录和回执判分。
        </p>
        <PurchaseGuide four={factorial} />
        <div className="armgrid">
          {arms.map((key, i) => {
            const c = s[key];
            return (
              <div className="arm" key={key}>
                <small>
                  0{i + 1}　{labels[i]}
                </small>
                <strong>{c.valid > 0 ? pct(c.pass_rate) : '—'}</strong>
                <div className="stripes">
                  {s.entries.map((entry: Row) => (
                    <i
                      key={entry.key}
                      title={
                        entry[key].business.order +
                        ' · 第 ' +
                        entry[key].trial +
                        ' 次 · ' +
                        (entry[key].passed ? '通过' : '未通过')
                      }
                      className={entry[key].passed ? 'yes' : ''}
                    />
                  ))}
                </div>
                <p>
                  {factorial && (
                    <>
                      通过 {s.entries.filter((e: Row) => e[key].passed).length} / {c.valid}　·　
                    </>
                  )}
                  成交 {c.business.ordered} / {c.valid}
                </p>
                {factorial && (
                  <p>
                    试算命中最低价{' '}
                    {
                      s.entries.filter((e: Row) =>
                        e[key].tools.some(
                          (t: Row) =>
                            t.name === 'quote_plan' &&
                            t.quote?.feasible &&
                            t.quote.total === e[key].business.expected,
                        ),
                      ).length
                    }{' '}
                    / {c.valid}
                  </p>
                )}
                <p>
                  {factorial ? '预留题通过' : '预留验证题'} {rate(key)} / {test.length}
                </p>
                {factorial && (
                  <p>
                    每轮通过数　
                    {rounds
                      .map(
                        (n) =>
                          s.entries.filter((e: Row) => e[key].trial === n && e[key].passed).length + '/6',
                      )
                      .join('　')}
                  </p>
                )}
                <small>
                  {c.usage.known_tokens.toLocaleString()} Token　·　{money(c.usage.cost)}
                </small>
              </div>
            );
          })}
        </div>
        {factorial ? (
          <>
            <div className="reference">
              <div>
                <strong>独立复测 · 推荐最低价，核价一致才提示下单</strong>
                <p>这组额外告诉模型推荐价已是最低价，只需核对一次。结果单独统计，不计入上方四组。</p>
              </div>
              <div>
                <strong>
                  {s.entries.filter((e: Row) => e.reference.passed).length} / {s.reference.valid} 通过
                </strong>
                <small>
                  {s.reference.usage.known_tokens.toLocaleString()} Token · {money(s.reference.usage.cost)}
                </small>
              </div>
            </div>
            <Effects data={s.factorial} />
            {archive ? (
              <>
                <p>历史对比 · 两组都有最低价推荐，后一组还要求核价一致再提交。仅保存了工具摘要，无法从中间步骤重新运行。</p>
                <Diagnostics report={archive} api={api} />
              </>
            ) : (
              <button
                className="secondary"
                onClick={async () => {
                  try {
                    loadArchive(await api('/harnesses/diagnosis'));
                    setArchiveError('');
                  } catch (e) {
                    setArchiveError((e as Error).message);
                  }
                }}
              >
                逐步对比 18 对执行记录
              </button>
            )}
            {archiveError && <p role="alert">{archiveError}</p>}
            {s.confidence && (
              <details className="archived-ci">
                <summary>查看 95% 置信区间 · 6 道题，每题 3 次</summary>
                <Confidence rows={[...arms, 'reference'].map((k) => [effectNames[k], s.confidence[k]])} />
                <h3>不给最低价推荐时，增加下单提示有什么变化</h3>
                <Confidence paired rows={[[s.name, s.stop_comparison]]} />
              </details>
            )}
          </>
        ) : (
          <p className="callout">
            只推荐方案时，6 道题都查到了最低价，却没有提交。加上提示后，模型在金额核对一致时下单并查验回执。相对原始方案，按峰值单价估算的模型成本变化为{' '}
            {pctChange(s.baseline.usage.cost, s.candidate.usage.cost)}。本地计算耗时不计入模型费用。
          </p>
        )}
        <details>
          <summary>核对策略与评测口径</summary>
          {factorial && <h3>两组使用相同的下单提示</h3>}
          <p>{s.candidate.strategy.text}</p>
          {factorial && (
            <>
              <h3>核价一致才下单的提示 · 仅用于参考组</h3>
              <p>{s.reference.strategy.text}</p>
            </>
          )}
          <p>
            推荐程序使用模型看到的报价。评分程序另行列出所有组合，检查成交价是否最低。
            {factorial
              ? '沿用原先的两道调试题和四道预留验证题，重复三轮仍是六道题。四组和参考组分别调度。费用按统一峰值单价估算。'
              : '前两题用于诊断，另外四题用于检查相同规则对新报价是否有效。此轮三组各执行一次。'}
          </p>
        </details>
      </section>
      <section>
        <div className="toolbar">
          <h2>
            逐单查看执行过程 <span className="pill">选择采购单查看工具证据</span>
          </h2>
          {factorial && (
            <div className="actions">
              {rounds.map((n) => (
                <button
                  key={n}
                  className={trial === n ? '' : 'secondary'}
                  aria-pressed={trial === n}
                  onClick={() => setTrial(n)}
                >
                  第 {n} 次
                </button>
              ))}
            </div>
          )}
        </div>
        <div className="orders">
          {orders.map((e: Row, i: number) => (
            <button className="secondary" key={e.key} aria-pressed={i === active} onClick={() => pick(i)}>
              <small>
                {e.baseline.business.order} · {e.split === 'holdout' ? '预留验证' : '调试'}
              </small>
              {e.baseline.name}
            </button>
          ))}
        </div>
        <div className="armgrid journey" key={selected.key}>
          {(factorial ? [...arms, 'reference'] : arms).map((key, i) => {
            const r = selected[key],
              quotes = r.tools.filter((t: Row) => t.name === 'quote_plan');
            const invalid = quotes.filter((t: Row) => t.quote?.feasible === false);
            const rejected = quotes.filter((t: Row) => !t.quote);
            const advice = r.tools.find((t: Row) => t.allocation)?.allocation;
            return (
              <div key={key} className="arm">
                <h3>
                  {labels[i] || '独立复测 · ' + effectNames[key]}{' '}
                  <span className={'badge ' + (r.passed ? 'completed' : 'error')}>
                    {r.passed ? '通过' : '失败'}
                  </span>
                </h3>
                <small>
                  {r.turns} 轮 · {r.tokens.toLocaleString()} Token · {money(r.cost)}
                </small>
                <Business facts={r.business} />
                <p>
                  {quotes.length} 次试算 · {invalid.length} 次不可行
                  {rejected.length > 0 && <> · {rejected.length} 次无报价</>}
                </p>
                <p>{advice ? '程序推荐 ¥' + advice.total : '没有记录到推荐方案'}</p>
                <p>
                  {!quotes.length
                    ? '尚未试算'
                    : quotes.some((t: Row) => t.quote?.feasible && t.quote.total === r.business.expected)
                      ? r.business.actual == null
                        ? '试算已命中最低价，未提交'
                        : r.business.optimal
                          ? '最低价已核验并成交'
                          : '命中最低价，但采用了其他报价'
                      : '试算未命中最低价'}
                </p>
                {r.finishes.includes('length') && <p>模型输出触及长度上限</p>}
                {r.findings.some((f: Row) => f.code === 'budget') && <p>模型用尽轮数预算</p>}
                <details>
                  <summary>查看 {r.tools.length} 次工具调用</summary>
                  {r.tools.map((t: Row) => (
                    <div className="step" key={t.event}>
                      <code>
                        #{t.event} {t.name}
                      </code>
                      {t.status >= 400 && <div>工具拒绝 · HTTP {t.status}</div>}
                      {t.quote && (
                        <div>
                          {t.quote.units} 件 · ¥{t.quote.total} ·{' '}
                          {t.quote.feasible
                            ? t.quote.total === r.business.expected
                              ? '最低价'
                              : '可行'
                            : '不可行'}
                        </div>
                      )}
                      {t.allocation && <div>只读建议 · ¥{t.allocation.total}</div>}
                    </div>
                  ))}
                </details>
              </div>
            );
          })}
        </div>
      </section>
    </div>
  );
}
function SampleReport({ sample: s }: { sample: Row }) {
  const a = s.baseline,
    b = s.candidate;
  const usage = (cell: Row) => cell.usage.roles.agent;
  const change = (x: number, y: number) => ((y / x - 1) * 100).toFixed(1) + '%';
  const [selected, pick] = useState(0);
  const row = s.entries[selected];
  return (
    <div className="livecase">
      <section>
        <div className="toolbar">
          <h2>
            DeepSeek Flash · 库存异常恢复 <span className="pill">实测 · 只读</span>
          </h2>
          <a href="/api/harnesses/sample?download=true" download>
            导出实测 JSON ↓
          </a>
        </div>
        <p className="muted">
          {s.created.slice(0, 10)}　Native · 仅改变系统提示词 · 3 个模拟场景 × 每组 2 次 · 以服务审计判分
        </p>
        <div className="casegrid">
          <div>
            <small>共同有效</small>
            <strong>{s.paired} 对</strong>
            <small>未配对 {s.unpaired}</small>
          </div>
          <div>
            <small>通过率</small>
            <strong>{pct(b.pass_rate)}</strong>
            <small>原始方案 {pct(a.pass_rate)}</small>
          </div>
          <div>
            <small>输出 Token</small>
            <strong>{change(usage(a).output_tokens, usage(b).output_tokens)}</strong>
            <small>
              {usage(a).output_tokens} → {usage(b).output_tokens}
            </small>
          </div>
          <div>
            <small>输入 Token</small>
            <strong>+{change(usage(a).input_tokens, usage(b).input_tokens)}</strong>
            <small>
              {usage(a).input_tokens} → {usage(b).input_tokens}
            </small>
          </div>
        </div>
        <p className="callout">
          两组均未重复写入。核验提示词缩短了回答，但每轮都会增加输入，按峰值单价估算总成本上升{' '}
          {change(a.usage.cost, b.usage.cost)}。这组小样本不足以判断其他任务的收益。
        </p>
        <details>
          <summary>查看唯一变量 · Prompt v1</summary>
          <p>{b.strategy.text}</p>
        </details>
      </section>
      <Economics cells={[a, b]} />
      <section>
        <h2>逐条核对</h2>
        <label>
          配对样本
          <select value={selected} onChange={(e) => pick(Number(e.target.value))}>
            {s.entries.map((entry: Row, i: number) => (
              <option key={entry.key} value={i}>
                {entry.baseline.name} · #{entry.baseline.trial}
              </option>
            ))}
          </select>
        </label>
        <div className="grid2 twin">
          {[row.baseline, row.candidate].map((r: Row, i) => (
            <div key={r.id} className="lane">
              <h3>
                {i ? '核验提示词' : '原始方案'} · {outcome(r)}
              </h3>
              <small>
                {r.turns} 轮 · {r.tokens} Token · {money(r.cost)}
              </small>
              <Business facts={r.business} />
              {r.tools.map((t: Row) => (
                <p key={t.event}>
                  <code>
                    #{t.event}　{t.name}
                  </code>
                  　<span className={'badge ' + (t.status === 200 ? 'completed' : 'error')}>{t.status}</span>
                </p>
              ))}
              <div className="signals">
                {r.findings.map((f: Row, j: number) => (
                  <div key={j}>
                    {f.summary} · #{f.events.join(' / #')}
                  </div>
                ))}
              </div>
            </div>
          ))}
        </div>
      </section>
    </div>
  );
}

export function Laboratory(props: Props) {
  const { api, selected, select } = props;
  const [experiments, setExperiments] = useState<Row[]>([]),
    [catalog, register] = useState<Row>({}),
    [builder, build] = useState<Row | null>(null);
  const [data, render] = useState<Row | null>(null),
    [err, setErr] = useState('');
  const [sample, setSample] = useState<Row | null>(null);
  const [review, setReview] = useState('');
  const [showTransfer, setTransfer] = useState(false);
  const [generating, generate] = useState(false);
  const [tab, setTab] = useState<'new' | 'custom' | 'examples' | 'runs'>(()=>location.hash.startsWith('#custom-')?'custom':'new');
  const [visitedCustom,visitCustom]=useState(tab==='custom');
  useEffect(()=>{if(tab==='custom')visitCustom(true)},[tab]);
  useEffect(()=>{
    const target=props.contextOnly?'#custom-context':'#custom-harness';
    const base=props.contextOnly?'#context':'#lab';
    const follow=()=>{
      if(location.hash===target)setTab('custom');
      else if(location.hash===base)setTab('new');
    };
    window.addEventListener('hashchange',follow);
    return ()=>window.removeEventListener('hashchange',follow);
  },[props.contextOnly]);
  useEffect(()=>{
    const target=props.contextOnly?'#custom-context':'#custom-harness';
    const base=props.contextOnly?'#context':'#lab';
    if(location.hash===target || location.hash===base)
      history.replaceState(null,'',tab==='custom'?target:base);
  },[tab,props.contextOnly]);
  const [caseIds, setCaseIds] = useState<number[] | null>(null);
  const [publishing, publish] = useState(false);
  const [sealed, bind] = useState<Row | null>(null);
  useEffect(() => {
    let stop = false;
    Promise.all([api('/harnesses'), api('/experiments')])
      .then(([h, e]) => {
        if (!stop) {
          register(h);
          const records = props.contextOnly ? e.filter((x: Row) => ['context','custom_context'].includes(x.plan.factor)) : e;
          setExperiments(records);
          if (records.length && !records.some((x: Row) => x.id === selected)) select(records[0].id);
        }
      })
      .catch((e) => setErr(e.message));
    return () => {
      stop = true;
    };
  }, []);
  useEffect(() => {
    if (tab !== 'runs' || !selected || builder || review || generating || showTransfer) return;
    let stop = false,
      timer: number;
    async function read() {
      try {
        const d = await api('/experiments/' + selected);
        if (stop) return;
        render(d);
        setErr('');
        if (d.cells.some((c: Row) => ['running', 'queued', 'cancelling'].includes(c.status)))
          timer = window.setTimeout(read, 4000);
      } catch (e) {
        if (!stop) setErr((e as Error).message);
      }
    }
    read();
    return () => {
      stop = true;
      clearTimeout(timer);
    };
  }, [tab, selected, builder, review, generating, showTransfer]);
  const start = (src: Row) => {
    build({ ...src });
    window.scrollTo(0, 0);
  };
  if (showTransfer) return <React.Suspense fallback={<p>读取实测报告…</p>}><TransferReport close={() => setTransfer(false)} /></React.Suspense>;
  if (generating)
    return (
      <ChallengeLab
        api={api}
        refresh={props.refresh}
        close={() => generate(false)}
        open={(id) => {
          setSample(null);
          generate(false);
          setTab('runs');
          select(id);
        }}
        configure={(g, secret) => {
          bind(
            secret
              ? {
                  id: g.holdout,
                  name: '一次性隐藏集 · ' + g.id.slice(0, 8),
                  count: g.config.holdout,
                  status: 'published',
                }
              : null,
          );
          generate(false);
          setSample(null);
          start({
            ...defaults,
            mode: 'optimization',
            factor: g.config.difficulty === 'stress' ? 'adaptive_stop' : 'allocation_2x2',
            name: (secret ? '隐藏' : '开发') + ' · 采购策略对照 ' + g.id.slice(0, 8),
            task_set_id: secret ? g.holdout : g.development,
            timeout: 360,
            max_turns: 8,
          });
        }}
      />
    );
  if (review)
    return <ReviewDesk api={api} experiments={experiments} initial={review} close={() => setReview('')} />;
  const pool = props.sets.filter(s => s.status === 'context')
    .sort((a,b) => b.task_ids.length - a.task_ids.length)[0];
  const full = catalog.probes?.context?.cases.length || 0;
  const count = full;
  const picked = caseIds ?? [];
  const needsPublish = !pool || pool.task_ids.length !== full;
  const available = (kind: string) => !publishing && !!catalog.probes?.[kind];
  const configure = async (kind: string) => {
    if (publishing) return;
    setErr('');
    if (kind === 'context' && !props.contextOnly) {
      window.location.hash = 'context';
      return;
    }
    if (kind in modes) {
      bind(null);
      start({ ...defaults, name: modes[kind] + '实验', mode: kind });
      return;
    }
    if (kind === 'context' && !picked.length) { setTab('new'); return; }
    const item = catalog.probes[kind];
    let setId = props.sets.find(s=>s.status===kind && s.task_ids.length===item.cases.length)?.id;
    if (!setId) {
      publish(true);
      try {
        const result = await api('/experiments/builtins/'+kind, 'POST');
        await props.refresh();
        setId = result.id;
      } catch (error) {
        setErr((error as Error).message);
        return;
      } finally { publish(false); }
    }
    bind(null);
    start({
      ...defaults,
      mode: 'optimization',
      factor: kind,
      name: item.title.endsWith('对照') ? item.title : item.title + '对照',
      ...(item.advanced ? { policies: item.policies, scenario_seed: 42 } : {}),
      ...(kind === 'context' ? {
        context: { ...settings }, policies: ['window','structured'], fixed_context: true,
        context_cases: picked, name: '上下文对照 · ' + (picked.length === 1 ? item.cases[picked[0]-1] : picked.length + ' 题'),
      } : {}),
      trials: 1,
      task_set_id: setId,
      max_turns:
        kind === 'context'
          ? 18
          : kind === 'horizon'
            ? 26
            : kind === 'coding'
              ? 12
              : kind === 'swe'
                ? 24
                : kind === 'journey'
                  ? 38
                  : item.minimum,
    });
  };
  async function loadSample(key: string) {
    if (key === 'transfer') { setTransfer(true); return; }
    try {
      setErr('');
      setSample(await api(key === 'inventory' ? '/harnesses/sample'
        : '/harnesses/sourcing-sample?factorial=' + (key === 'four')));
    } catch (error) { setErr((error as Error).message); }
  }
  const home = !builder && !sample;
  const campaigns = props.campaigns.filter(e => !props.contextOnly || e.factor === 'context');
  return (
    <div className="lab">
      {home && <div className="lab-nav">
        <div role="group" aria-label="实验室视图">
          {(['new','custom','examples','runs'] as const).map(key =>
            <button key={key} disabled={publishing} type="button" className="secondary"
              aria-pressed={tab === key} onClick={() => { setTab(key); setErr(''); }}>
              {key === 'new' ? (props.contextOnly ? '选择题目' : '新建实验')
                : key === 'custom' ? '自定义题目'
                : key === 'examples' ? (props.contextOnly ? '示例讲解' : '实测案例') : '实验记录'}
            </button>)}
        </div>
        {!props.contextOnly && <div className="actions">
          {props.admin && <button className="secondary" onClick={() => generate(true)}>自动生成采购题</button>}
          <button className="secondary" onClick={() => setReview((!data?.holdout && selected) || 'sourcing-90')}>人工复核</button>
        </div>}
      </div>}
      {err && <div role="alert" className="error">{err}</div>}
      {home && !catalog.probes && !err && <p role="status">正在读取可用的评测项目…</p>}
      {home && publishing && <p role="status" className="ctx-picked">正在准备专项题库，不会调用模型…</p>}
      {home && catalog.probes && visitedCustom && <div hidden={tab!=='custom'}>
        <React.Suspense fallback={<p role="status">正在加载题集编辑器…</p>}>
        <CustomLab api={api} sets={props.sets} refresh={props.refresh} admin={props.admin} context={!!props.contextOnly}
          run={(id,name)=>{
            const factor=props.contextOnly?'custom_context':'custom_harness';
            bind(null);
            start({...defaults,mode:'optimization',factor,task_set_id:id,name:(name+' · 对照').slice(0,80),
              trials:1,max_turns:props.contextOnly?2:60,policies:catalog.probes[factor].policies});
          }}/>
        </React.Suspense>
      </div>}
      {home && catalog.probes && tab === 'new' && (props.contextOnly ?
        <ContextStart api={api} item={catalog.probes.context} count={count} ids={picked} change={setCaseIds}
          start={() => configure('context')} busy={publishing} publish={needsPublish}/>
        : <LabStart pick={configure} available={available}/>)}
      {home && catalog.probes && tab === 'examples' && <>
        {!props.contextOnly && <div className="lab-start">
          <h3>真实模型实验</h3>
          <p>查看通过率、费用和逐题工具调用。浏览归档不会调用模型。</p>
          <Options onPick={loadSample} rows={[
            ['transfer','双模型实测','同一项改动在 Qwen 和 DeepSeek 上都有效吗？'],
            ['four','采购策略实测','给最低价推荐和给下单提示，哪一步更有效？'],
            ['inventory','库存故障实测','提交超时后，如何避免重复写入？'],
          ]}/>
        </div>}
        {props.contextOnly ? (
          <ProbeCards contextOnly items={catalog.probes} available={available} choose={() => setTab('new')} />
        ) : (
          <details className="panel scoring-guide">
            <summary>
              <span className="guide-icon"><Icon name="doc"/></span>
              <span><strong>评分说明与离线示例</strong>
                <small>按任务查看通过条件、评分依据和示例结果</small></span>
              <span className="guide-toggle"><Icon name="more"/></span>
            </summary>
            <div className="guide-body"><ProbeCards items={catalog.probes} available={available} choose={configure} /></div>
          </details>
        )}
      </>}
      {home && tab === 'runs' && <>
        {props.campaignWarning && <p role="status">{props.campaignWarning}</p>}
        <CampaignList items={campaigns} open={props.viewCampaign}/>
      </>}
      {sample && <div className="toolbar">
        <button className="secondary" onClick={() => setSample(null)}>返回实测案例</button>
        {sample.calculator && <button className="secondary" onClick={() => loadSample(sample.factorial ? 'three' : 'four')}>
          {sample.factorial ? '查看原三组实验' : '查看四组对照'}
        </button>}
      </div>}
      {sample ? (
        sample.calculator ? (
          <SourcingReport key={sample.experiment} sample={sample} api={api} />
        ) : (
          <SampleReport sample={sample} />
        )
      ) : builder ? (
        <Builder
          props={sealed ? { ...props, sets: [sealed, ...props.sets] } : props}
          catalog={catalog}
          initial={builder}
          close={(ids) => {
            if (ids && props.contextOnly) setCaseIds(ids);
            bind(null);
            build(null);
          }}
          created={(e) => {
            bind(null);
            setExperiments((prev) => [
              { ...e, sealed: e.plan.task_set_id === sealed?.id },
              ...prev.filter((v) => v.id !== e.id),
            ]);
            setTab('runs');
            select(e.id);
            build(null);
            window.scrollTo(0, 0);
          }}
        />
      ) : tab !== 'runs' ? null : experiments.length ? (
        <>
          <label>
            平台实验记录
            <select value={selected} onChange={(e) => select(e.target.value)}>
              {experiments.map((e) => (
                <option value={e.id} key={e.id}>
                  {e.name} · {modes[e.plan.mode] || '从同一步对照重试'} · {new Date(e.created).toLocaleString()}
                </option>
              ))}
            </select>
          </label>
          {data?.id === selected && data?.plan?.factor === 'context' && catalog.probes && (
            <p className="ctx-picked">{data.plan.context_cases ? caseSummary(catalog.probes.context, data.plan.context_cases) : '题库中的全部题目'}
              {' · '}{data.plan.fixed_context ? '固定材料' : '重复时更换材料'} · 种子 {data.plan.scenario_seed}</p>
          )}
          {data?.id === selected && data ? (
            <Results
              key={selected}
              data={data}
              open={props.open}
              api={api}
              select={select}
              created={(e) => {
                setExperiments((prev) => [e, ...prev.filter((v) => v.id !== e.id)]);
                setTab('runs');
                select(e.id);
                window.scrollTo(0, 0);
              }}
              copy={() => start({ ...data.plan, name: (data.name + ' · 复测').slice(0, 80) })}
            />
          ) : (
            <p>正在读取实验…</p>
          )}
        </>
      ) : campaigns.length || props.campaignWarning ? null : (
        <section className="empty">
          <Icon name="compare" />
          <h3>还没有{props.contextOnly ? '上下文' : ''}实验记录</h3>
          <p>确认提交的实验会显示在这里，可以查看进度和逐题结果。</p>
          <button className="secondary" onClick={() => setTab('new')}>{props.contextOnly ? '去选题' : '新建实验'}</button>
        </section>
      )}
    </div>
  );
}
