import React, { useState, useEffect, useRef } from 'react';
import { createRoot } from 'react-dom/client';
import '../../../dashboard/static/base.css';
import './style.css';
import { Brand, Icon, Theme, Comparison, Summary, Cover, PairedResults } from './Visuals';
import { Users, TaskEditor } from './AdminPages';
import { batchName } from './terms';
import { TermsHelp } from './TermsHelp';
const External = React.lazy(()=>import('./External').then(m=>({default:m.External})));
const ExternalGrade = React.lazy(()=>import('./External').then(m=>({default:m.ExternalGrade})));
const Verification = React.lazy(()=>import('./Verification').then(m=>({default:m.Verification})));
const Failures = React.lazy(()=>import('./Quality').then(m=>({default:m.Failures})));
const FailurePage = React.lazy(()=>import('./Quality').then(m=>({default:m.FailurePage})));
const QualityPage = React.lazy(()=>import('./Quality').then(m=>({default:m.QualityPage})));
import { Laboratory, Timeline } from './Laboratory';
import { CampaignDetail, sourceName, useCampaigns } from './CampaignRecords';
type Row = Record<string, any>;
import {Categories, Collections, Labels, matches, ModelLibrary, newest, profileName, taskLibrary} from './Resources';
let csrf = '';
async function api(path: string, method = 'GET', body?: unknown, headers: Record<string, string> = {}) {
  const r = await fetch('/api' + path, {
    method,
    headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf, ...headers },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const data = await r.json();
  if (!r.ok) throw new Error(typeof data.detail === 'string' ? data.detail : JSON.stringify(data.detail));
  return data;
}
const label: Record<string, string> = {
  queued: '排队中',
  paused: '已暂停',
  running: '运行中',
  executing: '执行中',
  waiting_grading: '等待评分',
  waiting_review: '待人工复核',
  grading: '评分中',
  completed: '已完成',
  completed_with_errors: '完成但有错误',
  execution_error: '执行错误',
  grading_error: '评分错误',
  cancelled: '已取消',
  cancelling: '取消中',
  succeeded: '成功',
  error: '错误',
  free: '空闲',
  busy: '使用中',
  quarantined: '已暂停，等待清理',
  draft: '草稿',
  published: '已发布',
  memory: '实验室专用 · 记忆',
  retention: '实验室专用 · 记忆策略',
  context: '实验室专用 · 上下文工程',
  custom_context: '自定义 · 上下文工程',
  custom_harness: '自定义 · Harness 工具任务',
  journey: '实验室专用 · 任务变更与恢复',
  coordination: '实验室专用 · 不同分工方式',
  horizon: '实验室专用 · 多步任务',
  team: '实验室专用 · 协作',
  coding: '实验室专用 · 代码修复',
  swe: '实验室专用 · 开源项目修复',
  timed_out: '已超时',
};
const fmt = (v: any) => (v == null ? '—' : (Number(v) * 100).toFixed(1) + '%');
function Badge({ value }: { value: string }) {
  return <span className={'badge ' + value}>{label[value] || value}</span>;
}
function Usage({ usage }: { usage: Row }) {
  return (
    <details>
      <summary>所有尝试的模型消耗 · 已知 {usage.known_tokens.toLocaleString()} tokens</summary>
      <p className="muted">包含失败、取消和重试；{usage.unknown_usage} 次请求未返回完整用量，不计为免费。</p>
      <table>
        <thead>
          <tr>
            <th>角色</th>
            <th>请求 / 重试</th>
            <th>输入 Token</th>
            <th>输出 Token</th>
            <th>未返回用量的请求数</th>
          </tr>
        </thead>
        <tbody>
          {Object.entries(usage.roles).map(([role, v]) => {
            const r = v as Row;
            return (
              <tr key={role}>
                <td>{{ agent: '被测模型', judge: '评分模型', user_agent: '模拟用户' }[role] || role}</td>
                <td>
                  {r.requests} / {r.retries}
                </td>
                <td>{r.input_tokens}</td>
                <td>{r.output_tokens}</td>
                <td>{r.unknown_usage}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </details>
  );
}
const externalPages = ['external','agents','rubrics'];
const linkedPages = ['lab','context','models','sets','tasks','quality','failures',...externalPages];
const reviewLink = () => location.hash.match(/^#(quality|failures)(?:\/([\da-f]{32})(?:\/([\da-f]{32}))?)?$/);
const labPage = () => location.hash==='#custom-context'?'context':location.hash==='#custom-harness'?'lab':
  reviewLink()?.[1] || (linkedPages.includes(location.hash.slice(1)) ? location.hash.slice(1) : 'batches');

function App() {
  const [reviewRoute,routeReview]=useState(reviewLink);
  const [batchQuery, setBatchQuery] = useState(''),
    [status, setStatus] = useState(''),
    [readyOnly, setReadyOnly] = useState(false);
  const [registerMode, setRegisterMode] = useState(false);
  const [user, setUser] = useState<Row | null>(null),
    [page, setPage] = useState<string>(labPage),
    [error, setError] = useState(''),
    [notice, setNotice] = useState('');
  const [batches, setBatches] = useState<Row[]>([]),
    [models, setModels] = useState<Row[]>([]),
    [sets, setSets] = useState<Row[]>([]),
    [tasks, setTasks] = useState<Row[]>([]);
  const [detail, setDetail] = useState<Row | null>(null),
    [trial, setTrial] = useState<Row | null>(null),
    [events, setEvents] = useState<string[]>([]),
    [files, setFiles] = useState<Row[]>([]),
    [attempt, setAttempt] = useState('');
  const [query, setQuery] = useState(''),
    [selected, setSelected] = useState<string[]>([]),
    [compareIds, setCompareIds] = useState<string[]>([]),
    [comparison, setComparison] = useState<Row | null>(null),
    [slots, setSlots] = useState<Row[]>([]);
  const [form, setForm] = useState<Row>({
    name: '',
    model_id: '',
    task_set_id: '',
    trials: 3,
    concurrency: 2,
    timeout: 900,
    max_turns: 30,
    sandbox: false,
  });
  const [filters,setFilters]=useState<Row>({});
  const [historyVisible,showHistory]=useState(false);
  const [busy, setBusy] = useState(false);
  const [source, setSource] = useState('');
  const [campaignId, viewCampaign] = useState('');
  const campaigns = useCampaigns(api, user?.role === 'admin' && ['batches','lab','context'].includes(page));
  const key = useRef(crypto.randomUUID());
  const cursor = useRef(0);
  const traceGeneration = useRef(0);
  useEffect(() => {
    key.current = crypto.randomUUID();
  }, [form]);
  async function act(fn: () => Promise<void>) {
    setError('');
    setBusy(true);
    try {
      await fn();
    } catch (e) {
      setError(String((e as Error).message));
    } finally {
      setBusy(false);
    }
  }
  async function refresh() {
    const [b, m, s] = await Promise.all([api('/evaluations'), api('/model-configs'), api('/task-sets')]);
    setBatches(b);
    setModels(m.sort((a:Row,b:Row)=> Number(!!a.issue)-Number(!!b.issue)));
    setSets(s);
  }
  useEffect(() => {
    const followLink = () => {
      routeReview(reviewLink());
      setPage(labPage());
      window.scrollTo(0, 0);
    };
    window.addEventListener('hashchange', followLink);
    return () => window.removeEventListener('hashchange', followLink);
  }, []);
  useEffect(() => {
    if (location.hash.startsWith('#custom-') && labPage()===page) return;
    if (reviewLink()?.[1]===page) return;
    const hash = linkedPages.includes(page) ? '#' + page : '';
    if (location.hash !== hash) history.replaceState(null, '', location.pathname + location.search + hash);
  }, [page]);
  useEffect(() => {
    api('/me')
      .then((u) => {
        csrf = u.csrf;
        setNotice('');
        setUser(u);
      })
      .catch(() => {});
  }, []);
  useEffect(() => {
    if (user) act(refresh);
  }, [user]);
  useEffect(() => {
    if (user && page==='tasks') act(async()=>setTasks(await taskLibrary(api)));
  }, [user,page]);
  useEffect(() => {
    if (!user) return;
    const t = setInterval(() => {
      if (page === 'batches' || page === 'external')
        api('/evaluations')
          .then(setBatches)
          .catch(() => {});
      if (page === 'detail' && detail)
        api('/evaluations/' + detail.id)
          .then(next=>setDetail(prev=>prev?.id===next.id?next:prev))
          .catch(() => {});
    }, 3000);
    return () => clearInterval(t);
  }, [user, page, detail?.id]);
  async function openBatch(id: string) {
    window.scrollTo(0, 0);
    setDetail(await api('/evaluations/' + id));
    setTrial(null);
    setPage('detail');
  }
  async function inspectTrial(id:string) {
    setTrial(await api('/runs/'+id));
    setAttempt('');setEvents([]);setFiles([]);
    requestAnimationFrame(()=>document.getElementById('trial-detail')?.scrollIntoView({block:'start'}));
  }
  async function loadTrace(id: string, reset = true) {
    const generation = reset ? ++traceGeneration.current : traceGeneration.current;
    if (reset) {
      cursor.current = 0;
      setAttempt(id);
      setEvents([]);
      setFiles(await api('/attempts/' + id + '/artifacts'));
    }
    const data = await api('/attempts/' + id + '/trace?cursor=' + cursor.current);
    if (generation !== traceGeneration.current) return;
    cursor.current = data.cursor;
    setEvents((old) => (reset ? data.events : [...old, ...data.events]));
  }
  const allBatches = [...batches, ...campaigns.items.flatMap(e => e.cells as Row[])]
    .sort((a,b) => Number(b.status === 'running') - Number(a.status === 'running')
      || b.created.localeCompare(a.created));
  const shown = allBatches.filter(
    (b) =>
      (!source || source === (b.campaign || 'workspace')) &&
      (!status || b.status === status) &&
      [b.name, batchName(b), b.snapshot.model_name].join(' ').toLowerCase().includes(batchQuery.toLowerCase().trim()),
  );
  const taskPool = historyVisible ? tasks : newest(tasks);
  const visibleTasks = taskPool.filter(t=>(!readyOnly || !t.missing.length) && matches(t,query,filters));
  const chosenKeys = new Set(tasks.filter(t=>selected.includes(t.id)).map(t=>t.task_key));
  const [experimentId, selectExperiment] = useState('');
  const [bindingTask, targetTask] = useState('');
  const [contextId, selectContext] = useState('');
  const navigation = [
    ['batches', '评测批次'],
    ['external', '外部 Agent 评测'],
    ['lab', 'Harness 实验室'],
    ['context', '上下文工程评测'],
    ['compare', '模型对比'],
    ['failures','失败归因'],
    ['tasks', '任务库'],
    ['sets', '评测集'],
    ['models', '模型配置'],
    ['agents', 'Agent 接入'],
    ['rubrics', '评分模板库'],
    ['quality','评测集质量复核'],
    ...(user?.role === 'admin'
      ? [
          ['editor', '新题目编辑'],
          ['users', '用户管理'],
          ['system', '系统状态'],
        ]
      : []),
  ];
  const go = (id: string) =>
    act(async () => {
      if (id !== 'rubrics') targetTask('');
      if (id==='quality'||id==='failures') {
        location.hash=id;
        routeReview(null);
      }
      setPage(id);
      setDetail(null);
      setTrial(null);
      window.scrollTo(0, 0);
      if (id === 'system') setSlots(await api('/system/slots'));
      if (id === 'batches' || id === 'compare') await refresh();
    });
  if (!user)
    return (
      <div className="login">
        <Cover />
        <div className="login-side">
          <Theme />
          <div className="login-card">
            <Brand />
            <h1>{registerMode ? '创建账号' : '欢迎回来'}</h1>
            <p>{registerMode ? '注册普通用户，开始管理评测任务。' :
              page === 'context' ? '登录后进入上下文工程评测' :
              page === 'lab' ? '登录后进入 Harness 实验室' : '登录 Agent Eval 评测中台'}</p>
            <form
              onSubmit={(e) => {
                e.preventDefault();
                const data = new FormData(e.currentTarget);
                act(async () => {
                  if (registerMode) {
                    if (data.get('password') !== data.get('confirm')) throw new Error('两次密码不一致');
                    await api('/auth/register', 'POST', {
                      name: data.get('name'),
                      password: data.get('password'),
                    });
                    setRegisterMode(false);
                    setNotice('注册成功，请使用新账号登录。');
                    return;
                  }
                  const u = await api('/auth/login', 'POST', Object.fromEntries(data));
                  csrf = u.csrf;
                  setNotice('');
                  setUser(u);
                });
              }}
            >
              <label>
                用户名
                <div className="input">
                  <Icon name="user" />
                  <input
                    placeholder="请输入用户名"
                    name="name"
                    required
                    maxLength={80}
                    autoComplete="username"
                  />
                </div>
              </label>
              <label>
                密码
                <div className="input">
                  <Icon name="key" />
                  <input
                    placeholder={registerMode ? '至少 12 位' : '请输入密码'}
                    name="password"
                    type="password"
                    required
                    minLength={registerMode ? 12 : undefined}
                    maxLength={256}
                    autoComplete={registerMode ? 'new-password' : 'current-password'}
                  />
                </div>
              </label>
              <>
                {registerMode && (
                  <label>
                    确认密码
                    <div className="input">
                      <Icon name="key" />
                      <input
                        placeholder="再次输入密码"
                        name="confirm"
                        type="password"
                        required
                        minLength={12}
                        maxLength={256}
                        autoComplete="new-password"
                      />
                    </div>
                    <small>密码至少 12 位；注册账号默认拥有普通用户权限。</small>
                  </label>
                )}
              </>
              <button disabled={busy}>
                {registerMode ? '注册普通用户' : '登录工作台'} <Icon name="arrow" />
              </button>
            </form>
            {notice && (
              <div role="status" className="notice">
                {notice}
              </div>
            )}
            <button
              className="text-button"
              disabled={busy}
              onClick={() => {
                setRegisterMode(!registerMode);
                setError('');
                setNotice('');
              }}
            >
              {registerMode ? '已有账号？返回登录' : '没有账号？注册'}
            </button>
            {error && <div className="error">{error}</div>}
            <small>首次部署时，请管理员先初始化账号。</small>
          </div>
        </div>
      </div>
    );
  return (
    <div className="layout">
      <aside>
        <Brand />
        <nav>
          {navigation.map(([id, text], i) => (
            <React.Fragment key={id}>
              {['batches', 'tasks', 'editor'].includes(id) && (
                <div className="nav-group">{i === 0 ? '评测空间' : id === 'tasks' ? '资源管理' : '系统管理'}</div>
              )}
              <button
                className={(page === 'detail' || page === 'new' ? 'batches' : page) === id ? 'active' : ''}
                onClick={() => go(id)}
              >
                <Icon name={({batches:'console',lab:'tune',context:'trace',external:'run',agents:'terminal',rubrics:'judge',failures:'alert',quality:'check'} as Row)[id] || id} />
                {text}
              </button>
            </React.Fragment>
          ))}
        </nav>
        <div className="account">
          <span className="avatar">{user.name.slice(0, 1).toUpperCase()}</span>
          <div>
            <strong>{user.name}</strong>
            <small>{user.role === 'admin' ? '管理员' : '评测用户'}</small>
          </div>
          <button
            className="tool"
            aria-label="退出登录"
            title="退出登录"
            onClick={() =>
              act(async () => {
                await api('/auth/logout', 'POST');
                setUser(null);
                setNotice('');
                setError('');
                csrf = '';
                window.location.reload();
              })
            }
          >
            <Icon name="logout" />
          </button>
        </div>
      </aside>
      <main>
        <header>
          <div>
            {['detail', 'new'].includes(page) ? (
              <button className="back" onClick={() => go('batches')}>
                <Icon name="back" />
                评测批次
              </button>
            ) : (
              <p className="eyebrow">EVALUATION WORKSPACE</p>
            )}
            <h1>
              {
                {
                  batches: '评测批次',
                  external: '外部 Agent 评测',
                  agents: 'Agent 接入',
                  rubrics: '评分模板库',
                  failures: '失败归因',
                  quality: '评测集质量复核',
                  lab: 'Harness 实验室',
                  context: '上下文工程评测',
                  tasks: '任务库',
                  sets: '评测集',
                  compare: '模型对比',
                  models: '模型配置',
                  new: '创建评测',
                  detail: '执行详情',
                  system: '系统状态',
                  users: '用户管理',
                  editor: '新题目编辑',
                }[page]
              }
            </h1>
          </div>
          <div className="actions">
            <TermsHelp />
            <Theme />
            {page === 'batches' && (
              <button
                onClick={() => {
                  key.current = crypto.randomUUID();
                  setPage('new');
                }}
              >
                <Icon name="plus" />
                新建评测
              </button>
            )}
          </div>
        </header>
        {error && (
          <div role="alert" className="error" onClick={() => setError('')}>
            {error} ×
          </div>
        )}
        {notice && (
          <div className="notice" onClick={() => setNotice('')}>
            {notice} ×
          </div>
        )}
        {page==='failures'&&<React.Suspense fallback={<p>正在加载失败归因…</p>}>
          <FailurePage api={api} batches={batches} id={reviewRoute?.[2]||''}
            open={(bid,rid)=>act(async()=>{await openBatch(bid);if(rid)await inspectTrial(rid)})}/>
        </React.Suspense>}
        {page==='quality'&&<React.Suspense fallback={<p>正在加载质量复核…</p>}>
          <QualityPage key={reviewRoute?.[0]||page} api={api} sets={sets} admin={user.role==='admin'}
            id={reviewRoute?.[2]||''} tid={reviewRoute?.[3]||''}/>
        </React.Suspense>}
        {externalPages.includes(page) && <React.Suspense fallback={<p>正在加载评测配置…</p>}><External api={api} admin={user.role==='admin'} page={page} initialTask={bindingTask}
          sets={sets} models={models} batches={batches} go={go} refresh={refresh} label={label}
          open={id=>act(()=>openBatch(id))}/></React.Suspense>}
        {(page === 'lab' || page === 'context') && (
          <Laboratory
            campaigns={campaigns.items}
            campaignWarning={campaigns.warning}
            viewCampaign={viewCampaign}
            key={page}
            contextOnly={page === 'context'}
            api={api}
            models={models}
            sets={sets}
            admin={user.role === 'admin'}
            refresh={refresh}
            selected={page === 'context' ? contextId : experimentId}
            select={page === 'context' ? selectContext : selectExperiment}
            open={(id) => act(() => openBatch(id))}
          />
        )}
        {campaignId && user.role === 'admin' && <CampaignDetail id={campaignId} api={api} close={() => viewCampaign('')}/>}
        {page === 'batches' && (
          <>
            <Summary batches={allBatches} />
            {campaigns.warning && <p role="status">{campaigns.warning}</p>}
            <div className="toolbar">
              <span className="muted">比较模型和执行框架，查看任务清单、历史压缩等改动是否有效。</span>
              <button className="secondary" onClick={() => go('lab')}>
                <Icon name="tune" />
                Harness 实验室
              </button>
            </div>
            <section className="data-panel">
              <div className="toolbar">
                <h2>
                  批次记录 <span className="pill">{shown.length}</span>
                  {batches.length >= 50 && <small>平台批次仅显示最近 50 个</small>}
                </h2>
                <div className="actions batch-filters">
                  <div className="input">
                    <Icon name="search" />
                    <input
                      type="search"
                      value={batchQuery}
                      onChange={(e) => setBatchQuery(e.target.value)}
                      placeholder="搜索批次或模型"
                      aria-label="搜索批次或模型"
                    />
                  </div>
                  {(campaigns.items.length > 0 || source) && <select value={source} aria-label="筛选批次来源" onChange={e => setSource(e.target.value)}>
                    <option value="">全部来源</option>
                    <option value="workspace">平台批次</option>
                    {[...new Set(campaigns.items.map(e => e.campaign))].map(id =>
                      <option value={id} key={id}>{sourceName(id)}</option>)}
                  </select>}
                  <select
                    value={status}
                    aria-label="筛选批次状态"
                    onChange={(e) => setStatus(e.target.value)}
                  >
                    <option value="">全部状态</option>
                    {[...new Set(allBatches.map((b) => b.status).concat(status ? [status] : []))].map((v) => (
                      <option key={v} value={v}>
                        {label[v] || v}
                      </option>
                    ))}
                  </select>
                </div>
              </div>
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>批次 / 模型</th>
                      <th>状态</th>
                      <th>已评分 / 计划数</th>
                      <th>原始 / 有效通过率</th>
                      <th>创建时间</th>
                      <th />
                    </tr>
                  </thead>
                  <tbody>
                    {shown.map((b) => (
                      <tr className="clickable" key={b.id} onClick={() => b.campaign ? viewCampaign(b.id) : act(() => openBatch(b.id))}>
                        <td>
                          <button className="link">{batchName(b)}</button>
                          <small>{b.snapshot.model_name}{b.campaign && <span className="campaign-tag">{sourceName(b.campaign)}</span>}</small>
                        </td>
                        <td>
                          <Badge value={b.status} />
                        </td>
                        <td>
                          {b.valid} / {b.total}
                          <progress max={b.total} value={b.valid} />
                        </td>
                        <td>{fmt(b.pass_rate)}{b.scorecard&&(' / '+(b.scorecard.pending?'待复核':fmt(b.scorecard.pass_rate)))}
                          {!b.campaign&&(b.errors>0||(b.valid>0&&b.pass_rate<1))&&
                            <small><a href={'#failures/'+b.id} onClick={e=>e.stopPropagation()}>查看归因</a></small>}
                        </td>
                        <td>{new Date(b.created).toLocaleString()}</td>
                        <td>
                          <Icon name="more" />
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              {!shown.length && (
                <div className="empty">
                  <Icon name={allBatches.length ? 'search' : 'sets'} />
                  <h3>{allBatches.length ? '未找到匹配的评测' : '还没有评测批次'}</h3>
                  {allBatches.length ? (
                    <button
                      className="secondary"
                      onClick={() => {
                        setBatchQuery('');
                        setSource('');
                        setStatus('');
                      }}
                    >
                      清除筛选
                    </button>
                  ) : (
                    <p>选择模型和已发布的评测集，创建第一个评测批次。</p>
                  )}
                </div>
              )}
            </section>
          </>
        )}
        {page === 'new' && (
          <section className="form-panel">
            <div className="toolbar"><h2>配置一次可复现的评测</h2>
              <button className="secondary" onClick={()=>go('external')}>评测外部 Agent</button></div>
            <p>每个任务独立重复运行，失败尝试与有效结果分别保留。</p>
            <form
              onSubmit={(e) => {
                e.preventDefault();
                act(async () => {
                  const b = await api('/evaluations', 'POST', form, { 'Idempotency-Key': key.current });
                  key.current = crypto.randomUUID();
                  await refresh();
                  await openBatch(b.id);
                });
              }}
            >
              <label>
                批次名称
                <input
                  required
                  value={form.name}
                  onChange={(e) => setForm({ ...form, name: e.target.value })}
                />
              </label>
              <div className="grid2">
                <label>
                  模型配置
                  <select
                    required
                    value={form.model_id}
                    onChange={(e) => setForm({ ...form, model_id: e.target.value })}
                  >
                    <option value="">选择模型</option>
                    {models.map((m) => (
                      <option key={m.id} value={m.id} disabled={!!m.issue}>
                        {profileName(m)} · {m.model_label||m.config.model?.model_id}{m.issue?' · '+m.issue:''}
                      </option>
                    ))}
                  </select>
                </label>
                <label>
                  任务集版本
                  <select
                    required
                    value={form.task_set_id}
                    onChange={(e) => setForm({ ...form, task_set_id: e.target.value,
                      sandbox: sets.find(s=>s.id===e.target.value)?.sandbox ?? (sets.find(s=>s.id===form.task_set_id)?.sandbox ? false : form.sandbox) })}
                  >
                    <option value="">选择已发布任务集</option>
                    {sets
                      .filter((s) => s.status === 'published')
                      .map((s) => (
                        <option key={s.id} value={s.id}>
                          {s.name} · {s.task_ids.length} 题{s.sandbox?' · Docker':''}
                        </option>
                      ))}
                  </select>
                </label>
                {[
                  ['trials', '每题重复次数', 10],
                  ['concurrency', '最多同时运行的试验数', 16],
                  ['timeout', '每次执行时限（秒）', 7200],
                  ['max_turns', '最大轮数', 200],
                ].map(([k, l, max]) => (
                  <label key={k}>
                    {l}
                    <input
                      type="number"
                      min={k === 'timeout' ? 30 : 1}
                      max={max}
                      value={form[k]}
                      onChange={(e) => setForm({ ...form, [k]: Number(e.target.value) })}
                    />
                  </label>
                ))}
              </div>
              <label className="check">
                <input
                  type="checkbox"
                  checked={form.sandbox}
                  disabled={!!sets.find(s=>s.id===form.task_set_id)?.sandbox}
                  onChange={(e) => setForm({ ...form, sandbox: e.target.checked })}
                />
                在 Docker 隔离环境中运行工具（多模态任务必需）
              </label>
              <div className="callout">
                预计生成 {(sets.find((s) => s.id === form.task_set_id)?.task_ids.length || 0) * form.trials}{' '}
                次试验。总分 ≥ 0.75 为通过，正常低分不会自动重跑。
              </div>
              <button disabled={busy}>创建并提交</button>
            </form>
          </section>
        )}
        {page === 'detail' && detail && (
          <>
            <div className="toolbar">
              <div>
                <h2>{batchName(detail)}</h2>
                <Badge value={detail.status} />
              </div>
              <div className="actions">
                {detail.snapshot.protocol==='external-v1' ? (
                  <button className="secondary" onClick={()=>go('external')}>返回外部评测</button>
                ) : detail.snapshot.experiment_id ? (
                  <button
                    className="secondary"
                    onClick={() => {
                      selectExperiment(detail.snapshot.experiment_id);
                      go('lab');
                    }}
                  >
                    返回实验与复测
                  </button>
                ) : (
                  <button
                    className="secondary"
                    onClick={() => {
                      const s = detail.snapshot;
                      setForm(
                        Object.fromEntries(
                          Object.keys(form).map((k) => [
                            k,
                            k === 'name'
                              ? detail.name + ' · 副本'
                              : k === 'model_id' && !models.some((m) => m.id === s[k])
                                ? ''
                                : s[k],
                          ]),
                        ),
                      );
                      key.current = crypto.randomUUID();
                      setPage('new');
                    }}
                  >
                    复制配置
                  </button>
                )}
                <button
                  className="danger"
                  disabled={busy || !['running', 'queued', 'waiting_review', 'cancelling'].includes(detail.status)}
                  onClick={() =>
                    act(async () => {
                      await api('/evaluations/' + detail.id + '/cancel', 'POST');
                      await openBatch(detail.id);
                    })
                  }
                >
                  取消批次
                </button>
              </div>
            </div>
            <div className="stats">
              {[
                ['有效评分覆盖率', fmt(detail.coverage)],
                ['原始通过率', fmt(detail.pass_rate)],
                ['平均得分', detail.avg_score?.toFixed(3) ?? '—'],
                [`每题 ${detail.snapshot.trials} 次均通过的比例`, fmt(detail.all_pass_rate)],
              ].map(([k, v]) => (
                <div key={k}>
                  <small>{k}</small>
                  <strong>{v}</strong>
                </div>
              ))}
            </div>
            <p className="muted">
              有效结果 {detail.valid}/{detail.total}；完整任务 {detail.full_tasks}/{detail.planned_tasks}
              ；执行/评分错误 {detail.errors}。只有全部重复试验都获得评分，才统计该题是否每次都通过。
            </p>
            <React.Suspense fallback={null}><Verification key={detail.id} api={api} batch={detail} refresh={async()=>setDetail(await api('/evaluations/'+detail.id))}/></React.Suspense>
            {detail.runs.some((r:Row)=>r.diagnosis)&&<React.Suspense fallback={<p>正在加载失败归因…</p>}>
              <Failures key={detail.id} api={api} batch={detail} view={r=>act(()=>inspectTrial(r.id))}
                refresh={async()=>setDetail(await api('/evaluations/'+detail.id))}/>
            </React.Suspense>}
            <section>
              <table>
                <thead>
                  <tr>
                    <th>任务</th>
                    <th>第几次试验</th>
                    <th>状态</th>
                    <th>总分</th>
                    <th>结果</th>
                  </tr>
                </thead>
                <tbody>
                  {detail.runs.map((r: Row) => (
                    <tr
                      key={r.id}
                      onClick={()=>act(()=>inspectTrial(r.id))}
                    >
                      <td>{r.name}{detail.snapshot.protocol==='external-v1'&&<small>{detail.snapshot.rubrics[r.task_id].name} · v{detail.snapshot.rubrics[r.task_id].version}</small>}</td>
                      <td>{r.trial + 1}</td>
                      <td>
                        <Badge value={r.status} />
                      </td>
                      <td>{r.result?.task_score?.toFixed(3) ?? '—'}</td>
                      <td>{r.status==='waiting_review'?'点击复核':r.result?.passed!=null ? (r.result.passed ? '通过' : '未通过') : '待取得有效结果'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </section>
            {detail.usage && <Usage usage={detail.usage} />}
            <details>
              <summary>本次运行保存的配置</summary>
              <pre>{JSON.stringify(detail.snapshot, null, 2)}</pre>
            </details>
            {trial && (
              <section className="trace" id="trial-detail">
                <div className="toolbar">
                  <h2>Trial {trial.trial + 1} · 尝试记录</h2>
                  <button
                    className="secondary"
                    onClick={() =>
                      act(async () => {
                        setTrial(await api('/runs/' + trial.id));
                      })
                    }
                  >
                    刷新
                  </button>
                </div>
                {detail.snapshot.protocol==='external-v1'&&<React.Suspense fallback={<p>正在加载评分明细…</p>}><ExternalGrade key={trial.id} trial={trial}
                  rubric={detail.snapshot.rubrics[trial.task_id]} api={api} done={async()=>{
                    setTrial(await api('/runs/'+trial.id));setDetail(await api('/evaluations/'+detail.id))
                  }}/></React.Suspense>}
                {['execution_error', 'timed_out'].includes(trial.status) && (
                  <button
                    onClick={() =>
                      act(async () => {
                        await api('/runs/' + trial.id + '/retry-execution', 'POST');
                        await openBatch(detail.id);
                      })
                    }
                  >
                    重试执行
                  </button>
                )}
                {trial.attempts.map((a: Row) => (
                  <div className="attempt" key={a.id}>
                    <button className="secondary" onClick={() => act(() => loadTrace(a.id))}>
                      {a.kind === 'execution' ? '执行' : '评分'} #{a.number}
                    </button>
                    <Badge value={a.status} />
                    <small>{new Date(a.started).toLocaleString()}</small>
                    {a.error && <p className="error">{a.error}</p>}
                    {a.kind === 'execution' && trial.status === 'grading_error' && (
                      <button
                        onClick={() =>
                          act(async () => {
                            await api('/executions/' + a.id + '/retry-grading', 'POST');
                            await openBatch(detail.id);
                          })
                        }
                      >
                        仅重试评分
                      </button>
                    )}
                  </div>
                ))}
                {attempt && detail.snapshot.protocol!=='external-v1'&& <Timeline key={attempt} api={api} aid={attempt} />}
                {events.map((line, i) => (
                  <details key={i}>
                    <summary>事件 {i + 1}</summary>
                    <pre>
                      {(() => {
                        try {
                          return JSON.stringify(JSON.parse(line), null, 2);
                        } catch {
                          return line;
                        }
                      })()}
                    </pre>
                  </details>
                ))}
                {attempt && (
                  <>
                    <button className="secondary" onClick={() => act(() => loadTrace(attempt, false))}>
                      加载后续事件
                    </button>
                    <h3>执行产物</h3>
                    {files.map((f) => (
                      <a
                        className="file"
                        key={f.path}
                        href={'/api/attempts/' + attempt + '/download?path=' + encodeURIComponent(f.path)}
                      >
                        {f.path}
                        <small>{(f.size / 1024).toFixed(1)} KB</small>
                      </a>
                    ))}
                  </>
                )}
              </section>
            )}
          </>
        )}
        {page === 'tasks' && (
          <>
            <div className="toolbar">
              <div className="input">
                <Icon name="search" />
                <input
                  type="search"
                  aria-label="搜索任务"
                  placeholder="搜索 ID、任务名称或分类"
                  value={query}
                  onChange={(e) => setQuery(e.target.value)}
                />
              </div>
              <label className="check">
                <input type="checkbox" checked={readyOnly} onChange={(e) => setReadyOnly(e.target.checked)} />
                仅看素材齐全
              </label>
              <label className="check">
                <input type="checkbox" checked={historyVisible} onChange={e=>showHistory(e.target.checked)}/>
                显示历史版本
              </label>
              {user.role === 'admin' && (
                <button
                  disabled={busy}
                  onClick={() =>
                    act(async () => {
                      const r = await api('/task-syncs', 'POST');
                      setTasks(await taskLibrary(api));
                      await refresh();
                      setNotice('同步完成，新增 ' + r.created + ' 个只读版本');
                    })
                  }
                >
                  同步任务目录
                </button>
              )}
            </div>
            <Categories rows={taskPool} value={filters} change={setFilters}/>
            <p className="muted" role="status">匹配 {visibleTasks.length} / {taskPool.length} {historyVisible?'个版本':'道题'} · 素材齐全 {visibleTasks.filter(t=>!t.missing.length).length}</p>
            {user.role === 'admin' && (
              <div className="toolbar">
                <span>已选 {selected.length} 道题</span>
                {!!selected.length && <button className="secondary" onClick={()=>setSelected([])}>清空选择</button>}
                <button
                  disabled={!selected.length}
                  onClick={() =>
                    act(async () => {
                      const name = prompt('评测集名称');
                      if (!name) return;
                      await api('/task-sets', 'POST', { name, task_ids: selected });
                      setSelected([]);
                      await refresh();
                      setPage('sets');
                    })
                  }
                >
                  创建评测集草稿
                </button>
              </div>
            )}
            <section className="catalog">
              <table>
                <thead>
                  <tr>
                    <th>选择</th>
                    <th>任务</th>
                    <th>业务场景 / 难度 / 考察能力</th>
                    <th>版本</th>
                    <th>素材</th>
                  </tr>
                </thead>
                <tbody>
                  {visibleTasks.map((t) => (
                    <tr key={t.id}>
                      <td>
                        <input
                          type="checkbox"
                          aria-label={'选择任务 ' + t.name}
                          disabled={!!t.missing.length || user.role !== 'admin' || (chosenKeys.has(t.task_key) && !selected.includes(t.id))}
                          checked={selected.includes(t.id)}
                          onChange={(e) =>
                            setSelected(
                              e.target.checked ? [...selected, t.id] : selected.filter((x) => x !== t.id),
                            )
                          }
                        />
                      </td>
                      <td>
                        <strong>{t.name}</strong>
                        <small>{t.task_key}</small>
                        <details>
                          <summary>题目说明</summary>
                          <p>{t.prompt}</p>
                        </details>
                        <button className="link" onClick={()=>{targetTask(t.id);go('rubrics')}}>绑定外部评分模板</button>
                      </td>
                      <td><Labels task={t}/></td>
                      <td>
                        <code>{t.digest.slice(0, 10)}</code>
                      </td>
                      <td>
                        <span className={'badge ' + (t.missing.length ? 'queued' : 'completed')}>
                          {t.missing.length ? '缺少 ' + t.missing.length + ' 项' : '齐全'}
                        </span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {!visibleTasks.length && <div className="empty">暂无匹配任务</div>}
            </section>
          </>
        )}
        {page === 'sets' && <Collections api={api} admin={user.role==='admin'} refresh={refresh}
          notify={setNotice} sets={sets} status={label}/>}
        {page === 'models' && <ModelLibrary api={api} admin={user.role==='admin'} refresh={refresh}
          notify={setNotice} models={models}/>}
        {page === 'compare' && (
          <>
            <p>选择 2–6 个批次，任务版本、评分模型配置和执行限制需一致。</p>
            <section>
              <div className="choices">
                {batches.length === 0 && <p className="muted">还没有可比较的批次。</p>}
                {batches.map((b) => (
                  <label className="check" key={b.id}>
                    <input
                      type="checkbox"
                      disabled={busy || (!compareIds.includes(b.id) && compareIds.length >= 6)}
                      checked={compareIds.includes(b.id)}
                      onChange={(e) => {
                        setComparison(null);
                        setCompareIds(
                          e.target.checked ? [...compareIds, b.id] : compareIds.filter((x) => x !== b.id),
                        );
                      }}
                    />
                    <span>
                      {batchName(b)}
                      <small>{b.snapshot.model_name}</small>
                    </span>
                    <Badge value={b.status} />
                  </label>
                ))}
              </div>
              <button
                disabled={compareIds.length < 2 || busy}
                onClick={() =>
                  act(async () => setComparison(await api('/comparisons', 'POST', { batch_ids: compareIds })))
                }
              >
                <Icon name="compare" />
                比较批次 · {compareIds.length} / 6
              </button>
            </section>
            {comparison && (
              <>
                <Comparison data={comparison} />
                <section>
                  <h2>各批次整体指标</h2>
                  <table>
                    <thead>
                      <tr>
                        <th>模型 / 批次</th>
                        <th>有效评分覆盖率</th>
                        <th>整体通过率</th>
                        <th>平均分</th>
                        <th>每次都通过的题目占比</th>
                      </tr>
                    </thead>
                    <tbody>
                      {comparison.batches.map((b: Row) => (
                        <tr key={b.id}>
                          <td>
                            {b.snapshot.model_name}
                            <small>{batchName(b)}</small>
                          </td>
                          <td>{fmt(b.coverage)}</td>
                          <td>{fmt(b.pass_rate)}</td>
                          <td>{b.avg_score?.toFixed(3) ?? '—'}</td>
                          <td>{fmt(b.all_pass_rate)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                  <p className="muted">通过率只计算有评分的试验。各批次缺少的评分数量不同时，请优先比较同题结果。</p>
                  <PairedResults data={comparison} />
                </section>
              </>
            )}
          </>
        )}
        {page === 'users' && user.role === 'admin' && (
          <Users
            api={api}
            currentName={user.name}
            onOwnChange={() => {
              setUser(null);
              csrf = '';
              setNotice('账号已更新，请重新登录。');
            }}
          />
        )}
        {page === 'editor' && user.role === 'admin' && <TaskEditor api={api} refreshSets={refresh} />}
        {page === 'system' && (
          <>
            <p>每个运行位置同时处理一次试验。清理异常时会暂停使用。点击恢复后，系统先清理残留进程与容器，成功后再启用。</p>
            <section>
              <table>
                <thead>
                  <tr>
                    <th>运行位置</th>
                    <th>状态</th>
                    <th>执行 ID</th>
                    <th>错误</th>
                  </tr>
                </thead>
                <tbody>
                  {slots.map((s) => (
                    <tr key={s.id}>
                      <td>{s.id}</td>
                      <td>
                        <Badge value={s.state} />
                      </td>
                      <td>{s.attempt_id || '—'}</td>
                      <td>
                        {s.error || '—'}
                        {s.state === 'quarantined' && (
                          <button
                            disabled={busy}
                            onClick={() =>
                              act(async () => {
                                await api('/system/slots/' + s.id + '/recover', 'POST');
                                setSlots(await api('/system/slots'));
                              })
                            }
                          >
                            重新清理并恢复
                          </button>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </section>
          </>
        )}
      </main>
    </div>
  );
}
createRoot(document.getElementById('root')!).render(<App />);
