'use strict';

const $ = q => document.querySelector(q);
const $$ = q => [...document.querySelectorAll(q)];
const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({
  '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
}[c]));
const desktopMode = location.pathname === '/desktop' && !!window.chrome?.webview;
const modal = $('#modal');
const labels = {done: '成功', failed: '失败', timeout: '超时', cancelled: '已停止'};
const typeName = t => t === 'windows' ? 'Windows' : 'Android ADB';
const names = {windows: 'Windows 窗口检查', adb: 'Android 设备检查'};

let state = {
  targets: [], game_inputs: [], input_modes: ['front', 'postmessage'],
  tasks: [], board: {day: '', games: [], week: []}, active: null, running: [],
  records: [], counts: {total: 0, done: 0, failed: 0, seconds: 0},
  preview: null, logs: [], error: '',
};
let online = false;
let closing = false;
let timer = 0;
let pollVersion = 0;
let taskFilter = 'all';
let lastLines = '';
let cleared = {key: '', length: 0};
let lastBusy = null;

function nativeSend(message) {
  if (desktopMode) window.chrome.webview.postMessage(JSON.stringify(message));
}

const dockUpdateSteps = {
  idle:       {label: '检查更新', action: 'check', hint: '手动检查 GameDock 正式版'},
  checking:   {label: '检查中…'},
  current:    {label: '重新检查', action: 'check', hint: '框架文件与发布版一致'},
  available:  {label: '一键更新', action: 'prepare', hint: '有可用的框架更新'},
  preparing:  {label: '准备中…'},
  ready:      {label: '重启切换', action: 'restart', hint: '新版已就绪，请先备份共用数据'},
  restarting: {label: '切换中…'},
  error:      {label: '重新检查', action: 'check', hint: '更新失败，请重试'},
};
let dockUpdateAction = null;

function syncDockUpdateButton() {
  const button = $('#dock-update button');
  const busy = !!state.active || state.queue != null;
  button.disabled = !dockUpdateAction || !online || busy || closing;
  button.title = busy ? '请等待当前任务结束' : '';
}

function renderDockUpdate(message) {
  const box = $('#dock-update');
  const step = Object.hasOwn(dockUpdateSteps, message.state) && dockUpdateSteps[message.state];
  box.hidden = !desktopMode || !step;
  dockUpdateAction = step?.action;
  syncDockUpdateButton();
  if (box.hidden) return;
  box.dataset.state = message.state;
  const text = message.text || step.hint || '';
  $('#dock-update-tag').textContent = message.tag && !text.includes(message.tag) ? message.tag : '';
  $('#dock-update-text').textContent = text;
  $('#dock-update-path').textContent = message.path || '';
  const button = $('#dock-update button');
  button.textContent = step.label;
  button.className = ['available', 'ready'].includes(message.state) ? 'primary' : 'quiet';
}

function notify(text) {
  clearTimeout(timer);
  const toast = $('#toast');
  toast.textContent = text;
  toast.hidden = false;
  timer = setTimeout(() => { toast.hidden = true; }, 3000);
}

function error(message) {
  const slot = modal.open && $('#error');
  if (slot) {
    slot.textContent = message;
    slot.hidden = false;
  } else {
    notify(message);
  }
}

function setHTML(node, html) {
  if (node && node._content !== html) {
    node.innerHTML = html;
    node._content = html;
  }
}

async function api(action, data = {}) {
  const res = await fetch('/api', {
    method: 'POST',
    headers: {'Content-Type': 'application/json', 'X-GameDock': '1'},
    body: JSON.stringify({...data, action}),
    signal: AbortSignal.timeout(action === 'kill' ? 60000 : 18000),
  });
  if (res.ok && action === 'image') return URL.createObjectURL(await res.blob());
  const body = await res.json();
  if (!res.ok) throw new Error(body.error || '请求失败');
  return body;
}

function duration(n) {
  return [Math.floor(n / 3600), Math.floor(n / 60) % 60, n % 60]
    .map(i => String(i).padStart(2, '0')).join(':');
}

function taskName(record) {
  const title = record.title || (record.task === 'check' ? '设备检查' : record.task);
  return title + (record.preflight ? ' · 预检' : record.update_only ? ' · 仅更新' : '');
}

function navigate() {
  const pages = ['library', 'console', 'history', 'devices'];
  const page = pages.includes(location.hash.slice(1)) ? location.hash.slice(1) : 'library';
  for (const a of $$('nav a')) {
    const on = a.dataset.page === page;
    a.classList.toggle('active', on);
    $('#' + a.dataset.page).hidden = !on;
  }
  if (modal.open) modal.close();
  window.scrollTo(0, 0);
}

