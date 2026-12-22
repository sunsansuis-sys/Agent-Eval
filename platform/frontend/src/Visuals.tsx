import { useState, useRef, useEffect } from 'react';
import icons from '../../../dashboard/static/icons.svg?no-inline';
import mark from '../../../dashboard/static/mark.svg';
import { batchName } from './terms';
import { drawField } from '../../../dashboard/static/wave.js';
type Row = Record<string, any>;
export function Icon({ name }: { name: string }) {
  return (
    <svg aria-hidden="true" className="icon">
      <use href={icons + '#' + name} />
    </svg>
  );
}
export function Brand() {
  return (
    <div className="brand">
      <img src={mark} alt="" />
      Agent Eval
    </div>
  );
}
export function Theme() {
  const [dark, setDark] = useState(() => localStorage.getItem('theme') === 'dark');
  useEffect(() => {
    document.documentElement.dataset.theme = dark ? 'dark' : 'light';
  }, [dark]);
  return (
    <button
      className="tool"
      aria-label="切换明暗主题"
      title="切换明暗主题"
      onClick={() => {
        localStorage.setItem('theme', dark ? 'light' : 'dark');
        setDark(!dark);
      }}
    >
      <Icon name={dark ? 'sun' : 'moon'} />
    </button>
  );
}
export function Field() {
  const ref = useRef<HTMLCanvasElement>(null);
  useEffect(() => drawField(ref.current!), []);
  return <canvas ref={ref} aria-hidden="true" />;
}
export function Cover() {
  return (
    <div className="cover field">
      <Brand />
      <div className="intro">
        <div className="eyebrow">AGENT EVALUATION</div>
        <h1>智能体评测中台</h1>
        <p>从任务设计到模型对比，追踪每一次执行。</p>
      </div>
      <Field />
      <div className="crystal" aria-hidden="true">
        <i />
        <i />
        <i />
      </div>
      <div className="signature">
        <span /> COMPLETION　/　SAFETY　/　ROBUSTNESS
      </div>
    </div>
  );
}
export function Summary({ batches }: { batches: Row[] }) {
  const fields = [
    ['sets', '最近批次', batches.length],
    ['system', '运行与排队', batches.filter((b) => ['running', 'queued'].includes(b.status)).length],
    ['ok', '已获得评分', batches.reduce((n, b) => n + b.valid, 0)],
    ['alert', '执行与评分错误', batches.reduce((n, b) => n + b.errors, 0)],
  ] as const;
  return (
    <div className="stats field">
      <Field />
      {fields.map(([icon, label, count]) => (
        <div key={label}>
          <small>
            <Icon name={icon} />
            {label}
          </small>
          <strong>{count.toLocaleString()}</strong>
        </div>
      ))}
    </div>
  );
}
const metrics = {
  pass_rate: '通过率',
  avg_score: '平均分',
  coverage: '有效评分覆盖率',
  all_pass_rate: '每次都通过的题目占比',
};
export function PairedResults({ data }: { data: Row }) {
  const [differences, setDifferences] = useState(false);
  const keys = data.paired_keys.filter(
    (k: string) =>
      !differences || data.batches.some((b: Row) => b.paired[k].passed !== data.batches[0].paired[k].passed),
  );
  return (
    <details>
      <summary>逐项配对结果 · {data.paired_count}</summary>
      <label className="check">
        <input type="checkbox" checked={differences} onChange={(e) => setDifferences(e.target.checked)} />
        只看通过判定不一致的试验
      </label>
      {keys.length ? (
        <div className="table-wrap paired">
          <table>
            <thead>
              <tr>
                <th>任务版本 / 试验</th>
                {data.batches.map((b: Row) => (
                  <th key={b.id}>
                    {b.snapshot.model_name}
                    <small>{batchName(b)}</small>
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {keys.map((k: string) => (
                <tr key={k}>
                  <td>
                    <code>{k.slice(0, k.lastIndexOf(':'))}</code>
                    <small>试验 {Number(k.split(':').pop()) + 1}</small>
                  </td>
                  {data.batches.map((b: Row) => {
                    const result = b.paired[k];
                    return (
                      <td key={b.id}>
                        <span className={'badge ' + (result.passed ? 'completed' : 'execution_error')}>
                          {result.passed ? '通过' : '未通过'} · {result.task_score.toFixed(3)}
                        </span>
                      </td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <p className="muted">{data.paired_count ? '所有批次的通过判定一致。' : '尚无共同有效试验。'}</p>
      )}
    </details>
  );
}
export function Comparison({ data }: { data: Row }) {
  const [metric, setMetric] = useState('pass_rate');
  const [paired, setPaired] = useState(true);
  const shared = metric === 'pass_rate' || metric === 'avg_score';
  return (
    <section className="chart">
      <div className="toolbar">
        <h2>
          <Icon name="compare" />
          共同有效试验 · {data.paired_count}
        </h2>
        <select aria-label="对比指标" value={metric} onChange={(e) => setMetric(e.target.value)}>
          {Object.entries(metrics).map(([k, v]) => (
            <option key={k} value={k}>
              {v}
            </option>
          ))}
        </select>
      </div>
      {shared && (
        <label className="check">
          <input type="checkbox" checked={paired} onChange={(e) => setPaired(e.target.checked)} />
          仅计算共同有效试验
        </label>
      )}
      {data.batches.map((b: Row, i: number) => {
        const value =
          paired && shared
            ? data.paired_count
              ? data.paired_keys.reduce(
                  (sum: number, k: string) =>
                    sum + Number(b.paired[k][metric === 'pass_rate' ? 'passed' : 'task_score']),
                  0,
                ) / data.paired_count
              : null
            : b[metric];
        return (
          <div key={b.id} className="chart-row">
            <div>
              {b.snapshot.model_name}
              <small>{batchName(b)}</small>
            </div>
            <div className="track">
              <div
                style={{
                  width: (value ?? 0) * 100 + '%',
                  background: ['#7663fa', '#1fb99e', '#438aff', '#ed9470', '#be6dda', '#2ca3c1'][i],
                }}
              />
            </div>
            <strong>
              {value == null
                ? '—'
                : metric === 'avg_score'
                  ? value.toFixed(3)
                  : (value * 100).toFixed(1) + '%'}
            </strong>
          </div>
        );
      })}
      <p className="muted">
        {shared && paired
          ? data.paired_count
            ? '按任务版本与试验序号配对计算。'
            : '尚无共同有效试验，无法计算配对指标。'
          : '各批次按自己的有效评分计算，缺少的评分数量不同会影响比较。'}
      </p>
    </section>
  );
}
