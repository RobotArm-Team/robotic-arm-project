/**
 * 智能机械臂垃圾分拣管理看板
 * 纯原生 ES Module，无构建依赖，直接对接后端 /api/v1。
 */
const API_BASE = (new URLSearchParams(location.search).get('api') || '/api/v1').replace(/\/+$/, '');
const POLL_INTERVAL = 2000;
const MAX_EVENTS = 100;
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
  overview: { title: '系统概览', subtitle: '机械臂、服务与分拣任务的整体运行状态' },
  events: { title: '实时事件', subtitle: '按时间倒序展示后端事件，支持任务编号与状态筛选' },
  statistics: { title: '分类统计', subtitle: '任务成功率与识别类别分布' },
  exceptions: { title: '异常日志', subtitle: '坐标越界、安全拦截与任务失败的可观测记录' },
  robot: { title: '机械臂控制', subtitle: '后端转发到板子 robot_agent，点击按钮即执行真实动作' },
  vision: { title: '垃圾分拣', subtitle: '白区定位与四类积木分拣 · 板端实时识别' },
  voice: { title: '语音识别', subtitle: '机械臂 USB 麦克风持续识别，语音控制可单独开关' },
  gesture: { title: '手势识别', subtitle: '板子摄像头实时识别，画面与手势类别经后端透传' },
  tasks: { title: '任务受理', subtitle: '提交分拣任务、查询结果与软件安全停止' },
};

const STATUS_LABELS = {
  RECEIVED: '已接收',
  REJECTED: '已拒绝',
  EXECUTING: '执行中',
  RETRYING: '重试中',
  SUCCEEDED: '成功',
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
  autoRefresh: true,
  inFlight: false,
  online: null,
  health: null,
  stats: null,
  events: [],
  eventFilter: { taskId: '', status: '', limit: 20 },
  exceptionFilter: { keyword: '', type: '', limit: 50 },
  queryTask: null,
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
    frameBlob: null,
    frameLoading: false,
    latestTimer: null,
    frameTimer: null,
  },
  datasetCapture: {
    type: 'positive',
    expectedClass: 'recyclable',
    session: `capture-${new Date().toISOString().slice(0, 10).replaceAll('-', '')}`,
    inFlight: false,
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
  '成功数': 'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M8 12l3 3 5-6',
  '失败数': 'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M9 9l6 6m0-6-6 6',
  '成功率': 'M3 18l7-7 4 4 7-9m-6 0h6v6',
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
  listEvents: (limit = MAX_EVENTS) => api.request(`/events?limit=${limit}`),
  getSummary: () => api.request('/statistics/summary'),
  createTask: payload => api.request('/tasks', { method: 'POST', body: payload }),
  getTask: taskId => api.request(`/tasks/${encodeURIComponent(taskId)}`),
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
    text.textContent = '后端已连接';
    alertBar.classList.add('hidden');
    return;
  }
  dot.classList.add('offline');
  text.textContent = '后端连接失败';
  alertBar.classList.remove('hidden');
  alertBar.innerHTML = `<strong>无法连接后端服务。</strong> 请确认后端已在 8080 端口启动（<code>src/backend</code> 下执行 <code>.\\mvnw.cmd spring-boot:run</code>），页面会在恢复后自动刷新。`;
}

function renderHealth() {
  const container = $('#healthCards');
  const health = state.health;
  if (!health) {
    container.innerHTML = [
      renderCard({ label: '系统状态', value: '—', hint: '等待数据' }),
      renderCard({ label: '机械臂状态', value: '—', hint: '等待数据' }),
      renderCard({ label: '急停状态', value: '—', hint: '等待数据' }),
      renderCard({ label: '故障状态', value: '—', hint: '等待数据' }),
    ].join('');
    return;
  }
  const estop = Boolean(health.estop_active);
  const faultCleared = Boolean(health.fault_cleared);
  container.innerHTML = [
    renderCard({
      label: '系统状态',
      value: healthBadge(health.status),
      hint: `上报时间 ${formatClock(health.timestamp)}`,
      tone: health.status === 'READY' ? 'tone-success' : health.status === 'SAFE_MODE' || health.status === 'OFFLINE' ? 'tone-danger' : 'tone-warn',
      small: true,
    }),
    renderCard({
      label: '机械臂状态',
      value: escapeHtml(ARM_STATE_LABELS[health.arm_state] || health.arm_state || '—'),
      hint: `原始值 ${escapeHtml(health.arm_state || '—')}`,
      tone: 'tone-purple',
      small: true,
    }),
    renderCard({
      label: '急停状态',
      value: estop ? '已触发' : '未触发',
      hint: estop ? '任务请求将被拒绝' : '安全门禁正常',
      tone: estop ? 'tone-danger' : 'tone-success',
      small: true,
    }),
    renderCard({
      label: '故障状态',
      value: faultCleared ? '已清除' : '未清除',
      hint: faultCleared ? '可以接收新任务' : '需先排除故障',
      tone: faultCleared ? 'tone-success' : 'tone-danger',
      small: true,
    }),
  ].join('');
}