function empty(title, body, action = '') {
  return `<div class="empty"><h3>${esc(title)}</h3><p>${esc(body)}</p>${action}</div>`;
}

function actions(label, danger = false) {
  return `<div class="actions"><button type="button" class="quiet" data-action="close">取消</button>
    <button type="submit" class="${danger ? 'danger' : 'primary'}">${esc(label)}</button></div>`;
}

function dialog(title, body, submit, cls = '') {
  modal.className = cls;
  modal.innerHTML = `<div class="panel-head"><h2 id="dialog-title">${esc(title)}</h2>
    <button type="button" class="icon" data-action="close" aria-label="关闭">×</button></div>
    <form class="body" id="dialog-form">${body}<div id="error" role="alert" hidden></div>
    ${submit ? actions(typeof submit.label === 'string' ? submit.label : '确认', !!submit.danger) : ''}</form>`;
  const form = $('#dialog-form');
  const button = form.querySelector('button[type=submit]');
  if (button) button.textContent = submit.label || '确认';
  form.onsubmit = async event => {
    event.preventDefault();
    if (!submit) return;
    if (button) button.disabled = true;
    try {
      await submit.run(form);
      modal.close();
    } catch (err) {
      error(err.message);
      if (button) button.disabled = false;
    }
  };
  if (!submit) {
    const footer = document.createElement('div');
    footer.className = 'actions';
    footer.innerHTML = '<button type="button" class="quiet" data-action="close">关闭</button>';
    form.appendChild(footer);
  }
  if (!modal.open) modal.showModal();
}

function confirmDialog(title, text, label, run, danger = false) {
  dialog(title, `<p>${text}</p>`, {label, run, danger});
}

function phase(job) {
  if (job.stopping) return '停止中';
  if (job.cleaning) return '清理中';
  if (job.preflight) return '预检中';
  if (job.update_only) return '更新中';
  if (String(job.task || '').startsWith('launch-')) return '启动中';
  return '运行中';
}

function renderStatus() {
  if (desktopMode) syncDockUpdateButton();
  $('#service').className = 'service ' + (online ? 'online' : 'offline');
  $('#service span').textContent = online ? '服务在线' : '连接中断';
  const active = state.active;
  $('#status').className = 'pill' + (active ? ' busy' : '');
  $('#status').textContent = active ? phase(active) : '待机中';
  const box = $('#active');
  if (!active) {
    box.hidden = true;
    setHTML(box, '');
    return;
  }
  box.hidden = false;
  setHTML(box, `<div class="bar"><div><strong>${esc(active.title || active.task)}</strong>
    <span class="tiny">${esc(active.target || '')} · ${esc(phase(active))}</span></div>
    <button class="danger" data-action="stop" data-id="${esc(active.id || '')}"
      ${!active.id || active.stopping ? 'disabled' : ''}>停止</button></div>`);
}

function taskRow(task, index) {
  const desc = [task.description, task.target, task.profile_id ? 'Profile 任务' : '']
    .filter(Boolean).join(' · ');
  const buttons = [];
  if (task.profile_id && task.options?.length) {
    buttons.push(`<button class="quiet" data-action="profile-launch" data-id="${esc(task.profile_id)}" data-script="${esc(task.script_id || '')}" ${state.active ? 'disabled' : ''}>启动选项</button>`);
  }
  if (task.assistant) {
    buttons.push(`<button class="quiet" data-action="preflight" data-index="${index}" ${state.active ? 'disabled' : ''}>预检</button>`);
  }
  if (task.can_update) {
    buttons.push(`<button class="quiet" data-action="update" data-index="${index}" ${state.active ? 'disabled' : ''}>仅更新</button>`);
  }
  if (task.profile_id) {
    buttons.push(`<button class="quiet" data-action="kill-processes" data-id="${esc(task.profile_id)}" ${state.active ? 'disabled' : ''}>清理进程</button>`);
  }
  buttons.push(`<button class="primary" data-action="run-task" data-index="${index}" ${state.active || !online ? 'disabled' : ''}>运行</button>`);
  return `<div class="task"><span class="emblem">${task.profile_id ? 'P' : 'T'}</span>
    <div class="task-copy"><h3 title="${esc(task.title || task.name)}">${esc(task.title || task.name)}</h3>
    <div class="meta" title="${esc(desc)}">${esc(desc)}</div></div>
    <div class="actions">${buttons.join('')}</div></div>`;
}

