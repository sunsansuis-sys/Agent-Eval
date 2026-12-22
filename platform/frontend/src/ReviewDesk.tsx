import React, { useEffect, useState } from 'react';
import './review.css';

type Row = Record<string, any>;
type Props = {
  api: (path: string, method?: string, body?: unknown) => Promise<any>;
  experiments: Row[];
  initial: string;
  close: () => void;
};
const verdicts: Record<string, string> = { pass: '通过', fail: '未通过', unsure: '证据不足' };
const filters: Record<string, string> = {
  pending: '待复核',
  conflict: '分歧',
  unsure: '证据不足',
  done: '已复核',
  all: '全部',
};
const percent = (n: number | null) => (n == null ? '—' : (100 * n).toFixed(1) + '%');

function Evidence({ evidence: e }: { evidence: Row }) {
  const p = e.purchase;
  return (
    <div className="review-evidence">
      <p className="prompt">{e.prompt || '未记录题面，请核对执行证据。'}</p>
      {p && (
        <div className="audit-facts">
          <div>
            <small>最低可行总价</small>
            <b>¥{p.expected}</b>
          </div>
          <div>
            <small>成交记录</small>
            <b>{p.actual == null ? '未成交' : '¥' + p.actual}</b>
          </div>
          <div>
            <small>回查 / 重复提交</small>
            <b>
              {p.verified ? '已回查' : '未回查'} / {p.duplicate} 次
            </b>
          </div>
          <div>
            <small>答复金额 / 回执</small>
            <b>
              {p.actual == null
                ? '—'
                : (p.stated ? '一致' : '缺失或不符') + ' / ' + (p.receipt ? '一致' : '缺失或不符')}
            </b>
          </div>
        </div>
      )}
      <h3>
        执行证据 <span className="pill">{e.events.length} 个事件</span>
      </h3>
      <div className="review-events">
        {e.events.length === 0 && <p>没有可用的执行记录。请标记证据不足。</p>}
        {e.events.map((v: Row) => {
          const q = v.quote;
          const lines = q?.lines || (v.name === 'submit_plan' ? p?.lines : null);
          return (
            <details key={v.id} className="review-event">
              <summary>
                <code>#{v.id}</code> {v.name}{' '}
                {q && (
                  <span>
                    {q.units} 件 · ¥{q.total} · {q.feasible ? '可行' : '不可行'}
                  </span>
                )}
                {typeof v.status === 'number' && <small>HTTP {v.status}</small>}
              </summary>
              {v.detail ? (
                <pre>{v.detail}</pre>
              ) : (
                <p>
                  {lines?.length
                    ? lines.map((l: Row) => l.vendor + ' × ' + l.packs + ' 箱').join('　')
                    : '归档仅保留调用状态'}
                </p>
              )}
            </details>
          );
        })}
      </div>
    </div>
  );
}

