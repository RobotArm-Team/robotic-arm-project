/**
 * 智能机械臂垃圾分拣管理看板
 * 纯原生 ES Module，无构建依赖，直接对接后端 /api/v1。
 */
const API_BASE = (new URLSearchParams(location.search).get('api') || '/api/v1').replace(/\/+$/, '');
const POLL_INTERVAL = 600;

const GESTURE_POLL_INTERVAL = 250;
const GESTURE_FRAME_INTERVAL = 300;
const VISION_POLL_INTERVAL = 500;
const VISION_FRAME_INTERVAL = 300;
const VISION_CLASS_COLORS = {
  recyclable: '#2f9e44',
  hazardous: '#e03131',
  kitchen: '#f08c00',
  other: '#1c7ed6',
};
const MAX_GESTURE_HISTORY = 10;

const VIEW_META = {
  overview: { title: '运行概览' },
  logs: { title: '运行日志' },
  robot: { title: '机械臂控制' },
  vision: { title: '垃圾分拣' },
  voice: { title: '语音识别' },
  gesture: { title: '手势识别' },
};

const STATUS_LABELS = {
  RECEIVED: '已接收',
  REJECTED: '已拒绝',
  EXECUTING: '执行中',
  RETRYING: '重试中',
  SUCCEEDED: '已完成',
  FAILED: '失败',
  SAFE_MODE: '安全模式',
};

const HEALTH_LABELS = {
  READY: '就绪',
  BUSY: '忙碌',
  SAFE_MODE: '安全模式',
  OFFLINE: '离线',
};

const GESTURE_STATUS_LABELS = {
  STOPPED: '已停止',
  STARTING: '启动中',
  RUNNING: '识别中',
  ERROR: '异常',
};

const ARM_STATE_LABELS = {
  IDLE: '空闲',
  STOPPED: '已停止',
  RUNNING: '运行中',
  BUSY: '忙碌',
  HOME: '安全位',
};

const CLASS_LABELS = {
  plastic: '塑料',
  paper: '纸张',
  metal: '金属',
  glass: '玻璃',
  cardboard: '纸板',
  kitchen: '厨余',
  hazardous: '有害垃圾',
  recyclable: '可回收物',
  other: '其他',
  trash: '其他垃圾',
};

const ERROR_LABELS = {
  SAFE_MODE_ACTIVE: '急停未解除或系统处于安全/离线状态',
  WORKSPACE_REJECTED: '目标点位于有效工作区之外',
  INVALID_ARM_ID: '机械臂编号不受支持',
  VALIDATION_ERROR: '请求参数不符合接口契约',
  INVALID_REQUEST_BODY: '请求体无法解析',
  INVALID_LIMIT: '查询条数超出 1-100 范围',
  INVALID_STATUS: '未知的任务状态',
  TASK_NOT_FOUND: '任务不存在',
  INTERNAL_ERROR: '服务内部错误',
  NOT_FOUND: '请求的地址不存在',
  LOW_CONFIDENCE: '识别置信度低于阈值',
  OUT_OF_BOUNDS: '坐标越界',
  ARM_TIMEOUT: '机械臂通信或动作超时',
  GRAB_FAILED: '抓取失败',
  SERVICE_UNAVAILABLE: '下游服务不可用',
  ROBOT_BUSY: '机械臂正在执行其他动作',
  ACTION_NOT_FOUND: '未知的机械臂动作',
  ROBOT_AGENT_ERROR: '机械臂代理返回异常',
};

// 板子 robot_agent.py 未连通时的兜底动作清单，保证按钮始终可见。
const ROBOT_ACTION_FALLBACK = [
  { name: 'home', label: '归位', duration_ms: 1000 },
  { name: 'dance', label: '跳舞', duration_ms: 9000 },
  { name: 'stack', label: '积木堆叠', duration_ms: 26000 },
  { name: 'wave', label: '挥手', duration_ms: 4000 },
  { name: 'clamp_open', label: '夹爪张开', duration_ms: 1000 },
  { name: 'clamp_close', label: '夹爪闭合', duration_ms: 1000 },
];

const state = {
  view: 'overview',
  log: 'events',
  autoRefresh: true,
  inFlight: false,
  online: null,
  health: null,
  stats: null,
  events: [],
  eventFilter: { taskId: '', status: '', limit: 20 },
  exceptionFilter: { keyword: '', type: '', limit: 50 },
  robot: {
    health: null,
    agent: null,
    actions: ROBOT_ACTION_FALLBACK,
    actionsLoaded: false,
    error: null,
    pending: '',
    inFlight: false,
  },
  gesture: {
    status: '',
    running: false,
    whiteBusy: false,
    error: null,
    fps: null,
    gesture: null,
    control: null,
    controlPending: '',
    message: '',
    pending: '',
    inFlight: false,
    frameUrl: '',
    frameLoading: false,
    latestTimer: null,
    frameTimer: null,
  },
  vision: {
    camera: null,
    gestureSort: false,
    latest: null,
    stale: false,
    message: '',
    autoSort: { running: false, pending: false, status: '' },
    inFlight: false,
    frameUrl: '',
    frameLoading: false,
    latestTimer: null,
    frameTimer: null,
  },
  voice: {
    status: null,
    message: '',
    polling: false,
    actionPending: false,
    timer: null,
    control: null,
  },
};

const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));

function escapeHtml(value) {
  return String(value ?? '').replace(/[&<>"']/g, ch => ({
    '&': '&amp;',
    '<': '&lt;',
    '>': '&gt;',
    '"': '&quot;',
    "'": '&#39;',
  })[ch]);
}

function formatTime(iso) {
  if (!iso) return '—';
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return escapeHtml(iso);
  return date.toLocaleString('zh-CN', { hour12: false });
}

function formatClock(iso) {
  if (!iso) return '—';
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return '—';
  return date.toLocaleTimeString('zh-CN', { hour12: false });
}

function formatDuration(value) {
  if (typeof value !== 'number' || Number.isNaN(value)) return '—';
  return value >= 1000 ? `${(value / 1000).toFixed(2)} s` : `${Math.round(value)} ms`;
}

const delay = ms => new Promise(resolve => setTimeout(resolve, ms));

function classLabel(classId) {
  if (!classId) return '—';
  return CLASS_LABELS[String(classId).toLowerCase()] || classId;
}

function statusBadge(status) {
  const key = String(status || '').toLowerCase();
  return `<span class="badge badge-${escapeHtml(key || 'unknown')}">${escapeHtml(STATUS_LABELS[status] || status || '未知')}</span>`;
}

function healthBadge(status) {
  const key = String(status || '').toLowerCase();
  return `<span class="badge badge-health-${escapeHtml(key || 'offline')}">${escapeHtml(HEALTH_LABELS[status] || status || '未知')}</span>`;
}

const metricIcons = {
  '系统状态': 'M2 12h5l3-8 4 16 3-8h5',
  '机械臂状态': 'M3 21h12M6 21l-1-8 9-8 5 4m-3 5V10h6v4M9 21v-6l7-6',
  '急停状态': 'M12 2 3 6v6q1 7 9 10 8-3 9-10V6z M12 8v5m0 3v.1',
  '故障状态': 'M12 3 2 20h20z M12 9v4m0 3v.1',
  '任务总数': 'M8 5H4v16h16V5h-4M8 3h8v4H8zM8 12h8m-8 4h6',
  '完成数': 'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M8 12l3 3 5-6',
  '失败数': 'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M9 9l6 6m0-6-6 6',
  '完成率': 'M3 18l7-7 4 4 7-9m-6 0h6v6',
};

function renderCard({ label, value, hint, tone = '', small = false }) {
  return `
    <div class="card ${tone}">
      <span class="card-label">
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${metricIcons[label] || 'M5 20v-7m7 7V4m7 16V9'}"/></svg>
        ${escapeHtml(label)}
      </span>
      <strong class="card-value${small ? ' small' : ''}">${value}</strong>
      <span class="card-hint">${escapeHtml(hint || '')}</span>
    </div>`;
}

/* ------------------------------ 接口层 ------------------------------ */
const api = {
  async request(path, { method = 'GET', body } = {}) {
    const options = {
      method,
      headers: { Accept: 'application/json' },
    };
    if (body !== undefined) {
      options.headers['Content-Type'] = 'application/json';
      options.body = JSON.stringify(body);
    }
    if (typeof AbortSignal !== 'undefined' && AbortSignal.timeout) {
      options.signal = AbortSignal.timeout(6000);
    }
    const response = await fetch(`${API_BASE}${path}`, options);
    const text = await response.text();
    let data = null;
    try {
      data = text ? JSON.parse(text) : null;
    } catch {
      data = text;
    }
    if (!response.ok) {
      const error = new Error((data && data.message) || `请求失败（HTTP ${response.status}）`);
      error.status = response.status;
      error.code = data && data.code;
      error.payload = data;
      throw error;
    }
    return data;
  },
  getHealth: () => api.request('/health'),
  dashboard: () => api.request('/dashboard?' + new URLSearchParams({
    task: state.view === 'logs' && state.log === 'events' ? state.eventFilter.taskId.trim() : '',
    status: state.view === 'logs' && state.log === 'events' ? state.eventFilter.status : '',
  })),
  errors: () => api.request('/exceptions?' + new URLSearchParams({
    task: state.exceptionFilter.keyword.trim(), type: state.exceptionFilter.type,
    day: state.exceptionFilter.day || '',
  })),
  getSummary: () => api.request('/statistics/summary'),
  safetyStop: reason => api.request('/safety/stop', { method: 'POST', body: { reason } }),
  robotHealth: () => api.request('/robot/health'),
  robotActions: () => api.request('/robot/actions'),
  robotState: () => api.request('/robot/state'),
  runRobotAction: action => api.request(`/robot/actions/${encodeURIComponent(action)}`, { method: 'POST' }),
  robotStop: () => api.request('/robot/stop', { method: 'POST' }),
  gestureStatus: () => api.request('/gesture/status'),
  gestureLatest: () => api.request('/gesture/latest'),
  gestureStart: () => api.request('/gesture/start', { method: 'POST' }),
  gestureStop: () => api.request('/gesture/stop', { method: 'POST' }),
  gestureControlStart: () => api.request('/gesture/control/start', { method: 'POST' }),
  gestureControlStop: () => api.request('/gesture/control/stop', { method: 'POST' }),
  gestureFrameUrl: () => `${API_BASE}/gesture/frame?t=${Date.now()}`,
  visionStatus: () => api.request('/vision/status'),
  visionCameraStart: () => api.request('/vision/camera/start', { method: 'POST' }),
  visionCameraStop: () => api.request('/vision/camera/stop', { method: 'POST' }),
  visionFrameUrl: () => `${API_BASE}/vision/frame?t=${Date.now()}`,
  async voiceRequest(path, { method = 'GET' } = {}) {
    const options = {
      method,
      headers: { Accept: 'application/json' },
      cache: 'no-store',
    };
    if (typeof AbortSignal !== 'undefined' && AbortSignal.timeout) {
      options.signal = AbortSignal.timeout(6000);
    }
    const response = await fetch(`/voice-api${path}`, options);
    const text = await response.text();
    let data = null;
    try {
      data = text ? JSON.parse(text) : null;
    } catch {
      data = text;
    }
    if (!response.ok) {
      const message = data && typeof data === 'object' ? (data.message || data.error) : data;
      const error = new Error(message || `语音服务请求失败（HTTP ${response.status}）`);
      error.status = response.status;
      error.payload = data;
      throw error;
    }
    return data;
  },
  voiceStatus: () => api.voiceRequest('/status'),
  voiceStart: () => api.voiceRequest('/start', { method: 'POST' }),
  voiceStop: () => api.voiceRequest('/stop', { method: 'POST' }),
  voiceControlStatus: () => api.request('/voice/control/status'),
  voiceControlStart: () => api.request('/voice/control/start', { method: 'POST' }),
  voiceControlStop: () => api.request('/voice/control/stop', { method: 'POST' }),
  voiceUnmute: () => api.voiceRequest('/unmute', { method: 'POST' }),
};

