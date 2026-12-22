import {useEffect, useRef, useState} from 'react';
import {Icon} from './Visuals';
import './campaign.css';

type Row = Record<string, any>;
type Read = (path: string) => Promise<any>;
const pct = (n: number | null) => n == null ? '—' : (n*100).toFixed(1)+'%';
const names: Record<string,string> = {
  queued:'排队中', executing:'执行中', running:'运行中', waiting_grading:'待评分', grading:'评分中',
  execution_error:'执行错误', grading_error:'评分错误', paused:'已暂停', cancelled:'已取消', completed:'已完成',
};
export const sourceName = (id: string) => id === 'n10' ? '双模型复验' : '上下文 84 题';

export function useCampaigns(api: Read, enabled: boolean) {
  const [items, setItems] = useState<Row[]>([]);
  const [warning, warn] = useState('');
  useEffect(() => {
    if (!enabled) { setItems([]); warn(''); return; }
    let closed = false, timer: number;
    async function read() {
      try {
        const data = await api('/campaign-records');
        if (closed) return;
        setItems(data.experiments);
        warn(data.unavailable.length ? '部分本地实验暂时无法读取，稍后自动刷新。' : '');
      } catch {
        if (!closed) warn('本地实验记录暂时无法刷新。');
      }
      if (!closed) timer = window.setTimeout(read, 15000);
    }
    read();
    return () => { closed = true; clearTimeout(timer); };
  }, [enabled, api]);
  return {items: enabled ? items : [], warning};
}

export function CampaignList({items, open}: {items: Row[]; open: (id: string) => void}) {
  if (!items.length) return null;
  const current = items.filter(e => e.campaign === 'n11').flatMap(e => e.cells as Row[]);
  const count = current.reduce((n,c) => n + c.valid, 0);
  return <section className="campaign-list">
    <h2>本地实测 <span className="pill">{items.length}</span></h2>
    {current.length > 0 && <div className="campaign-progress">
      <strong>84 题双模型评测</strong>
      <span>{count.toLocaleString()} / 2,016 已评分</span>
      <progress max={2016} value={count} aria-label="三阶段总评分进度"/>
    </div>}
    {items.map(item => {
      const cells: Row[] = item.cells;
      const valid = cells.reduce((a,c) => a+c.valid,0);
      const total = cells.reduce((a,c) => a+c.total,0);
      return <details key={item.id} className="panel campaign-group">
        <summary>
          <span><strong>{item.name}</strong><small>{sourceName(item.campaign)} · {new Date(item.created).toLocaleDateString()} · {cells.length} 个批次</small></span>
          <span>{cells.some(c => c.status==='paused') && '已暂停 · '}{valid} / {total} 已评分</span>
          <Icon name="more"/>
        </summary>
        <div className="table-wrap"><table>
          <thead><tr><th>模型</th><th>执行策略</th><th>状态</th><th>通过 / 已评分</th><th>通过率</th><th>结果</th></tr></thead>
          <tbody>{cells.map(c => <tr key={c.id}>
            <td>{c.snapshot.model_name}</td><td>{c.policy.replace(/^Native · /,'')}</td>
            <td>{names[c.status]}</td><td>{c.passed} / {c.valid}</td><td>{pct(c.pass_rate)}</td>
            <td><button className="link" onClick={() => open(c.id)}>逐题查看</button></td>
          </tr>)}</tbody>
        </table></div>
      </details>;
    })}
  </section>;
}

export function CampaignDetail({id, api, close}: {id: string; api: Read; close: () => void}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [cell, setCell] = useState<Row | null>(null);
  const [error, warn] = useState('');
  useEffect(() => {
    const node = dialog.current!;
    node.showModal();
    let closed = false, timer: number;
    async function load() {
      try {
        const data = await api('/campaign-records/'+id);
        if (closed) return;
        setCell(data);
        warn('');
        if (data.status !== 'completed') timer = window.setTimeout(load, 10000);
      } catch (e) { if (!closed) warn((e as Error).message); }
    }
    load();
    return () => { closed = true; clearTimeout(timer); node.close(); };
  }, [api,id]);
  return <dialog className="terms-dialog campaign-detail" ref={dialog} onClose={close} aria-labelledby="campaign-name">
    <div className="terms-top">
      <div className="toolbar">
        <h2 id="campaign-name">{cell?.name || '批次详情'}</h2>
        <button className="tool" aria-label="关闭批次详情" onClick={() => dialog.current?.close()}><Icon name="close"/></button>
      </div>
      {error && <p role="alert">{error}</p>}
      {cell ? <>
        <p>{cell.snapshot.model_name} · {sourceName(cell.campaign)} · 只读</p>
        <strong>{names[cell.status]}　已评分 {cell.valid} / {cell.total}　通过 {cell.passed}　通过率 {pct(cell.pass_rate)}</strong>
      </> : !error && '正在读取逐题结果…'}
    </div>
    {cell && <div className="table-wrap"><table>
      <thead><tr><th>任务</th><th>结果</th><th>得分</th></tr></thead>
      <tbody>{cell.tasks.map((task:Row) => <tr key={task.key}>
        <td>{task.name}<small>{task.failures.join('、')}</small></td>
        <td>{task.passed == null ? (cell.status==='paused' && task.status==='queued' ? '已暂停' : names[task.status])
          : <span className={'badge '+(task.passed ? 'completed':'error')}>{task.passed ? '通过':'未通过'}</span>}</td>
        <td>{task.score == null ? '—' : task.score.toFixed(2)}</td>
      </tr>)}</tbody>
    </table></div>}
  </dialog>;
}