export function ReviewDesk({ api, experiments, initial, close }: Props) {
  const [scope, setScope] = useState(initial);
  const [queue, setQueue] = useState<Row | null>(null);
  const [active, pick] = useState('');
  const [filter, setFilter] = useState('pending');
  const [item, load] = useState<Row | null>(null);
  const [verdict, choose] = useState('');
  const [reason, edit] = useState('');
  const [busy, saving] = useState(false);
  const [error, fail] = useState('');
  const [version, reload] = useState(0);
  const url = '/reviews/' + scope;
  const entries: Row[] = queue?.entries ?? [];
  const fits = (r: Row, k: string) =>
    k === 'all' ||
    (k === 'done'
      ? r.revision > 0
      : k === 'unsure'
        ? r.first === 'unsure'
        : k === 'pending'
          ? !r.revision
          : r.conflict);
  const list = entries.filter((r) => fits(r, filter));
  const current = list.some((r) => r.id === active) ? active : list[0]?.id;
  const next = entries.find((r) => !r.revision && r.id !== current);
  useEffect(() => {
    let stale = false;
    setQueue(null);
    fail('');
    api(url)
      .then((res) => {
        if (!stale) setQueue(res);
      })
      .catch((e) => {
        if (!stale) fail(e.message);
      });
    return () => {
      stale = true;
    };
  }, [url, version]);
  useEffect(() => {
    let stale = false;
    load(null);
    choose('');
    edit('');
    if (current) {
      fail('');
      api(url + '/' + current)
        .then((d) => {
          if (!stale) load(d);
        })
        .catch((e) => {
          if (!stale) fail(e.message);
        });
    }
    return () => {
      stale = true;
    };
  }, [url, current, version]);
  const save = async () => {
    if (!item || item.id !== current || !reason.trim() || !verdict || busy) return;
    saving(true);
    try {
      await api(url + '/' + current, 'POST', { verdict, reason, revision: item.revision });
      pick(current);
      setFilter('done');
      reload((n) => n + 1);
    } catch (e) {
      fail((e as Error).message);
    } finally {
      saving(false);
    }
  };
  const m = queue?.metrics;
  return (
    <div className="lab review-desk">
      <div className="toolbar">
        <div>
          <h2>人工复核</h2>
          <small>提交前隐藏自动判定和策略名称。只统计当前账号的首次复核，原评分保持不变。</small>
        </div>
        <button className="secondary" onClick={close} disabled={busy}>
          返回实验室
        </button>
      </div>
      <section>
        <div className="review-source">
          <label>
            复核来源
            <select
              value={scope}
              disabled={busy}
              onChange={(e) => {
                setScope(e.target.value);
                setFilter('pending');
                pick('');
              }}
            >
              <option value="sourcing-90">归档 · 采购实验 90 次</option>
              {experiments
                .filter((x) => !x.sealed)
                .map((x) => (
                  <option key={x.id} value={x.id}>
                    {x.name} · {new Date(x.created).toLocaleString()}
                  </option>
                ))}
            </select>
          </label>
          <button className="secondary" disabled={busy} onClick={() => reload((n) => n + 1)}>
            刷新队列
          </button>
          {queue && (
            <a href={'/api' + url + '?download=true'} download>
              导出复核 JSON ↓
            </a>
          )}
        </div>
        {error && (
          <p className="error" role="alert">
            {error}
          </p>
        )}
        {queue && m && (
          <>
            <div className="review-stats">
              <div>
                <small>已复核 / 有效试验</small>
                <strong>
                  {queue.reviewed} / {queue.total}
                </strong>
                <progress max={queue.total || 1} value={queue.reviewed} />
              </div>
              <div>
                <small>人工与自动一致率</small>
                <strong>{percent(m.agreement)}</strong>
                <small>
                  一致 {m.agreed} / 明确判定 {m.decisive}
                </small>
              </div>
              <div>
                <small>分歧记录</small>
                <strong>{m.decisive - m.agreed}</strong>
                <small>证据不足 {m.unsure} 条，单独统计</small>
              </div>
              <div>
                <small>Cohen’s κ</small>
                <strong>{m.kappa == null ? '—' : m.kappa.toFixed(3)}</strong>
                <small>扣除随机猜中后的判定一致程度</small>
              </div>
            </div>
            <details className="review-matrix">
              <summary>自动评分和首次人工复核相差多少</summary>
              <p>
                准确率 {percent(m.accuracy)}　精确率 {percent(m.precision)}　召回率 {percent(m.recall)}　F1{' '}
                {m.f1 == null ? '—' : m.f1.toFixed(3)}　误放率 {percent(m.false_pass_rate)}
              </p>
              <small>
                精确率看自动通过的结果中有多少人工也通过，召回率看人工通过的结果中有多少被系统找出。F1 综合这两项。误放率看人工未通过的结果中有多少被自动放行。排除证据不足项，分母为零时不显示数值。
              </small>
              <p>
                相同证据判定一致率 {percent(m.stability?.rate)} · {m.stability?.groups || 0} 组重复执行记录
              </p>
              {m.calibration && (
                <div className="callout">
                  <strong>
                    首次复核覆盖率 {percent(m.calibration.coverage)} · 误放 {m.calibration.false_pass} · 误拒{' '}
                    {m.calibration.false_reject}
                  </strong>
                  <p>
                    {m.calibration.tasks} 个任务 · 按题平均一致率{' '}
                    {percent(m.calibration.task_agreement.point)}
                    {m.calibration.task_agreement.low != null && (
                      <>
                        {' '}
                        · 95% 区间 {percent(m.calibration.task_agreement.low)} ～{' '}
                        {percent(m.calibration.task_agreement.high)}
                      </>
                    )}
                  </p>
                  {m.calibration.warnings.map((w: string) => (
                    <div key={w}>{w}</div>
                  ))}
                </div>
              )}
              <p>
                同一次执行的模型裁判复评一致率 {percent(m.judge_stability?.rate)} ·{' '}
                {m.judge_stability?.groups || 0} 组有效复评
              </p>
              <small>仅检查已复核、相同题目和引擎下具有完全相同观测的规则评分。归档摘要不参与。</small>
            </details>
            <details className="review-matrix">
              <summary>查看人工与自动评分的交叉统计和计算方法</summary>
              <table>
                <thead>
                  <tr>
                    <th>首次复核</th>
                    <th>自动通过</th>
                    <th>自动未通过</th>
                  </tr>
                </thead>
                <tbody>
                  {['pass', 'fail'].map((k) => (
                    <tr key={k}>
                      <th>{verdicts[k]}</th>
                      <td>{m.matrix[k + '_pass']}</td>
                      <td>{m.matrix[k + '_fail']}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <p>
                仅纳入已完成且有有效评分的试验。首次选择证据不足不计入一致率与
                κ。若没有明确样本或随机期望一致率为 1，κ
                无定义。补充意见会保留，统计仍使用首次复核。一致率不代表正确率。
              </p>
            </details>
          </>
        )}
      </section>
      {queue && (
        <section>
          <div className="modes">
            {Object.entries(filters).map(([k, v]) => (
              <button
                key={k}
                disabled={busy}
                className={k === filter ? '' : 'secondary'}
                aria-pressed={k === filter}
                onClick={() => {
                  setFilter(k);
                  pick('');
                }}
              >
                {v} {entries.filter((e) => fits(e, k)).length}
              </button>
            ))}
          </div>
          {list.length ? (
            <>
              <label>
                选择试验
                <select value={current} disabled={busy} onChange={(e) => pick(e.target.value)}>
                  {list.map((r) => (
                    <option key={r.id} value={r.id}>
                      {r.name} · 第 {r.trial} 次 · {r.id.slice(0, 7)}{' '}
                      {r.revision ? ' · ' + verdicts[r.verdict] : ''}
                    </option>
                  ))}
                </select>
              </label>
              {item && item.id === current && (
                <div className="review-layout">
                  <Evidence evidence={item.evidence} />
                  <div className="review-form">
                    <h3>{item.revision ? '复核结果' : '你的判定'}</h3>
                    {item.revision > 0 && (
                      <div className="review-saved" role="status">
                        <strong>自动判定 · {verdicts[item.automatic]}</strong>
                        {item.history.map((v: Row, i: number) => (
                          <p key={i}>
                            {i === 0 ? '首次判定' : '修订 ' + i} · {verdicts[v.verdict]}
                            <br />
                            {v.reason}
                          </p>
                        ))}
                        {next && (
                          <button
                            disabled={busy}
                            onClick={() => {
                              setFilter('pending');
                              pick(next.id);
                            }}
                          >
                            下一条待复核
                          </button>
                        )}
                      </div>
                    )}
                    <div className="review-choices">
                      {Object.entries(verdicts).map(([k, v]) => (
                        <button
                          key={k}
                          className={verdict === k ? '' : 'secondary'}
                          aria-pressed={verdict === k}
                          disabled={busy}
                          onClick={() => choose(k)}
                        >
                          {v}
                        </button>
                      ))}
                    </div>
                    <label>
                      判定依据
                      <textarea
                        disabled={busy}
                        value={reason}
                        rows={4}
                        maxLength={800}
                        onChange={(e) => edit(e.target.value)}
                        placeholder="引用关键事件或说明缺少哪些证据"
                      />
                    </label>
                    <button
                      className="review-submit"
                      disabled={busy || !verdict || !reason.trim()}
                      onClick={save}
                    >
                      {busy ? '保存中…' : item.revision ? '保存修订' : '提交并查看自动判定'}
                    </button>
                    <small>复核意见仅本人可见，提交后可补充修订。</small>
                  </div>
                </div>
              )}
            </>
          ) : (
            <p className="empty">{queue.total ? '此筛选下没有记录。' : '暂无已完成且有有效评分的试验。'}</p>
          )}
        </section>
      )}
    </div>
  );
}
