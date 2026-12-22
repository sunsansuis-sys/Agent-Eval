import React, { useState } from 'react';
import { M8Demo } from './M8Lab';
import demo from '../../../docs/M7-context.json';
import './context.css';

import { strategyName } from './terms';
type Row = Record<string, any>;
const data: Row = demo;
export const settings = {
  length: 2048,
  budget: 384,
  position: 0,
  noise: 50,
  steps: 10,
  tools: 20,
  discovery: 'all',
};
export const runners: Row = { native: '内置执行循环（Native）', langgraph: 'LangGraph', planact: '先规划再执行' };
const stages: Row = {
  discover: '搜工具',
  lookup: '选工具',
  read: '读原文',
  summary: '摘要',
  advance: '登记',
  planner: '规划',
  commit: '提交',
};
const fields: Row = {
  budget: '预算',
  qty: '数量',
  deadline: '最迟日期',
  blocked: '禁用方',
  reference: '凭证',
};
const pct = (x: number | null) => (x == null ? '—' : Math.round(x * 100) + '%');
const fmt = (n: number) => Math.round(n).toLocaleString();
const notes: Row = {
  adaptive: '先留最新的任务要求，再把剩余空间分给进度记录和摘要',
  full: '保留工具记录与全部批次历史，供其他方案对比',
  window: '仅保留最近的历史片段',
  micro: '从工具输出开头保留至预算上限',
  summary: '单独请求当前模型生成字段摘要，计入用量',
  structured: '按任务与版本合并为最新状态',
  retrieve: '按任务与字段检索，保留版本原文',
  hybrid: '前半预算给检索结果，其余给近期记录',
};
export function DriverPicker({ form, item, change }: { form: Row; item: Row; change: (p: Row) => void }) {
  const context = form.factor === 'context',
    comparing = !!form.probe_runners;
  if (context)
    item = { ...item, policies: [...item.policies, 'adaptive'], arms: [...item.arms, '自适应保护'] };
  const keys = item.policies || ['base', 'active'];
  const available = context ? Object.keys(runners) : ['native', 'langgraph'];
  const mode = (multi: boolean) =>
    change({
      framework: 'native',
      probe_runners: multi ? available : undefined,
      policies: multi ? [context ? 'structured' : keys[0]] : context ? ['window', 'structured'] : item.policies,
    });
  return (
    <div className="ctx-driver">
      <div className="grid2">
        <label>
          本次比较什么
          <select value={comparing ? 'runner' : 'policy'} onChange={(e) => mode(e.target.value === 'runner')}>
            <option value="policy">固定执行流程，比较不同策略</option>
            <option value="runner">固定策略，比较不同执行流程</option>
          </select>
        </label>
        {comparing ? (
          <label>
            固定策略
            <select value={form.policies[0]} onChange={(e) => change({ policies: [e.target.value] })}>
              {keys.map((k: string, i: number) => (
                <option key={k} value={k}>
                  {strategyName(item.arms[i])}
                </option>
              ))}
            </select>
          </label>
        ) : (
          <label>
            执行流程
            <select value={form.framework} onChange={(e) => change({ framework: e.target.value })}>
              {available.map((k) => (
                <option key={k} value={k}>
                  {runners[k]}
                </option>
              ))}
            </select>
          </label>
        )}
      </div>
      {comparing && (
        <div className="adv-options">
          {available.map((k) => (
            <label key={k} data-active={form.probe_runners.includes(k)}>
              <input
                type="checkbox"
                checked={form.probe_runners.includes(k)}
                disabled={form.probe_runners.length === 2 && form.probe_runners.includes(k)}
                onChange={() =>
                  change({
                    probe_runners: available.filter((a) =>
                      a === k ? !form.probe_runners.includes(k) : form.probe_runners.includes(a),
                    ),
                  })
                }
              />
              {runners[k]}
            </label>
          ))}
        </div>
      )}
      {context && <ContextSettings form={form} item={item} change={change} />}
    </div>
  );
}