function checkRow(target) {
  const config = target.config || {};
  const kind = config.type === 'adb' ? 'Android ADB' : 'Windows 窗口';
  const detail = config.type === 'adb' ? (config.serial || '') : (config.title || '');
  return `<div class="task"><span class="emblem ${config.type === 'adb' ? 'adb' : 'windows'}">${config.type === 'adb' ? 'A' : 'W'}</span>
    <div class="task-copy"><h3 title="${esc('检查 · ' + target.name)}">${esc('检查 · ' + target.name)}</h3>
    <div class="meta">${esc(kind + ' · ' + detail)}</div></div>
    <div class="actions"><button class="primary" data-action="check-target" data-name="${esc(target.name)}" ${state.active || !online ? 'disabled' : ''}>检查画面</button></div></div>`;
}

function renderTasks() {
  const tasks = state.tasks.map((task, index) => ({task, index}));
  let rows = [];
  if (taskFilter === 'all' || taskFilter === 'game') rows = tasks.map(item => taskRow(item.task, item.index));
  if (taskFilter === 'all' || taskFilter === 'check') rows = rows.concat(state.targets.map(checkRow));
  const box = $('#tasks');
  if (!rows.length) {
    setHTML(box, empty('暂无任务', taskFilter === 'check' ? '请先在设备页添加目标。' : '导入 profiles.json 后，其中的脚本任务会显示在这里。'));
  } else {
    setHTML(box, rows.join(''));
  }
  for (const b of $$('#task-filter button')) {
    b.setAttribute('aria-pressed', String(b.dataset.filter === taskFilter));
  }
}

function programCard(game) {
  const badges = [];
  if (game.profile) badges.push('<span class="badge">Profile</span>');
  if (game.custom) badges.push('<span class="badge">自选</span>');
  if (game.marked) badges.push('<span class="badge">已打卡</span>');
  const buttons = [];
  buttons.push(`<button class="${game.marked ? 'quiet' : 'primary'}" data-action="mark" data-id="${esc(game.id)}" ${!online ? 'disabled' : ''}>${game.marked ? '撤销打卡' : '标记完成'}</button>`);
  if (game.options?.length) {
    buttons.push(`<button class="quiet" data-action="launch" data-id="${esc(game.id)}" ${state.active || !online ? 'disabled' : ''}>启动</button>`);
  }
  buttons.push(`<button class="quiet" data-action="kill-processes" data-id="${esc(game.id)}" ${state.active || !online ? 'disabled' : ''}>清理进程</button>`);
  if (desktopMode && game.custom && !game.profile) {
    buttons.push(`<button class="quiet" data-action="forget-game" data-id="${esc(game.id)}" ${state.active ? 'disabled' : ''}>移出列表</button>`);
  }
  return `<article class="card ${game.marked ? 'marked' : ''}">
    <div class="between"><h3>${esc(game.title)}${badges.join('')}</h3>
      <img src="/icons/${esc(game.id)}.png" data-fallback="/logo.svg" alt="" width="30" height="30"></div>
    <p class="meta">${esc(game.detail || '本机程序')}</p>
    <div class="actions">${buttons.join('')}</div></article>`;
}

function renderPrograms() {
  const games = state.board?.games || [];
  const html = games.length
    ? games.map(programCard).join('')
    : empty('还没有程序', desktopMode ? '点击“添加本机 EXE”，或导入 profiles.json 清单。' : '导入 profiles.json，或在桌面版中添加本机 EXE。');
  setHTML($('#library-list'), html);
  setHTML($('#games'), games.length ? games.map(programCard).join('') : empty('没有可打卡项目', '导入 profiles 或添加本机程序后会显示在这里。'));
  $('#board-date').textContent = state.board?.day ? `游戏日 ${state.board.day}` : '';
  $('#add-game').hidden = !desktopMode;
}

