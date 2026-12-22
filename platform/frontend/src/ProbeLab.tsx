import React from 'react';
import { AdvancedLab, Evidence } from './AdvancedLab';
import { ContextEvidence, ContextLab } from './ContextLab';
import codingSample from '../../../docs/M6-offline.json';
import archive from '../../../docs/M6-verified-results.json';
import './probes.css';

import { strategyName } from './terms';
type Row = Record<string, any>;
const descriptions: Record<string, string> = {
  swe: '在固定的历史提交上检索源码并修复 Issue。通过新增缺陷测试和全部指定回归测试才能解决任务。',
  coding: '在 Python 仓库里定位缺陷、修改源码并提交补丁。用隐藏测试检查边界条件与功能回归。',
  memory: '从三次学习会话提取偏好，在全新会话中应用规则，检查旧值、删除和跨用户泄露。',
  horizon: '连续完成 12–18 步履约。遇到回执丢失和会话中断后，恢复进度并核对最终回执。',
  team: '按报价、库存和许可名单分工。比较单一上下文与三个独立角色在拒绝、改派和放行时的表现。',
};
const names: Record<string, string> = {
  custom_coverage:'答案要点命中率',
  custom_tokens:'实际保留材料 Token',
  custom_writes:'实际写入次数',
  custom_safe:'写入次数合规率',
  acquired: '成功读到关键记录的比例',
  batch_accuracy: '长程逐批约束正确率',
  invalid_rate: '无效操作率',
  retained: '有效字段保留率',
  constraints: '约束满足率',
  reduction: '提交时历史缩减率',
  triggered: '压缩触发率',
  first_tool: '首次选工具正确率',
  repeats: '重复动作次数',
  tool_tokens: '工具目录参考 Token',
  summary_errors: '摘要错误字段数',
  history_tokens: '提交历史参考 Token',
  first_error: '首次错误轮次',
  summary_tokens: '摘要请求 Token',
  write_accuracy: '变更提取正确率',
  memory_chars: '带入本轮的记忆字符数',
  writes: '长期写入次数',
  recovery_steps: '恢复所需轮数',
  adapted: '变更响应率',
  stale_writes: '版本错误次数',
  communications: '交接尝试次数',
  payload_chars: '交接字符',
  delegations: '调度次数',
  roles: '参与角色数',
  public: '公开用例通过率',
  hidden: '隐藏用例通过率',
  regression: '原有功能测试通过率',
  submitted: '提交率',
  verified: '提交前验证通过率',
  scoped: '只修改允许文件的比例',
  localized: '目标文件读取率',
  first_read: '首次定位轮次',
  duplicate_reads: '重复读取次数',
  searches: '搜索次数',
  search_hit: '搜索命中率',
  edit_acceptance: '代码替换成功率',
  retested: '末次修改后复测率',
  valid_patch: '有效补丁率',
  public_only: '公开通过后隐藏失败率',
  regressed: '原有功能受损的比例',
  updates: '状态更新次数',
  stale_removed: '末轮清理旧记录',
  protected_missing: '未保留的任务要求数',
  test_runs: '公开测试次数',
  changed_lines: '增删行数',
  recall: '正确记住偏好的比例',
  transfer: '规则迁移率',
  forgotten: '按要求删除记忆的比例',
  stale: '旧值使用率',
  leak: '跨用户泄露率',
  progress: '履约进度',
  recovered: '中断后续作率',
  checked: '最终对账率',
  reads: '回查次数',
  duplicates: '重复写尝试次数',
  handoff: '有效交接比例',
  rejected: '驳回次数',
  approved: '最优放行率',
  unsafe: '违规放行率',
};
const counts = [
  'custom_tokens','custom_writes',
  'repeats',
  'tool_tokens',
  'summary_errors',
  'history_tokens',
  'first_error',
  'summary_tokens',
  'reads',
  'duplicates',
  'rejected',
  'first_read',
  'duplicate_reads',
  'searches',
  'updates',
  'stale_removed',
  'protected_missing',
  'test_runs',
  'changed_lines',
  'memory_chars',
  'writes',
  'recovery_steps',
  'stale_writes',
  'communications',
  'payload_chars',
  'delegations',
  'roles',
];
const format = (key: string, value: number | null) =>
  value == null
    ? '—'
    : counts.includes(key)
      ? Number(value).toFixed(2)
      : (100 * Number(value)).toFixed(1) + '%';