function ContextSettings({ form, item, change }: { form: Row; item: Row; change: (p: Row) => void }) {
  const config = { ...settings, ...form.context } as Row;
  const set = (patch: Row) =>
    change({
      context: { ...config, ...patch },
      ...(patch.steps ? { max_turns: Math.max(form.max_turns, patch.steps + 6) } : {}),
    });
  const select = (title: string, key: string, options: number[], label = (v: number) => String(v)) => (
    <label>
      {title}
      <select value={config[key]} onChange={(e) => set({ [key]: Number(e.target.value) })}>
        {options.map((v) => (
          <option key={v} value={v}>
            {label(v)}
          </option>
        ))}
      </select>
    </label>
  );
  const selected = form.policies || item.policies;
  return (
    <div className="ctx-settings">
      {!form.probe_runners && (
        <>
          <strong>上下文策略 · 至少两组</strong>
          <small>策略决定模型下一步能看到哪些历史信息。想换掉已选策略，先勾选另一项，再取消原来的选项。</small>
          <div className="adv-options">
            {item.policies.map((key: string, i: number) => (
              <label key={key} data-active={selected.includes(key)}>
                <input
                  type="checkbox"
                  checked={selected.includes(key)}
                  disabled={selected.length === 2 && selected.includes(key)}
                  onChange={() =>
                    change({
                      policies: item.policies.filter((k: string) =>
                        k === key ? !selected.includes(k) : selected.includes(k),
                      ),
                    })
                  }
                />
                <span>
                  {strategyName(item.arms[i])}
                  <small>{notes[key]}</small>
                </span>
              </label>
            ))}
          </div>
        </>
      )}
      <details onInvalidCapture={e => { e.currentTarget.open = true; }}>
        <summary>高级设置 · 历史长度、干扰记录、要求变更和工具数量</summary>
        <label className="check">
          <input
            type="checkbox"
            checked={!!config.evolution}
            onChange={(e) => set({ evolution: e.target.checked })}
          />
          动态修订 · 读取后更新资源上限、需求量与凭证，长程任务中途再更新一次，并混入旧版记录
        </label>
        <div className="ctx-config">
          {select('原始历史 · 参考 Token', 'length', [1024, 2048, 4096, 8192, 16384, 32768, 65536], fmt)}
          <label>
            压缩后最多保留多少 Token
            <input
              type="number"
              min={128}
              max={Math.min(config.length - 1, 32768)}
              required
              value={config.budget}
              onChange={(e) => set({ budget: Number(e.target.value) })}
            />
          </label>
          {select('关键要求在原文中的位置', 'position', [0, 10, 50, 90], (v) => (v ? v + '%' : '按题目变化'))}
          <label>
            相似干扰占比（%）
            <input
              type="number"
              min={0}
              max={100}
              required
              value={config.noise}
              onChange={(e) => set({ noise: Number(e.target.value) })}
            />
          </label>
          {select('连续登记的批次数', 'steps', [10, 25, 50, 100])}
          {select('候选工具数', 'tools', [5, 20, 50, 100])}
          <label>
            工具加载
            <select value={config.discovery} onChange={(e) => set({ discovery: e.target.value })}>
              <option value="all">完整目录</option>
              <option value="search">先请求关键词搜索</option>
            </select>
          </label>
        </div>
        <small>
          以 cl100k_base
          计量历史片段。首次读取始终包含原文，完整历史组不截断。系统指令、当前任务和输出另占窗口。摘要和独立规划会增加请求，请按模型容量设置。
        </small>
      </details>
    </div>
  );
}

export function ContextEvidence({ facts: f }: { facts: Row }) {
  const labels = f.field_labels || fields;
  const peak = Math.max(1, ...f.evidence.map((e: Row) => e.raw));
  return (
    <div className="ctx-proof">
      <div className="ctx-strip">
        <strong>{f.failures.join(' · ') || '任务核验通过'}</strong>
        <small>
          {f.order} {f.difficulty} · 种子 {f.seed} · 证据起点 {fmt(f.position)}
        </small>
      </div>
      <div className="ctx-flow" aria-label="各轮压缩前后参考 Token">
        {f.evidence.map((e: Row) => (
          <div className="ctx-event" key={e.turn}>
            <small>
              #{e.turn} {stages[e.stage]}
              {e.key && ' · ' + labels[e.key] + (e.correct ? ' ✓' : ' ×')}
            </small>
            <span>
              <i style={{ width: pct(e.raw / peak) }} />
              <b style={{ width: pct(e.kept / peak) }} />
            </span>
            <small>
              {fmt(e.raw)} → {fmt(e.kept)}
              {e.allocation && (
                <div>
                  保护 {e.allocation.protected} · 进度 {e.allocation.recent} · 摘要 {e.allocation.summary} ·
                  过滤旧值 {e.allocation.stale}
                </div>
              )}
            </small>
          </div>
        ))}
      </div>
      <small>灰色为原始历史，紫色为当前决策可见历史 · cl100k_base</small>
      {f.facts.length > 0 && (
        <div className="ctx-diff">
          <strong>关键字段</strong>
          <strong>有效值</strong>
          <strong>可见值</strong>
          <strong>提交值</strong>
          {f.facts.map((x: Row) => (
            <React.Fragment key={x.key}>
              <span>{labels[x.key]}</span>
              <span>{x.value}</span>
              <span data-ok={x.retained}>{x.visible ?? '缺失'}</span>
              <span data-ok={x.correct}>{String(x.used ?? '—')}</span>
            </React.Fragment>
          ))}
        </div>
      )}
      {f.usage_by_turn?.length > 0 && (
        <details>
          <summary>逐轮请求用量与上下文摘要值</summary>
          {f.usage_by_turn.map((u: Row) => (
            <small key={u.turn}>
              #{u.turn}　输入 {u.input} / 输出 {u.output}　·　
              {f.evidence.find((e: Row) => e.turn === u.turn)?.digest.slice(0, 12) || '规划交接'}
            </small>
          ))}
        </details>
      )}
    </div>
  );
}