function renderDevices() {
  const html = state.targets.length ? state.targets.map(target => {
    const config = target.config || {};
    const kind = config.type === 'adb' ? 'Android ADB' : 'Windows';
    const detail = config.type === 'adb'
      ? `序列号 ${config.serial || ''}`
      : `窗口 ${config.title || ''}${config.pid ? ' · PID ' + config.pid : ''}`;
    return `<article class="device"><div class="between"><h3>${esc(target.name)}</h3><span class="badge">${esc(kind)}</span></div>
      <p class="meta">${esc(detail)}</p>
      <div class="actions"><button class="quiet" data-action="edit-device" data-name="${esc(target.name)}">编辑</button>
      <button class="quiet" data-action="delete-device" data-name="${esc(target.name)}">删除</button>
      <button class="primary" data-action="check-device" data-name="${esc(target.name)}" ${state.active || !online ? 'disabled' : ''}>检查画面</button></div></article>`;
  }).join('') : empty('尚未配置设备', '添加 Windows 窗口或 ADB 目标后即可检查画面。', '<button class="primary" data-action="add">添加第一台设备</button>');
  setHTML($('#device-list'), html);
  const modes = state.input_modes || ['front', 'postmessage'];
  const inputHtml = (state.game_inputs || []).map(row => {
    const options = modes.map(mode => `<option value="${esc(mode)}" ${row.saved === mode ? 'selected' : ''}>${mode === 'postmessage' ? '后台窗口消息' : '前台输入'}</option>`).join('');
    return `<div class="input-row"><div><strong>${esc(row.name || row.key)}</strong>
      <p class="tiny">${esc(row.note || '')}${row.source === 'game' ? ' · 已单独保存' : ' · 默认'}</p></div>
      <label><select data-input-key="${esc(row.key)}">${options}</select></label></div>`;
  }).join('');
  setHTML($('#game-input-list'), inputHtml || '<p class="tiny" style="padding:12px 0">导入 profiles 或添加本机程序后可配置输入偏好。</p>');
}

function renderHistory() {
  const counts = state.counts || {total: 0, done: 0, failed: 0, seconds: 0};
  $('#total').textContent = counts.total;
  $('#done').textContent = counts.done;
  $('#failed').textContent = counts.failed;
  $('#time').textContent = duration(counts.seconds || 0);
  const status = $('#result-filter').value;
  const records = state.records.filter(r => !status || r.status === status);
  const html = records.length ? records.map(record => `<button class="record" data-action="detail" data-id="${esc(record.id)}">
    <span class="emblem">${record.task === 'check' ? 'C' : 'R'}</span>
    <div><strong>${esc(taskName(record))}</strong><div class="tiny">${esc(record.target)} · ${esc(record.reason || '')}</div></div>
    <time>${esc(String(record.started_at || '').replace('T', ' ').slice(5, 16))}</time>
    <span class="duration">${duration(record.elapsed_sec || 0)}</span>
    <span class="pill ${esc(record.status)}">${esc(labels[record.status] || record.status)}</span></button>`).join('')
    : empty('没有符合条件的记录', '运行设备检查或任务后可在这里查看详情。');
  setHTML($('#records'), html);
}

function renderLogs() {
  const key = state.active?.id || state.records?.[0]?.id || 'init';
  const raw = state.logs || [];
  const start = cleared.key === key ? cleared.length : 0;
  const lines = raw.slice(start).map(line => `<div>${esc(line)}</div>`).join('');
  const box = $('#lines');
  if (lines !== lastLines) {
    lastLines = lines;
    box.innerHTML = lines;
    if ($('#scroll').checked) box.scrollTop = box.scrollHeight;
  }
}

function renderAll() {
  renderStatus();
  renderTasks();
  renderPrograms();
  renderDevices();
  renderHistory();
  renderLogs();
  $('#problem').hidden = !state.error;
  $('#problem').textContent = state.error || '';
  const busy = !!state.active;
  if (desktopMode && busy !== lastBusy) {
    lastBusy = busy;
    nativeSend({op: 'busy', value: busy});
  }
}

async function poll() {
  if (closing) return;
  const version = ++pollVersion;
  try {
    const next = await api('state');
    if (version !== pollVersion || closing) return;
    state = next;
    online = true;
    renderAll();
  } catch (err) {
    if (version !== pollVersion || closing) return;
    online = false;
    if (desktopMode) syncDockUpdateButton();
    $('#service').className = 'service offline';
    $('#service span').textContent = '连接中断';
    $('#problem').hidden = false;
    $('#problem').textContent = '无法读取本地服务 · ' + err.message;
    renderTasks();
  }
  if (!closing) setTimeout(poll, state.active ? 700 : 2000);
}

function startCheck(name, delay = 0, focus = false) {
  return api('start', {
    mode: 'check', target: name, delay: Number(delay) || 0, focus: !!focus,
  }).then(async () => {
    if (location.hash !== '#console') location.hash = 'console';
    notify('已提交设备检查');
    await poll();
  });
}

