import React, { useRef, useState } from 'react';
import './diagnostics.css';

import { strategyName } from './terms';
type Row = Record<string, any>;
type API = (path: string, method?: string, body?: unknown, headers?: Record<string, string>) => Promise<any>;
type Launch = (e: Row) => void;
const pct = (n: number | null) => (n == null ? '—' : (100 * n).toFixed(1) + '%');
const checks: Record<string, string> = {
  regressions: '转为失败的次数',
  pass_drop: '通过率下降（百分点）',
  score_drop: '均分下降',
  cost_growth: '费用增长 %',
  latency_growth: '耗时增长 %',
  tokens_growth: 'Token 增长 %',
  safety_violations: '对照组安全违规次数',
};
const changes: Record<string, string> = {
  same: '一致',
  added: '新增',
  removed: '缺失',
  action: '操作变化',
  arguments: '参数变化',
  outcome: '结果变化',
};
const states: Record<string, string> = {
  ok: '通过',
  regression: '拦截',
  incomplete: '证据不完整',
  pass: '通过',
  fail: '超限',
  missing: '缺数据',
};
export function GateEditor({ value, change }: { value?: Row | null; change: (v: Row | null) => void }) {
  return (
    <div className="gate-editor">
      <small>填写允许的最大变化，只检查已填的指标。全部留空时，原来通过的题不能失败，平均分也不能下降。</small>
      <div className="grid2">
        {Object.keys(checks).map((k) => {
          const count = ['regressions', 'safety_violations'].includes(k);
          return (
            <label key={k}>
              {checks[k]}
              <input
                type="number"
                min="0"
                max={k === 'score_drop' ? 1 : k === 'pass_drop' ? 100 : count ? undefined : 10000}
                step={count ? 1 : 'any'}
                placeholder="未启用"
                value={value?.[k] ?? ''}
                onChange={(e) => {
                  const next = { ...value };
                  if (e.target.value === '') delete next[k];
                  else next[k] = Number(e.target.value);
                  change(Object.values(next).some((n) => n != null) ? next : null);
                }}
              />
            </label>
          );
        })}
      </div>
    </div>
  );
}

function GateResult({ data, title }: { data: Row; title: string }) {
  return (
    <div className="gate-result">
      <strong>
        {title} · {states[data.status]}
      </strong>
      {data.checks.map((r: Row) => (
        <div key={r.key}>
          <span>{checks[r.key]}</span>
          <b>
            {r.value == null ? '—' : Number(r.value.toFixed(4))} / {r.limit}
          </b>
          <span className={'mark ' + r.status}>{states[r.status]}</span>
        </div>
      ))}
    </div>
  );
}

export function Gates({ report, path, api }: { report: Row; path: string; api: API }) {
  const [limits, edit] = useState<Row | null>(null),
    [sim, save] = useState<Row | null>(null),
    [err, error] = useState(''),
    [busy, wait] = useState(false);
  const link = path + '&limits=' + encodeURIComponent(JSON.stringify(limits));
  if (!report.gate_result) return null;
  return (
    <details className="m5-gates">
      <summary>改动后是否达标 · 查看标准或试算</summary>
      <GateResult data={report.gate_result} title="正式判定 · 实际值 / 上限" />
      <p>
        只比较两组都有评分的同题试验。缺少配对或指标、从零增加而无法计算涨幅时，不能判为达标。试算不会改动原结果。
      </p>
      <fieldset disabled={busy}>
        <GateEditor
          value={limits}
          change={(v) => {
            edit(v);
            save(null);
            error('');
          }}
        />
        <button
          className="secondary"
          disabled={!limits}
          onClick={async () => {
            wait(true);
            try {
              save((await api(link)).simulation);
            } catch (e) {
              error((e as Error).message);
            } finally {
              wait(false);
            }
          }}
        >
          按新标准试算
        </button>
      </fieldset>
      {err && <p role="alert">{err}</p>}
      {sim && (
        <>
          <GateResult title="模拟结果" data={sim} />
          <a href={'/api' + link + '&download=true'} download>
            导出含模拟判定的报告 ↓
          </a>
        </>
      )}
    </details>
  );
}