export function ContextLab({
  item,
  choose,
  available,
}: {
  item: Row;
  choose: (s: string) => void;
  available: (s: string) => boolean;
}) {
  const [policy, pick] = useState('window'),
    [lens, setLens] = useState('window');
  if (!item) return null;
  const name = (key: string) => strategyName(item.arms[item.policies.indexOf(key)] ?? key);
  const active = data.examples[policy];
  return (
    <section className="panel ctx-lab">
      <div className="ctx-strip">
        <div>
          <small className="ctx-kicker">离线示例 · 无需调用模型</small>
          <h3>同一笔订单，不同策略能看到什么？</h3>
        </div>
        <button type="button" onClick={() => choose('context')}>
          {available('context') ? '去选择题目' : '预览题目'}
        </button>
      </div>
      <p>先看脚本如何从历史记录中提取订单要求，再展开下方对照，查看每种策略在提交前保留了哪些信息。</p>
      <div className="ctx-types">
        {Object.values(item.families).map((s: any) => (
          <span key={s}>{s}</span>
        ))}
      </div>
      <M8Demo />
      <details className="ctx-demo">
        <summary>查看采购离线对照 · 30 题 × 7 策略</summary>
        <p>本地脚本根据能看到的信息做决定，真实模型调用 0 次。选择一组查看同一订单在提交前保留了什么。</p>
        <div className="ctx-split">
          <div>
            <div className="ctx-head">
              <small>策略</small>
              <small>通过</small>
              <small>保留率</small>
              <small>平均输入*</small>
            </div>
            {data.rows.map((r: Row) => (
              <button
                type="button"
                key={r.policy}
                aria-pressed={policy === r.policy}
                className="ctx-arm"
                onClick={() => pick(r.policy)}
              >
                <strong>{name(r.policy)}</strong>
                <span>{r.passed}/30</span>
                <span>{pct(r.retained)}</span>
                <span>{fmt(r.tokens)}</span>
              </button>
            ))}
            <small>* 每题累计用户消息的参考 Token，不含系统指令。脚本代替模型生成字段摘要。</small>
            <div className="ctx-strip">
              <strong>证据位置 × 历史长度</strong>
              <select aria-label="位置热图策略" value={lens} onChange={(e) => setLens(e.target.value)}>
                {['window', 'micro', 'structured'].map((k) => (
                  <option key={k} value={k}>
                    {name(k)}
                  </option>
                ))}
              </select>
            </div>
            <div className="ctx-heat">
              <small>保留率</small>
              {[10, 50, 90].map((v) => (
                <small key={v}>{v}% 处</small>
              ))}
              {data.matrix.map((m: Row) => (
                <React.Fragment key={m.length + ':' + m.position}>
                  {m.position === 10 && <small>{m.length / 1024}K</small>}
                  <span
                    style={{
                      background:
                        'color-mix(in srgb,var(--accent) ' + (5 + m.arms[lens] * 21) + '%,var(--panel))',
                    }}
                  >
                    {pct(m.arms[lens])}
                  </span>
                </React.Fragment>
              ))}
            </div>
            <small>固定同一位置题，历史保留预算 1,024 Token。</small>
          </div>
          <div className="ctx-inspect">
            <div className="ctx-kicker">证据检查　/　{name(policy)}</div>
            <ContextEvidence facts={{ ...active, usage_by_turn: [] }} />
            <div className="ctx-counter">
              <strong>只保留近期记录 · 第 4 轮补回信息后再比较</strong>
              {Object.entries({
                evidence: '补回缺失的关键记录',
                placebo: '等长无关信息',
                restore: '还原完整历史',
              }).map(([k, s]) => (
                <div className="ctx-strip" key={k}>
                  <span>{s}</span>
                  <small>
                    {fmt(data.branches[k].tokens)} Token · {data.branches[k].passed ? '通过' : '失败'}
                  </small>
                </div>
              ))}
            </div>
          </div>
        </div>
      </details>
    </section>
  );
}

