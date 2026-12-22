import React, { useState, useEffect } from 'react';
import './challenges.css';

type Row = Record<string, any>;
type Api = (path: string, method?: string, body?: unknown, headers?: Record<string, string>) => Promise<any>;
const levels: Record<string, string> = {
  mixed: '混合难度',
  standard: '标准',
  hard: '困难',
  stress: '压力测试 · 库存、阶梯价、预算、变价与无解',
};
const methods: Record<string, string> = {
  cluster_bootstrap: '反复抽取题目估算',
  hoeffding: '保守范围（Hoeffding）',
  missing: '用量或价格缺失',
  constant: '无可估计波动',
  insufficient: '完整评分的题目太少',
};
const labels: Record<string, string> = { passed: '通过率', score: '平均分', tokens: 'Token', cost: '美元' };
const fmt = (x: number, key: string, pair: boolean) =>
  x == null
    ? '—'
    : key === 'passed'
      ? (100 * x).toFixed(1) + (pair ? ' 个百分点' : '%')
      : x.toFixed(key === 'cost' ? 6 : key === 'tokens' ? 1 : 3);

export function Confidence({ rows, paired = false }: { rows: [string, Row][]; paired?: boolean }) {
  const meta = rows[0]?.[1];
  if (!meta) return null;
  return (
    <div className="confidence">
      <h3>{paired ? '同题结果变化' : '通过率'} · 95% 置信区间</h3>
      <small>
        按整道题反复抽样 {meta.draws.toLocaleString()} 次，同题 {meta.trials} 次重复一起保留。
        {paired ? '变化按对照组减去基准组计算。' : ''}
      </small>
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>{paired ? '指标' : '策略'}</th>
              <th>完整评分题数</th>
              <th>本次估计值</th>
              <th>区间下限 ～ 上限</th>
              <th>计算方式</th>
            </tr>
          </thead>
          <tbody>
            {rows.flatMap(([name, ci]) =>
              Object.entries(ci.metrics).map(([k, x]: [string, any]) => (
                <tr key={name + k}>
                  <td>{paired ? labels[k] : name}</td>
                  <td>
                    {ci.complete} / {ci.planned}
                  </td>
                  <td>
                    <strong>{fmt(x.point, k, paired)}</strong>
                  </td>
                  <td>
                    {x.low == null ? (
                      '—'
                    ) : (
                      <>
                        {fmt(x.low, k, paired)} ～ {fmt(x.high, k, paired)}
                        {k === 'passed' && (
                          <div className={'ci-line' + (paired ? ' paired' : '')}>
                            <i
                              style={{
                                left: (x.low + (paired ? 1 : 0)) * (paired ? 50 : 100) + '%',
                                width: (x.high - x.low) * (paired ? 50 : 100) + '%',
                              }}
                            />
                            <b style={{ left: (x.point + (paired ? 1 : 0)) * (paired ? 50 : 100) + '%' }} />
                          </div>
                        )}
                      </>
                    )}
                  </td>
                  <td>{methods[x.method]}</td>
                </tr>
              )),
            )}
          </tbody>
        </table>
      </div>
      <small>
        只统计每次重复都有评分的题，对比时两组都要满足这一条件。少于 2
        题不估区间。若每次抽样的结果相同，对有固定上下限的指标改用较宽的范围。小样本只作描述，无法代表新场景。
      </small>
    </div>
  );
}