export function ForkPanel({
  run,
  api,
  created,
  turn,
}: {
  run: Row;
  api: API;
  created: Launch;
  turn?: number;
}) {
  const [info, load] = useState<Row | null>(null),
    [form, set] = useState<Row>({ turn: 1, trials: 1 }),
    [busy, wait] = useState(false),
    [err, error] = useState(''),
    [pre, preview] = useState<Row | null>(null);
  const key = useRef(crypto.randomUUID());
  const path = '/runs/' + run.id + '/forks';
  const change = (v: Row) => {
    set({ ...form, ...v });
    preview(null);
    error('');
    key.current = crypto.randomUUID();
  };
  async function act(fn: () => Promise<void>) {
    wait(true);
    error('');
    try {
      await fn();
    } catch (e) {
      error((e as Error).message);
    } finally {
      wait(false);
    }
  }
  if (!run.forkable) return null;
  return (
    <div className="fork-box">
      {!info ? (
        <button
          disabled={busy}
          className="secondary"
          onClick={() =>
            act(async () => {
              const d = await api(path);
              load(d);
              const point =
                d.points.find((p: Row) => p.turn === turn && !p.disabled) ||
                [...d.points].reverse().find((p: Row) => !p.disabled);
              change({ policy: d.policies[0].key, turn: point.turn });
            })
          }
        >
          从这一步换种做法重试
        </button>
      ) : (
        <fieldset disabled={busy}>
          <div className="toolbar">
            <h3>从同一步比较不同做法</h3>
            <button
              className="back"
              onClick={() => {
                load(null);
                preview(null);
              }}
            >
              收起
            </button>
          </div>
          <small>
            {info.model} · {info.name} · 原做法与新做法各运行相同次数
          </small>
          <label>
            从哪次决策开始
            <select value={form.turn} onChange={(e) => change({ turn: Number(e.target.value) })}>
              {info.points.map((p: Row) => (
                <option key={p.turn} value={p.turn} disabled={p.disabled}>
                  第 {p.turn} 轮之前 · {p.role} · 复用 {p.turn - 1} 轮
                </option>
              ))}
            </select>
          </label>
          <small>
            环境 {info.points[form.turn - 1].environment.slice(0, 10)}　上下文{' '}
            {info.points[form.turn - 1].context.slice(0, 10)}
          </small>
          <label>
            要改变的操作
            <select
              disabled={!!form.multi}
              value={form.policy}
              onChange={(e) => change({ policy: e.target.value })}
            >
              {info.policies.map((p: Row) => (
                <option key={p.key} value={p.key}>
                  {strategyName(p.label)}
                </option>
              ))}
            </select>
          </label>
          {info.policies.length > 1 && (
            <label className="check">
              <input
                type="checkbox"
                checked={!!form.multi}
                onChange={(e) => change({ multi: e.target.checked })}
              />
              同时比较原做法和所有可选改动
            </label>
          )}
          <p>
            {form.multi
              ? info.policies.map((p: Row) => strategyName(p.label)).join(' / ')
              : info.policies.find((p: Row) => p.key === form.policy).text}
          </p>
          {info.points[form.turn - 1].role === 'advance' && (
            <small>从选定批次开始，每轮都应用这项改动，直到提交。</small>
          )}
          <label>
            每组重复次数
            <select value={form.trials} onChange={(e) => change({ trials: Number(e.target.value) })}>
              {Array.from({ length: 10 }, (_, i) => (
                <option key={i}>{i + 1}</option>
              ))}
            </select>
          </label>
          <details>
            <summary>设置允许的最大退步幅度</summary>
            <GateEditor value={form.limits} change={(limits) => change({ limits })} />
          </details>
          {!pre ? (
            <button
              className="secondary"
              onClick={() => act(async () => preview(await api(path + '/preview', 'POST', form)))}
            >
              检查重试配置
            </button>
          ) : (
            <div>
              <p>
                选定步骤之前的记录直接复用，不调用模型。各组合计最多 {pre.decisions}{' '}
                次新决策，重试另计。提交将调用所选模型并可能产生费用。
              </p>
              <button
                onClick={() =>
                  act(async () =>
                    created(
                      await api(path, 'POST', form, {
                        'Preview-Hash': pre.fingerprint,
                        'Idempotency-Key': key.current,
                      }),
                    ),
                  )
                }
              >
                确认提交 {pre.count} 次对照试验
              </button>
            </div>
          )}
        </fieldset>
      )}
      {err && (
        <p className="error" role="alert">
          {err}
        </p>
      )}
    </div>
  );
}

function Step({ s }: { s?: Row }) {
  if (!s) return <span>—</span>;
  return (
    <span>
      <b>{s.name === 'answer' ? '最终回答' : s.name}</b>
      <small>
        事件 {s.event}
        {s.turn ? ' · 第 ' + s.turn + ' 轮' : ''}
        {s.name !== 'answer' ? ' · ' + s.status : ''}
        {s.quote?.total != null ? ' · ¥' + s.quote.total : ''}
      </small>
    </span>
  );
}