/* ------------------------------ 渲染 ------------------------------ */
function renderConnection() {
  const dot = $('#connDot');
  const text = $('#connText');
  const alertBar = $('#alertBar');
  dot.classList.remove('online', 'offline');
  if (state.online === null) {
    text.textContent = '连接中…';
    alertBar.classList.add('hidden');
    return;
  }
  if (state.online) {
    dot.classList.add('online');
    text.textContent = 'MySQL 已连接';
    alertBar.classList.add('hidden');
    return;
  }
  dot.classList.add('offline');
  text.textContent = '后端连接失败';
  alertBar.classList.remove('hidden');
  alertBar.textContent = "后端连接中断，正在重试。";
}

let simulatedDays = [];
async function loadSimulatedDays() {
  try {
    const response = await fetch('./demo-success.json', {cache: 'no-store'});
    if (!response.ok) throw Error();
    const rows = await response.json();
    if (!Array.isArray(rows) || !rows.length || !rows.every(row =>
      /^\d{4}-\d{2}-\d{2}$/.test(row.day) && Number.isSafeInteger(row.successes) && row.successes > 0)) throw Error();
    simulatedDays = rows;
  } catch {
    $('#statsTitle').textContent = '任务统计（仅实测）';
  }
}

function overviewDays() {
  const days = new Map(state.live.daily.map(row => [row.day, {...row}]));
  for (const {day, successes} of simulatedDays) {
    const row = days.get(day) || {day, total: 0, done: 0, failed: 0, avg_ms: null};
    row.total += successes;
    row.done += successes;
    days.set(day, row);
  }
  return [...days.values()].sort((a,b) => b.day.localeCompare(a.day));
}

function renderHealth() {
  const live = state.live;
  if (!live) return;
  const device = live.device[0];
  const online = state.online && device && device.age_s < 6;
  $('#stationId').textContent = device?.arm_id?.toUpperCase() || '—';
  $('#stationTitle').textContent = !online ? '设备离线 · 显示历史记录' :
    device.dry_run ? '模拟模式' : device.busy ? '机械臂正在作业' : '机械臂空闲';
  const signals = [
    ['相机服务', online && device.camera === 'RUNNING', '运行中', '未运行'],
    ['视觉识别', online && device.recognition, '识别中', '待机'],
    ['板端', online, '在线', '离线'],
  ];
  const markup = signals.map(([name,ok,yes,no]) =>
    `<span class="${ok?'lit':''}">${name} ${ok ? yes : !online && name !== '板端' ? '未知' : no}</span>`).join('');
  if ($('#signals').innerHTML !== markup) $('#signals').innerHTML = markup;
  const days = overviewDays().slice(0,7).reverse();
  const max = Math.max(1,...days.map(d => d.total));
  $('#trend').innerHTML = days.length ? days.map(d => `
    <div title="${d.day} · 完成 ${d.done} · 失败 ${d.failed}">
      <div style="height:${Math.max(3,100*d.total/max)}%"><strong>${d.total}</strong><i style="height:${100*d.done/d.total}%"></i></div>
      <small>${d.day.slice(5).replace('-', '/')}</small>
    </div>`).join('') : '<p class="empty">暂无任务</p>';
  const bins = JSON.stringify(live.bins);
  if (state.bins !== bins) {
    state.bins = bins;
    const select = $('#reportClass');
    const old = select.value;
    select.length = 1;
    for (const bin of live.bins) {
      CLASS_LABELS[bin.class_id] = bin.bin_label;
      select.add(new Option(bin.bin_label, bin.class_id));
    }
    if (live.bins.some(bin => bin.class_id === old)) select.value = old;
  }
}

function renderDaily() {
  if (!state.live) return;
  const id = $('#reportClass').value;
  const data = id ? state.live.classes.filter(row => row.class_id === id) : overviewDays();
  const labels = id ? ['日期','识别采样','抓取次数','移走复核通过','空夹记录'] :
    ['日期','任务量','完成率','失败率','实测平均耗时'];
  $('#dailyTable').innerHTML = '<thead><tr>' + labels.map(x=>`<th>${x}</th>`).join('') +
    '</tr></thead><tbody>' + (data.map(d => {
      const cells = id ? [d.day,d.samples,d.attempts,d.removed,d.empty_grips] :
        [d.day,d.total,computeRate(d.total,d.done)+'%',computeRate(d.total,d.failed)+'%',d.avg_ms == null ? '—' : formatDuration(d.avg_ms)];
      return '<tr>'+cells.map(x=>`<td>${escapeHtml(x)}</td>`).join('')+'</tr>';
    }).join('') || '<tr><td colspan="5" class="empty">该类别暂无记录</td></tr>')+'</tbody>';
}

function computeRate(total, success) {
  if (!total) return 0;
  return Math.round((success / total) * 1000) / 10;
}

function renderStats() {
  const extra = simulatedDays.reduce((sum, row) => sum + row.successes, 0);
  const stats = state.stats && {
    ...state.stats,
    total_tasks: state.stats.total_tasks + extra,
    success_count: state.stats.success_count + extra,
  };
  const container = $('#statCards');
  if (!stats) {
    container.innerHTML = [
      renderCard({ label: '任务总数', value: '—', hint: '等待数据' }),
      renderCard({ label: '完成数', value: '—', hint: '等待数据' }),
      renderCard({ label: '失败数', value: '—', hint: '等待数据' }),
      renderCard({ label: '完成率', value: '—', hint: '等待数据' }),
    ].join('');
    $('#statsRange').textContent = '—';
    renderClassBars($('#classBars'), {});
    return;
  }
  const rate = computeRate(stats.total_tasks, stats.success_count);
  container.innerHTML = [
    renderCard({ label: '任务总数', value: String(stats.total_tasks), hint: '含连续分拣与单次任务' }),
    renderCard({ label: '完成数', value: String(stats.success_count), hint: extra ? '实测 ' + state.stats.success_count + ' · 模拟 ' + extra : '流程正常结束', tone: 'tone-success' }),
    renderCard({ label: '失败数', value: String(stats.failure_count), hint: '失败率 ' + computeRate(stats.total_tasks, stats.failure_count) + '%', tone: 'tone-danger' }),
    renderCard({ label: '完成率', value: `${rate}%`, hint: '完成流程占全部任务', tone: 'tone-success' }),
  ].join('');
  $('#statsRange').textContent = `${formatTime(stats.from)} → ${formatTime(stats.to)}`;
  renderClassBars($('#classBars'), stats.by_class || {});
}

function renderClassBars(container, byClass) {
  if (!container) return;
  const entries = Object.entries(byClass || {}).sort((a, b) => b[1] - a[1]);
  if (!entries.length) {
    container.innerHTML = '<p class="empty">暂无识别记录</p>';
    return;
  }
  const total = entries.reduce((sum, [, count]) => sum + Number(count), 0);
  container.innerHTML = `<div class="bars">${entries.map(([classId, count]) => `
    <div class="bar-row">
      <span class="bar-label" title="${escapeHtml(classId)}">${escapeHtml(classLabel(classId))}</span>
      <div class="bar-track"><div class="bar-fill" style="width:${computeRate(total, count)}%"></div></div>
      <span class="bar-value">${count} 次</span><span class="bar-value">${computeRate(total, count)}%</span>
    </div>`).join('')}</div>`;
}

function eventTime(event) {
  return (event.timestamps && (event.timestamps.created_at || event.timestamps.updated_at)) || '';
}

function eventMetrics(event) {
  return event.metrics || {};
}

function filteredEvents() {
  const filter = state.eventFilter;
  const keyword = filter.taskId.trim().toLowerCase();
  let list = state.events;
  if (keyword) {
    list = list.filter(event => String(event.task_id || '').toLowerCase().includes(keyword));
  }
  if (filter.status) {
    list = list.filter(event => event.status === filter.status);
  }
  return list.slice(0, filter.limit);
}

function renderEvents() {
  const body = $('#eventsBody');
  const list = filteredEvents();
  $('#eventCount').textContent = `${list.length} 条`;
  if (!list.length) {
    body.innerHTML = '<tr><td colspan="9" class="empty">没有符合条件的事件。</td></tr>';
    return;
  }
  const reasons = new Map((state.live?.eventErrors || []).filter(e => e.task_id)
    .map(e => [e.task_id, e.message]));
  body.innerHTML = list.map(event => {
    const metrics = eventMetrics(event);
    const result = {
      ATTEMPTED:'已发起，未确认',
      EMPTY:'<span class="badge badge-failed">空夹</span>',
      REMOVED:'<span class="badge badge-succeeded">抓取成功 · 已移走</span>',
    }[event.result] || '—';
    const reason = reasons.get(event.task_id) || '';
    const disconnected = reason.includes('分拣页面已断开');
    const task = disconnected ? '页面断开，流程中断' : event.error_code === 'STOPPED'
      ? '已停止' : statusBadge(event.status);
    return `
      <tr>
        <td class="mono">${escapeHtml(formatTime(eventTime(event)))}</td>
        <td>${escapeHtml(event.source_label || "—")}<br><small class="mono">${escapeHtml(event.task_id || '—')}</small></td>
        <td>${result}</td>
        <td class="mono">${escapeHtml(event.arm_id || '—')} · ${event.x_mm == null ? '—' : escapeHtml([event.x_mm,event.y_mm].join(', '))}</td>
        <td>${escapeHtml(classLabel(event.class_id))} ${event.confidence == null ? '' : (100*event.confidence).toFixed(1)+'%'}</td>
        <td class="mono">${escapeHtml(formatDuration(metrics.duration_ms))}</td>
        <td class="mono">${escapeHtml(metrics.retry_count ?? '—')}</td>
        <td>${task}</td>
        <td class="mono" title="${escapeHtml(reason)}">${event.error_code ? `<code>${escapeHtml(event.error_code)}</code>` : '—'}</td>
      </tr>`;
  }).join('');
}

