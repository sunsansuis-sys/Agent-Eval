import React, { useState } from 'react';
import demo from '../../../docs/M6-capabilities.json';
import './advanced.css';

import { strategyName } from './terms';
type Row = Record<string, any>;
const suites: Row = demo.suites;
const descriptions: Row = {
  custom_context:'各组收到相同的任务目标，材料按每道题设置的 Token 预算保留。分轮变更题会在第一次回答后追加最新要求。',
  custom_harness:'各组从同一初始状态开始。核查组写入前必须先查状态，工具返回和故障均由当前题目的配置模拟。',
  retention: '连续处理两名用户的 8 次偏好变更，再用 3 次独立会话检查能否记住偏好、用于新场景、按要求删除并避免混用其他用户的信息。',
  journey: '执行中改变订单内容和优先级，模拟回执丢失与进程退出。比较新进程恢复后需要多少轮才能继续完成订单。',
  coordination: '固定报价、库存和合规约束，改变信息如何分发、谁做决策。比较最终放行、交接质量与通信开销。',
};
const notes: Row = {
  full:'提供全部原始材料与适用的变更',
  direct:'由模型自行决定何时查单和写入',
  tail:'只保留材料最后一段',
  edges:'将预算分给开头和结尾',
  verify:'未核查状态时拦截写入并提醒',
  none: '独立会话不携带历史',
  window: '仅保留该用户最近两次写入',
  summary: '模型合并上一版档案与当次变更',
  retrieve: '按字段相关性和时间检索最多三次写入',
  profile: '分用户记录字段值和更新轮次，按要求删除',
  cold: '隐藏恢复进度，需回查账本',
  periodic: '每完成一单保存，过期时必须回查',
  journal: '每步成功后记录最新回执',
  solo: '同一个助手依次完成三个角色的工作',
  pipeline: '各角色看不到彼此的对话，只收到上一步交接的内容',
  supervisor: '主管逐次指派，驳回后重新调度',
  board: '各角色将局部信息写入共享记录，协调者找出同时符合库存和合规要求的选项',
  debate: '库存与合规独立提案，仲裁者决策',
};
const changes: Row = {
  insert: '临时插单',
  quantity: '调整数量',
  capacity: '变更容量',
  cancel: '取消订单',
  priority: '加急重排',
};
const roles: Row = {
  planner: '规划',
  executor: '执行',
  reviewer: '复核',
  supervisor: '调度',
  coordinator: '协调',
  inventory: '库存提案',
  compliance: '合规提案',
  arbiter: '仲裁',
  agent: '单 Agent',
  close: '结束',
};
const labels: Row = {
  color: '颜色',
  address: '地址',
  invoice: '发票',
  channel: '渠道',
  route: '配送',
  wrap: '包装',
};
const metric: Row = {
  retention: ['正确记住偏好', '记忆字符'],
  journey: ['恢复轮数', '状态回查'],
  coordination: ['交接尝试', '通信字符'],
};

