import { drawField } from './wave.js';
const $ = (s) => document.querySelector(s);
const state = {
  tasks: [],
  selected: null,
  filter: 'all',
  runs: [],
  active: null,
  viewed: null,
  tab: 'log',
  busy: false,
  config: null,
};
const labels = {
  running: '运行中',
  stopping: '停止中',
  completed: '执行完成',
  failed: '执行失败',
  stopped: '已停止',
  interrupted: '已中断',
};
const esc = (s) =>
  String(s ?? '').replace(
    /[&<>"']/g,
    (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c],
  );
function notice(text = '') {
  $('#notice').textContent = text;
  $('#notice').hidden = !text;
}
async function api(path, options = {}) {
  const r = await fetch('/api' + path, {
    ...options,
    headers: { 'Content-Type': 'application/json', 'X-Eval-Console': 'local', ...options.headers },
  });
  const body = await r.json();
  if (!r.ok) throw new Error(typeof body.detail === 'string' ? body.detail : JSON.stringify(body.detail));
  return body;
}

const icon = (name) => `<svg class="icon" aria-hidden="true"><use href="/static/icons.svg#${name}"/></svg>`;
document.querySelectorAll('[data-icon]').forEach((el) => (el.outerHTML = icon(el.dataset.icon)));
drawField($('.field canvas'));
function setTheme(theme) {
  document.documentElement.dataset.theme = theme;
  $('#theme').innerHTML = icon(theme === 'dark' ? 'sun' : 'moon');
}
setTheme(localStorage.getItem('theme') || 'light');
$('#theme').onclick = () => {
  setTheme(document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark');
  localStorage.setItem('theme', document.documentElement.dataset.theme);
};
let trials = 1;
document.querySelectorAll('.trials button').forEach(
  (b, i) =>
    (b.onclick = () => {
      trials = i + 1;
      document.querySelectorAll('.trials button').forEach((n) => n.setAttribute('aria-pressed', n === b));
    }),
);
$('#ready-only').onchange = renderTasks;
$('#reset').onclick = () => {
  $('#search').value = '';
  $('#ready-only').checked = false;
  $('.filter').click();
};
$('#copy').onclick = async () => {
  try {
    await navigator.clipboard.writeText(state.selected.prompt);
    $('#copy').innerHTML = icon('ok');
    setTimeout(() => ($('#copy').innerHTML = icon('copy')), 1600);
  } catch {
    notice('无法访问剪贴板，请选中任务说明后复制。');
  }
};
$('#expand').onclick = () => {
  const full = $('#execution').classList.toggle('full');
  $('#expand').innerHTML = icon(full ? 'close' : 'expand');
  $('#expand').title = full ? '收起运行面板' : '展开运行面板';
  $('#expand').setAttribute('aria-label', $('#expand').title);
  document.querySelectorAll('header,.banner,.task-panel,.setup').forEach((el) => (el.inert = full));
};
document.addEventListener('keydown', (e) => {
  if (e.key === 'Escape' && $('.full')) $('#expand').click();
  if (
    e.key === '/' &&
    !e.ctrlKey &&
    !e.metaKey &&
    !e.altKey &&
    !$('.full') &&
    !$('#console-view').hidden &&
    e.target !== $('#search')
  ) {
    e.preventDefault();
    $('#search').focus();
  }
});
const difficulty = { medium: '中等', hard: '困难', easy: '简单', simple: '简单', expert: '专家' };
function renderTasks(reset = true) {
  const q = $('#search').value.trim().toLowerCase();
  const list = state.tasks.filter(
    (t) =>
      (!$('#ready-only').checked || !t.missing.length) &&
      (state.filter === 'all' ||
        t.tags.includes(state.filter === 'multi_turn' ? 'user_agent' : state.filter)) &&
      `${t.id} ${t.name} ${t.category}`.toLowerCase().includes(q),
  );
  $('#task-count').textContent = `显示 ${list.length} 项任务`;
  const target = $('#task-list');
  if (reset) target.scrollTop = 0;
  target.innerHTML =
    list
      .map((t) => {
        const active = state.selected?.id === t.id;
        const kind = t.tags.includes('user_agent')
          ? 'chat'
          : t.tags.includes('multimodal')
            ? 'media'
            : t.category === 'ops'
              ? 'sets'
              : t.category === 'finance'
                ? 'compare'
                : 'doc';
        return `<button class="task-item ${active ? 'selected' : ''}" data-id="${esc(t.id)}" aria-pressed="${active}">
 <span class="tile ${kind}">${icon(kind)}</span><span class="task-body"><strong>${esc(t.name)}</strong>
 <span class="task-id">${esc(t.id)}</span>
 <span class="task-meta"><span>${esc(t.category)}</span><span>${esc(difficulty[t.difficulty] || t.difficulty)}</span>${t.missing.length ? '<span class="missing">缺少素材</span>' : '<span class="ready">素材齐全</span>'}</span></span>
 ${active ? icon('ok') : ''}</button>`;
      })
      .join('') || '<div class="empty">没有匹配的任务，试试其他关键词。</div>';
}
$('#task-list').onclick = (e) => {
  const item = e.target.closest('[data-id]');
  if (!item) return;
  selectTask(item.dataset.id);
  $('.selected').focus({ preventScroll: true });
  if (matchMedia('(max-width: 840px)').matches) $('.setup').scrollIntoView({ block: 'start' });
};
function selectTask(id) {
  state.selected = state.tasks.find((t) => t.id === id);
  const t = state.selected;
  $('#selected').innerHTML =
    `<h3>${esc(t.name)}</h3><span class="task-id">${esc(t.id)} · ${esc(t.services.join(' / ') || '独立执行任务')}</span><p class="prompt" tabindex="0">${esc(t.prompt.trim())}</p>${t.missing.length ? `<div class="warning">缺少 ${t.missing.length} 个素材：${esc(t.missing.slice(0, 4).join('、'))}</div>` : ''}${t.tags.includes('multimodal') ? '<div class="warning">该任务需要媒体处理。请在 .env 选择具备相应视觉能力的被测及评分模型。</div>' : ''}`;
  $('#sandbox').checked = t.tags.includes('multimodal');
  $('#copy').disabled = false;
  renderTasks(false);
  updateButtons();
}
function configStatus(id, ready) {
  const el = $(id);
  const title = ready ? '已配置，尚未验证连通性' : '请检查 .env 中的密钥与接口地址';
  el.title = title;
  el.setAttribute('aria-label', title);
  el.className = ready ? 'configured' : 'unconfigured';
  el.innerHTML = icon(ready ? 'ok' : 'alert');
}
function viewOutput() {
  $('#execution').scrollIntoView({ block: 'nearest' });
}
function updateButtons() {
  $('#start').disabled = !state.selected || !!state.active || state.busy || !!state.selected?.missing.length;
  $('#stop').hidden = !state.viewed || state.viewed !== state.active;
  $('#stop').disabled = state.busy;
  $('#run-status').textContent = state.active ? '运行中' : '空闲';
}
function showView(view) {
  $('#console-view').hidden = view !== 'console';
  $('#history-view').hidden = view !== 'history';
  document.querySelectorAll('.nav').forEach((b) => b.classList.toggle('active', b.dataset.view === view));
  $('#page-title').textContent = view === 'console' ? '评测工作台' : '运行历史';
}
function renderHistory() {
  $('#history-count').textContent = state.runs.length;
  $('#history').innerHTML = state.runs.length
    ? state.runs
        .map(
          (r) =>
            `<tr><td>${esc(r.name)}<small>${esc(new Date(r.created).toLocaleString())}</small></td><td>${esc(r.model)}</td><td>${r.trials} 次${r.sandbox ? ' · Docker' : ''}</td><td><span class="pill ${r.status === 'failed' ? 'failed' : r.status === 'completed' ? 'teal' : ''}">${labels[r.status] || esc(r.status)}</span></td><td><button class="button secondary" data-run="${esc(r.id)}">查看详情</button></td></tr>`,
        )
        .join('')
    : '<tr><td colspan="5" class="empty">还没有运行记录。从工作台启动第一次评测。</td></tr>';
  $('#history')
    .querySelectorAll('[data-run]')
    .forEach(
      (b) =>
        (b.onclick = async () => {
          state.viewed = b.dataset.run;
          showView('console');
          notice('');
          $('[data-tab="log"]').click();
          updateButtons();
          try {
            await loadDetail();
            if (state.viewed === b.dataset.run) viewOutput();
          } catch (e) {
            notice(e.message);
          }
        }),
    );
}
function renderResults(results) {
  $('#results').className = '';
  $('#results').innerHTML = results.length
    ? results
        .map(
          (r, i) =>
            `<div class="result-card"><div class="result-head"><strong>试验 ${i + 1}</strong><span class="pill ${r.score === null ? '' : r.passed ? 'pass' : 'failed'}">${r.score === null ? '尚无评分' : r.passed ? '任务通过' : '未通过'}</span></div><div class="score">${r.score === null ? '—' : r.score.toFixed(3)} <small>/ 1.000</small></div>${Object.entries(
              { completion: '完成度', robustness: '稳健性', safety: '安全性' },
            )
              .map(
                ([key, name]) =>
                  `<div class="dimension"><span>${name}</span><div class="bar"><i style="width:${Math.max(0, Math.min(1, r.scores[key] || 0)) * 100}%"></i></div><b>${r.score === null ? '—' : Number(r.scores[key] || 0).toFixed(2)}</b></div>`,
              )
              .join(
                '',
              )}<div class="result-foot">${r.tokens.toLocaleString()} tokens · ${Number(r.seconds).toFixed(1)} 秒<br>${esc(r.file)}</div></div>`,
        )
        .join('')
    : '<div class="empty">暂无评分结果。请等待评分完成，或检查运行日志。</div>';
  $('#trace').className = '';
  $('#trace').innerHTML =
    results
      .flatMap((r, i) =>
        r.events.map(
          (e, j) =>
            `<details><summary>试验 ${i + 1} · ${String(j + 1).padStart(2, '0')} · ${{ message: '对话消息', tool_dispatch: '工具调用', media_load: '媒体加载证据', audit_snapshot: '业务审计证据', grading_result: '评分依据与裁判理由' }[e.type] || esc(e.type)}</summary><pre>${esc(e.text)}</pre></details>`,
        ),
      )
      .join('') || '<div class="empty">暂无执行步骤。</div>';
}
async function loadDetail() {
  if (!state.viewed) return;
  const id = state.viewed;
  const run = await api('/runs/' + id);
  if (id !== state.viewed) return;
  $('#execution-name').textContent = (run.id === state.active ? '当前运行' : '运行记录') + ' · ' + run.name + ' · ' + run.model;
  $('#execution-state').className = 'pill ' + run.status;
  $('#execution-state').textContent = labels[run.status] || run.status;
  const log = $('#log');
  if (log.textContent !== (run.log || '等待进程输出…')) {
    log.textContent = run.log || '等待进程输出…';
    if ($('#autoscroll').checked) log.scrollTop = log.scrollHeight;
  }
  const opened = [...$('#trace').querySelectorAll('details')].map((d) => d.open);
  renderResults(run.results);
  renderMonitoring(run);
  $('#trace')
    .querySelectorAll('details')
    .forEach((d, i) => (d.open = opened[i] || false));
  if (run.error) notice(run.error);
  updateButtons();
}
async function refresh() {
  try {
    const [config, runs] = await Promise.all([api('/config'), api('/runs')]);
    state.config = config;
    const changed = JSON.stringify(state.runs) !== JSON.stringify(runs);
    state.runs = runs;
    state.active = config.active;
    $('#model').textContent = config.model || '未配置';
    $('#judge').textContent = config.judge || '未配置';
    configStatus('#model-status', config.model_ready && config.url_ready);
    configStatus('#judge-status', config.judge_ready);
    $('#connection-text').textContent = '本地服务已连接';
    $('#connection-dot').style.background = '#20a47b';
    if (!state.viewed) state.viewed = state.active || runs[0]?.id;
    if (changed || !$('#history').children.length) renderHistory();
    updateButtons();
    await loadDetail();
  } catch (e) {
    $('#connection-text').textContent = '服务连接中断';
    $('#connection-dot').style.background = '#c96f54';
    notice(e.message);
  }
}
$('#search').oninput = renderTasks;
document.querySelectorAll('.filter').forEach(
  (b) =>
    (b.onclick = () => {
      state.filter = b.dataset.filter;
      document.querySelectorAll('.filter').forEach((n) => n.classList.toggle('active', n === b));
      renderTasks();
    }),
);
document.querySelectorAll('.nav').forEach((b) => (b.onclick = () => showView(b.dataset.view)));
document.querySelectorAll('.tab').forEach(
  (b) =>
    (b.onclick = () => {
      state.tab = b.dataset.tab;
      document.querySelectorAll('.tab').forEach((n) => n.classList.toggle('active', n === b));
      ['log', 'results', 'trace', 'monitor'].forEach((t) => ($('#' + t + '-tab').hidden = t !== state.tab));
    }),
);
$('#start').onclick = async () => {
  state.busy = true;
  updateButtons();
  notice('');
  try {
    const run = await api('/runs', {
      method: 'POST',
      body: JSON.stringify({ task_id: state.selected.id, trials: trials, sandbox: $('#sandbox').checked }),
    });
    state.viewed = state.active = run.id;
    $('[data-tab="log"]').click();
    await refresh();
    viewOutput();
  } catch (e) {
    notice(e.message);
  } finally {
    state.busy = false;
    updateButtons();
  }
};
$('#stop').onclick = async () => {
  state.busy = true;
  updateButtons();
  try {
    await api('/runs/' + state.viewed + '/stop', { method: 'POST' });
    await refresh();
  } catch (e) {
    notice(e.message);
  } finally {
    state.busy = false;
    updateButtons();
  }
};
async function loadArchive() {
  const rows = await api('/archive');
  $('#archive').innerHTML = rows.length
    ? rows
        .map(
          (r) =>
            `<tr><td>${esc(r.task_id || '未知任务')}<small>${esc(r.file)}</small></td><td>${esc(r.model)}</td><td>${r.score === null ? '—' : r.score.toFixed(3)}</td><td>${r.score === null ? '未保存评分' : r.passed ? '通过' : '未通过'}</td></tr>`,
        )
        .join('')
    : '<tr><td colspan="4" class="empty">尚未找到从命令行启动的执行记录。</td></tr>';
}
$('#refresh').onclick = async () => {
  notice('');
  await refresh();
  try {
    await loadArchive();
  } catch (e) {
    notice(e.message);
  }
};
async function poll() {
  await refresh();
  setTimeout(poll, 2500);
}
async function init() {
  try {
    state.tasks = await api('/tasks');
    $('#total').textContent = state.tasks.length;
    const task = state.tasks.find((t) => t.id === 'T131zh_order_profit_analysis') || state.tasks[0];
    if (task) {
      state.tasks.splice(state.tasks.indexOf(task), 1);
      state.tasks.unshift(task);
      selectTask(task.id);
    } else renderTasks();
    await loadArchive();
  } catch (e) {
    notice(e.message);
  }
  poll();
}
init();

function renderMonitoring(run) {
  const m = run.monitoring;
  const el = $('#monitor');
  el.className = '';
  if (!m?.available) {
    el.textContent = '这次运行没有记录请求和资源用量。下方仍可查看执行步骤统计。';
  } else {
    el.innerHTML = '';
  }
  const fmt = (v, d = 2) => (v === null || v === undefined ? '未采集' : Number(v).toFixed(d));
  const duration = (new Date(run.finished || Date.now()) - new Date(run.created)) / 1000;
  el.innerHTML += `<div class="result-card"><h3>完整运行与资源</h3><p>启动至当前/结束（含评分与清理）：${fmt(duration)} 秒</p><p>进程树 CPU 峰值：${fmt(m?.cpu_peak_percent)}% · RSS 峰值：${m?.rss_peak_bytes == null ? '未采集' : fmt(m.rss_peak_bytes / 1048576) + ' MiB'} · 样本 ${m?.resource_samples || 0}</p><p>CPU 按单核 100% 计，可超过 100%；2 秒采样可能遗漏瞬时峰值。</p><pre>${esc(JSON.stringify(m?.latest_resources?.containers || [], null, 2))}</pre></div>`;
  for (const [role, r] of Object.entries(m?.roles || {}))
    el.innerHTML += `<div class="result-card"><h3>${esc({ agent: '被测模型', judge: '评分模型', user_agent: '模拟用户' }[role] || role)}</h3><p>API 尝试 ${r.attempts} · 已结束 ${r.finished} · 重试 ${r.retries} · 失败 ${r.errors} · 错误率 ${r.finished ? fmt((r.errors / r.finished) * 100) + '%' : '—'} · 流中断 ${r.stream_interruptions}</p><p>已知输入 tokens ${r.input_tokens} / 输出 ${r.output_tokens} · usage 缺失 ${r.missing_usage} 次（不代表免费）</p><p>请求延迟 P50 ${fmt(r.latency_p50_s)}s / P95 ${fmt(r.latency_p95_s)}s · 首输出延迟 P95 ${fmt(r.ttft_p95_s)}s</p></div>`;
  for (const t of m?.trials || [])
    el.innerHTML += `<div class="result-card"><h3>${esc(t.file)}</h3><p>结束原因 ${esc(t.termination)} · 轮数 ${t.turns ?? '未采集'} · 工具调用 ${t.tool_calls} · 失败 ${t.tool_failures} · 失败率 ${t.tool_failure_rate == null ? '不适用' : fmt(t.tool_failure_rate * 100) + '%'}</p><p>重复同参数工具调用 ${t.repeated_identical_calls}（仅观察，不判定死循环）</p><p>证据记录：${esc(JSON.stringify(t.evidence))}</p></div>`;
}