function checkTarget(name) {
  const target = state.targets.find(t => t.name === name);
  if (!target) return;
  const kind = target.config?.type || 'windows';
  const win = kind === 'windows';
  dialog(names[kind] || '设备检查', `<p>检查会在本机保存一张截图，不会点击或按键。</p>
    <div class="row"><label>启动延时（秒）<input id="delay" type="number" min="0" max="30" required value="${win ? 3 : 0}"></label>
    ${win ? '<label class="inline"><input type="checkbox" id="focus">尝试激活窗口</label>' : ''}</div>
    ${win ? '<p class="tiny">请在倒计时内切到目标窗口并保持前台，或勾选自动激活。</p>' : ''}`,
    {label: '开始检查', run: form => startCheck(name, $('#delay').value, !!$('#focus')?.checked)});
}

function editDevice(kind = 'windows', item = null, andRun = false) {
  const config = item?.config || {};
  const win = kind === 'windows';
  const defaultName = win ? 'desktop' : 'android';
  modal.dataset.kind = kind;
  modal.dataset.itemName = item?.name || '';
  const tabs = !item && !andRun ? `<div class="segment">${['windows', 'adb'].map(t =>
    `<button type="button" data-action="platform" data-type="${t}" aria-pressed="${kind === t}">${esc(typeName(t))}</button>`).join('')}</div>` : '';
  const body = `${tabs}
    <label>设备名称<input required id="name" maxlength="80" ${item ? 'disabled' : ''} value="${esc(item?.name || (!state.targets.some(t => t.name === defaultName) ? defaultName : ''))}" placeholder="为这台设备命名"></label>
    <div class="between"><label>${win ? '窗口' : '设备'}列表</label><button class="link quiet" type="button" data-action="scan">扫描</button></div>
    <select id="found" aria-label="扫描结果"><option value="">手动填写或点击扫描</option></select>
    ${win ? `<div class="row"><label>完整窗口标题<input required id="title" value="${esc(config.title || '')}"></label>
      <label>进程号（选填）<input type="number" min="1" id="pid" value="${esc(config.pid || '')}"></label></div>
      <label>输入方式<select id="input"><option value="front" ${config.input !== 'postmessage' ? 'selected' : ''}>前台输入</option>
      <option value="postmessage" ${config.input === 'postmessage' ? 'selected' : ''}>后台窗口消息</option></select></label>` :
      `<label>ADB 序列号<input required id="serial" value="${esc(config.serial || '')}" placeholder="例如 emulator-5554"></label>
      <label>前台应用包名（选填）<input id="package" value="${esc(config.package || '')}"></label>`}
    <div class="row"><label>宽度（可选）<input type="number" min="1" id="w" value="${esc(config.size?.[0] || '')}"></label>
      <label>高度（可选）<input type="number" min="1" id="h" value="${esc(config.size?.[1] || '')}"></label></div>
    ${win ? '<p class="tiny">画面检查只读取当前窗口截图；输入方式仅保存偏好。</p>' : '<p class="tiny">ADB 路径请在本地配置文件中设置，网页不会接受自定义可执行文件。</p>'}`;
  dialog(andRun ? names[kind] : item ? '编辑设备' : '添加设备', body, {
    label: andRun ? '保存并检查' : '保存设备',
    run: async form => {
      const name = $('#name').value.trim();
      const next = {type: kind};
      if (win) {
        next.title = $('#title').value;
        if ($('#pid').value) next.pid = Number($('#pid').value);
        next.input = $('#input').value;
      } else {
        next.serial = $('#serial').value.trim();
        if ($('#package').value.trim()) next.package = $('#package').value.trim();
      }
      if ($('#w').value || $('#h').value) next.size = [Number($('#w').value), Number($('#h').value)];
      await api('save', {name, config: next, edit: !!item});
      notify('设备配置已保存');
      await poll();
      if (andRun) await startCheck(name, win ? 3 : 0, false);
    },
  });
}