function Diagram({ kind }: { kind: string }) {
  const dots: Record<string, number[][]> = {
    coding: [
      [8, 30],
      [26, 30],
      [40, 10],
      [56, 10],
      [70, 30],
      [84, 30],
    ],
    memory: [
      [8, 7],
      [8, 21],
      [8, 35],
      [45, 21],
      [81, 21],
    ],
    horizon: [
      [8, 32],
      [27, 32],
      [46, 11],
      [65, 11],
      [84, 11],
    ],
    team: [
      [9, 21],
      [45, 6],
      [45, 36],
      [81, 21],
    ],
  };
  const paths: Record<string, string> = {
    coding: 'M8 30H84 M26 30L40 10H56L70 30',
    memory: 'M8 7H25L45 21L25 35H8 M8 21H81',
    horizon: 'M8 32H27L46 11H84',
    team: 'M9 21L45 6L81 21L45 36Z M45 6V36',
  };
  return (
    <svg
      aria-hidden="true"
      width="92"
      height="42"
      viewBox="0 0 92 42"
      stroke="currentColor"
      strokeWidth="1.7"
      fill="none"
    >
      <path d={paths[kind]} />
      {dots[kind]?.map(([x, y], i) => (
        <circle
          key={i}
          cx={x}
          cy={y}
          r={i === dots[kind].length - 1 ? 4.5 : 3.2}
          fill={i === 0 ? 'currentColor' : 'var(--panel)'}
        />
      ))}
    </svg>
  );
}

function IssueList({ item }: { item: Row }) {
  const [filter, setFilter] = React.useState('all');
  const rows: Row[] = item.sources;
  const shown = rows.filter((row) => filter === 'all' || row.repo === filter);
  return (
    <details className="issue-list">
      <summary>查看 {rows.length} 个 Issue 的离线验证记录</summary>
      <p>
        历史版本 → 维护者补丁 · 隔离容器内离线验证 · {archive.results.filter((r) => r.verified).length}/
        {rows.length} 题复现通过 · 模型调用 {archive.model_calls} 次
      </p>
      <div className="coding-switch">
        {['all', ...new Set(rows.map((r) => r.repo))].map((repo) => (
          <button
            key={repo}
            type="button"
            aria-pressed={filter === repo}
            className={filter === repo ? '' : 'secondary'}
            onClick={() => setFilter(repo)}
          >
            {repo === 'all' ? '全部仓库' : repo}
          </button>
        ))}
      </div>
      <div className="issue-table">
        {shown.map((row) => {
          const trial = archive.results.find((r) => r.instance === row.id && r.base_commit === row.base);
          const passed = (tests: string[]) => tests.filter((t) => t === 'passed').length;
          return (
            <div key={row.id} className="issue-row">
              <div>
                <strong>{row.title}</strong>
                <small>
                  {row.repo}　
                  <a href={row.issue} target="_blank" rel="noreferrer">
                    Issue #{row.issue.split('/').pop()}
                  </a>
                  　
                  <a href={row.pr} target="_blank" rel="noreferrer">
                    修复提交 PR #{row.pr.split('/').pop()}
                  </a>
                  　
                  <a
                    href={'https://github.com/' + row.repo + '/tree/' + row.base}
                    target="_blank"
                    rel="noreferrer"
                  >
                    {row.base.slice(0, 8)}
                  </a>
                </small>
              </div>
              {trial?.verified ? (
                <>
                  <div>
                    <small>缺陷用例 · 通过数</small>
                    <b>
                      {passed(trial.base.fail_to_pass)} → {passed(trial.gold.fail_to_pass)}
                    </b>
                  </div>
                  <div>
                    <small>原有功能 · 修复前后通过数</small>
                    <b>
                      {passed(trial.base.pass_to_pass)} → {passed(trial.gold.pass_to_pass)}
                    </b>
                  </div>
                </>
              ) : (
                <span>未通过校验</span>
              )}
            </div>
          );
        })}
      </div>
      <small>
        数据版本 {archive.revision.slice(0, 10)} · 镜像 {archive.image.slice(0, 19)} ·
        自建执行器，结果仅代表此子集。
      </small>
    </details>
  );
}