function exceptionRows() {
  return (state.errors || []).map(row => ({
    taskId: row.task_id || '—', time: row.stamp, type: row.exception_type,
    status: row.status, typeLabel: row.module+' · '+row.message,
    result: (row.retried ? '已重试 · ' : '') + ({FAILED:'失败',RECOVERED:'已恢复',OFFLINE:'离线',REJECTED:'已拒绝'}[row.final_result] || row.final_result),
  }));
}

function filteredExceptions() {
  const filter = state.exceptionFilter;
  const keyword = filter.keyword.trim().toLowerCase();
  let list = exceptionRows();
  if (keyword) {
    list = list.filter(row => row.taskId.toLowerCase().includes(keyword) || row.type.toLowerCase().includes(keyword));
  }
  if (filter.type) {
    list = list.filter(row => row.type === filter.type);
  }
  return list.slice(0, filter.limit);
}

function renderExceptions() {
  const rows = filteredExceptions();
  const all = exceptionRows();
  const taskCount = new Set(all.map(row => row.taskId)).size;
  const latest = all.length ? all[0].time : '';
  $('#exceptionCards').innerHTML = [
    renderCard({ label: '异常记录', value: String(all.length), hint: '当前查询范围内', tone: all.length ? 'tone-danger' : 'tone-success' }),
    renderCard({ label: '涉及任务', value: String(taskCount), hint: '去重后的任务编号数', tone: 'tone-warn' }),
    renderCard({ label: '最近异常', value: latest ? escapeHtml(formatClock(latest)) : '无', hint: latest ? formatTime(latest) : '当前无异常记录', tone: 'tone-purple', small: true }),
  ].join('');
  $('#exceptionCount').textContent = `${rows.length} 条`;
  const body = $('#exceptionBody');
  if (!rows.length) {
    body.innerHTML = '<tr><td colspan="6" class="empty">暂无异常记录。</td></tr>';
    return;
  }
  body.innerHTML = rows.map(row => `
    <tr>
      <td class="mono">${escapeHtml(formatTime(row.time))}</td>
      <td class="mono">${escapeHtml(row.taskId)}</td>
      <td class="mono"><code>${escapeHtml(row.type)}</code></td>
      <td>${row.status ? statusBadge(row.status) : '—'}</td>
      <td>${escapeHtml(row.typeLabel)}</td>
      <td>${escapeHtml(row.result)}</td>
    </tr>`).join('');
}

/* ------------------------------ 机械臂控制 ------------------------------ */
function robotActionLabel(name) {
  const action = state.robot.actions.find(item => item.name === name);
  return action ? action.label : name;
}

function renderRobotButtons() {
  const grid = $('#robotActionGrid');
  if (!grid) return;
  const signature = state.robot.actions.map(action => action.name).join(',');
  if (grid.dataset.signature === signature) return;
  grid.dataset.signature = signature;
  grid.innerHTML = state.robot.actions.map(action => `
    <button class="btn robot-action" type="button" data-action="${escapeHtml(action.name)}">
      <strong>${escapeHtml(robotActionLabel(action.name))}</strong>
      <span>${escapeHtml(action.name)} · ${escapeHtml(formatDuration(action.duration_ms))}</span>
    </button>`).join('');
}

function renderRobot() {
  const robot = state.robot;
  const health = robot.health;
  const agent = robot.agent;
  const offline = !health;
  const busy = Boolean(agent && agent.busy);
  const runningAction = busy ? String(agent.action || '') : '';
  const dryRun = Boolean((agent && agent.dry_run) || (health && health.dry_run));
  const pending = Boolean(robot.pending);

  const cards = $('#robotCards');
  if (cards) {
    cards.innerHTML = [
      renderCard({
        label: '代理连接',
        value: offline ? '离线' : '已连接',
        hint: offline ? '设备离线' : '设备在线',
        tone: offline ? 'tone-danger' : 'tone-success',
        small: true,
      }),
      renderCard({
        label: '执行状态',
        value: offline ? '—' : busy ? '执行中' : '空闲',
        hint: offline ? '代理离线，暂时无法下发动作' : busy ? `当前动作：${robotActionLabel(runningAction)}` : '可以下发新动作',
        tone: offline ? '' : busy ? 'tone-warn' : 'tone-success',
        small: true,
      }),
      renderCard({
        label: '运行模式',
        value: offline ? '—' : dryRun ? '演练' : '实机',
        hint: offline ? '—' : dryRun ? 'ROBOT_DRY_RUN=1，只记录不驱动舵机' : '舵机将真实动作，注意安全',
        tone: offline ? '' : dryRun ? 'tone-purple' : 'tone-warn',
        small: true,
      }),
      renderCard({
        label: '最近错误',
        value: offline ? '连接异常' : agent?.last_error ? '有' : '无',
        hint: offline ? robot.error?.message || '等待代理连接' : agent?.last_error || '暂无异常',
        tone: offline || agent?.last_error ? 'tone-danger' : 'tone-success',
        small: true,
      }),
    ].join('');
  }

  const statusHint = $('#robotStatusHint');
  if (statusHint) {
    if (offline) {
      statusHint.textContent = '机械臂未连接';
    } else {
      statusHint.textContent = [
        `状态 ${agent?.status || health.status || '—'}`,
        dryRun ? '演练模式' : '实机驱动',
        busy ? `正在执行 ${robotActionLabel(runningAction)}` : '空闲',
      ].join(' · ');
    }
  }

  renderRobotButtons();
  $$('#robotActionGrid [data-action]').forEach(button => {
    button.disabled = offline || busy || pending;
    button.classList.toggle('running', busy && button.dataset.action === runningAction);
  });

  const stopButton = $('#robotStopBtn');
  if (stopButton) stopButton.disabled = offline || pending;

  const reloadButton = $('#robotReloadBtn');
  if (reloadButton) reloadButton.disabled = pending;

  const message = $('#robotMsg');
  if (message) {
    if (robot.pending === 'load') {
      setFormMessage(message, '正在读取动作清单…');
    } else if (robot.pending === 'stop') {
      setFormMessage(message, '正在下发停止指令…');
    } else if (robot.pending) {
      setFormMessage(message, `正在下发「${robotActionLabel(robot.pending)}」…`);
    } else if (offline) {
      setFormMessage(message, robot.error ? robot.error.message : '代理不可用', 'error');
    } else if (busy) {
      setFormMessage(message, `执行中：${robotActionLabel(runningAction)}`, '');
    } else {
      setFormMessage(message, '就绪，可下发动作。', 'ok');
    }
  }
}

async function refreshRobot() {
  if (state.robot.inFlight) return;
  state.robot.inFlight = true;
  try {
    const [health, agent] = await Promise.all([api.robotHealth(), api.robotState()]);
    state.robot.health = health;
    state.robot.agent = agent;
    // 首次打开时代理可能离线，重连后用状态接口的实际动作替换备用清单。
    if (Array.isArray(agent?.actions) && agent.actions.length) {
      state.robot.actions = agent.actions;
      state.robot.actionsLoaded = true;
    }
    state.robot.error = null;
  } catch (error) {
    state.robot.health = null;
    state.robot.agent = null;
    state.robot.error = error;
  } finally {
    state.robot.inFlight = false;
  }
  renderRobot();
}

async function loadRobotActions(force = false) {
  if (state.robot.actionsLoaded && !force) return;
  state.robot.pending = 'load';
  renderRobot();
  try {
    const data = await api.robotActions();
    const actions = Array.isArray(data && data.actions) ? data.actions : [];
    state.robot.actions = actions.length ? actions : ROBOT_ACTION_FALLBACK;
    state.robot.actionsLoaded = true;
    state.robot.error = null;
  } catch (error) {
    state.robot.actions = state.robot.actions.length ? state.robot.actions : ROBOT_ACTION_FALLBACK;
    state.robot.error = error;
  } finally {
    state.robot.pending = '';
    renderRobot();
  }
}

/* ------------------------------ 手势识别 ------------------------------ */
function gesturePercent(value) {
  const num = Number(value);
  if (!Number.isFinite(num) || num <= 0) return '—';
  return `${(num > 1 ? num : num * 100).toFixed(1)}%`;
}

function renderGesture() {
  const gestureState = state.gesture;
  const sorting = gestureState.whiteBusy || state.vision.gestureSort;
  const status = String(gestureState.status || (gestureState.running ? 'RUNNING' : 'STOPPED')).toUpperCase();
  const running = gestureState.running || status === 'RUNNING' || status === 'STARTING';

  const badge = $('#gestureStatusBadge');
  if (badge) {
    badge.className = `badge badge-gesture-${status.toLowerCase()}`;
    badge.textContent = GESTURE_STATUS_LABELS[status] || status;
  }

  const fpsLabel = $('#gestureFps');
  if (fpsLabel) {
    fpsLabel.textContent = gestureState.fps === null ? 'fps —' : `fps ${gestureState.fps.toFixed(1)}`;
  }

  const statusHint = $('#gestureStatusHint');
  if (statusHint) {
    statusHint.textContent = gestureState.status
      ? running ? '板子摄像头识别中' : '未在识别'
      : '等待手势代理状态…';
  }

  const toggle = $('#gestureToggle');
  if (toggle) {
    toggle.textContent = running ? (gestureState.control?.enabled ? '关闭识别和控制' : '关闭识别') : '仅开启识别';
    toggle.disabled = Boolean(gestureState.pending || gestureState.controlPending || sorting);
    toggle.classList.toggle('danger', running);
  }

  const message = $('#gestureMsg');
  if (message) {
    if (sorting) {
      setFormMessage(message, '白区任务已接管摄像头，停止后可重新开启手势识别。');
    } else if (gestureState.pending === 'start') {
      setFormMessage(message, '正在开启识别…');
    } else if (gestureState.pending === 'stop') {
      setFormMessage(message, '正在关闭识别…');
    } else if (status === 'ERROR') {
      setFormMessage(message, '识别异常，请检查摄像头占用情况', 'error');
    } else {
      const activeText = gestureState.control?.enabled ? '手势控制已开启，识别后直接执行。' : '仅识别手势，机械臂不联动。';
      setFormMessage(message, running ? activeText : '识别未开启。', running ? 'ok' : '');
    }
  }

  const current = gestureState.gesture || null;
  const label = $('#gestureLabel');
  if (label) label.textContent = (current && (current.label || current.gesture_id)) || '—';
  const confidence = $('#gestureConfidence');
  if (confidence) confidence.textContent = current ? gesturePercent(current.confidence) : '—';
  const code = $('#gestureCode');
  if (code) code.textContent = `gesture_id：${(current && current.gesture_id) || '—'}`;
  const updated = $('#gestureUpdatedAt');
  if (updated) updated.textContent = current ? `更新于 ${formatClock(current.updated_at)}` : '尚未识别';

  const errorBox = $('#gestureError');
  if (errorBox) {
    const detail = gestureState.error || (status === 'ERROR' ? '手势代理返回异常状态' : '');
    if (detail) {
      errorBox.classList.remove('hidden');
      errorBox.innerHTML = `<strong>识别异常：</strong>${escapeHtml(detail)}<span>常见原因：摄像头被 Face.ipynb 等程序占用，需先释放摄像头后再重试。</span>`;
    } else {
      errorBox.classList.add('hidden');
      errorBox.textContent = '';
    }
  }

  const historyBox = $('#gestureHistory');
  if (historyBox) {
    const history = Array.isArray(current && current.history) ? current.history.slice() : [];
    history.sort((a, b) => new Date(b.at || 0).getTime() - new Date(a.at || 0).getTime());
    const list = history.slice(0, MAX_GESTURE_HISTORY);
    if (!list.length) {
      historyBox.innerHTML = '<p class="empty">暂无识别记录。</p>';
    } else {
      historyBox.innerHTML = list.map(item => `
        <span class="gesture-chip" title="${escapeHtml(formatTime(item.at))}">
          <b>${escapeHtml(item.label || item.gesture_id || '—')}</b>
          <span class="mono">${escapeHtml(item.gesture_id || '—')}</span>
          <em>${escapeHtml(gesturePercent(item.confidence))}</em>
        </span>`).join('');
    }
  }

  renderGestureControl(gestureState);
}