function computeRate(total, success) {
  if (!total) return 0;
  return Math.round((success / total) * 1000) / 10;
}

function renderStats() {
  const stats = state.stats;
  const container = $('#statCards');
  if (!stats) {
    container.innerHTML = [
      renderCard({ label: '任务总数', value: '—', hint: '等待数据' }),
      renderCard({ label: '成功数', value: '—', hint: '等待数据' }),
      renderCard({ label: '失败数', value: '—', hint: '等待数据' }),
      renderCard({ label: '成功率', value: '—', hint: '等待数据' }),
    ].join('');
    $('#statsRange').textContent = '—';
    renderClassBars($('#classBars'), {});
    renderDonut();
    return;
  }
  const rate = computeRate(stats.total_tasks, stats.success_count);
  container.innerHTML = [
    renderCard({ label: '任务总数', value: String(stats.total_tasks), hint: '全部已受理任务' }),
    renderCard({ label: '成功数', value: String(stats.success_count), hint: '状态为 SUCCEEDED', tone: 'tone-success' }),
    renderCard({ label: '失败数', value: String(stats.failure_count), hint: '含 FAILED 与 SAFE_MODE', tone: 'tone-danger' }),
    renderCard({ label: '成功率', value: `${rate}%`, hint: '成功数 / 任务总数', tone: 'tone-success' }),
  ].join('');
  $('#statsRange').textContent = `${formatTime(stats.from)} → ${formatTime(stats.to)}`;
  renderClassBars($('#classBars'), stats.by_class || {});
  renderDonut();
}

function renderClassBars(container, byClass) {
  if (!container) return;
  const entries = Object.entries(byClass || {}).sort((a, b) => b[1] - a[1]);
  if (!entries.length) {
    container.innerHTML = '<p class="empty">暂无识别类别数据。视觉侧写入 detection_event 后自动展示。</p>';
    return;
  }
  const max = Math.max(...entries.map(([, count]) => count), 1);
  container.innerHTML = `<div class="bars">${entries.map(([classId, count]) => `
    <div class="bar-row">
      <span class="bar-label" title="${escapeHtml(classId)}">${escapeHtml(classLabel(classId))}</span>
      <div class="bar-track"><div class="bar-fill" style="width:${Math.max((count / max) * 100, 3)}%"></div></div>
      <span class="bar-value">${count}</span>
    </div>`).join('')}</div>`;
}

function renderDonut() {
  const stats = state.stats;
  const donut = $('#successDonut');
  if (!stats) {
    donut.style.background = 'conic-gradient(var(--border-strong) 0 100%)';
    $('#donutRate').textContent = '—';
    $('#legendSuccess').textContent = '0';
    $('#legendFailure').textContent = '0';
    $('#legendRest').textContent = '0';
    return;
  }
  const success = stats.success_count;
  const failure = stats.failure_count;
  const rest = Math.max(stats.total_tasks - success - failure, 0);
  const finished = success + failure;
  const ratio = finished ? success / finished : 0;
  const successDeg = (ratio * 100).toFixed(1);
  donut.style.background = finished
    ? `conic-gradient(var(--accent-2) 0 ${successDeg}%, var(--danger) ${successDeg}% 100%)`
    : 'conic-gradient(var(--border-strong) 0 100%)';
  $('#donutRate').textContent = finished ? `${Math.round(ratio * 100)}%` : '—';
  $('#legendSuccess').textContent = String(success);
  $('#legendFailure').textContent = String(failure);
  $('#legendRest').textContent = String(rest);
}

function eventTime(event) {
  return (event.timestamps && (event.timestamps.created_at || event.timestamps.updated_at)) || '';
}

function eventMetrics(event) {
  return event.metrics || {};
}