async function scanDevice() {
  const kind = modal.dataset.kind || 'windows';
  const name = modal.dataset.itemName || $('#name')?.value.trim();
  const select = $('#found');
  if (!select) return;
  select.innerHTML = '<option>扫描中…</option>';
  try {
    const rows = await api('discover', {type: kind, name});
    const win = kind === 'windows';
    select.innerHTML = `<option value="">${rows.length ? '请选择目标' : '未发现目标，可手动填写'}</option>` +
      rows.map((r, i) => `<option value="${i}" ${!win && r.state !== 'device' ? 'disabled' : ''}>${esc(win ? r.title + ' · ' + r.pid : r.serial + ' · ' + r.state)}</option>`).join('');
    select.onchange = () => {
      const row = rows[select.value];
      if (!row) return;
      if (win) {
        $('#title').value = row.title;
        $('#pid').value = row.pid;
      } else {
        $('#serial').value = row.serial;
      }
    };
  } catch (err) {
    select.innerHTML = '<option>扫描失败，请手动填写</option>';
    error(err.message);
  }
}

function launchDialog(game, options = game.options || []) {
  const usable = options.filter(o => !(o.missing || []).length);
  const html = options.map(o => `<label class="launch-choice"><input type="radio" name="choice" value="${esc(o.id)}"
    ${(o.missing || []).length || !usable.includes(o) ? 'disabled' : ''} ${o.id === 'clean' && usable.includes(o) ? 'checked' : ''}>
    <span><strong>${esc(o.label)}</strong><small>${(o.missing || []).length ? '缺少 ' + esc(o.missing.join('、')) : esc((o.paths || []).at(-1) || '')}</small></span></label>`).join('');
  dialog(game.title + ' · 启动', `<p>选择本次要打开的程序。启动不会自动打卡。</p><div class="launch-choices">${html || '<p class="tiny">没有可用的启动选项。</p>'}</div>`,
    usable.length ? {
      label: '确认启动',
      run: async () => {
        const choice = modal.querySelector('input[name=choice]:checked')?.value;
        if (!choice) throw new Error('请选择启动方式');
        await api('start', {mode: 'launch', game: game.id, choice, execute: true});
        notify('已请求启动');
        await poll();
      },
    } : null);
}

function profileLaunch(profileId, scriptId = '') {
  const game = (state.board?.games || []).find(g => g.id === profileId);
  if (!game) return;
  let options = game.options || [];
  if (scriptId) {
    const allowed = new Set(['clean', 'both-' + scriptId, 'script-' + scriptId]);
    options = options.filter(o => allowed.has(o.id));
  }
  launchDialog(game, options);
}

function cleanupDialog(id) {
  const game = (state.board?.games || []).find(g => g.id === id);
  const title = game?.title || id;
  confirmDialog(title + ' · 清理进程',
    '将按当前清单或自选路径结束相关程序及其子进程。不会删除程序文件、配置、运行记录或打卡记录。',
    '结束相关进程', async () => {
      const result = await api('kill', {game: id});
      notify(result.message || '清理完成');
      await poll();
    }, true);
}

function runTask(task) {
  if (!task) return;
  const extra = task.profile_id
    ? '该任务来自本机 profiles.json，执行内容与清理范围由清单定义。'
    : '请确认任务用途后再执行。';
  confirmDialog(task.title || task.name,
    `确认运行此任务？${extra}运行前请确认相关程序与设备状态。`,
    '确认运行', async () => {
      await api('start', {mode: 'run', task: task.name, target: task.target, execute: true});
      notify('已提交任务');
      if (location.hash !== '#console') location.hash = 'console';
      await poll();
    });
}

async function openDetail(id) {
  const detail = await api('detail', {id});
  const frames = detail.frames || [];
  const logs = (detail.logs || []).map(line => esc(line)).join('\n');
  dialog('运行详情', `<div class="logbox">${logs || '暂无日志'}</div>
    <div class="row">${frames.length ? frames.map(f => `<button type="button" class="quiet" data-action="frame" data-frame="${esc(f)}">${esc(f)}</button>`).join('') : '<span class="tiny">没有截图</span>'}</div>
    <img id="frame-view" class="full" alt="运行截图" hidden>`, null, 'wide');
  modal.dataset.detailId = id;
}

async function loadFrame(name) {
  const id = modal.dataset.detailId;
  if (!id || !name) return;
  const view = $('#frame-view');
  if (!view) return;
  if (view.dataset.url) URL.revokeObjectURL(view.dataset.url);
  const url = await api('image', {id, frame: name});
  view.dataset.url = url;
  view.src = url;
  view.hidden = false;
}

function saveInputs() {
  const inputs = {};
  for (const select of $$('[data-input-key]')) inputs[select.dataset.inputKey] = select.value;
  return api('save_inputs', {inputs}).then(async () => {
    notify('输入偏好已保存');
    await poll();
  });
}

