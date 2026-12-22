import React, { useState } from 'react';
import { strategyName } from './terms';
import report from '../../../docs/M10-public.json';
import './transfer.css';

const scenarios = ['x_purchase', 'x_coding', 'x_context'] as const;
const families: Record<string, string> = {
  compression: '压缩后能否保留要求', retention: '能否记住早期要求', conflict: '新旧记录冲突', position: '关键信息出现的位置',
  tools: '能否找到合适的工具', long: '连续完成多批订单',
};

export function TransferReport({ close }: { close: () => void }) {
  const [stage, select] = useState<(typeof scenarios)[number]>('x_purchase');
  const [filter, setFilter] = useState('全部');
  const { title, tasks, arms, width, effects } = report[stage];
  const groups = Array.from(new Set(tasks.map((t) => t.group)));
  const visible = tasks.filter((t) => filter === '全部' || t.group === filter);
  const count = (index: number) => visible.filter((t) => t.passed[index]).length;
  const metrics = filter === '全部';
  return (
    <div className="lab transfer">
      <div className="toolbar">
        <div>
          <small>2026.12.18　/　阿里云百炼　/　136 次实测归档</small>
          <h2>同一套执行策略，换模型后还有用吗？</h2>
        </div>
        <button className="secondary" onClick={close}>返回实验室</button>
      </div>
      <div className="toolbar">
        <div className="actions">
          {scenarios.map((s) => (
            <button key={s} aria-pressed={s === stage} className={s === stage ? '' : 'secondary'}
              onClick={() => { select(s); setFilter('全部'); }}>
              {report[s].title} · {report[s].tasks.length} 题
            </button>
          ))}
        </div>
        {groups.length > 1 && (
          <select aria-label="任务分组" value={filter} onChange={(e) => setFilter(e.target.value)}>
            {['全部', ...groups].map((g) => <option key={g}>{g}</option>)}
          </select>
        )}
      </div>
      <p className="muted">{stage === 'x_purchase'
        ? '两组都会收到最低价推荐。第一组提示核价可行就下单。第二组由程序检查下一步，变价时要求确认，无解时只查单、不提交。'
        : stage === 'x_context'
          ? '同一份订单中途会更新。比较只留最近记录、逐项保存最新要求，以及在此基础上给一次纠错机会。'
          : '两组都提示模型先测试再修复。第二组还检查工具参数，并在最后提醒查看修改内容和提交补丁。'}</p>
      <div className="grid2" aria-live="polite">
        {[0, width].map((offset) => (
          <section className="panel" key={offset}>
            <small>{title}　/　{filter}任务通过率</small>
            <h2>{arms[offset].model} {offset ? 'V4.1 Flash' : '3.8 Flash'}</h2>
            {arms.slice(offset, offset + width).map((arm, i) => {
              const n = count(i + offset);
              return (
                <div className="transfer-arm" key={arm.label}>
                  <div><b>{strategyName(arm.label)}</b><strong>{n}/{visible.length} · {(100*n/visible.length).toFixed(1)}%</strong></div>
                  <div className="transfer-track"><i style={{ width: 100*n/visible.length+'%' }} /></div>
                  {metrics && <small>{arm.tokens.toLocaleString()} Token　·　约 ¥{arm.cost.toFixed(4)}
                    {stage === 'x_coding' && <>　·　提交 {arm.submitted} 次　·　不符合要求的操作 {arm.invalid} 次</>}
                  </small>}
                </div>
              );
            })}
          </section>
        ))}
      </div>
      {metrics && <section className="panel">
        <h3>通过率变化与 95% 区间 · 百分点</h3>
        {effects.map((effect) => (
          <div className="transfer-effect" key={effect.before+effect.after}>
            <b>{strategyName(effect.before)} → {strategyName(effect.after)}</b>
            <span>Qwen　{effect.intervals[0]}</span><span>DeepSeek　{effect.intervals[1]}</span>
          </div>
        ))}
        <small>括号前是改动后减去改动前的通过率，方括号内是 95% 置信区间。按同题结果反复抽样 2,000 次，差值都相同时改用保守估计。区间包含 0 时，暂时无法确定效果方向。</small>
      </section>}
      <section className="panel">
        <h3>逐题判分 · {visible.length} 题</h3>
        <div className="transfer-scroll">
          <table>
            <thead><tr><th>任务</th>{arms.map((a, i) => (
              <th key={i}>{a.model}<br/><small>{strategyName(a.label)}</small></th>
            ))}</tr></thead>
            <tbody>{visible.map((t) => (
              <tr key={t.name}>
                <td><small>{t.group}　</small>{t.url
                  ? <a href={t.url} target="_blank" rel="noreferrer">{t.name} ↗</a>
                  : (families[t.name] || t.name)}</td>
                {t.passed.map((passed, i) => <td key={i}>
                  <span className={passed ? 'transfer-pass' : 'transfer-fail'}>{passed ? '✓ 通过' : '未通过'}</span>
                </td>)}
              </tr>
            ))}</tbody>
          </table>
        </div>
        <p>每题每组执行一次，由程序判分。费用按完成执行的计量用量估算。此页读取本地归档，不会调用模型。</p>
        {stage === 'x_coding' && <p>覆盖 Flask、Django、SymPy 三个仓库，含 3 道复测和 10 道新增题。自建 Docker 环境的子集成绩无法与官方全量榜单直接比较。</p>}
      </section>
    </div>
  );
}