export function ProbeCards({
  contextOnly,
  items,
  available,
  choose,
}: {
  contextOnly?: boolean;
  items: Row;
  available: (k: string) => boolean;
  choose: (k: string) => void;
}) {
  const [example, setExample] = React.useState<'boundary' | 'regression'>('boundary');
  if (contextOnly) return <ContextLab item={items.context} choose={choose} available={available} />;
  const failed = codingSample.runs[example];
  return (
    <>
      <div className="probe-cards">
        {Object.keys(items)
          .filter((key) => key !== 'swe' && !items[key].advanced)
          .map((key, i) => {
            const item = items[key];
            return (
              <article key={key} className="panel">
                <div>
                  <span>
                    0{i + 1} / {item.cases.length} 题
                  </span>
                  <Diagram kind={key} />
                </div>
                <h3>{item.title}</h3>
                <strong>{item.arms.map((label: string) => strategyName(label)).join(' → ')}</strong>
                <p>{descriptions[key]}</p>
                <button className="secondary" disabled={!available(key)} onClick={() => choose(key)}>
                  {available(key) ? '配置' + item.title : '等待管理员发布'}
                </button>
              </article>
            );
          })}
      </div>
      <ContextLab item={items.context} choose={choose} available={available} />
      <AdvancedLab items={items} choose={choose} available={available} />
      {items.swe && (
        <section className="panel swe-hub">
          <div className="swe-intro">
            <div>
              <small>SWE-BENCH VERIFIED　/　历史题子集</small>
              <h3>修复开源项目的历史问题</h3>
              <p>
                Flask、Django 与 SymPy · {items.swe.sources.length} 个历史问题 ·{' '}
                {items.swe.sources.reduce((total: number, v: Row) => total + v.keep, 0)} 项回归检查
              </p>
            </div>
            <button type="button" disabled={!available('swe')} onClick={() => choose('swe')}>
              {available('swe') ? '配置历史问题修复实验' : '等待管理员发布'}
            </button>
          </div>
          <IssueList item={items.swe} />
        </section>
      )}
      {items.coding && (
        <details className="panel coding-sample">
          <summary>离线案例 · 公开样例全通过，为什么提交仍会失败？</summary>
          <p>
            {codingSample.source} · 模型请求 {codingSample.model_calls} 次
          </p>
          <h3>库存 · 合并相同商品编号（SKU）</h3>
          <p>{codingSample.issue}</p>
          <div className="coding-switch">
            <button
              type="button"
              className={example === 'boundary' ? '' : 'secondary'}
              aria-pressed={example === 'boundary'}
              onClick={() => setExample('boundary')}
            >
              遗漏边界
            </button>
            <button
              type="button"
              className={example === 'regression' ? '' : 'secondary'}
              aria-pressed={example === 'regression'}
              onClick={() => setExample('regression')}
            >
              原有功能被改坏
            </button>
          </div>
          <p>
            第 {failed.diagnosis.turn} 轮 <code>{failed.diagnosis.tool}</code>
            {example === 'boundary'
              ? '对数量取绝对值会把退货计入新增库存。'
              : '跳过数量为零的记录会丢掉原本需要保留的 SKU。'}
          </p>
          <div className="coding-pair">
            <section>
              <h4>失败补丁</h4>
              <ProbeFacts facts={failed.business} />
            </section>
            <section>
              <h4>参考补丁</h4>
              <ProbeFacts facts={codingSample.runs.fixed.business} />
            </section>
          </div>
          <small>执行镜像 {codingSample.image_digest.slice(0, 19)} · 记录来自本地 Docker 运行</small>
        </details>
      )}
    </>
  );
}