function renderRecentEvents() {
  const body = $('#recentEventsBody');
  const list = state.events.slice(0, 8);
  if (!list.length) {
    body.innerHTML = '<tr><td colspan="5" class="empty">暂无事件。提交一个任务后会出现在这里。</td></tr>';
    return;
  }
  body.innerHTML = list.map(event => `
    <tr>
      <td class="mono">${escapeHtml(formatTime(eventTime(event)))}</td>
      <td class="mono">${escapeHtml(event.task_id || '—')}</td>
      <td>${statusBadge(event.status)}</td>
      <td class="mono">${escapeHtml(formatDuration(eventMetrics(event).duration_ms))}</td>
      <td class="mono">${event.error_code ? `<code>${escapeHtml(event.error_code)}</code>` : '—'}</td>
    </tr>`).join('');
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
  body.innerHTML = list.map(event => {
    const metrics = eventMetrics(event);
    const vision = metrics.vision_verified;
    return `
      <tr>
        <td class="mono">${escapeHtml(formatTime(eventTime(event)))}</td>
        <td class="mono">${escapeHtml(event.task_id || '—')}</td>
        <td>${statusBadge(event.status)}</td>
        <td class="mono">${escapeHtml(event.arm_id || '—')}</td>
        <td>${escapeHtml(classLabel(event.class_id))}</td>
        <td class="mono">${escapeHtml(formatDuration(metrics.duration_ms))}</td>
        <td class="mono">${escapeHtml(metrics.retry_count ?? '—')}</td>
        <td>${vision === true ? '通过' : vision === false ? '未通过' : '—'}</td>
        <td class="mono">${event.error_code ? `<code>${escapeHtml(event.error_code)}</code>` : '—'}</td>
      </tr>`;
  }).join('');
}

function exceptionTypeOf(event) {
  if (event.error_code) {
    return { code: event.error_code, label: ERROR_LABELS[event.error_code] || event.error_code };
  }
  if (['REJECTED', 'FAILED', 'SAFE_MODE'].includes(event.status)) {
    return {
      code: `STATUS_${event.status}`,
      label: event.status === 'REJECTED' ? '任务被安全门禁拒绝'
        : event.status === 'FAILED' ? '任务执行失败'
          : '系统进入安全模式',
    };
  }
  return null;
}