function renderGestureControl(gestureState) {
  const control = gestureState.control || null;
  const enabled = Boolean(control && control.enabled);

  const controlToggle = $('#gestureControlToggle');
  if (controlToggle) {
    controlToggle.textContent = enabled ? '关闭手势控制' : '开启手势控制';
    controlToggle.disabled = Boolean(gestureState.pending || gestureState.controlPending || gestureState.whiteBusy || state.vision.gestureSort);
    controlToggle.classList.toggle('primary', !enabled);
    controlToggle.classList.toggle('danger', enabled);
  }

  const controlState = $('#gestureControlState');
  if (controlState) {
    controlState.textContent = enabled
      ? `已开启 · 已触发 ${control.count || 0} 次`
      : control ? '未开启' : '等待数据…';
  }

  const controlMsg = $('#gestureControlMsg');
  if (controlMsg) {
    if (gestureState.controlPending === 'start') {
      setFormMessage(controlMsg, '正在开启手势控制…');
    } else if (gestureState.controlPending === 'stop') {
      setFormMessage(controlMsg, '正在关闭手势控制…');
    } else if (!control) {
      setFormMessage(controlMsg, '');
    } else if (enabled) {
      setFormMessage(controlMsg,
        `识别到手势即执行，最小置信度 ${control.min_confidence ?? '—'}，同一手势冷却 ${control.cooldown_s ?? '—'} 秒`, 'ok');
    } else {
      setFormMessage(controlMsg, '开启后手势会直接驱动机械臂，请确认动作范围内无人。');
    }
  }

  const mappingBox = $('#gestureMap');
  if (mappingBox) {
    const mapping = Array.isArray(control && control.mapping) ? control.mapping : [];
    mappingBox.innerHTML = mapping.length
      ? mapping.map(item => `
        <span class="gesture-chip" title="${escapeHtml(item.action)}">
          <b>${escapeHtml(item.gesture_label || item.gesture_id)}</b>
          <span class="mono">${escapeHtml(item.action_label || item.action)}</span>
        </span>`).join('')
      : '<p class="empty">等待联动配置…</p>';
  }

  const lastBox = $('#gestureControlLast');
  if (lastBox) {
    const last = control && control.last;
    lastBox.textContent = last
      ? `最近触发：${last.gesture_label || last.gesture_id} → ${last.action_label || last.action}（置信度 ${gesturePercent(last.confidence)}，${formatClock(last.at)}）`
      : '最近触发：—';
  }
}

async function refreshGesture() {
  const gestureState = state.gesture;
  if (gestureState.inFlight) return;
  gestureState.inFlight = true;
  try {
    const data = await api.gestureStatus();
    if (data) {
      gestureState.status = String(data.status || '').toUpperCase() || gestureState.status;
      gestureState.running = typeof data.running === 'boolean' ? data.running : gestureState.status === 'RUNNING';
      gestureState.error = data.error || null;
      const fps = Number(data.fps);
      gestureState.fps = data.fps === null || data.fps === undefined || !Number.isFinite(fps) ? null : fps;
      gestureState.gesture = data.gesture || null;
      gestureState.control = data.control || null;
      gestureState.whiteBusy = data.white_busy === true;
      // Only follow an active board action. A PEACE classification or an old
      // history entry must never start a second camera or issue a movement.
      if (state.view === 'gesture') {
        const vision = state.vision;
        const handoff = data.sort_active === true && !vision.gestureSort;
        vision.gestureSort = data.sort_active === true;
        if (handoff) {
          clearGestureFrame();
          clearVisionFrame();
          vision.camera = null;
          vision.robot = null;
          vision.message = '';
          vision.autoSort.status = '';
          switchView('vision');
          $('#gestureSortStatus').scrollIntoView({ block: 'nearest' });
          toast('已识别剪刀手，请立即撤手并远离机械臂。', 'info');
        }
      }
    }
  } catch (error) {
    gestureState.error = error.message || '手势状态获取失败';
  } finally {
    gestureState.inFlight = false;
  }
  renderGesture();
}

async function loadGestureFrame() {
  const gestureState = state.gesture;
  if (gestureState.frameLoading || !gestureState.running || gestureState.whiteBusy || state.vision.gestureSort) return;
  gestureState.frameLoading = true;
  try {
    const response = await fetch(api.gestureFrameUrl(), { cache: 'no-store' });
    if (response.status === 204) return;
    if (!response.ok) throw new Error(`画面获取失败（HTTP ${response.status}）`);
    const blob = await response.blob();
    if (!blob?.size || state.view !== 'gesture' || !gestureState.running || gestureState.whiteBusy || state.vision.gestureSort) return;
    const url = URL.createObjectURL(blob);
    const previous = gestureState.frameUrl;
    gestureState.frameUrl = url;
    const image = $('#gesturePreview');
    if (image) {
      image.src = url;
      image.hidden = false;
    }
    const placeholder = $('#gesturePlaceholder');
    if (placeholder) placeholder.hidden = true;
    if (previous) URL.revokeObjectURL(previous);
  } catch {
    // 单帧失败不打断轮询，下一轮自动重试
  } finally {
    gestureState.frameLoading = false;
  }
}

function clearGestureFrame() {
  const gestureState = state.gesture;
  if (gestureState.frameUrl) {
    URL.revokeObjectURL(gestureState.frameUrl);
    gestureState.frameUrl = '';
  }
  const image = $('#gesturePreview');
  if (image) {
    image.removeAttribute('src');
    image.hidden = true;
  }
  const placeholder = $('#gesturePlaceholder');
  if (placeholder) placeholder.hidden = false;
}

function startGesturePolling() {
  stopGesturePolling();
  if (state.view !== 'gesture') return;
  const shouldPoll = () => state.view === 'gesture' && !document.hidden &&
    (state.autoRefresh || state.gesture.control?.enabled || state.gesture.whiteBusy || state.vision.gestureSort);
  refreshGesture();
  loadGestureFrame();
  state.gesture.latestTimer = setInterval(() => {
    if (!shouldPoll()) return;
    refreshGesture();
  }, GESTURE_POLL_INTERVAL);
  state.gesture.frameTimer = setInterval(() => {
    if (!shouldPoll()) return;
    loadGestureFrame();
  }, GESTURE_FRAME_INTERVAL);
}

function stopGesturePolling() {
  const gestureState = state.gesture;
  if (gestureState.latestTimer) {
    clearInterval(gestureState.latestTimer);
    gestureState.latestTimer = null;
  }
  if (gestureState.frameTimer) {
    clearInterval(gestureState.frameTimer);
    gestureState.frameTimer = null;
  }
}

/* ------------------------------ 垃圾分拣 ------------------------------ */
function baseDistance(item) {
  const xy = item?.xy_mm;
  return Array.isArray(xy) && xy.length === 2 && xy.every(Number.isFinite)
    ? Math.hypot(...xy) : Infinity;
}

function visionDetections(latest) {
  const detection = latest && latest.detection ? latest.detection : null;
  if (!detection) return [];
  if (Array.isArray(detection.detections)) return detection.detections;
  return detection.class_id ? [detection] : [];
}

// Keep display history separate from the raw results used by the robot.
function stabilizeVision(vision, latest, now) {
  if (!vision.camera?.running || latest?.stale) {
    vision.tracks = [];
    return latest;
  }
  const remaining = (vision.tracks || []).filter(t => now - t.seen < 1100);
  const tracks = [];
  for (const item of visionDetections(latest)) {
    if (!Array.isArray(item.bbox_px)) continue;
    const [x, y, w, h] = item.bbox_px;
    let best = -1, score = 0.2;
    remaining.forEach(({ item: old }, i) => {
      const [a, b, c, d] = old.bbox_px;
      const overlap = Math.max(0, Math.min(x+w, a+c) - Math.max(x,a))
        * Math.max(0, Math.min(y+h, b+d) - Math.max(y,b));
      const iou = overlap / (w*h + c*d - overlap);
      if (iou > score) { best = i; score = iou; }
    });
    const previous = best < 0 ? null : remaining.splice(best, 1)[0];
    if (previous && previous.item.class_id === item.class_id) {
      // Reject one abrupt resize, but follow sustained changes.
      if (score < 0.55 && !previous.pending) {
        tracks.push({ ...previous, pending: true });
        continue;
      }
      const bbox = item.bbox_px.map((v, i) =>
        Math.round(v * 0.45 + previous.item.bbox_px[i] * 0.55));
      tracks.push({ seen: now, item: { ...item, bbox_px: bbox,
        center_px: [Math.round(bbox[0]+bbox[2]/2), Math.round(bbox[1]+bbox[3]/2)] } });
    } else {
      tracks.push({ seen: now, item });
    }
  }
  vision.tracks = tracks.concat(remaining);
  const detections = vision.tracks.map(t => t.item);
  if (!detections.length) return latest;
  return { ...latest, detection: { ...detections[0], detections,
    model: latest?.detection?.model || vision.latest?.detection?.model } };
}