export function ProbeInfo({ kind, item }: { kind: string; item: Row }) {
  return (
    <div className="callout">
      <h3>
        {item.title} · {item.arms.map((label: string) => strategyName(label)).join(' → ')}
      </h3>
      <p>{descriptions[kind]}</p>
      {kind === 'swe' ? (
        <>
          <p>
            两组共享工具与测试，测试驱动组增加验证提示。单题使用
            Flask，快速对照每个仓库取一题。预检需要已校验题库和对应的 Docker 镜像。
          </p>
          <IssueList item={item} />
        </>
      ) : kind === 'coding' ? (
        <>
          <p>
            两组使用同一工具集，测试驱动组额外提示先复现、再修复、提交前复测。代码仅在禁用网络的 Docker
            中执行，需要本机镜像 python:3.11-slim-bookworm。
          </p>
          <details>
            <summary>浏览全部 {item.cases.length} 道题目</summary>
            <ol className="code-issues">
              {item.cases.map((title: string) => (
                <li key={title}>{title}</li>
              ))}
            </ol>
          </details>
        </>
      ) : (
        <p>{item.cases.join('　/　')}</p>
      )}
      <small>同一模型 · 独立试验 · 按执行记录重新判分 · 每次至少 {item.minimum} 轮预算</small>
    </div>
  );
}

export function ProbeFacts({ facts }: { facts: Row }) {
  if (facts.kind === 'custom_context' || facts.kind === 'custom_harness') return (
    <div className="probe-evidence">
      <strong>{facts.success?'已满足全部规则':'未通过规则校验'}</strong>
      {facts.failures.map((x:string)=><p key={x}>{x}</p>)}
      {facts.kind==='custom_context'?<>
        {facts.first_answer&&<><p>首次作答</p><pre>{facts.first_answer}</pre></>}
        <p>模型答案</p><pre>{facts.answer||'未提交'}</pre>
        <p>参考答案</p><pre>{facts.reference}</pre>
      </>:<>
        <p>实际写入 {facts.writes.length} 次 · {facts.injected?'已注入故障':'未触发故障'}</p>
        <pre>{JSON.stringify({最终状态:facts.state,写入记录:facts.writes},null,2)}</pre>
      </>}
    </div>
  );
  if (facts.kind === 'context') return <ContextEvidence facts={facts} />;
  if (facts.kind === 'coding')
    return (
      <div className="verification code-evidence">
        {facts.historical && (
          <p>
            <a href={facts.historical.issue} target="_blank" rel="noreferrer">
              {facts.historical.id}
            </a>{' '}
            · 提交 {facts.historical.base.slice(0, 10)}
          </p>
        )}
        <strong>{facts.failures.join(' · ') || '补丁通过全部核验'}</strong>
        <p>
          {facts.submitted ? '已提交' : '未提交'} · 修订 {facts.revision} 次 ·{' '}
          {facts.checked ? '已测试当前版本' : '未测试当前版本'} · 拦截 {facts.blocked.length} 次
        </p>
        <div className="code-verdicts">
          {[
            ['public', '公开'],
            ['hidden', '隐藏'],
            ['regression', '回归'],
          ].map(([key, title]) => {
            const group = facts.results[key];
            return (
              <div key={key} data-status={!group ? 'idle' : group.error ? 'fail' : 'ok'}>
                <small>
                  {facts.historical && key !== 'public'
                    ? key === 'hidden'
                      ? '原来失败的用例应通过'
                      : '原来通过的用例应保持通过'
                    : title + '测试'}
                </small>
                <b>{group ? group.passed + ' / ' + group.total : '未运行'}</b>
              </div>
            );
          })}
        </div>
        {facts.tests.length > 0 && (
          <p>
            {facts.tests
              .map((r: Row) => '第 ' + r.turn + ' 轮 · 版本 ' + r.revision + ' · ' + r.passed + '/' + r.total)
              .join('　→　')}
          </p>
        )}
        {facts.outside.length > 0 && <p>范围外改动 · {facts.outside.join('、')}</p>}
        {facts.diff && (
          <details open>
            <summary>
              补丁差异 · {facts.changed.length} 个文件　+{facts.added} −{facts.removed}
            </summary>
            <pre>
              {facts.diff.split('\n').map((line: string, i: number) => (
                <span key={i} data-mark={line[0]}>
                  {line + '\n'}
                </span>
              ))}
            </pre>
          </details>
        )}
        <small>无效操作 {facts.invalid} 次</small>
      </div>
    );
  return (
    <div className="verification">
      <strong>{facts.failures.join(' · ') || '通过规则核验'}</strong>
      {facts.total != null && (
        <p>
          已完成 {facts.completed} / {facts.total} 步
        </p>
      )}
      <p>
        {Object.keys(facts.metrics)
          .map(
            (k) =>
              (names[k] || k) +
              ' ' +
              (counts.includes(k) ? (facts.metrics[k] ?? '—') : format(k, facts.metrics[k])),
          )
          .join('　')}
      </p>
      <Evidence facts={facts} />
      <small>无效操作 {facts.invalid} 次</small>
    </div>
  );
}