export function AdvancedLab({
  items,
  choose,
  available,
}: {
  items: Row;
  choose: (k: string) => void;
  available: (k: string) => boolean;
}) {
  const [kind, setKind] = useState('retention');
  const [idx, setIdx] = useState(0);
  const item = items[kind];
  if (!item?.advanced) return null;
  return (
    <section className="panel adv-lab">
      <div className="adv-heading">
        <div>
          <small>STRATEGY LAB　/　进阶实验</small>
          <h3>同一任务，切换执行策略</h3>
        </div>
        <div className="adv-tabs">
          {Object.keys(suites).map((key) => (
            <button
              type="button"
              key={key}
              aria-pressed={kind === key}
              onClick={() => {
                setKind(key);
                setIdx(0);
              }}
            >
              {items[key]?.title}
            </button>
          ))}
        </div>
      </div>
      <p>{descriptions[kind]}</p>
      <div className="adv-summary">
        <div className="adv-chips">
          {item.arms.map((name: string, i: number) => (
            <span key={name} title={notes[item.policies[i]]}>
              {strategyName(name)}
            </span>
          ))}
        </div>
        <button type="button" disabled={!available(kind)} onClick={() => choose(kind)}>
          {available(kind) ? '配置' + item.title : '等待管理员发布'}
        </button>
      </div>
      <details className="adv-demo">
        <summary>
          查看离线策略对照 · {item.policies.length} 组 × {item.cases.length} 题
        </summary>
        <div className="adv-heading">
          <p>脚本根据可见信息做决定 · 模型调用 {demo.model_calls} 次 · 同进程回放，仅验证规则</p>
          <select aria-label="离线案例" value={idx} onChange={(e) => setIdx(Number(e.target.value))}>
            {item.cases.map((name: string, i: number) => (
              <option key={i} value={i}>
                {strategyName(name)}
              </option>
            ))}
          </select>
        </div>
        {item.policies.map((key: string, i: number) => {
          const t = suites[kind][key][idx],
            m = t.metrics;
          const values =
            kind === 'retention'
              ? [Math.round(m.recall * 3) + '/3', m.memory_chars]
              : kind === 'journey'
                ? [m.recovery_steps, m.reads]
                : [m.communications, m.payload_chars];
          return (
            <div className="adv-row" key={key}>
              <div>
                <b>{strategyName(item.arms[i])}</b>
                <small>{notes[key]}</small>
              </div>
              {values.map((v: string | number, j: number) => (
                <div key={j}>
                  <small>{metric[kind][j]}</small>
                  <b>{v}</b>
                </div>
              ))}
              <div>
                <small>决策轮数</small>
                <b>{t.turns}</b>
              </div>
              <span className={'badge ' + (t.passed ? 'completed' : 'error')}>
                {t.passed ? '通过' : '失败'}
              </span>
              <Evidence facts={{ kind, ...t }} sample />
            </div>
          );
        })}
      </details>
    </section>
  );
}

export function PolicyChoices({
  item,
  kind,
  selected,
  change,
}: {
  item: Row;
  kind: string;
  selected: string[];
  change: (keys: string[]) => void;
}) {
  return (
    <div className="adv-picker">
      <p>{descriptions[kind]}</p>
      <strong>选择至少两组策略 · 已选 {selected.length} 组</strong>
      <div className="adv-options">
        {item.policies.map((key: string, i: number) => (
          <label key={key} data-active={selected.includes(key)}>
            <input
              type="checkbox"
              checked={selected.includes(key)}
              disabled={selected.length <= 2 && selected.includes(key)}
              onChange={() =>
                change(
                  item.policies.filter((k: string) =>
                    k === key ? !selected.includes(key) : selected.includes(k),
                  ),
                )
              }
            />
            <span>
              {strategyName(item.arms[i])}
              <small>{notes[key]}</small>
            </span>
          </label>
        ))}
      </div>
      <small>
        {item.cases.join('　/　')} · 同一模型和预算 · 最低 {item.minimum} 轮
      </small>
    </div>
  );
}

export function Evidence({ facts: f, sample = false }: { facts: Row; sample?: boolean }) {
  if (!f.evidence?.length) return null;
  return (
    <div className="adv-evidence">
      {f.resume_proof && (
        <strong>
          进程切换已校验 · 第 {f.resume_proof.turn} 轮 · 恢复耗时 {Number(f.resume_proof.seconds).toFixed(2)}{' '}
          秒 · {f.resume_proof.checkpoint.slice(0, 10)}
        </strong>
      )}
      <div>
        {f.evidence.map((e: Row, i: number) => {
          const ok =
            f.kind === 'retention'
              ? e.correct && e.forgotten && !e.leak && !e.stale
              : f.kind === 'journey'
                ? e.adapted
                : e.valid;
          const label =
            f.kind === 'retention'
              ? e.user + ' · ' + e.fields.map((k: string) => labels[k]).join('/') + ' · ' + e.chars + ' 字符'
              : f.kind === 'journey'
                ? changes[e.kind] + ' ' + e.order + (e.adapted ? ' · ' + e.delay + ' 轮响应' : ' · 未响应')
                : roles[e.stage] + ' → ' + roles[e.target];
          return (
            <span data-ok={ok} key={i}>
              #{e.turn} {label} {ok ? '✓' : '×'}
            </span>
          );
        })}
      </div>
      {sample && f.failures?.length > 0 && <small>{f.failures.join(' · ')}</small>}
    </div>
  );
}