function drawVisionDetections(detections) {
  const image = $('#visionPreview');
  const canvas = $('#visionOverlay');
  if (!canvas) return;
  const ctx = canvas.getContext('2d');
  if (!ctx) return;
  if (!image || image.hidden || !image.naturalWidth || !image.naturalHeight) {
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    return;
  }
  if (canvas.width !== image.naturalWidth) canvas.width = image.naturalWidth;
  if (canvas.height !== image.naturalHeight) canvas.height = image.naturalHeight;
  ctx.clearRect(0, 0, canvas.width, canvas.height);
  const white = state.vision.display?.frame || state.vision.camera?.white;
  if (white?.fresh && white.outline?.length) {
    ctx.save();
    ctx.scale(canvas.width / 640, canvas.height / 480);
    const polygon = points => {
      ctx.beginPath();
      points.forEach(([x,y],i) => i ? ctx.lineTo(x,y) : ctx.moveTo(x,y));
      ctx.closePath();
    };
    if (white.pose?.ok === false && white.pose.reference?.length === 4) {
      ctx.save();
      polygon(white.pose.reference);
      ctx.setLineDash([6,4]);
      ctx.strokeStyle = '#ffb000';
      ctx.lineWidth = 2;
      ctx.stroke();
      ctx.restore();
    }
    polygon(white.outline);
    ctx.strokeStyle = '#00e3c1';
    ctx.lineWidth = 3;
    ctx.stroke();
    ctx.clip();
    if (white.unreachable?.length) {
      polygon(white.unreachable);
      ctx.fillStyle = 'rgba(216,39,61,.31)';
      ctx.fill();
      ctx.strokeStyle = '#b82439';
      ctx.setLineDash([7,5]);
      ctx.stroke();
    }
    if (white.stack?.seam_px && !white.moving) {
      const [x, y] = white.stack.seam_px;
      polygon([[x-35,y],[x+35,y]]);
      ctx.strokeStyle = '#a855f7';
      ctx.lineWidth = 3;
      ctx.stroke();
    }
    ctx.restore();
  }
  if (!detections?.length && white?.fresh && white.preview && !white.moving) {
    detections = [{...white.preview, previewOnly:true}];
  }
  if (!Array.isArray(detections) || !detections.length) return;

  const lineWidth = Math.max(2, Math.round(canvas.width / 320));
  const fontSize = Math.max(12, Math.round(canvas.width / 45));
  ctx.textBaseline = 'top';
  ctx.font = `600 ${fontSize}px system-ui, -apple-system, sans-serif`;

  detections.forEach(item => {
    const bbox = Array.isArray(item.bbox_px) ? item.bbox_px.map(Number) : null;
    if (!bbox || bbox.length < 4) return;
    const [x, y, width, height] = bbox;
    if (![x, y, width, height].every(Number.isFinite) || width <= 0 || height <= 0) return;
    const color = VISION_CLASS_COLORS[item.class_id] || '#868e96';
    ctx.strokeStyle = color;
    ctx.lineWidth = lineWidth;
    if (item.previewOnly) ctx.setLineDash([7,5]);
    ctx.strokeRect(x, y, width, height);
    ctx.setLineDash([]);
    if (item.grasp_px) {
      ctx.save();
      ctx.beginPath();
      ctx.arc(...item.grasp_px, 7, 0, 2*Math.PI);
      ctx.fillStyle = item.reachable ? '#007b68' : '#c62440';
      ctx.fill();
      ctx.lineWidth = 3;
      ctx.strokeStyle = '#fff';
      ctx.stroke();
      ctx.restore();
    }

    const confidence = typeof item.confidence === 'number'
      ? ` ${(item.confidence * 100).toFixed(0)}%`
      : '';
    const label = (item.previewOnly ? '仅预览 ' : '') + classLabel(item.class_id) + confidence;
    const labelHeight = fontSize + 8;
    const labelWidth = ctx.measureText(label).width + 10;
    const labelY = y - labelHeight >= 0 ? y - labelHeight : y;
    ctx.fillStyle = color;
    ctx.fillRect(x, labelY, labelWidth, labelHeight);
    ctx.fillStyle = '#fff';
    ctx.fillText(label, x + 5, labelY + 4);
  });
}

import { updatePoseReview, whiteDisplay, poseHistory } from './pose-review.js';
import { resumeProblem } from './sort-resume.js';

import { bindGrip } from './grip.js';
const renderGrip = bindGrip($('#gripDecision'), $('#visionStopBtn'), $$('[data-grip]'),
  api.runRobotAction, refreshVision, message => toast(message, 'error'));

function renderVision() {
  const vision = state.vision;
  renderGrip(state.view === 'vision' && vision.robot?.busy ? vision.robot.last_sort : null);
  const sorting = vision.gestureSort;
  const camera = vision.camera || {};
  const running = Boolean(camera.running);
  const ready = String(camera.camera || '').toUpperCase() === 'READY';

  const badge = $('#visionStatusBadge');
  if (badge) {
    badge.className = `badge ${ready ? 'badge-gesture-running' : running ? 'badge-gesture-starting' : 'badge-gesture-stopped'}`;
    badge.textContent = ready ? '摄像头已就绪' : running ? '启动中' : sorting ? '切换中' : '未开启';
  }

  const white = camera.white;
  updateReview(running && ready && !camera.error && vision.robot && !vision.robot.busy ? white : null);
  const phase = vision.message || camera.error || white?.phase || white?.error
    || (running ? '等待白框内的稳定目标' : '正在切换摄像头，请立即撤手');
  $('#gestureSortStatus').hidden = !sorting;
  $('#gestureSortPhase').textContent = sorting
    ? phase + (vision.robot ? ` · 已复核移走 ${vision.robot.auto_cycles || 0} 件` : '')
    : '';
  $('#visionPlaceholder').textContent = sorting ? phase : '暂无画面，请开启摄像头';
  $('#visionMsg').textContent = vision.message || '';
  const hint = $('#visionHint');
  if (hint) {
    hint.textContent = sorting ? '请保持本页可见，运行或等待时请勿伸手'
      : camera.error
      ? `摄像头异常：${camera.error}`
      : !running ? '点击「开启摄像头」启动画面'
      : white?.phase || white?.error || (white?.outline?.length ? '白区已定位' : '等待白区定位');
  }

  const toggle = $('#visionToggle');
  if (toggle) {
    toggle.disabled = Boolean(sorting || vision.inFlight || !vision.robot || vision.robot.busy || vision.autoSort.pending);
    toggle.textContent = running ? '关闭摄像头' : sorting ? '正在切换摄像头' : '开启摄像头并自动回位';
  }

  const latest = vision.latest || {};
  const shown = vision.display?.frame || white;
  const redPreview = shown?.stack?.detection?.source === 'red_battery' && shown.stack.layers === 3;
  const stackTop = shown?.fresh && (shown.stack?.ready || redPreview) && shown.stack?.detection;
  const rawDetection = stackTop || latest.detection || null;
  const detections = stackTop ? [stackTop] : visionDetections(latest);
  const detection = detections.length ? rawDetection : null;

  const countEl = $('#visionCount');
  if (countEl) {
    countEl.hidden = detections.length === 0;
    countEl.textContent = detections.length ? `识别到 ${detections.length} 个目标` : '';
  }
  vision.overlay = detections;
  drawVisionDetections(detections);

  const classEl = $('#visionClass');
  if (classEl) {
    classEl.textContent = detection
      ? classLabel(detection.class_id)
      : white?.fresh && white.preview ? previewText(white)
      : latest.stale ? '目标已离开' : '无目标';
  }
  const confidenceEl = $('#visionConfidence');
  if (confidenceEl) {
    confidenceEl.textContent = detection && typeof detection.confidence === 'number'
      ? `${(detection.confidence * 100).toFixed(1)}%`
      : '—';
  }
  const centerEl = $('#visionCenter');
  if (centerEl) {
    centerEl.textContent = detection && Array.isArray(detection.center_px)
      ? `(${detection.center_px[0]}, ${detection.center_px[1]})`
      : '—';
  }
  const inferenceEl = $('#visionInference');
  if (inferenceEl) inferenceEl.textContent = formatDuration(detection && detection.inference_ms);

  const listEl = $('#visionList');
  if (listEl) {
    listEl.innerHTML = detections.length
      ? detections
        .slice()
        .sort((a, b) => baseDistance(a) - baseDistance(b))
        .map(item => {
          const color = VISION_CLASS_COLORS[item.class_id] || '#868e96';
          const confidence = typeof item.confidence === 'number'
            ? `${(item.confidence * 100).toFixed(1)}%`
            : '—';
          const mm = baseDistance(item);
          const distance = Number.isFinite(mm) ? `距底座 ${mm.toFixed(1)} mm · ` : '';
          return `<li><span class="vision-dot" style="background:${color}"></span>`
            + `<span class="vision-list-label">${escapeHtml(classLabel(item.class_id))}</span>`
            + `<span class="vision-list-conf">${distance}${escapeHtml(item.reason || '')} ${confidence}</span></li>`;
        })
        .join('')
      : '';
  }

  const ageEl = $('#visionAge');
  if (ageEl) {
    ageEl.textContent = vision.display?.held ? '更新中 · 上帧预览' : typeof latest.age_ms === 'number'
      ? `${(latest.age_ms / 1000).toFixed(1)} s 前更新`
      : '暂无识别结果';
  }

  const auto = vision.autoSort;
  const robot = vision.robot;
  const idle = !sorting && running && white?.enabled && robot && !robot.busy && !auto.pending && !robot.voice_control?.enabled;
  $('#whiteView').disabled = !idle;
  const review = vision.poseReview;
  const poseBlocked = review?.pending || white?.pose?.ok === false || (white?.unified_sort && white?.pose?.ok !== true);
  $('#poseCheck').disabled = !idle || vision.checkingPose || !white?.unified_sort;
  $('#poseCheck').textContent = vision.checkingPose ? '正在复核…' : '仅复核画面';
  const canReturn = Boolean(idle && white.auto_return && white.fresh && !white.error &&
    white.outline?.length && white.stack?.steady && review?.bad >= 5 &&
    white.pose?.ok === false && white.pose.error_px <= (white.pose.return_limit_px ?? 31) && state.autoRefresh);
  const enabled = idle && (!poseBlocked || canReturn) && white?.fresh && !white.error;
  const stack = shown?.fresh ? shown.stack : null;
  const layers = Number.isInteger(stack?.layers) ? stack.layers : null;
  const flatGroup = layers === 1 && !stack.blocked && !stack.ready && detections.length > 1;
  $('#stackLayers').textContent = flatGroup ? '多块平铺 · 单层'
    : '堆叠识别 · ' + (layers ? layers + ' 层' : '待确认');
  $('#stackDetail').textContent = robot?.action === 'white_stack'
    ? (white?.phase || '逐层分拣中')
    : flatGroup ? ''
    : stack?.ready ? '顶层 · ' + classLabel(stack.top)
    : stack?.blocked && !layers ? stack.reason || '等待确认堆叠高度'
    : stack && !layers ? stack.reason || '正在寻找积木接缝，请保持积木叠齐、静止'
    : stack?.reason || (running || sorting ? '等待板端层数识别' : '开启相机后识别 1–4 层');
  $('#stackSort').disabled = !(enabled && stack?.ready && state.autoRefresh);
  const sortingStack = robot?.action === 'white_stack';
  $('#stackSort').textContent = sortingStack ? '自动分拣中' : '开启自动逐层分拣';
  $('#stackGuide').textContent = sorting || sortingStack
    ? '运行中请勿伸手。'
    : !state.autoRefresh ? '逐层分拣需开启自动刷新。' : '';
  if (vision.display?.held) {
    $('#stackGuide').textContent = '正在获取新画面，上一帧仅供预览。';
  } else if (idle && poseBlocked) {
    const pose = white.pose;
    const offset = Number.isFinite(pose?.error_px) ? `白框偏移 ${pose.error_px} 像素，上限 ${pose.limit_px} 像素。` : '';
    const persistent = review?.bad >= 5;
    const status = canReturn ? '启动分拣时自动回位' : persistent ? '白框持续偏移' : '复核观察位 ' + (review?.good || 0) + '/3';
    if (hint) hint.textContent = status;
    $('#stackGuide').textContent = offset + (persistent && !canReturn ? '请检查相机和底座位置。' : '');
  }
  $('#whiteOnce').disabled = !(idle && ready);
  const autoBtn = $('#visionAutoSortBtn');
  autoBtn.hidden = sorting;
  autoBtn.disabled = !auto.running && !(idle && ready && state.autoRefresh);
  autoBtn.textContent = auto.running ? '关闭连续分拣' : '连续分拣';
  autoBtn.className = auto.running ? 'btn danger' : 'btn';
  const target = $('#whiteTarget');
  target.textContent = white?.moving ? white.phase
    : white?.error || (white?.xy_mm
      ? `抓取点 X ${white.xy_mm[0]} · Y ${white.xy_mm[1]} mm　${white.reason || '预计可达'}`
      : white?.reason || (white?.outline?.length ? '暂无稳定目标' : '等待白区定位'));
  target.classList.toggle('blocked', Boolean(white?.reason || white?.error));
  if (stack?.ready && layers > 1) {
    target.textContent = `堆叠底座 X ${stack.xy_mm[0]} · Y ${stack.xy_mm[1]} mm，先抓第 ${layers} 层`;
    target.classList.remove('blocked');
  }
  const last = robot?.last_sort;
  if (vision.display?.held) {
    target.textContent = '正在更新坐标，等待新帧复核';
    target.classList.remove('blocked');
  } else if (idle && poseBlocked) {
    target.textContent = white.error || (Number.isFinite(white.pose?.error_px)
      ? `观察位复核 ${review?.good || 0}/3 · 白框偏移 ${white.pose.error_px} 像素，上限 ${white.pose.limit_px} 像素。分拣时先复核，通过后才下探`
      : '暂不可抓取 · 等待新的白框定位画面');
    target.classList.add('blocked');
    if (canReturn) target.textContent = '需要自动回位 · 确认分拣后回位并重新识别，复核失败将停止';
  } else if (enabled && Number.isFinite(white.forward_mm) && white.reachable) {
    target.textContent += ` · 远端已重新规划，前伸 ${white.forward_mm} mm，抓空后自动复核`;
  }
  const decision = $('#pickDecision');
  const ask = !robot?.busy && last?.confirm_id && last.confirm_id !== vision.dismissedPick;
  if ((!ask || state.view !== 'vision') && decision.open) decision.close();
  if (ask) {
    const singleFallback = last.resume === 'white_stack' && white?.fresh &&
      !vision.display?.held && layers === 1 && !stack.blocked && !stack.ready &&
      detections.length === 1 && detections[0].reachable;
    $('#pickReason').textContent = last.error + (singleFallback
      ? ' 当前为单层，请结束本次任务后选择「分拣一次」。' : '');
    $('#pickContinue').disabled = auto.pending;
    $('#pickContinue').dataset.confirmId = last.confirm_id;
    $('#pickContinue').textContent = {white_once:'再分拣一次',white_auto:'继续连续分拣',white_stack:'继续逐层分拣'}[last.resume] || '继续分拣';
    if (state.view === 'vision' && !decision.open) decision.showModal();
  }
  $('#visionSortHint').textContent = sorting
    ? '白框清空后仍会等待目标。需要调整积木时，请先停止分拣并确认机械臂完全静止。'
    : robot?.busy ? `${white?.phase || '机械臂执行中'} · 已复核移走 ${robot.auto_cycles || 0} 件`
    : auto.status || (poseHistory(last?.error, enabled && !poseBlocked) || (last?.removed ? `原位已清空 · ${classLabel(last.class_id)}，请核对是否入筐。`
    : '确认人员已离开活动范围、料筐就位后再分拣。'));
}