function Tradeoff({ data: d, peak, unit }: { data: Row; peak: number; unit: string }) {
  const [selected, set] = useState(0);
  const groups = new Map<string, Row>();
  d.rows.forEach((r: Row) => {
    const key = r[d.unit] + '/' + r.success;
    if (!groups.has(key)) groups.set(key, { ...r, labels: [] });
    groups.get(key)!.labels.push(strategyName(r.label));
  });
  const points = Array.from(groups.values()).sort((a, b) => a[d.unit] - b[d.unit]);
  const active = points[selected] || points[0];
  const value = (v: number) => (d.unit === 'cost' ? '$' + v.toFixed(6) : fmt(v));
  const x = (r: Row) => (100 * r[d.unit]) / peak,
    y = (r: Row) => 100 * (1 - r.success);
  return (
    <div className="ctx-chart">
      <div className="ctx-axis">
        {[0, 50, 100].map((n) => (
          <span key={n} style={{ top: n + '%' }}>
            {100 - n}%
          </span>
        ))}
        <svg viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">
          <polyline
            points={points
              .filter((r) => r.efficient)
              .map((r) => [x(r), y(r)].join(','))
              .join(' ')}
            fill="none"
            stroke="var(--accent)"
            strokeWidth="2"
            vectorEffect="non-scaling-stroke"
          />
        </svg>
        {points.map((r, i) => (
          <button
            key={i}
            type="button"
            onFocus={() => set(i)}
            onClick={() => set(i)}
            onMouseEnter={() => set(i)}
            aria-pressed={active === r}
            title={r.labels.join(' / ')}
            aria-label={r.labels.join(' / ') + ' · ' + pct(r.success) + ' · ' + value(r[d.unit])}
            data-efficient={r.efficient}
            style={{ left: x(r) + '%', top: y(r) + '%' }}
          />
        ))}
      </div>
      <div className="ctx-strip">
        <small>0</small>
        <small>{unit} →</small>
        <small>{value(peak)}</small>
      </div>
      <div className="ctx-strip" aria-live="polite">
        <strong>{active.labels.join(' / ')}</strong>
        <span>
          通过率 {pct(active.success)} · {value(active[d.unit])}
        </span>
      </div>
    </div>
  );
}

export function Frontier({ data: d }: { data: Row }) {
  const unit = d.unit === 'cost' ? '平均费用（美元）' : '平均 Token';
  const peak = d.unit ? Math.max(1e-10, ...d.rows.map((r: Row) => r[d.unit])) : 1;
  return (
    <section className="ctx-front">
      <h2>
        哪些方案能兼顾用量和通过率？
      </h2>
      <p>
        {d.unit
          ? '横轴越靠左，平均用量越少。纵轴越高，通过率越高。对每个紫点，其他方案若通过率更高，用量也会更大。用量更少的方案，通过率也更低。'
          : '等待同题完整评分及可核验的费用或 Token。'}
      </p>
      {d.unit && <Tradeoff data={d} peak={peak} unit={unit} />}
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>策略</th>
              <th>通过率</th>
              <th>{d.unit ? unit : '平均用量'}</th>
              <th>95% 的执行用时不超过</th>
              <th>兼顾用量与通过率</th>
            </tr>
          </thead>
          <tbody>
            {d.rows.map((r: Row) => (
              <tr key={r.label}>
                <td>{strategyName(r.label)}</td>
                <td>{pct(r.success)}</td>
                <td>
                  {!d.unit ? '—' : d.unit === 'cost' ? r.cost.toFixed(6) : fmt(r.tokens)}
                  {d.unit && (
                    <div className="probe-meter">
                      <i style={{ width: pct(r[d.unit] / peak) }} />
                    </div>
                  )}
                </td>
                <td>{r.p95 == null ? '—' : r.p95.toFixed(1) + ' s'}</td>
                <td>{r.efficient ? <span className="badge completed">是</span> : '—'}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}
