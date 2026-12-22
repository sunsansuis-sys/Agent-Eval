import React, { useState } from 'react';
import demo from '../../../docs/M8-offline.json';
import './depth.css';

import { strategyName } from './terms';
type Row = Record<string, any>;
const pct = (n: number | null) => (n == null ? '—' : (n * 100).toFixed(1) + '%');
const delta = (n: number | null) => (n == null ? '—' : (n > 0 ? '+' : '') + (100 * n).toFixed(1) + ' 个百分点');
const labels: Row = {
  full: '完整历史',
  window: '只留近期记录',
  micro: '只留工具结果开头',
  structured: '按字段保留最新值',
  hybrid: '相关和近期记录各半',
  adaptive: '优先保留最新要求',
};
const modes: Row = { natural: '照旧执行', restore: '恢复历史', evidence: '补回证据', placebo: '等长无关内容' };

export function M8Demo() {
  const [index, select] = useState(0);
  const a = demo.budget[index];
  const pieces = [
    ['约束', a.protected],
    ['进度', a.recent],
    ['摘要', a.summary],
    ['剩余', a.unused],
  ] as const;
  return (
    <details className="m8-demo">
      <summary>任务变更后如何分配历史空间 · M8 离线验证</summary>
      <p>30 题 · 每题初始历史 2,048 Token · 历史上限 160 Token · 75% 相似干扰 · 本地脚本，未调用真实模型</p>
      <div className="m8-grid">
        <div>
          <div className="m8-line">
            <small>策略</small>
            <small>通过</small>
            <small>使用旧值</small>
            <small>平均输入</small>
          </div>
          {demo.rows.map((r) => (
            <div className="m8-line" key={r.policy} data-highlight={r.policy === 'adaptive'}>
              <strong>{labels[r.policy]}</strong>
              <span>{r.success}/30</span>
              <span>{r.stale} 题</span>
              <span>{r.reference_input.toLocaleString()}</span>
              <i style={{ width: pct(r.success / 30) }} />
            </div>
          ))}
          <small>
            平均输入为各轮公开观测的参考 Token 总和按题平均。结构化与自适应均全通过，结构化输入更少。
          </small>
        </div>
        <div className="m8-budget">
          <div className="ctx-strip">
            <strong>长程任务 06 · {a.phase === 'commit' ? '提交' : '批次登记'}</strong>
            <span>第 {a.turn} 轮</span>
          </div>
          <div className="m8-split">
            {pieces.map(([label, n]) => (
              <i key={label} style={{ width: pct(n / a.limit) }} />
            ))}
          </div>
          <div className="m8-key">
            {pieces.map(([label, n]) => (
              <span key={label}>
                {label} <b>{n}</b>
              </span>
            ))}
          </div>
          <input
            aria-label="查看逐轮预算"
            type="range"
            min={0}
            max={demo.budget.length - 1}
            value={index}
            onChange={(e) => select(Number(e.target.value))}
          />
          <small>
            过滤旧记录 {a.stale} 条 · 未保留的要求 {a.missing.length} 条 · 拖动查看每轮预算
          </small>
          <h4>5 道长程题 · 从首次登记起每轮都改变可见信息</h4>
          <div className="m8-key">
            {demo.branches.map((b) => (
              <span key={b.mode}>
                {modes[b.mode]}{' '}
                <b>
                  {b.success}/{b.n}
                </b>
              </span>
            ))}
          </div>
          <p>固定只保留最近记录，观察补回信息后脚本能否答对。</p>
        </div>
      </div>
    </details>
  );
}

export function DepthPanel({ data }: { data: Row }) {
  const [choice, set] = useState(0);
  const cells: Row[] = data.cells;
  if (!cells.length || cells.some((c) => !c.depth)) return null;
  const k = Math.min(choice || data.plan.trials, data.plan.trials);
  return (
    <section className="m8-panel">
      <div className="ctx-strip">
        <h3>重复试验与过程分析</h3>
        <label>
          每题抽取几次试验（K）{' '}
          <select aria-label="每题抽取几次试验（K）" value={k} onChange={(e) => set(Number(e.target.value))}>
            {cells[0].depth.curve.map((r: Row) => (
              <option key={r.k}>{r.k}</option>
            ))}
          </select>
        </label>
      </div>
      <div className="m8-scroll">
        <table>
          <thead>
            <tr>
              {[
                '模型 / 策略',
                '评分齐全的题数',
                k + ' 次中至少通过一次',
                k + ' 次全部通过',
                '自主恢复',
                '首次错误轮',
                '重复调用',
                '疑似无效输出',
                '有用量记录的比例',
              ].map((s) => (
                <th key={s}>{s}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {cells.map((c) => {
              const d = c.depth,
                r = d.curve[k - 1];
              return (
                <tr key={c.id}>
                  <td>
                    {c.model} / {strategyName(c.harness.label)}
                  </td>
                  <td>
                    {d.complete}/{d.tasks}
                  </td>
                  <td>{pct(r?.any)}</td>
                  <td>{pct(r?.all)}</td>
                  <td>{d.exposed ? d.recovered + '/' + d.exposed + ' · ' + pct(d.recovery) : '—'}</td>
                  <td>{d.first_error?.toFixed(1) ?? '—'}</td>
                  <td>{d.calls ? d.repeated + '/' + d.calls : '—'}</td>
                  <td>{d.metered ? d.flagged_output.toLocaleString() + ' · ' + pct(d.flagged_rate) : '—'}</td>
                  <td>
                    {d.metered}/{d.observed}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <small>
        从每道评分齐全的题中随机选取不重复的 K
        次，分别估计至少一次成功和全部成功的概率。恢复率只统计出现工具错误或已知故障后仍通过的原始试验。
      </small>
      <details>
        <summary>查看重复与用量口径</summary>
        <p>
          工具名、参数、状态和响应完全相同记为重复。只累加整轮调用均重复或报错的输出
          Token，必要复核也可能被标记。缺失用量不计入占比。从中途重试时只统计新增决策。
        </p>
      </details>
      {data.branches && (
        <>
          <h4>从同一步继续，比较改动前后结果</h4>
          <div className="m8-scroll">
            <table>
              <thead>
                <tr>
                  <th>干预</th>
                  <th>配对</th>
                  <th>原做法通过率</th>
                  <th>改后通过率</th>
                  <th>净变化</th>
                  <th>改后通过 / 改后失败</th>
                </tr>
              </thead>
              <tbody>
                {data.branches.map((r: Row) => (
                  <tr key={r.label}>
                    <td>{strategyName(r.label)}</td>
                    <td>{r.paired}</td>
                    <td>{pct(r.natural)}</td>
                    <td>{pct(r.treated)}</td>
                    <td>{delta(r.delta)}</td>
                    <td>
                      {r.fixed} / {r.lost}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
      {data.holdout && (
        <>
          <h4>开发集 → 隐藏新题</h4>
          {data.generalization ? (
            data.generalization.rows.map((r: Row) => (
              <p key={r.label}>
                {strategyName(r.label)}　{pct(r.development)}（{r.dev_n} 次） → {pct(r.holdout)}（{r.test_n} 次）　
                {delta(r.gap)}
              </p>
            ))
          ) : (
            <small>需先完成相同配置的开发实验，且两组均完整评分。新题差异仅作描述。</small>
          )}
        </>
      )}
    </section>
  );
}