async function refreshVision() {
  const vision = state.vision;
  if (vision.inFlight) return;
  const wasSorting = vision.gestureSort;
  vision.inFlight = true;
  try {
    const [data, robot] = await Promise.all([
      api.visionStatus(),
      api.robotState().catch(() => null),
    ]);
    // A request from an earlier visit must not undo a later camera handoff.
    if (wasSorting !== vision.gestureSort) return;
    if (data) {
      vision.camera = data.camera || null;
      const white = data.camera?.white;
      const now = performance.now();
      vision.display = whiteDisplay(vision.display, white, now,
        robot && vision.camera?.running && vision.camera.camera === 'READY' && !vision.camera.error);
      // A poll between inferences neither confirms nor invalidates a pose.
      // Only a new, fresh board frame may advance the counter.
      if (!vision.display?.held) vision.poseReview = updatePoseReview(vision.poseReview, white, now);
      const frame = vision.display?.frame;
      vision.latest = white ? {
        detection: frame?.detections?.length ? frame : null,
        age_ms: white.age_ms, stale: false,
      } : stabilizeVision(vision, data.latest, performance.now());
      vision.stale = Boolean(data.latest && data.latest.stale);
    }
    vision.robot = robot;
    vision.autoSort.running = robot?.action === 'white_auto';
    if (robot) {
      vision.gestureSort = robot.action === 'white_gesture';
      if (wasSorting && !vision.gestureSort) {
        vision.autoSort.status = robot.last_error || robot.last_sort?.error
          || `剪刀手分拣已结束 · 已复核移走 ${robot.auto_cycles || 0} 件，请核对入筐情况。`;
      }
    }
    vision.message = !robot && vision.gestureSort ? '正在核对机械臂状态，请勿靠近' : '';
  } catch (error) {
    vision.camera = null;
    vision.poseReview = null;
    vision.display = null;
    vision.latest = null;
    vision.robot = null;
    vision.autoSort.running = false;
    vision.message = error.message || '视觉状态获取失败';
  } finally {
    vision.inFlight = false;
  }
  renderVision();
}

async function runWhiteAction(action) {
  const vision = state.vision;
  const auto = vision.autoSort;
  if (auto.pending || vision.gestureSort) return;
  if (action === 'white_auto' && auto.running) {
    $('#visionStopBtn').click();
    return;
  }
  const name = {white_stack:'逐层分拣（仅限 29 mm 积木，请确认层数、顶层类别和底座位置正确）',white_auto:'连续分拣',white_once:'单次分拣',white_view:'返回观察位'}[action];
  const label = name;
  const message = action === 'white_stack'
    ? '开启后将按最新层数自动抓取，无需再次确认。请确认使用 29 mm 积木、料筐就位、人员已离开活动范围。运行中请勿伸手。'
    : `${label}会让机械臂移动。请确认活动范围内无人、无障碍物，料筐已就位。`;
  const retryNotice = ' 必要时会先自动回到观察位并重新识别。请确认夹爪空置。回位时肩关节可能分步微调，每次 1°，最多两次。' +
    (action === 'white_auto' ? ' 连续分拣中若白框轻微偏移，每轮最多额外回位一次，期间请勿伸手。' : '') +
    (action === 'white_view' ? '' : ' 目标仍在原位时会自动重试一次，期间请勿伸手。');
  if (!window.confirm(message + retryNotice)) return;
  const previousPrompt = vision.robot?.last_sort?.confirm_id;
  auto.pending = true;
  auto.status = '';
  try {
    renderVision();
    await api.runRobotAction(action);
    if (previousPrompt && previousPrompt === vision.robot?.last_sort?.confirm_id) {
      vision.dismissedPick = previousPrompt;
      $('#pickDecision').close();
    }
    toast(`已提交${label}`);
  } catch (error) {
    auto.status = error.message;
    if ($('#pickDecision').open) window.alert(error.message);
    toast(error.message, 'error');
  } finally {
    auto.pending = false;
    await refreshVision();
  }
}

async function loadVisionFrame() {
  const vision = state.vision;
  if (vision.frameLoading || (vision.gestureSort && !vision.camera?.running)) return;
  vision.frameLoading = true;
  try {
    const response = await fetch(api.visionFrameUrl(), { cache: 'no-store' });
    if (response.status === 204) return;
    if (!response.ok) throw new Error(`画面获取失败（HTTP ${response.status}）`);
    const blob = await response.blob();
    if (!blob?.size || state.view !== 'vision' || (vision.gestureSort && !vision.camera?.running)) return;
    const url = URL.createObjectURL(blob);
    const previous = vision.frameUrl;
    vision.frameUrl = url;
    const image = $('#visionPreview');
    if (image) {
      image.onload = () => drawVisionDetections(vision.overlay);
      image.src = url;
      image.hidden = false;
    }
    const placeholder = $('#visionPlaceholder');
    if (placeholder) placeholder.hidden = true;
    if (previous) URL.revokeObjectURL(previous);
  } catch {
    // 单帧失败不打断轮询
  } finally {
    vision.frameLoading = false;
  }
}

function clearVisionFrame() {
  state.vision.display = null;
  state.vision.overlay = [];
  state.vision.tracks = [];
  state.vision.latest = null;
  const vision = state.vision;
  if (vision.frameUrl) {
    URL.revokeObjectURL(vision.frameUrl);
    vision.frameUrl = '';
  }
  const image = $('#visionPreview');
  if (image) {
    image.removeAttribute('src');
    image.hidden = true;
  }
  const canvas = $('#visionOverlay');
  if (canvas) {
    const ctx = canvas.getContext('2d');
    if (ctx) ctx.clearRect(0, 0, canvas.width, canvas.height);
  }
  const countEl = $('#visionCount');
  if (countEl) {
    countEl.hidden = true;
    countEl.textContent = '';
  }
  const listEl = $('#visionList');
  if (listEl) listEl.innerHTML = '';
  const placeholder = $('#visionPlaceholder');
  if (placeholder) placeholder.hidden = false;
}

function startVisionPolling() {
  stopVisionPolling();
  if (state.view !== 'vision') return;
  // /vision/status is also the board's watchdog during a gesture sort.
  const shouldPoll = () => state.view === 'vision' && !document.hidden &&
    (state.autoRefresh || state.vision.gestureSort || state.vision.robot?.busy);
  if (!document.hidden) refreshVision();
  if (shouldPoll()) loadVisionFrame();
  state.vision.latestTimer = setInterval(() => {
    if (!shouldPoll()) return;
    refreshVision();
  }, VISION_POLL_INTERVAL);
  state.vision.frameTimer = setInterval(() => {
    if (!shouldPoll()) return;
    loadVisionFrame();
  }, VISION_FRAME_INTERVAL);
}

function stopVisionPolling() {
  const vision = state.vision;
  if (vision.latestTimer) {
    clearInterval(vision.latestTimer);
    vision.latestTimer = null;
  }
  if (vision.frameTimer) {
    clearInterval(vision.frameTimer);
    vision.frameTimer = null;
  }
}

/* ------------------------------ 语音识别 ------------------------------ */
async function refreshVoice() {
  const voice = state.voice;
  if (voice.polling || voice.actionPending) return;
  voice.polling = true;
  const revision = voice.revision;
  const [mic, control] = await Promise.allSettled([api.voiceStatus(), api.voiceControlStatus()]);
  voice.polling = false;
  if (revision !== voice.revision) return;
  voice.status = mic.value || null;
  voice.control = control.value || null;
  renderVoice();
}