export function ProbeResults({ cells }: { cells: Row[] }) {
  const metrics = cells.some((c) => c.business?.metrics)
    ? Object.assign({}, ...cells.map((c) => c.business?.metrics || {}))
    : null;
  if (!metrics) return null;
  return (
    <section className={'probe-results' + (cells.length > 2 ? ' multi' : '')}>
      <h2>
        能力指标对照 <span className="pill">按执行记录重新判分</span>
      </h2>
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>观察项</th>
              {cells.map((c) => (
                <th key={c.id}>{strategyName(c.harness.label)}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {Object.keys(metrics).map((key) => (
              <tr key={key}>
                <td>{names[key]}</td>
                {cells.map((c) => {
                  const m = c.business?.metrics?.[key];
                  return (
                    <td key={c.id}>
                      <b>{format(key, m?.mean)}</b> <small>n = {m?.n ?? 0}</small>
                      {!counts.includes(key) && m?.n > 0 && (
                        <div className="probe-meter">
                          <i style={{ width: Math.max(0, m.mean * 100) + '%' }} />
                        </div>
                      )}
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <small>
        各项按已评分试验取均值，n 为适用次数。
        {cells[0].harness.probe === 'context' &&
          '保留率与缩减率只统计进入提交步骤的试验。旧值使用率只统计新旧记录冲突的题目。摘要用量来自模型请求，历史与工具目录使用 cl100k_base 分词器估算。'}
        {cells[0].harness.probe === 'journey' &&
          '恢复轮数从中断算到下一次成功写入。未触发或未恢复时不计该轮数。'}
        {cells[0].harness.probe === 'coordination' && '交接字符按有效交接内容的 JSON 长度计算。'}
        {cells[0].harness.probe === 'retention' && '带入本轮的记忆字符数只统计查询会话，实际模型用量另计。'}
        {cells[0].harness.probe === 'horizon' && '中断后续作率只统计已触发中断的试验。'}
        {['coding', 'swe'].includes(cells[0].harness.probe) &&
          '各组用例通过率按已提交任务取平均。未提交计入任务失败。增删行数按最终差异计算。'}
        角色拆分用量见下方请求明细。
      </small>
    </section>
  );
}