function importFile(file) {
  const reader = new FileReader();
  reader.onload = () => {
    let document;
    try {
      document = JSON.parse(String(reader.result || ''));
    } catch (err) {
      notify('JSON 解析失败 · ' + err.message);
      return;
    }
    dialog('导入 profiles', `<p class="tiny">清单中的本机路径会直接用于启动与清理。只导入你信任的文件。</p>
      <label class="inline"><input type="checkbox" id="replace">覆盖同编号已有配置</label>`, {
      label: '导入',
      run: async () => {
        const result = await api('import_profiles', {document, replace: !!$('#replace')?.checked});
        notify(`已导入 ${result.profiles || 0} 个配置`);
        await poll();
      },
    });
  };
  reader.readAsText(file, 'utf-8');
}

async function act(button) {
  const action = button.dataset.action;
  const id = button.dataset.id || '';
  const name = button.dataset.name || '';
  switch (action) {
    case 'dock-update':
      if (!desktopMode || !dockUpdateAction || button.disabled) break;
      nativeSend({op: 'dock-update', action: dockUpdateAction});
      dockUpdateAction = null;
      syncDockUpdateButton();
      break;
    case 'add-game':
      if (desktopMode) nativeSend({op: 'pick'});
      else notify('请使用桌面版添加本机 EXE');
      break;
    case 'add-profile':
      if (desktopMode) nativeSend({op: 'pick-profile'});
      else $('#profile-file').click();
      break;
    case 'add':
      editDevice('windows');
      break;
    case 'platform':
      editDevice(button.dataset.type || 'windows');
      break;
    case 'new-check':
      editDevice(button.dataset.type || 'windows', null, true);
      break;
    case 'scan':
      await scanDevice();
      break;
    case 'save-inputs':
      await saveInputs();
      break;
    case 'edit-device': {
      const target = state.targets.find(t => t.name === name);
      if (target) editDevice(target.config?.type || 'windows', target);
      break;
    }
    case 'delete-device': {
      const target = state.targets.find(t => t.name === name);
      confirmDialog('删除设备', `移除本机的“${esc(name)}”配置？历史记录和截图会保留。`, '确认删除', async () => {
        await api('delete', {name});
        notify('设备配置已删除');
        await poll();
      }, true);
      break;
    }
    case 'check-device':
    case 'check-target':
      checkTarget(name);
      break;
    case 'mark': {
      const game = (state.board?.games || []).find(g => g.id === id);
      if (!game) break;
      await api('mark', {game: id, day: state.board.day, done: !game.marked});
      notify(game.marked ? '已撤销打卡' : '已完成打卡');
      await poll();
      break;
    }
    case 'launch': {
      const game = (state.board?.games || []).find(g => g.id === id);
      if (game) launchDialog(game);
      break;
    }
    case 'profile-launch':
      profileLaunch(id, button.dataset.script || '');
      break;
    case 'kill-processes':
      cleanupDialog(id);
      break;
    case 'forget-game':
      if (desktopMode) nativeSend({op: 'forget', key: id});
      break;
    case 'run-task': {
      const task = state.tasks[Number(button.dataset.index)];
      runTask(task);
      break;
    }
    case 'preflight': {
      const task = state.tasks[Number(button.dataset.index)];
      if (!task) break;
      await api('start', {mode: 'preflight', task: task.name, target: task.target});
      notify('正在预检，不启动程序');
      await poll();
      break;
    }
    case 'update': {
      const task = state.tasks[Number(button.dataset.index)];
      if (!task) break;
      confirmDialog('仅更新', `运行“${esc(task.title || task.name)}”配置的独立更新入口，不执行日常脚本。`, '确认更新', async () => {
        await api('start', {mode: 'update', task: task.name, target: task.target, execute: true});
        notify('已提交更新');
        await poll();
      });
      break;
    }
    case 'stop':
      await api('stop', {id});
      notify('已请求停止');
      await poll();
      break;
    case 'detail':
      await openDetail(id);
      break;
    case 'frame':
      await loadFrame(button.dataset.frame || '');
      break;
    case 'copy':
      await navigator.clipboard.writeText($('#lines').innerText);
      notify('日志已复制');
      break;
    case 'clear':
      cleared = {key: state.active?.id || state.records?.[0]?.id || 'init', length: (state.logs || []).length};
      lastLines = '';
      renderLogs();
      notify('已清空当前显示，本地日志仍保留');
      break;
    case 'help':
      dialog('使用说明', `<p><strong>程序库</strong>：桌面版可添加本机 EXE；profiles.json 可定义程序、脚本、启动选项、成功条件与清理范围。</p>
        <p><strong>任务</strong>：Profile 任务支持预检、运行与独立更新入口；预检不会启动程序。运行前请确认清单来源可信。</p>
        <p><strong>设备</strong>：可添加 Windows 窗口或 ADB 目标并执行只读画面检查。</p>
        <p><strong>清理</strong>：按清单或自选程序路径结束相关进程，不删除文件、配置、记录或打卡数据。</p>
        <p class="tiny">桌面版可添加本机程序与导入清单；浏览器版可导入 profiles.json。</p>`);
      break;
    case 'shutdown':
      confirmDialog(desktopMode ? '关闭 GameDock' : '关闭本地服务',
        desktopMode ? '将关闭窗口和本地服务。下次启动 GameDock 即可重新打开。' : '关闭后页面将断开连接。下次启动即可重新打开。',
        desktopMode ? '关闭 GameDock' : '关闭服务', async () => {
        await api('shutdown');
        closing = true;
        ++pollVersion;
        online = false;
        $('#problem').hidden = false;
        $('#problem').textContent = desktopMode
          ? 'GameDock 正在关闭。'
          : '本地服务已关闭，重新启动后刷新页面即可连接。';
        if (desktopMode) nativeSend({op: 'close'});
        renderStatus();
      }, true);
      break;
    case 'close':
      modal.close();
      break;
    default:
      break;
  }
}