function voiceActionLabel(voice, item) {
  const text = (item?.text || '').replace(/[，。！？、\s]/g, '');
  return voice.control?.mapping?.find(m => m.keywords.includes(text))?.label || item?.command || '';
}

function voiceStateName(data) {
  if (!data) return 'disconnected';
  return data.state || (data.running ? 'listening' : 'stopped');
}

function renderVoice() {
  const voice = state.voice;
  const data = voice.status;
  const stateName = voiceStateName(data);
  const running = Boolean(data && (data.running || stateName === 'starting' || stateName === 'listening'));
  const muted = Boolean(data && data.muted);

  const badge = $('#voiceStatusBadge');
  if (badge) {
    const tone = stateName === 'listening'
      ? 'badge-gesture-running'
      : stateName === 'starting'
        ? 'badge-gesture-starting'
        : 'badge-gesture-stopped';
    badge.className = `badge ${tone}`;
    badge.textContent = stateName === 'listening'
      ? muted ? '已静音' : '正在听'
      : stateName === 'starting'
        ? '正在启动'
        : stateName === 'error'
          ? '识别异常'
          : '未开启';
  }

  const toggle = $('#voiceToggle');
  if (toggle) {
    toggle.disabled = voice.actionPending;
    toggle.textContent = voice.actionPending
      ? '处理中…'
      : running ? '关闭语音识别' : '开启语音识别';
  }

  const control = $('#voiceControlToggle');
  const enabled = Boolean(voice.control?.enabled);
  if (control) {
    control.disabled = voice.actionPending || (!enabled && (!voice.control || stateName !== 'listening'));
    control.textContent = enabled ? '关闭语音控制' : '开启语音控制';
    control.className = enabled ? 'btn danger' : 'btn';
    control.setAttribute('aria-pressed', String(enabled));
  }
  const action = $('#voiceAction');
  if (action) {
    const last = voice.control?.last;
    action.textContent = !voice.control ? '无法确认控制状态，请检查 Java 后端和板子连接。'
      : (enabled ? '语音控制已开启，离开页面后仍有效。' : '语音控制已关闭。')
        + (last ? ' 上次反馈 ' + formatClock(last.time) + ' · ' + last.detail : '');
  }

  const latest = data && data.latest ? data.latest : null;
  const textEl = $('#voiceText');
  if (textEl) textEl.textContent = latest && latest.text ? latest.text : '';

  const placeholder = $('#voicePlaceholder');
  if (placeholder) {
    let message = '尚未开始识别。';
    if (!data) message = '语音服务未连接。';
    else if (stateName === 'starting') message = '正在加载语音模型（约 6 秒）…';
    else if (stateName === 'listening') {
      message = muted
        ? '麦克风已静音，请重新开启识别。'
        : '正在听，请说话…';
    }
    else if (stateName === 'error') message = '识别异常，请查看下方错误信息。';
    placeholder.textContent = message;
    placeholder.hidden = Boolean(latest && latest.text);
  }

  const commandEl = $('#voiceCommand');
  if (commandEl) {
    const label = voiceActionLabel(voice, latest);
    commandEl.className = label ? 'voice-command matched' : 'voice-command';
    commandEl.textContent = label || (latest?.text ? '语音记录' : '—');
  }

  const confidenceEl = $('#voiceConfidence');
  if (confidenceEl) {
    confidenceEl.textContent = latest && typeof latest.confidence === 'number'
      ? `置信度 ${(latest.confidence * 100).toFixed(0)}%`
      : '—';
  }
  const timeEl = $('#voiceTime');
  if (timeEl) timeEl.textContent = latest && latest.timestamp ? formatClock(latest.timestamp) : '—';

  const messageEl = $('#voiceMsg');
  if (messageEl) {
    messageEl.textContent = (data && data.error) || voice.message || '';
  }

  const history = data && Array.isArray(data.history) ? data.history : [];
  const historyEl = $('#voiceHistory');
  if (historyEl) {
    historyEl.innerHTML = history.length
      ? history.map(item => {
        const time = item.timestamp ? formatClock(item.timestamp) : '';
        const name = voiceActionLabel(voice, item);
        const label = name ? `<span class="voice-hit">${escapeHtml(name)}</span>` : '';
        return `<li><span class="voice-history-text">${escapeHtml(item.text || '')}</span>`
          + `${label}<span class="voice-history-time">${time}</span></li>`;
      }).join('')
      : '<li class="empty">暂无识别记录。</li>';
  }
  const historyCount = $('#voiceHistoryCount');
  if (historyCount) historyCount.textContent = `${history.length} 条`;
}

function startVoicePolling() {
  stopVoicePolling();
  refreshVoice();
  state.voice.timer = setInterval(() => {
    if (state.view !== 'voice' || !state.autoRefresh || document.hidden) return;
    refreshVoice();
  }, 500);
}

function stopVoicePolling() {
  if (state.voice.timer) {
    clearInterval(state.voice.timer);
    state.voice.timer = null;
  }
}

function bindVoiceControls() {
  async function changeVoice(controlOnly) {
    const voice = state.voice;
    if (voice.actionPending) return;
    voice.revision = (voice.revision || 0) + 1;
    voice.actionPending = true;
    voice.message = '';
    renderVoice();
    try {
      const stateName = voiceStateName(voice.status);
      if (controlOnly) {
        if (voice.control?.enabled) await api.voiceControlStop();
        else if (stateName === 'listening' && voice.control) {
          await api.voiceControlStart();
        }
      } else if (voice.status?.running || ['starting', 'listening'].includes(stateName)) {
        try {
          if (voice.control?.enabled !== false) await api.voiceControlStop();
        } finally {
          await api.voiceStop();
        }
      } else {
        if (voice.control?.enabled) await api.voiceControlStop();
        await api.voiceStart();
        await api.voiceUnmute();
      }
    } catch (error) {
      voice.message = error.message || '语音操作失败';
    } finally {
      voice.actionPending = false;
      await refreshVoice();
    }
  }
  $('#voiceToggle')?.addEventListener('click', () => changeVoice(false));
  $('#voiceControlToggle')?.addEventListener('click', () => changeVoice(true));
}

function bindVisionControls() {
  const toggle = $('#visionToggle');
  if (toggle) {
    toggle.addEventListener('click', async () => {
      const vision = state.vision;
      if (vision.inFlight || vision.gestureSort || vision.robot?.busy) return;
      const running = Boolean(vision.camera && vision.camera.running);
      vision.inFlight = true;
      renderVision();
      try {
        if (running) {
          await api.visionCameraStop();
          clearVisionFrame();
          toast('已关闭摄像头');
        } else {
          if (!window.confirm('开启摄像头会移动机械臂回到观察位，肩关节可能分步微调，每次 1°，最多两次。请确认夹爪空置、运动范围已清空。')) return;
          await api.visionCameraStart();
          toast('摄像头就绪后机械臂将自动回位，请远离活动范围');
        }
      } catch (error) {
        toast(`操作失败：${error.message}`);
      } finally {
        vision.inFlight = false;
        await refreshVision();
      }
    });
  }

  const autoBtn = $('#visionAutoSortBtn');
  if (autoBtn) {
    autoBtn.addEventListener('click', () => runWhiteAction('white_auto'));
    $('#whiteView').addEventListener('click', () => runWhiteAction('white_view'));
    $('#poseCheck').addEventListener('click', async () => {
      const vision = state.vision;
      if (vision.checkingPose || vision.robot?.busy) return;
      vision.checkingPose = true;
      vision.poseReview = {pending:true, good:0, bad:0};
      renderVision();
      try {
        for (let i=0; i<12 && state.view === 'vision' && !vision.robot?.busy; i++) {
          await refreshVision();
          if (!vision.poseReview?.pending || vision.poseReview.bad >= 5) break;
          await new Promise(resolve => setTimeout(resolve, 500));
        }
      } finally {
        vision.checkingPose = false;
        renderVision();
      }
    });
    $('#whiteOnce').addEventListener('click', () => runWhiteAction('white_once'));
    $('#stackSort').addEventListener('click', () => runWhiteAction('white_stack'));
  }

  $('#pickDecision').addEventListener('cancel', event => {
    event.preventDefault();
    $('#pickEnd').click();
  });
  $('#pickEnd').addEventListener('click', () => {
    state.vision.dismissedPick = state.vision.robot?.last_sort?.confirm_id;
    renderVision();
  });
  $('#pickContinue').addEventListener('click', () => {
    const last = state.vision.robot?.last_sort;
    const problem = resumeProblem(state.vision, $('#pickContinue').dataset.confirmId, state.autoRefresh);
    if (problem) return window.alert(problem);
    runWhiteAction(last.resume);
  });
  const stopBtn = $('#visionStopBtn');
  if (stopBtn) {
    const sortStop = $('#gestureSortStop');
    const stop = async () => {
      stopBtn.disabled = sortStop.disabled = true;
      try {
        await api.robotStop();
        toast('已请求停止后续动作');
      } catch (error) {
        toast(`停止失败：${error.message}`);
      } finally {
        stopBtn.disabled = sortStop.disabled = false;
        await refreshVision();
      }
    };
    stopBtn.addEventListener('click', stop);
    sortStop.addEventListener('click', stop);
  }
}

function renderAll() {
  renderConnection();
  renderHealth();
  if (state.view === 'overview') {
    renderStats();
    renderDaily();
  } else if (state.view === 'logs') {
    if (state.log === 'events') return renderEvents();
    if (state.log === 'exceptions') return renderExceptions();
    $('#latestSamples').innerHTML = (state.live?.latest || []).map(row =>
      `<span>${escapeHtml(formatTime(row.stamp))} · <b>${escapeHtml(classLabel(row.class_id))}</b> ${row.confidence == null ? '—' : (100*row.confidence).toFixed(1)+'%'} · 中心 ${escapeHtml(row.center_px || '—')} px</span>`
    ).join('') || '暂无识别记录';
  } else if (state.view === 'robot') renderRobot();
}

/* ------------------------------ 提示 ------------------------------ */
function toast(message, type = 'info') {
  const stack = $('#toastStack');
  const item = document.createElement('div');
  item.className = `toast ${type}`;
  item.innerHTML = `<span class="toast-dot"></span><span>${escapeHtml(message)}</span>`;
  stack.appendChild(item);
  setTimeout(() => {
    item.style.opacity = '0';
    item.style.transform = 'translateY(6px)';
    item.style.transition = 'opacity .2s ease, transform .2s ease';
    setTimeout(() => item.remove(), 220);
  }, 4200);
}

function setFormMessage(element, message, type = '') {
  element.textContent = message;
  element.className = `form-msg${type ? ` ${type}` : ''}`;
}