function exceptionRows() {
  return state.events
    .map(event => {
      const type = exceptionTypeOf(event);
      if (!type) return null;
      return {
        time: eventTime(event),
        taskId: event.task_id || '—',
        type: type.code,
        typeLabel: type.label,
        status: event.status,
        result: STATUS_LABELS[event.status] || event.status || '—',
      };
    })
    .filter(Boolean);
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
    renderCard({ label: '异常记录', value: String(all.length), hint: '最近 100 条事件中的异常', tone: all.length ? 'tone-danger' : 'tone-success' }),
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
      <td>${statusBadge(row.status)}</td>
      <td>${escapeHtml(row.typeLabel)}</td>
      <td>${escapeHtml(row.result)}</td>
    </tr>`).join('');
}

function renderStatistics() {
  const stats = state.stats;
  const cards = $('#statisticsCards');
  if (!stats) {
    cards.innerHTML = '';
    $('#statisticsRange').textContent = '—';
    $('#statisticsBars').innerHTML = '<p class="empty">加载中…</p>';
    $('#classTableBody').innerHTML = '<tr><td colspan="3" class="empty">加载中…</td></tr>';
    return;
  }
  const rate = computeRate(stats.total_tasks, stats.success_count);
  const failureRate = computeRate(stats.total_tasks, stats.failure_count);
  cards.innerHTML = [
    renderCard({ label: '任务总数', value: String(stats.total_tasks), hint: '统计区间内全部任务' }),
    renderCard({ label: '成功率', value: `${rate}%`, hint: `${stats.success_count} / ${stats.total_tasks}`, tone: 'tone-success' }),
    renderCard({ label: '失败率', value: `${failureRate}%`, hint: `${stats.failure_count} / ${stats.total_tasks}`, tone: 'tone-danger' }),
    renderCard({ label: '识别类别数', value: String(Object.keys(stats.by_class || {}).length), hint: '来自 detection_event', tone: 'tone-purple' }),
  ].join('');
  $('#statisticsRange').textContent = `${formatTime(stats.from)} → ${formatTime(stats.to)}`;
  renderClassBars($('#statisticsBars'), stats.by_class || {});

  const entries = Object.entries(stats.by_class || {}).sort((a, b) => b[1] - a[1]);
  const total = entries.reduce((sum, [, count]) => sum + count, 0);
  const body = $('#classTableBody');
  if (!entries.length) {
    body.innerHTML = '<tr><td colspan="3" class="empty">暂无识别数据。</td></tr>';
    return;
  }
  body.innerHTML = entries.map(([classId, count]) => `
    <tr>
      <td>${escapeHtml(classLabel(classId))} <span class="mono">${escapeHtml(classId)}</span></td>
      <td class="mono">${count}</td>
      <td class="mono">${total ? ((count / total) * 100).toFixed(1) : '0.0'}%</td>
    </tr>`).join('');
}

function renderTaskResult() {
  const container = $('#taskResult');
  const task = state.queryTask;
  if (!task) {
    container.innerHTML = '<p class="empty">尚未查询任务。</p>';
    return;
  }
  container.innerHTML = `
    <div class="result-head">
      <strong>${escapeHtml(task.task_id || '—')}</strong>
      ${statusBadge(task.status)}
    </div>
    <div class="result-grid">
      <div class="result-item"><span>视觉复核</span><b>${task.vision_verified ? '通过' : '未通过'}</b></div>
      <div class="result-item"><span>重试次数</span><b>${escapeHtml(task.retry_count ?? '—')}</b></div>
      <div class="result-item"><span>耗时</span><b>${escapeHtml(formatDuration(task.duration_ms))}</b></div>
      <div class="result-item"><span>错误码</span><b>${escapeHtml(task.error_code || '无')}</b></div>
    </div>
    <pre class="result-json">servo_state = ${escapeHtml(JSON.stringify(task.servo_state ?? {}, null, 2))}</pre>`;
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
        hint: offline ? '后端无法访问板子 5005 端口' : `robot_agent · ${health.status || 'READY'}`,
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
      statusHint.textContent = '未连接机械臂代理，请确认板子上已启动 robot_agent.py';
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
  const white = state.vision.camera?.white;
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

import { updatePoseReview } from './pose-review.js';

function renderVision() {
  const vision = state.vision;
  const grip = $('#gripDecision');
  const pendingGrip = vision.robot?.last_sort;
  if (vision.robot?.busy && pendingGrip?.grip_id && state.view === 'vision') {
    grip.dataset.token = pendingGrip.grip_id;
    $('#gripDestination').textContent = `目标料桶为「${pendingGrip.label}」。空夹后若仍有重试次数，将自动重新定位抓取。`;
    if (!grip.open) grip.showModal();
  } else if (grip.open) grip.close();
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
  updateReview(white);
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
  const redPreview = white?.stack?.detection?.source === 'red_battery' && white.stack.layers === 3;
  const stackTop = white?.fresh && (white.stack?.ready || redPreview) && white.stack?.detection;
  const rawDetection = stackTop || latest.detection || null;
  const detections = stackTop ? [stackTop] : visionDetections(latest);
  const detection = detections.length ? rawDetection : null;

  const modelEl = $('#visionModel');
  if (modelEl) {
    modelEl.textContent = white?.model || rawDetection?.model
      ? `模型 ${white?.model || rawDetection.model}`
      : '模型 —';
  }

  const countEl = $('#visionCount');
  if (countEl) {
    countEl.hidden = detections.length === 0;
    countEl.textContent = detections.length ? `识别到 ${detections.length} 个目标` : '';
  }
  drawVisionDetections(detections);

  const classEl = $('#visionClass');
  if (classEl) {
    classEl.textContent = detection
      ? classLabel(detection.class_id)
      : white?.fresh && white.preview ? previewText(white)
      : latest.stale ? '目标已离开' : '无目标';
  }
  const rawEl = $('#visionRaw');
  if (rawEl) rawEl.textContent = detection ? `class_id ${detection.class_id}` : 'class_id —';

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
        .sort((a, b) => (Number(b.confidence) || 0) - (Number(a.confidence) || 0))
        .map(item => {
          const color = VISION_CLASS_COLORS[item.class_id] || '#868e96';
          const confidence = typeof item.confidence === 'number'
            ? `${(item.confidence * 100).toFixed(1)}%`
            : '—';
          return `<li><span class="vision-dot" style="background:${color}"></span>`
            + `<span class="vision-list-label">${escapeHtml(classLabel(item.class_id))}</span>`
            + `<span class="vision-list-conf">${escapeHtml(item.reason || '')} ${confidence}</span></li>`;
        })
        .join('')
      : '';
  }

  const ageEl = $('#visionAge');
  if (ageEl) {
    ageEl.textContent = typeof latest.age_ms === 'number'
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
    white.pose?.ok === false && white.pose.error_px <= 31 && state.autoRefresh);
  const enabled = idle && (!poseBlocked || canReturn) && white?.fresh && !white.error;
  const stack = white?.fresh ? white.stack : null;
  const layers = Number.isInteger(stack?.layers) ? stack.layers : null;
  $('#stackLayers').textContent = '堆叠识别 · ' + (layers ? layers + ' 层' : '待确认');
  $('#stackDetail').textContent = robot?.action === 'white_stack'
    ? (white?.phase || '逐层分拣中')
    : stack?.ready ? '顶层 · ' + classLabel(stack.top) + (stack.detection?.source === 'apple_icon' ? '（苹果核图案匹配）' : '') + '，从上往下分拣'
    : stack?.blocked && !layers ? stack.reason || '等待确认堆叠高度'
    : stack && !layers ? stack.reason || '正在寻找积木接缝，请保持积木叠齐、静止'
    : stack?.reason || (running || sorting ? '等待板端层数识别' : '开启相机后识别 1–4 层');
  if (stack?.preview_xy && !stack.ready && !white.moving) {
    const [x, y] = stack.preview_xy;
    const error = stack.preview_error;
    $('#stackDetail').textContent += ` · 估计底座 X ${x} / Y ${y} mm`
      + (Number.isFinite(error) ? ` · 接缝偏差 ${error} px` : '');
  }
  $('#stackSort').disabled = !(enabled && stack?.ready && state.autoRefresh);
  const sortingStack = robot?.action === 'white_stack';
  $('#stackSort').textContent = sortingStack ? '自动分拣中' : '开启自动逐层分拣';
  $('#stackGuide').textContent = sorting
    ? '剪刀手模式支持平铺积木或一堆叠齐的积木。每次返回观察位后重新识别。'
    : sortingStack
    ? '每次回到观察位后，确认原堆减少一层再继续。运行中请勿伸手，需终止时点「停止当前动作」。'
    : '一次开启，自动适应 1–4 层。请保持自动刷新，人员离开机械臂活动范围。';
  const canPlan = white?.reachable || ['相邻积木过近','超出关节可达范围'].includes(white?.reason);
  const singleFallback = layers === 1 && stack.steady && !stack.ready && !stack.blocked
    && white.reachable && !white.error && white.detections?.length === 1;
  if (singleFallback && enabled) {
    $('#stackGuide').textContent = '当前仅有一块可达积木。请核对类别和位置，可点击「分拣一次」重新定位抓取。';
  }
  if (idle && poseBlocked) {
    const pose = white.pose;
    const offset = Number.isFinite(pose?.error_px) ? `白框偏移 ${pose.error_px} 像素，上限 ${pose.limit_px} 像素。` : '';
    const persistent = review?.bad >= 5;
    const status = canReturn ? '启动分拣时自动回位' : persistent ? '白框持续偏移' : '复核观察位 ' + (review?.good || 0) + '/3';
    if (hint) hint.textContent = status;
    $('#stackGuide').textContent = offset + (canReturn ? '启动分拣后先自动回位，重新定位通过后才抓取。' : persistent
      ? '黄色虚线为标定参考，青线为当前白框。请检查底座、相机和地图是否移位，恢复后仅复核画面。'
      : '连续 3 个新画面通过后自动恢复可用按钮，不会自动抓取。');
  }
  $('#whiteOnce').disabled = !(enabled && white.fresh && canPlan && white.outline?.length && !stack?.blocked && !(layers > 1));
  const autoBtn = $('#visionAutoSortBtn');
  autoBtn.hidden = sorting;
  autoBtn.disabled = !auto.running && !(enabled && white.fresh && white.outline?.length && state.autoRefresh && !stack?.blocked && !(layers > 1));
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
  if (idle && poseBlocked) {
    target.textContent = white.error || (Number.isFinite(white.pose?.error_px)
      ? `暂不可抓取 · 白框偏移 ${white.pose.error_px} 像素，需连续 3 帧不超过 ${white.pose.limit_px} 像素`
      : '暂不可抓取 · 等待新的白框定位画面');
    target.classList.add('blocked');
    if (canReturn) target.textContent = '需要自动回位 · 确认分拣后回位并重新识别，复核失败将停止';
  } else if (enabled && white.forward_mm && white.reachable) {
    target.textContent += ` · 远端补偿 ${white.forward_mm} mm`;
  }
  const decision = $('#pickDecision');
  const ask = !robot?.busy && last?.confirm_id && last.confirm_id !== vision.dismissedPick;
  if ((!ask || state.view !== 'vision') && decision.open) decision.close();
  if (ask) {
    $('#pickReason').textContent = last.error + (singleFallback && last.resume === 'white_stack'
      ? ' 当前为单层，请结束本次任务后选择「分拣一次」。' : '');
    const resumeReady = last.resume === 'white_stack' ? stack?.ready && stack?.steady
      : last.resume === 'white_auto' ? (stack?.ready || (canPlan && !stack?.blocked && !(layers > 1)))
      : last.resume === 'white_once' && canPlan && !stack?.blocked && !(layers > 1);
    $('#pickContinue').disabled = !(enabled && resumeReady && white.fresh && white.outline?.length && !white.error && (state.autoRefresh || last.resume === 'white_once'));
    $('#pickContinue').textContent = {white_once:'再分拣一次',white_auto:'继续连续分拣',white_stack:'继续逐层分拣'}[last.resume] || '继续分拣';
    if (state.view === 'vision' && !decision.open) decision.showModal();
  }
  $('#visionSortHint').textContent = sorting
    ? '白框清空后仍会等待目标。需要调整积木时，请先停止分拣并确认机械臂完全静止。'
    : auto.status || (robot?.busy
    ? `${white?.phase || '机械臂执行中'} · 已复核移走 ${robot.auto_cycles || 0} 件`
    : enabled && !poseBlocked && last?.error?.includes('观察位复核失败') ? '当前观察位已通过复核，请确认目标后手动启动分拣。'
    : last?.error || (last?.removed ? `原位已清空 · ${classLabel(last.class_id)}，请核对是否入筐。`
    : '确认人员已离开活动范围、料筐就位后再分拣。'));
  renderDatasetCapture();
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
      vision.poseReview = updatePoseReview(vision.poseReview, white, performance.now());
      vision.latest = white ? {
        detection: white.fresh && white.detections?.length ? white : null,
        age_ms: white.age_ms, stale: false,
      } : stabilizeVision(vision, data.latest, performance.now());
      const detector = $('#visionDetector');
      if (detector) detector.textContent = white ? (white.fresh ? '板端 YOLO' : '') : data.detector ? '物品识别 v3 · ' + data.detector : '';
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
  const retryNotice = ' 必要时会先自动回到观察位并重新识别。请确认夹爪空置。回位时肩关节可能自动微调一次（1°）。' +
    (action === 'white_auto' ? ' 连续分拣中若白框轻微偏移，每轮最多额外回位一次，期间请勿伸手。' : '') +
    (action === 'white_view' ? '' : ' 目标仍在原位时会自动重试一次，期间请勿伸手。');
  if (!window.confirm(message + retryNotice)) return;
  auto.pending = true;
  auto.status = '';
  renderVision();
  try {
    await api.runRobotAction(action);
    toast(`已提交${label}`);
  } catch (error) {
    auto.status = error.message;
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
    vision.frameBlob = blob;
    const url = URL.createObjectURL(blob);
    const previous = vision.frameUrl;
    vision.frameUrl = url;
    const image = $('#visionPreview');
    if (image) {
      image.onload = () => drawVisionDetections(visionDetections(state.vision.latest));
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
  state.vision.tracks = [];
  state.vision.latest = null;
  const vision = state.vision;
  if (vision.frameUrl) {
    URL.revokeObjectURL(vision.frameUrl);
    vision.frameUrl = '';
  }
  vision.frameBlob = null;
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

function renderDatasetCapture() {
  const capture = state.datasetCapture;
  const expectedClass = $('#datasetExpectedClass');
  if (expectedClass) expectedClass.disabled = capture.type === 'negative' || capture.inFlight;
  const status = $('#datasetCaptureStatus');
  if (status) {
    status.textContent = capture.inFlight
      ? '正在准备下载…'
      : capture.type === 'negative'
        ? '将下载纯地图背景 JPG 与空 LabelMe JSON。'
        : '将下载 JPG 与待标注 JSON；之后需框住完整方块。';
  }
  const button = $('#datasetCaptureBtn');
  if (button) {
    button.disabled = capture.inFlight || !state.vision.frameBlob;
    button.textContent = capture.inFlight ? '采集中…' : capture.type === 'negative' ? '采集负样本' : '采集正样本';
  }
}

function safeCaptureSession(value) {
  const normalized = value.trim();
  if (!/^[A-Za-z0-9_-]{3,64}$/.test(normalized)) {
    throw new Error('会话名只能使用英文、数字、连字符和下划线（3–64 位）');
  }
  return normalized;
}

function downloadBlob(blob, filename) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  link.style.display = 'none';
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

async function imageDimensions(blob) {
  if ('createImageBitmap' in window) {
    const bitmap = await createImageBitmap(blob);
    const dimensions = { width: bitmap.width, height: bitmap.height };
    bitmap.close();
    return dimensions;
  }
  const url = URL.createObjectURL(blob);
  try {
    const image = new Image();
    await new Promise((resolve, reject) => {
      image.onload = resolve;
      image.onerror = () => reject(new Error('无法读取摄像头图片尺寸'));
      image.src = url;
    });
    return { width: image.naturalWidth, height: image.naturalHeight };
  } finally {
    URL.revokeObjectURL(url);
  }
}

function nextCaptureIndex(session, type, expectedClass) {
  const key = `robotarm.datasetCapture.${session}.${type}.${expectedClass}`;
  const current = Number.parseInt(localStorage.getItem(key) || '0', 10) || 0;
  const next = current + 1;
  localStorage.setItem(key, String(next));
  return next;
}

async function captureDatasetSample() {
  const capture = state.datasetCapture;
  if (capture.inFlight) return;
  capture.inFlight = true;
  renderDatasetCapture();
  try {
    const session = safeCaptureSession(capture.session);
    const response = await fetch(api.visionFrameUrl(), { cache: 'no-store' });
    if (response.status === 204) throw new Error('摄像头暂无画面，请先开启摄像头');
    if (!response.ok) throw new Error(`画面获取失败（HTTP ${response.status}）`);
    const imageBlob = await response.blob();
    if (!imageBlob.size) throw new Error('摄像头返回了空图片');
    const { width, height } = await imageDimensions(imageBlob);
    const expectedClass = capture.type === 'negative' ? 'background' : capture.expectedClass;
    const index = nextCaptureIndex(session, capture.type, expectedClass);
    const stem = `${session}_${capture.type}_${expectedClass}_${String(index).padStart(4, '0')}`;
    const imageName = `${stem}.jpg`;
    const annotation = {
      version: '5.0.1',
      flags: {
        capture_type: capture.type,
        review_status: capture.type === 'negative'
          ? 'pending_background_review'
          : 'pending_complete_block_annotation',
        expected_class: expectedClass,
        capture_source: 'vision-dashboard',
      },
      shapes: [],
      imagePath: imageName,
      imageData: null,
      imageHeight: height,
      imageWidth: width,
    };
    downloadBlob(imageBlob, imageName);
    downloadBlob(
      new Blob([JSON.stringify(annotation, null, 2)], { type: 'application/json' }),
      `${stem}.json`,
    );
    toast(`已下载 ${imageName} 与同名 JSON；浏览器首次使用时请允许多文件下载`, 'success');
  } catch (error) {
    toast(`采集失败：${error.message}`, 'error');
  } finally {
    capture.inFlight = false;
    renderDatasetCapture();
  }
}

function bindDatasetCaptureControls() {
  const type = $('#datasetCaptureType');
  if (type) {
    type.addEventListener('change', () => {
      state.datasetCapture.type = type.value;
      renderDatasetCapture();
    });
  }
  const expectedClass = $('#datasetExpectedClass');
  if (expectedClass) {
    expectedClass.addEventListener('change', () => {
      state.datasetCapture.expectedClass = expectedClass.value;
    });
  }
  const session = $('#datasetSession');
  if (session) {
    session.value = state.datasetCapture.session;
    session.addEventListener('input', () => {
      state.datasetCapture.session = session.value;
    });
  }
  const button = $('#datasetCaptureBtn');
  if (button) button.addEventListener('click', captureDatasetSample);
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
    if (!data) message = '语音服务未连接，请确认机械臂 5020 端口已启动。';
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
          if (!window.confirm('开启摄像头会移动机械臂回到观察位，并可能自动微调 1°。请确认夹爪空置、运动范围已清空。')) return;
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

  const gripDialog = $('#gripDecision');
  $('#gripStop').addEventListener('click', () => $('#visionStopBtn').click());
  gripDialog.addEventListener('cancel', event => {
    event.preventDefault();
    $('#gripStop').click();
  });
  const choices = $$('[data-grip]');
  choices.forEach(button => button.addEventListener('click', async () => {
    const token = gripDialog.dataset.token;
    if (!gripDialog.open || token !== state.vision.robot?.last_sort?.grip_id) return;
    choices.forEach(b => b.disabled = true);
    try {
      await api.runRobotAction(`grip_${button.dataset.grip}_${token}`);
    } catch (error) {
      toast(error.message, 'error');
    } finally {
      await refreshVision();
      choices.forEach(b => b.disabled = false);
    }
  }));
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
    if (last?.confirm_id && ['white_auto','white_once','white_stack'].includes(last.resume)) {
      runWhiteAction(last.resume);
    }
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
  renderStats();
  renderRecentEvents();
  renderEvents();
  renderExceptions();
  renderStatistics();
  renderTaskResult();
  renderRobot();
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
  if (state.inFlight) return;
  state.inFlight = true;
  try {
    const [health, stats, events] = await Promise.all([
      api.getHealth(),
      api.getSummary(),
      api.listEvents(MAX_EVENTS),
    ]);
    state.health = health;
    state.stats = stats;
    state.events = Array.isArray(events) ? events : [];
    state.online = true;
    $('#updatedAt').textContent = `更新于 ${formatClock(new Date().toISOString())}`;
    renderAll();
    if (state.view === 'robot') refreshRobot();
    if (state.view === 'gesture') refreshGesture();
    if (manual && state.view === 'vision') refreshVision();
  } catch (error) {
    state.online = false;
    renderConnection();
    if (manual) toast(error.message || '刷新失败', 'error');
  } finally {
    state.inFlight = false;
  }
}

function startPolling() {
  setInterval(() => {
    if (!state.autoRefresh || document.hidden) return;
    refresh(false);
  }, POLL_INTERVAL);
}

/* ------------------------------ 视图切换 ------------------------------ */
function switchView(view) {
  if (!VIEW_META[view]) return;
  state.view = view;
  $$('.nav-item').forEach(item => item.classList.toggle('active', item.dataset.view === view));
  $$('.view').forEach(panel => panel.classList.toggle('active', panel.id === `view-${view}`));
  $('#pageTitle').textContent = VIEW_META[view].title;
  $('#pageSubtitle').textContent = VIEW_META[view].subtitle;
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
  $$('.nav-item').forEach(item => {
    item.addEventListener('click', () => switchView(item.dataset.view));
  });
  $$('[data-goto-capture]').forEach(item => {
    item.addEventListener('click', () => {
      switchView('vision');
      requestAnimationFrame(() => $('#datasetCapturePanel')?.scrollIntoView({ behavior: 'smooth', block: 'start' }));
    });
  });
  $$('[data-goto]').forEach(item => {
    item.addEventListener('click', () => switchView(item.dataset.goto));
  });
}

function bindRefresh() {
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
    renderEvents();
  });
  $('#eventReset').addEventListener('click', () => {
    taskInput.value = '';
    statusSelect.value = '';
    limitSelect.value = '20';
    state.eventFilter = { taskId: '', status: '', limit: 20 };
    renderEvents();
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
      keyword: keywordInput.value,
      type: typeSelect.value,
      limit: Number(limitSelect.value) || 50,
    };
    renderExceptions();
  });
  $('#exceptionReset').addEventListener('click', () => {
    keywordInput.value = '';
    typeSelect.value = '';
    limitSelect.value = '50';
    state.exceptionFilter = { keyword: '', type: '', limit: 50 };
    renderExceptions();
  });
  keywordInput.addEventListener('keydown', event => {
    if (event.key === 'Enter') $('#exceptionApply').click();
  });
}

function bindCreateTask() {
  const form = $('#createTaskForm');
  const taskIdInput = $('#createTaskId');
  const message = $('#createTaskMsg');
  const button = $('#createTaskBtn');

  const nextTaskId = () => `task-${Date.now()}`;
  taskIdInput.value = nextTaskId();
  $('#randomTaskBtn').addEventListener('click', () => {
    taskIdInput.value = nextTaskId();
    setFormMessage(message, '');
  });

  form.addEventListener('submit', async event => {
    event.preventDefault();
    const data = new FormData(form);
    const taskId = String(data.get('task_id') || '').trim();
    const calibrationId = String(data.get('calibration_id') || '').trim();
    const numbers = ['x_mm', 'y_mm', 'z_mm', 'timeout_ms'].map(key => Number(data.get(key)));
    if (!taskId) {
      setFormMessage(message, '请填写任务编号。', 'error');
      return;
    }
    if (!calibrationId) {
      setFormMessage(message, '请填写标定编号。', 'error');
      return;
    }
    if (numbers.some(value => !Number.isFinite(value))) {
      setFormMessage(message, '坐标与超时时间必须是有效数字。', 'error');
      return;
    }
    const payload = {
      task_id: taskId,
      arm_id: data.get('arm_id'),
      target_pose: {
        task_id: taskId,
        x_mm: numbers[0],
        y_mm: numbers[1],
        z_mm: numbers[2],
        calibration_id: calibrationId,
        workspace_ok: data.get('workspace_ok') === 'on',
      },
      bin_id: data.get('bin_id'),
      timeout_ms: numbers[3],
    };

    button.disabled = true;
    setFormMessage(message, '提交中…');
    try {
      const result = await api.createTask(payload);
      const duplicated = Boolean(result && result.idempotent);
      setFormMessage(message, duplicated ? '任务已存在，返回已有任务状态。' : '任务已受理。', 'ok');
      toast(duplicated ? `任务 ${taskId} 已存在，返回已有状态` : `任务 ${taskId} 已受理`, duplicated ? 'info' : 'success');
      $('#queryTaskId').value = taskId;
      taskIdInput.value = nextTaskId();
      await refresh(false);
    } catch (error) {
      const detail = error.code ? `${error.code}：${error.message}` : error.message;
      setFormMessage(message, detail || '提交失败', 'error');
      toast(detail || '提交失败', 'error');
      await refresh(false);
    } finally {
      button.disabled = false;
    }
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

function bindTaskQuery() {
  const input = $('#queryTaskId');
  const button = $('#queryTaskBtn');
  const lookup = async () => {
    const taskId = input.value.trim();
    if (!taskId) {
      toast('请输入任务编号', 'error');
      return;
    }
    button.disabled = true;
    try {
      const task = await api.getTask(taskId);
      state.queryTask = task;
      renderTaskResult();
    } catch (error) {
      state.queryTask = null;
      renderTaskResult();
      toast(error.code ? `${error.code}：${error.message}` : error.message, 'error');
    } finally {
      button.disabled = false;
    }
  };
  button.addEventListener('click', lookup);
  input.addEventListener('keydown', event => {
    if (event.key === 'Enter') lookup();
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

function init() {
  $('#apiBaseLabel').textContent = API_BASE;
  bindNavigation();
  bindRefresh();
  bindEventFilters();
  bindExceptionFilters();
  bindCreateTask();
  bindSafety();
  bindTaskQuery();
  bindRobotControls();
  bindGestureControls();
  bindVisionControls();
  bindDatasetCaptureControls();
  bindVoiceControls();
  renderAll();
  renderGesture();
  renderVision();
  renderVoice();
  refresh(true);
  startPolling();
}

init();
import { updateReview, previewText } from './review.js';