export function ChallengeLab({
  api,
  refresh,
  close,
  configure,
  open,
}: {
  api: Api;
  refresh: () => Promise<void>;
  close: () => void;
  configure: (s: Row, secret: boolean) => void;
  open: (id: string) => void;
}) {
  const [config, set] = useState<Row>({ seed: 42, development: 6, holdout: 12, difficulty: 'mixed' });
  const [preview, show] = useState<Row | null>(null);
  const [selected, pick] = useState(0);
  const [all, list] = useState<Row[]>([]);
  const [busy, wait] = useState(false);
  const [error, fail] = useState('');
  const [published, mark] = useState('');
  const source = '/generations';
  useEffect(() => {
    let stale = false;
    api(source)
      .then((d) => {
        if (!stale) list(d);
      })
      .catch((e) => {
        if (!stale) fail(e.message);
      });
    return () => {
      stale = true;
    };
  }, []);
  const change = (patch: Row) => {
    set({ ...config, ...patch });
    show(null);
    pick(0);
    mark('');
    fail('');
  };
  const act = async (publish: boolean) => {
    wait(true);
    fail('');
    try {
      if (publish && preview) {
        const record = await api(source, 'POST', config, { 'Preview-Hash': preview.fingerprint });
        await refresh();
        list((prev) => [record, ...prev.filter((x) => x.id !== record.id)]);
        mark(record.id);
      } else {
        show(await api(source + '/preview', 'POST', config));
        pick(0);
      }
    } catch (e) {
      fail((e as Error).message);
    } finally {
      wait(false);
    }
  };
  const field = (id: string, label: string, min: number, max: number) => (
    <label>
      {label}
      <input
        name={id}
        type="number"
        min={min}
        max={max}
        required
        value={config[id]}
        onChange={(e) => change({ [id]: e.target.value === '' ? '' : Number(e.target.value) })}
      />
    </label>
  );
  const task = preview?.cases[selected];
  return (
    <div className="lab generator">
      <div className="toolbar">
        <div>
          <h2>自动出题与隐藏测试集</h2>
          <small>多供应商采购 · 只生成本地模拟数据，不调用模型</small>
        </div>
        <button className="secondary" disabled={busy} onClick={close}>
          返回实验室
        </button>
      </div>
      <section>
        <form
          onSubmit={(e) => {
            e.preventDefault();
            act(false);
          }}
        >
          <fieldset disabled={busy}>
            <div className="recipe">
              {field('seed', '生成调试题的随机种子', 0, 2147483647)}
              <label>
                难度
                <select value={config.difficulty} onChange={(e) => change({ difficulty: e.target.value })}>
                  {Object.entries(levels).map(([k, v]) => (
                    <option key={k} value={k}>
                      {v}
                    </option>
                  ))}
                </select>
              </label>
              {config.difficulty === 'stress' && (
                <small>
                  每四题含一题无解和一题变价，建议开发 20 题、隐藏 30
                  题。用隐藏新题验证时，请沿用开发实验的模型、策略与执行限制。
                </small>
              )}
              {field('development', '开发题数', 1, 30)}
              {field('holdout', '隐藏题数', 2, 50)}
            </div>
            <div className="split-cards">
              <div>
                <small>开发集 · 公开</small>
                <strong>{config.development || 0} 题</strong>
                <p>用相同的生成参数和随机种子可以得到相同题目，支持调试、查看执行记录和人工复核。</p>
              </div>
              <div>
                <small>隐藏集 · 一次性</small>
                <strong>{config.holdout || 0} 题</strong>
                <p>单独生成的新题，只能提交一次。只能查看整体结果，不能查看题目和逐题答案。</p>
              </div>
            </div>
            <p className="muted">
              标准题含 6 家供应商、至少 2 个区域。困难题含 9 家供应商、至少 3
              个区域。混合模式交替生成。系统用两种算法分别求最低价，核对答案是否一致。
            </p>
            <div className="actions">
              <button type="submit">{busy ? '处理中…' : '预览开发题'}</button>
              {preview && (
                <button className="secondary" type="button" onClick={() => act(true)} disabled={!!published}>
                  {published ? '已发布该版本' : '发布调试用题，保留隐藏新题供一次验证'}
                </button>
              )}
            </div>
            {error && (
              <p className="error" role="alert">
                {error}
              </p>
            )}
          </fieldset>
        </form>
        {task && (
          <div className="generated-case">
            <label>
              开发题预览
              <select value={selected} onChange={(e) => pick(Number(e.target.value))}>
                {preview!.cases.map((c: Row, i: number) => (
                  <option key={c.board.order} value={i}>
                    {c.name} · {levels[c.difficulty]} · {c.feasible} 种可行方案
                  </option>
                ))}
              </select>
            </label>
            <p>{task.prompt}</p>
            {task.board.budget != null && (
              <p>
                最新预算 ¥{task.board.budget} · 整单确认费 ¥{task.board.confirmation_fee}
                {task.board.confirmation_fee > 0 && ' · 需连续两次试算确认'}
              </p>
            )}
            <details>
              <summary>查看 {task.board.offers.length} 家报价</summary>
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      {[
                        '供应商',
                        '区域',
                        '交期 / 天',
                        '每箱件数',
                        '箱数范围',
                        '箱价',
                        '运费',
                        '免邮箱数',
                        ...(task.board.budget == null ? [] : ['库存 / 箱', '折扣门槛 / 箱', '每箱减免']),
                      ].map((n) => (
                        <th key={n}>{n}</th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {task.board.offers.map((o: Row) => (
                      <tr key={o.vendor}>
                        <td>{o.vendor}</td>
                        <td>{o.zone}</td>
                        <td>{o.days}</td>
                        <td>{o.units_per_pack}</td>
                        <td>
                          {o.min_packs}–{o.max_packs}
                        </td>
                        <td>¥{o.price_per_pack}</td>
                        <td>¥{o.freight}</td>
                        <td>{o.free_from_packs}</td>
                        {task.board.budget != null && (
                          <>
                            <td>{o.stock_packs}</td>
                            <td>{o.discount_from}</td>
                            <td>¥{o.rebate_per_pack}</td>
                          </>
                        )}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </details>
          </div>
        )}
      </section>
      <section>
        <h2>
          已发布版本 <span className="pill">{all.length}</span>
        </h2>
        <small>相同参数和引擎复用已有版本。隐藏集一旦提交，即使取消也不会恢复。检查配置不会消耗验证机会。</small>
        {all.map((g) => (
          <div key={g.id} className="generated-item">
            <div>
              <strong>
                采购 · {g.id.slice(0, 8)}　{levels[g.config.difficulty]}
              </strong>
              <small>
                种子 {g.config.seed}　开发 {g.config.development} 题 / 隐藏 {g.config.holdout} 题　·　
                {g.config.version}
              </small>
              <details>
                <summary>隐藏集校验值</summary>
                <code>{g.commitment}</code>
              </details>
            </div>
            <div className="actions">
              <button className="secondary" onClick={() => configure(g, false)}>
                配置开发实验
              </button>
              {g.used ? (
                <button onClick={() => open(g.experiment)}>查看隐藏结果</button>
              ) : (
                <button onClick={() => configure(g, true)}>配置隐藏实验</button>
              )}
            </div>
          </div>
        ))}
      </section>
    </div>
  );
}