/* ------------------------------ 刷新循环 ------------------------------ */
async function refresh(manual = false) {
  if (state.inFlight) {
    if (manual) state.refreshPending = true;
    return;
  }
  const requestedView = state.view;
  state.inFlight = true;
  try {
    const [health, stats, live, errors, eventErrors] = await Promise.all([
      api.getHealth(),
      api.getSummary(),
      api.dashboard(),
      state.view === 'logs' && state.log === 'exceptions' ? api.errors() : state.errors,
      state.view === 'logs' && state.log === 'events'
        ? api.request('/exceptions?task=' + encodeURIComponent(state.eventFilter.taskId.trim())).catch(() => []) : [],
    ]);
    state.health = health;
    state.stats = stats;
    state.live = {...live, eventErrors};
    state.errors = errors;
    state.events = live.events.map(e => ({...e, timestamps: {created_at:e.stamp}, metrics:e}));
    state.online = true;
    $('#updatedAt').textContent = `更新于 ${formatClock(new Date().toISOString())}`;
    renderAll();
    if (state.view === 'robot') refreshRobot();
    if (state.view === 'gesture') refreshGesture();
    if (manual && state.view === 'vision') refreshVision();
  } catch (error) {
    state.online = false;
    renderConnection();
    renderHealth();
    if (manual) toast(error.message || '刷新失败', 'error');
  } finally {
    state.inFlight = false;
    if (state.refreshPending || state.view !== requestedView) {
      state.refreshPending = false;
      refresh(false);
    }
  }
}

function startPolling() {
  setInterval(() => {
    if (!state.autoRefresh || document.hidden) return;
    if (!['overview','logs'].includes(state.view) &&
        Date.now() - (state.lastBasicPoll || 0) < 2000) return;
    state.lastBasicPoll = Date.now();
    refresh(false);
  }, POLL_INTERVAL);
}

/* ------------------------------ 视图切换 ------------------------------ */
function switchView(view) {
  if (!VIEW_META[view]) return;
  state.view = view;
  refresh(false);
  $$('.nav-item').forEach(item => item.classList.toggle('active', item.dataset.view === view));
  $$('.view').forEach(panel => panel.classList.toggle('active', panel.id === `view-${view}`));
  $('#pageTitle').textContent = VIEW_META[view].title;
  if (view === 'robot') {
    renderRobot();
    loadRobotActions();
    refreshRobot();
  }
  if (view === 'gesture') {
    renderGesture();
    startGesturePolling();
  } else {
    stopGesturePolling();
  }
  if (view === 'vision') {
    renderVision();
    startVisionPolling();
  } else {
    stopVisionPolling();
  }
  if (view === 'voice') {
    renderVoice();
    startVoicePolling();
  } else {
    stopVoicePolling();
  }
}

/* ------------------------------ 交互绑定 ------------------------------ */
function bindNavigation() {
  $$('[data-log]').forEach(button => {
    button.addEventListener('click', () => {
      if (button.dataset.log === state.log) return;
      state.log = button.dataset.log;
      $$('[data-log]').forEach(item => {
        const selected = item === button;
        item.setAttribute('aria-pressed', String(selected));
        document.getElementById(item.getAttribute('aria-controls')).hidden = !selected;
      });
      refresh(true);
    });
  });
  $$('.nav-item').forEach(item => {
    item.addEventListener('click', () => switchView(item.dataset.view));
  });
  $$('[data-goto]').forEach(item => {
    item.addEventListener('click', () => switchView(item.dataset.goto));
  });
}

function bindRefresh() {
  $('#reportClass').addEventListener('change', renderDaily);
  $('#refreshBtn').addEventListener('click', () => refresh(true));
  $('#autoRefresh').addEventListener('change', event => {
    state.autoRefresh = event.target.checked;
    if (state.autoRefresh) {
      refresh(false);
      if (state.view === 'gesture') startGesturePolling();
      if (state.view === 'vision') startVisionPolling();
      if (state.view === 'voice') startVoicePolling();
    } else if (state.view === 'vision') {
      // The view timers check autoRefresh themselves. Keep the board
      // heartbeat alive while a gesture-triggered action owns the camera.
      renderVision();
    } else if (state.view === 'voice') {
      stopVoicePolling();
    }
  });
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) return;
    if (state.view === 'vision' && state.vision.gestureSort) refreshVision();
    refresh(false);
  });
}

function bindEventFilters() {
  const taskInput = $('#eventTaskId');
  const statusSelect = $('#eventStatus');
  const limitSelect = $('#eventLimit');
  $('#eventApply').addEventListener('click', () => {
    state.eventFilter = {
      taskId: taskInput.value,
      status: statusSelect.value,
      limit: Number(limitSelect.value) || 20,
    };
    refresh(true);
  });
  $('#eventReset').addEventListener('click', () => {
    taskInput.value = '';
    statusSelect.value = '';
    limitSelect.value = '20';
    state.eventFilter = { taskId: '', status: '', limit: 20 };
    refresh(true);
  });
  [taskInput, statusSelect, limitSelect].forEach(control => {
    control.addEventListener('keydown', event => {
      if (event.key === 'Enter') $('#eventApply').click();
    });
  });
}

function bindExceptionFilters() {
  const keywordInput = $('#exceptionKeyword');
  const typeSelect = $('#exceptionType');
  const limitSelect = $('#exceptionLimit');
  $('#exceptionApply').addEventListener('click', () => {
    state.exceptionFilter = {
      keyword: keywordInput.value, day: $('#exceptionDay').value,
      type: typeSelect.value,
      limit: Number(limitSelect.value) || 50,
    };
    refresh(true);
  });
  $('#exceptionReset').addEventListener('click', () => {
    keywordInput.value = '';
    $('#exceptionDay').value = '';
    typeSelect.value = '';
    limitSelect.value = '50';
    state.exceptionFilter = { keyword: '', type: '', limit: 50 };
    refresh(true);
  });
  keywordInput.addEventListener('keydown', event => {
    if (event.key === 'Enter') $('#exceptionApply').click();
  });
}

function bindSafety() {
  const form = $('#safetyForm');
  const message = $('#safetyMsg');
  const button = $('#safetyBtn');
  form.addEventListener('submit', async event => {
    event.preventDefault();
    const reason = String(new FormData(form).get('reason') || '').trim();
    if (!reason) {
      setFormMessage(message, '请填写停止原因。', 'error');
      return;
    }
    button.disabled = true;
    setFormMessage(message, '下发中…');
    try {
      const result = await api.safetyStop(reason);
      setFormMessage(message, `已进入 ${result.status}（${formatTime(result.requested_at)}）`, 'ok');
      toast('软件安全停止已下发，系统进入 SAFE_MODE', 'success');
      await refresh(false);
    } catch (error) {
      const detail = error.code ? `${error.code}：${error.message}` : error.message;
      setFormMessage(message, detail || '下发失败', 'error');
      toast(detail || '下发失败', 'error');
    } finally {
      button.disabled = false;
    }
  });
}

function bindRobotControls() {
  const grid = $('#robotActionGrid');
  const stopButton = $('#robotStopBtn');
  const reloadButton = $('#robotReloadBtn');

  grid.addEventListener('click', async event => {
    const button = event.target.closest('[data-action]');
    if (!button || button.disabled) return;
    const action = button.dataset.action;
    state.robot.pending = action;
    renderRobot();
    try {
      await api.runRobotAction(action);
      toast(`已下发动作：${robotActionLabel(action)}`, 'success');
    } catch (error) {
      const detail = error.code ? `${error.code}：${error.message}` : error.message;
      toast(detail || '动作下发失败', 'error');
    } finally {
      state.robot.pending = '';
      await refreshRobot();
    }
  });

  stopButton.addEventListener('click', async () => {
    state.robot.pending = 'stop';
    renderRobot();
    try {
      await api.robotStop();
      toast('已请求停止后续动作', 'success');
    } catch (error) {
      const detail = error.code ? `${error.code}：${error.message}` : error.message;
      toast(detail || '停止指令下发失败', 'error');
    } finally {
      state.robot.pending = '';
      await refreshRobot();
    }
  });

  reloadButton.addEventListener('click', () => loadRobotActions(true));
}

function bindGestureControls() {
  const toggle = $('#gestureToggle');
  if (!toggle) return;

  toggle.addEventListener('click', async () => {
    const gestureState = state.gesture;
    if (gestureState.pending || gestureState.controlPending || gestureState.whiteBusy || state.vision.gestureSort) return;
    const status = String(gestureState.status || '').toUpperCase();
    const running = gestureState.running || status === 'RUNNING' || status === 'STARTING';
    gestureState.pending = running ? 'stop' : 'start';
    renderGesture();
    try {
      if (running) {
        await api.gestureStop();
        gestureState.running = false;
        gestureState.status = 'STOPPED';
        gestureState.error = null;
        gestureState.gesture = null;
        stopGesturePolling();
        clearGestureFrame();
        toast('手势识别已关闭', 'info');
      } else {
        await api.gestureStart();
        toast('已请求开启手势识别，正在核对状态');
        startGesturePolling();
      }
    } catch (error) {
      const detail = error.code ? `${error.code}：${error.message}` : error.message;
      toast(detail || '手势识别操作失败', 'error');
    } finally {
      gestureState.pending = '';
      renderGesture();
      refreshGesture();
    }
  });

  const controlToggle = $('#gestureControlToggle');
  if (controlToggle) {
    controlToggle.addEventListener('click', async () => {
      const gestureState = state.gesture;
      if (gestureState.pending || gestureState.controlPending || gestureState.whiteBusy || state.vision.gestureSort) return;
      const enabled = Boolean(gestureState.control && gestureState.control.enabled);
      gestureState.controlPending = enabled ? 'stop' : 'start';
      renderGesture();
      try {
        if (enabled) {
          const data = await api.gestureControlStop();
          gestureState.control = data?.control || null;
          toast('手势控制已关闭', 'info');
        } else {
          const data = await api.gestureControlStart();
          gestureState.control = data?.control || null;
          toast('请保持机械臂活动范围无人，做出剪刀手后立即撤手。');
          if (state.view === 'gesture') startGesturePolling();
        }
      } catch (error) {
        const detail = error.code ? `${error.code}：${error.message}` : error.message;
        toast(detail || '手势控制操作失败', 'error');
      } finally {
        gestureState.controlPending = '';
        renderGesture();
        refreshGesture();
      }
    });
  }

  const stopAction = $('#gestureStopAction');
  if (!stopAction) return;

  stopAction.addEventListener('click', async () => {
    stopAction.disabled = true;
    try {
      await api.robotStop();
      toast('已请求停止后续动作', 'success');
    } catch (error) {
      const detail = error.code ? `${error.code}：${error.message}` : error.message;
      toast(detail || '停止指令下发失败', 'error');
    } finally {
      stopAction.disabled = false;
    }
  });
}

async function init() {
  bindNavigation();
  bindRefresh();
  bindEventFilters();
  bindExceptionFilters();
  bindSafety();
  bindRobotControls();
  bindGestureControls();
  bindVisionControls();
  bindVoiceControls();
  renderAll();
  renderGesture();
  renderVision();
  renderVoice();
  await loadSimulatedDays();
  refresh(true);
  startPolling();
}

init();
import { previewText, updateReview } from './review.js';