export function Diagnostics({
  report,
  locate,
  api,
  created,
}: {
  report: Row;
  locate?: (key: string) => void;
  api: API;
  created?: Launch;
}) {
  const [group, filter] = useState(-1),
    [picked, pick] = useState(''),
    [expanded, expand] = useState(false);
  if (!report.diagnostics || !report.entries.length) return null;
  const groups = report.diagnostics.clusters;
  const members = groups[group]?.members;
  const items = report.entries.filter((e: Row) => !members || members.some((m: Row) => m.key === e.key));
  const item = items.find((e: Row) => e.key === picked) || items[0];
  if (!item) return null;
  const left = strategyName(report.baseline?.harness.label || '仅计算器', report.baseline?.strategy?.prompt),
    right = strategyName(report.candidate?.harness.label || '推荐价与核价一致才提示下单', report.candidate?.strategy?.prompt);
  const first = item.first_difference;
  return (
    <div className="diagnostics">
      <h3>
        对比每一步，查找失败原因{' '}
        <span className="pill">
          {report.diagnostics.count} 条异常 · {groups.length} 类
        </span>
      </h3>
      <small>相同类型的失败归在一起。系统按动作顺序找出两组首次不同的步骤，供排查原因。最早的差异未必导致失败。</small>
      <div className="grid2">
        <label>
          按失败类型筛选
          <select
            value={group}
            onChange={(e) => {
              filter(Number(e.target.value));
              pick('');
              expand(false);
            }}
          >
            <option value={-1}>全部配对</option>
            {groups.map((g: Row, i: number) => (
              <option key={i} value={i}>
                {g.label} · {g.tool || g.code} · {g.count} 条
              </option>
            ))}
          </select>
        </label>
        <label>
          选择同一任务的两次执行
          <select
            value={item.key}
            onChange={(e) => {
              pick(e.target.value);
              expand(false);
            }}
          >
            {items.map((e: Row) => (
              <option key={e.key} value={e.key}>
                {e.baseline.business?.order || e.baseline.name} · 第 {e.baseline.trial} 次
              </option>
            ))}
          </select>
        </label>
      </div>
      <div className="grid2 diagnoses">
        {[item.baseline, item.candidate].map((r, i) => {
          const d = r.diagnosis;
          return (
            <div key={r.id}>
              <strong>{i ? right : left}</strong>
              <p>{d ? d.label + ' · ' + d.summary : r.passed ? '通过' : '等待有效证据'}</p>
              {d && (
                <small>
                  {d.turn ? '疑似关键步骤 · 第 ' + d.turn + ' 轮　' : ''}
                  {d.evidence.length ? '关联事件 ' + d.evidence.join(' → ') : '缺少具体事件'}
                </small>
              )}
              {created && <ForkPanel key={r.id} run={r} turn={d?.turn} api={api} created={created} />}
            </div>
          );
        })}
      </div>
      <p>{first == null ? '未观察到可比较的步骤差异' : '两组第一次不同发生在第 ' + (first + 1) + ' 项'}</p>
      <div className="align-list">
        {item.alignment.map((r: Row, i: number) => {
          if (!expanded && i >= 6 && !(first != null && Math.abs(i - first) <= 1)) return null;
          return (
            <div key={i} className={i === first ? 'first' : ''}>
              <Step s={r.left} />
              <em>
                {i + 1} · {changes[r.kind]}
              </em>
              <Step s={r.right} />
            </div>
          );
        })}
      </div>
      {item.alignment.length > 6 && (
        <button className="back" onClick={() => expand(!expanded)}>
          {expanded ? '折叠' : '展开全部 ' + item.alignment.length + ' 项'}
        </button>
      )}
      {locate && (
        <button className="back" onClick={() => locate(item.key)}>
          并排查看原始步骤 ↓
        </button>
      )}
    </div>
  );
}

export function ForkSummary({ report }: { report: Row }) {
  const v = report.intervention;
  if (!v) return null;
  return (
    <div className="callout">
      <h3>改动后多通过了多少次</h3>
      {v.prefix && (
        <p>
          单次复用的历史前缀 · {v.prefix.tokens ?? '—'} Token · 估算费用{' '}
          {v.prefix.cost == null ? '—' : '$' + v.prefix.cost.toFixed(6)}
        </p>
      )}
      <p>
        失败修复率 {pct(v.repair_rate)}（{v.fixed}/{v.failures}） · 原来通过、改后失败的比例 {pct(v.regression_rate)}（
        {v.lost}/{v.passes}）
      </p>
      <small>
        方向随当前基准组切换。每次复用 {v.reused_turns}{' '}
        轮，只统计从这一步继续执行的新增用量。此前步骤按原请求估算，实际节省取决于重跑过程。耗时含隔离环境恢复。样本来自同一任务。
      </small>
    </div>
  );
}