function handleDesktopMessage(event) {
  const message = event.data;
  if (!message || typeof message !== 'object') return;
  if (message.op === 'dock-update') {
    renderDockUpdate(message);
  } else if (message.op === 'picked') {
    dialog('添加本机程序', `<p class="tiny">${esc(message.path)}</p>
      <label>显示名称<input id="custom-name" maxlength="36" required value="${esc(String(message.title || '').slice(0, 36))}"></label>
      <p class="tiny">添加时不会运行该程序。</p>`, {
      label: '加入程序库',
      run: async () => {
        const title = $('#custom-name').value.trim();
        if (!title) throw new Error('请填写显示名称');
        nativeSend({op: 'add', title});
        notify('已提交添加请求');
      },
    });
  } else if (message.op === 'profile-picked') {
    dialog('导入 profiles', `<p class="tiny">${esc(message.path)}</p>
      <label class="inline"><input type="checkbox" id="replace">覆盖同编号已有配置</label>`, {
      label: '导入',
      run: async () => {
        nativeSend({op: 'import-profile', replace: !!$('#replace')?.checked});
        notify('正在导入清单');
      },
    });
  } else if (message.op === 'profiles-result') {
    notify(message.ok ? `清单已导入${message.profiles ? ' · ' + message.profiles + ' 个配置' : ''}` : '清单导入失败 · ' + (message.text || ''));
    poll();
  } else if (message.op === 'result') {
    notify(message.ok ? (message.text || '操作完成') : '操作失败 · ' + (message.text || ''));
    poll();
  }
}

document.addEventListener('click', event => {
  const button = event.target.closest('button');
  if (!button || button.disabled) return;
  if (button.dataset.filter) {
    taskFilter = button.dataset.filter;
    renderTasks();
    return;
  }
  if (button.dataset.action) {
    Promise.resolve(act(button)).catch(err => error(err.message));
  }
});

document.addEventListener('error', event => {
  const img = event.target;
  if (img?.tagName === 'IMG' && img.dataset.fallback) {
    img.src = img.dataset.fallback;
    delete img.dataset.fallback;
  }
}, true);

window.addEventListener('hashchange', navigate);
$('#result-filter').onchange = renderHistory;
$('#scroll').onchange = () => {
  if ($('#scroll').checked) $('#lines').scrollTop = $('#lines').scrollHeight;
};
modal.addEventListener('close', () => {
  const view = $('#frame-view');
  if (view?.dataset.url) URL.revokeObjectURL(view.dataset.url);
});

if (desktopMode) {
  window.chrome.webview.addEventListener('message', handleDesktopMessage);
  nativeSend({op: 'dock-update', action: 'status'});
  $('#add-game').hidden = false;
}

if (!desktopMode) {
  const input = document.createElement('input');
  input.type = 'file';
  input.accept = '.json,application/json';
  input.id = 'profile-file';
  input.hidden = true;
  input.onchange = () => {
    const file = input.files?.[0];
    if (file) importFile(file);
    input.value = '';
  };
  document.body.appendChild(input);
}

navigate();
poll();
