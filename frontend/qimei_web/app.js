/* 齐镁（qimei）学生成长服务前端：纯原生 JS、无构建依赖 */
'use strict';

/* ============================================================
 * 基础配置与状态
 * ============================================================ */
const P = '/api/qimei';
const API_ROOT = (() => {
  const q = new URLSearchParams(location.search).get('api');
  if (q) return q.replace(/\/+$/, '');
  if (location.protocol === 'http:' || location.protocol === 'https:') return '';
  return 'http://127.0.0.1:8006';
})();

const state = {
  token: null,
  user: null,
  meta: null,
  students: null,
  upsellStudents: null,
  view: null,
  psychFilter: { status: '', risk_level: '' },
  riskFilter: { status: '', risk_type: '' },
  progressFilter: { student_id: '' },
  progressItems: [],
  progressDocs: [],
  progressSla: [],
  staffList: null,
  guardianChildId: null,
  academicFilter: { student_id: '' },
  life: { init: false, country: '', category: '', keyword: '', forum: { country: '', category: '', keyword: '', mine: false, items: [], total: 0 }, forumCountries: [] },
  chat: { sessionId: null, sessions: [], sending: false, language: '', langData: null },
  memory: { status: 'active' },
  upsellRecs: [],
  opsTab: 'emotion',
  opsFilter: { student_id: '', emotion_degree: '', keyword: '' },
};

const INTENT_LABELS = {
  emotion_chat: '情绪关怀',
  academic_query: '学业考务查询',
  progress_query: '进度查询',
  overseas_life: '海外生活支持',
  upselling: '增值服务',
  referral: '老带新优惠',
  leave_request: '请假',
  feedback_submit: '反馈',
  exam_apply: '考试/考务申请',
  custom_reminder: '自定义提醒',
  life_interest: '升学/政策兴趣',
  human_handover: '人工转接',
  memory_save: '记忆保存',
  memory_recall: '记忆回顾',
};
const DEGREE_LABELS = { '轻度': '轻度', '中度': '中度', '重度': '重度' };
const HANDOVER_SOURCE_LABELS = {
  psych_crisis: '心理危机', business_risk: '退费/失联/家庭变故风险', manual: '学生主动转人工',
  exam_apply: '考试申请', life_interest: '升学政策兴趣', upsell_interest: '增值服务兴趣',
};
const ALERT_STATUS_LABELS = { pending: '待处理', following: '跟进中', resolved: '已解决', dismissed: '已关闭' };
const STAGES = ['document_prep', 'submitted', 'under_review', 'offer_received', 'visa_processing', 'enrolled'];

/* ============================================================
 * 工具函数
 * ============================================================ */
const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
const mainEl = () => document.getElementById('content');

function esc(v) {
  return String(v ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}
function fmt(v) { return v ? String(v).replace('T', ' ') : '—'; }
function isStudent() { return !!state.user && state.user.user_type === 'student'; }
function isTeacher() {
  const u = state.user;
  if (!u) return false;
  if (u.user_type === 'admin') return true;
  return ['admin', 'teacher', 'team_leader', 'counselor', 'manager', 'director'].includes(u.role_code || '');
}
function isManager() {
  const u = state.user;
  if (!u) return false;
  if (u.user_type === 'admin') return true;
  return ['admin', 'manager', 'director', 'ceo'].includes(u.role_code || '');
}
function isStaff() {
  const u = state.user;
  if (!u) return false;
  if (['parent', 'guardian', 'guardian_parent'].includes(u.role_code || '')) return false;
  return ['employee', 'admin'].includes(u.user_type || '');
}
function isGuardian() {
  const u = state.user;
  if (!u) return false;
  if (u.user_type === 'student') return false;
  return ['parent', 'guardian', 'guardian_parent'].includes(u.role_code || '') || !isStaff();
}
function metaLabels(group) { return (state.meta && state.meta.labels && state.meta.labels[group]) || {}; }
function labelOf(group, key, fallback) { return metaLabels(group)[key] || fallback || key; }

function bind(root, selector, evt, fn) {
  $$(selector, root).forEach((el) => el.addEventListener(evt, (e) => fn(el, e)));
}

let toastTimer = null;
function toast(msg, type = 'info') {
  const el = document.getElementById('toast');
  if (!el) return;
  el.textContent = msg;
  el.className = 'toast show' + (type === 'error' ? ' error' : type === 'ok' ? ' ok' : '');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { el.className = 'toast'; }, 3400);
}

function showLoginError(msg) {
  const el = document.getElementById('loginError');
  if (!el) return;
  el.textContent = msg;
  el.style.display = msg ? 'block' : 'none';
}

function openModal(title, html) {
  const m = document.getElementById('modal');
  m.innerHTML = `
    <div class="modal-mask" data-close></div>
    <div class="modal-card">
      <div class="modal-head"><h3>${esc(title)}</h3><button class="icon-btn" data-close>✕</button></div>
      <div class="modal-body">${html}</div>
    </div>`;
  m.classList.add('show');
  bind(m, '[data-close]', 'click', () => closeModal());
  return $('.modal-body', m);
}
function closeModal() {
  const m = document.getElementById('modal');
  if (!m) return;
  m.classList.remove('show');
  m.innerHTML = '';
}

function riskBadge(level, label) {
  const map = { low: 'badge-green', medium: 'badge-orange', high: 'badge-red' };
  const names = { low: '低风险', medium: '中风险', high: '高风险' };
  return `<span class="badge ${map[level] || 'badge-gray'}">${esc(label || names[level] || level || '—')}</span>`;
}
function alertStatusBadge(status) {
  const map = { pending: 'badge-orange', following: 'badge-blue', resolved: 'badge-green', dismissed: 'badge-gray' };
  return `<span class="badge ${map[status] || 'badge-gray'}">${esc(ALERT_STATUS_LABELS[status] || status || '—')}</span>`;
}
function emptyHtml(text) { return `<div class="empty">${esc(text)}</div>`; }

function pageUrlOf(url) {
  if (!url) return '';
  if (/^https?:\/\//i.test(url)) return url;
  return location.origin + (url.startsWith('/') ? url : '/' + url);
}

function linkify(text) {
  // 助手对话支持简单 Markdown：**粗体**、[标题](URL)、裸 URL、换行；先转义防 XSS
  let s = esc(text || '');
  const links = [];
  s = s.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+|\/qimei\/[^\s)]+)\)/g, (_, title, url) => {
    links.push({ title, url });
    return `@@L${links.length - 1}@@`;
  });
  s = s.replace(/https?:\/\/[^\s<>"']+/g, (m) => { links.push({ title: m, url: m }); return `@@L${links.length - 1}@@`; });
  s = s.replace(/\/qimei\/[^\s<>"']+/g, (m) => { links.push({ title: m, url: location.origin + m }); return `@@L${links.length - 1}@@`; });
  s = s.replace(/\*\*([^*\n]+)\*\*/g, '<strong>$1</strong>');
  s = s.replace(/\n/g, '<br>');
  return s.replace(/@@L(\d+)@@/g, (_, i) => {
    const l = links[Number(i)];
    const u = /^https?:\/\//i.test(l.url) ? l.url : location.origin + l.url;
    return `<a href="${esc(u)}" target="_blank" rel="noopener">${esc(l.title)}</a>`;
  });
}

function initialViewFromUrl() {
  const v = new URLSearchParams(location.search).get('view');
  return v && VIEWS[v] ? v : null;
}

function syncViewToUrl(view) {
  try {
    const params = new URLSearchParams(location.search);
    params.set('view', view);
    history.replaceState(null, '', location.pathname + '?' + params.toString() + location.hash);
  } catch (e) { /* ignore */ }
}

/* ============================================================
 * API 请求
 * ============================================================ */
async function api(method, path, body) {
  const headers = { 'Content-Type': 'application/json' };
  if (state.token) headers['Authorization'] = 'Bearer ' + state.token;
  let res;
  try {
    res = await fetch(API_ROOT + P + path, {
      method,
      headers,
      body: body !== undefined && body !== null ? JSON.stringify(body) : undefined,
    });
  } catch (e) {
    throw new Error('无法连接后端服务（' + (API_ROOT || location.origin) + '），请检查网络和服务地址。');
  }
  let payload = null;
  try { payload = await res.json(); } catch (e) { /* ignore */ }
  if (!payload || payload.code !== 0) {
    const msg = (payload && payload.message) || ('请求失败（HTTP ' + res.status + '）');
    if (res.status === 401 && state.token) {
      doLogout();
      throw new Error('登录已失效，请重新登录');
    }
    const err = new Error(msg);
    err.status = res.status;
    throw err;
  }
  return payload.data;
}

/* ============================================================
 * 登录 / 会话启动
 * ============================================================ */
function renderDemoUsers() {
  const box = document.getElementById('demoUsers');
  if (!box) return;
  const users = (state.meta && state.meta.demo_users) || [];
  if (!users.length) {
    box.innerHTML = emptyHtml('当前未开启演示账号，请通过统一认证登录。');
    return;
  }
  box.innerHTML = users.map((u) => `
    <button class="demo-user" data-username="${esc(u.username)}" type="button">
      <span class="u-name">${esc(u.username)}</span>
      <span class="u-label">${esc(u.label || '')}</span>
    </button>`).join('');
  bind(box, '[data-username]', 'click', (el) => loginUser(el.dataset.username));
}

async function loginUser(username) {
  showLoginError('');
  const btn = document.getElementById('loginBtn');
  if (btn) btn.disabled = true;
  try {
    const data = await api('POST', '/auth/dev-login', { username });
    state.token = data.token;
    localStorage.setItem('qimei_token', data.token);
    state.user = Object.assign({}, data.user, { student_id: data.student_id });
    // 重新拉取 /auth/me 以获得 student 档案信息
    try {
      const me = await api('GET', '/auth/me');
      state.user = me;
    } catch (e) { /* keep login user */ }
    state.students = null;
    state.upsellStudents = null;
    enterApp();
  } catch (e) {
    showLoginError(e.message);
    toast(e.message, 'error');
  } finally {
    if (btn) btn.disabled = false;
  }
}

function doLogout() {
  state.token = null;
  state.user = null;
  state.students = null;
  state.upsellStudents = null;
  state.chat = { sessionId: null, sessions: [], sending: false };
  localStorage.removeItem('qimei_token');
  const app = document.getElementById('appView');
  const login = document.getElementById('loginView');
  if (app) app.style.display = 'none';
  if (login) login.style.display = 'flex';
  const modal = document.getElementById('modal');
  if (modal) { modal.classList.remove('show'); modal.innerHTML = ''; }
}

function showLogin() {
  const app = document.getElementById('appView');
  const login = document.getElementById('loginView');
  if (app) app.style.display = 'none';
  if (login) login.style.display = 'flex';
}

function tabsForUser() {
  if (isStudent()) {
    return [
      ['chat', '学生智能助手'], ['memory', '我的记忆'], ['psych', '心理关怀'], ['academic', '学业考务'],
      ['progress', '进度追踪'], ['life', '生活支持'], ['forum', '留学圈'], ['upsell', '增值转化'],
    ];
  }
  if (isTeacher()) {
    return [
      ['psych', '心理关怀'], ['risk', '高危预警'], ['academic', '学业考务'],
      ['progress', '进度追踪'], ['life', '生活支持'], ['upsell', '增值转化'],
      ['ops', '后台管理'],
    ];
  }
  if (isGuardian()) return [['guardian', '进度与文书']];
  return [['progress', '进度追踪'], ['upsell', '增值转化'], ['life', '生活支持']];
}
const TAB_ICONS = { chat: '💬', memory: '🗂️', psych: '🧠', risk: '🚨', academic: '📚', progress: '🧭', life: '🌍', forum: '💬', upsell: '🎯', ops: '⚙️', guardian: '📄' };

function renderNav() {
  const nav = document.getElementById('navTabs');
  if (!nav) return;
  const tabs = tabsForUser();
  nav.innerHTML = tabs.map(([key, label]) => `
    <button class="nav-tab ${state.view === key ? 'active' : ''}" data-view="${key}" type="button">
      ${TAB_ICONS[key] || ''} ${esc(label)}
    </button>`).join('');
  bind(nav, '[data-view]', 'click', (el) => switchView(el.dataset.view));
}

function enterApp() {
  const app = document.getElementById('appView');
  const login = document.getElementById('loginView');
  if (login) login.style.display = 'none';
  if (app) app.style.display = 'block';
  const nameEl = document.getElementById('userName');
  const roleEl = document.getElementById('userRole');
  if (nameEl) nameEl.textContent = state.user.real_name || state.user.username || '';
  if (roleEl) {
    const roleName = state.user.role_name || state.user.user_type || '';
    roleEl.textContent = roleName + (isStudent() ? ' · 学生' : isGuardian() ? ' · 监护人（只读）' : ' · 工作人员');
  }
  renderNav();
  const tabs = tabsForUser();
  const fromUrl = initialViewFromUrl();
  const initial = [state.view, fromUrl].find((k) => k && tabs.some(([t]) => t === k));
  switchView(initial || tabs[0][0]);
}

const VIEWS = {
  chat: viewChat,
  memory: viewMemories,
  psych: viewPsych,
  risk: viewRisk,
  academic: viewAcademic,
  progress: viewProgress,
  life: viewLife,
  forum: viewForum,
  upsell: viewUpsell,
  ops: viewOps,
  guardian: viewGuardian,
};

async function switchView(key) {
  const tabs = tabsForUser();
  if (!tabs.some(([k]) => k === key)) {
    key = tabs[0][0];
  }
  state.view = key;
  syncViewToUrl(key);
  renderNav();
  mainEl().innerHTML = '<div class="card"><div class="empty">加载中…</div></div>';
  try {
    await VIEWS[key]();
  } catch (e) {
    mainEl().innerHTML = `
      <div class="card">
        <h2>加载失败</h2>
        <div class="alert-box warn">${esc(e.message)}</div>
        <button class="btn primary" id="retryBtn">重试</button>
      </div>`;
    const btn = document.getElementById('retryBtn');
    if (btn) btn.addEventListener('click', () => switchView(key));
  }
}

function noAccess() {
  mainEl().innerHTML = '<div class="card"><h2>无权访问</h2><p class="muted">当前账号角色无法访问该模块。</p></div>';
}

async function getStudents(force = false) {
  if (state.students && !force) return state.students;
  const d = await api('GET', '/psych/students');
  // /psych/students 的条目主键字段为 student_id，统一补 id 便于下拉选择复用
  state.students = (d.items || []).map((s) => Object.assign({}, s, { id: s.student_id ?? s.id }));
  return state.students;
}

async function getUpsellStudents(force = false) {
  if (state.upsellStudents && !force) return state.upsellStudents;
  const d = await api('GET', '/upsell/students');
  state.upsellStudents = d.items || [];
  return state.upsellStudents;
}

function studentOptions(students, { value = '', includeAll = false, placeholder = '请选择学生' } = {}) {
  let opts = '';
  if (includeAll) opts += `<option value="" ${value === '' ? 'selected' : ''}>全部学生</option>`;
  else if (!value) opts += `<option value="" disabled selected>${esc(placeholder)}</option>`;
  opts += students.map((s) => `<option value="${s.id}" ${String(s.id) === String(value) ? 'selected' : ''}>${esc(s.name)}（${esc(s.student_no || s.school || '')}）</option>`).join('');
  return opts;
}

/* ============================================================
 * 学生记忆管理（学生端）：查看/确认/拒绝/删除/清空
 * ============================================================ */
const MEMORY_STATUS_LABELS = {
  active: '生效中', proposed: '待确认', rejected: '已拒绝',
  deleted: '已删除', expired: '已过期', superseded: '已被替代', duplicate: '重复',
};
const MEMORY_STATUS_BADGES = {
  active: 'badge-green', proposed: 'badge-orange', rejected: 'badge-gray',
  deleted: 'badge-gray', expired: 'badge-gray', superseded: 'badge-gray', duplicate: 'badge-gray',
};
const MEMORY_SOURCE_LABELS = {
  user_explicit: '学生明确记忆', curator_rule: '对话中提取', system: '系统整理',
};

async function viewMemories() {
  if (!isStudent()) return noAccess();
  let status = (state.memory && state.memory.status) || 'active';
  mainEl().innerHTML = `
    <div class="card">
      <div class="section-head">
        <h2>我的记忆</h2>
        <div class="row">
          <div class="chips" id="memoryTabs">
            <button class="chip ${status === 'active' ? 'active' : ''}" data-mem-status="active" type="button">已确认</button>
            <button class="chip ${status === 'proposed' ? 'active' : ''}" data-mem-status="proposed" type="button">待确认</button>
            <button class="chip ${status === 'all' ? 'active' : ''}" data-mem-status="all" type="button">全部</button>
          </div>
          <button class="btn danger small" id="memoryPurgeAll" type="button">清空全部记忆</button>
        </div>
      </div>
      <div class="notice">这里保存助手记住的关于你的信息，只有你自己可见。待确认的记忆需要你确认后才会生效；你可以随时删除或清空。</div>
      <div id="memoryList" class="stack" style="margin-top:12px"><div class="empty">加载中…</div></div>
    </div>`;

  const listEl = document.getElementById('memoryList');

  async function loadMemories(currentStatus) {
    status = currentStatus;
    state.memory.status = status;
    if (!listEl) return;
    listEl.innerHTML = '<div class="empty">加载中…</div>';
    try {
      const d = await api('GET', '/chat/memories?status=' + encodeURIComponent(status));
      const items = d.items || [];
      if (!items.length) {
        const emptyText = status === 'proposed'
          ? '暂时没有待确认的记忆。你在对话中提到偏好、目标或事实后，可能会在这里出现待确认项。'
          : '还没有保存任何记忆。你可以在对话中说“记住：……”，或在对话中自然提到自己的目标与偏好。';
        listEl.innerHTML = `<div class="empty">${esc(emptyText)}</div>`;
        return;
      }
      listEl.innerHTML = items.map((item) => {
        const statusLabel = MEMORY_STATUS_LABELS[item.status] || item.status || '';
        const badge = MEMORY_STATUS_BADGES[item.status] || 'badge-gray';
        const sourceLabel = MEMORY_SOURCE_LABELS[item.source] || item.source || '未知来源';
        const actions = [];
        if (item.status === 'proposed') {
          actions.push(`<button class="btn primary small" data-mem-action="confirm" data-mem-id="${item.id}" type="button">确认</button>`);
          actions.push(`<button class="btn small" data-mem-action="reject" data-mem-id="${item.id}" type="button">拒绝</button>`);
        }
        if (item.status === 'active' || item.status === 'proposed') {
          actions.push(`<button class="btn danger small" data-mem-action="delete" data-mem-id="${item.id}" type="button">删除</button>`);
        }
        actions.push(`<button class="btn danger small" data-mem-action="hard_delete" data-mem-id="${item.id}" type="button">彻底删除</button>`);
        return `
          <div class="card memory-card">
            <div class="row between memory-card-head">
              <div class="row">
                <span class="badge badge-blue">${esc(item.kind_label || item.kind || '')}</span>
                <span class="badge ${badge}">${esc(statusLabel)}</span>
                <span class="memory-source">${esc(sourceLabel)}</span>
              </div>
              <div class="row memory-actions">${actions.join('')}</div>
            </div>
            <div class="memory-content">${esc(item.content || '')}</div>
            <div class="memory-meta">
              ${item.candidate_reason ? `来源说明：${esc(item.candidate_reason)}` : ''}
              ${item.created_at || item.create_time ? `创建：${esc(fmt(item.create_time))}` : ''}
              ${item.update_time ? `更新：${esc(fmt(item.update_time))}` : ''}
              ${item.confirmed_at ? `确认：${esc(fmt(item.confirmed_at))}` : ''}
              ${item.expires_at ? `过期：${esc(fmt(item.expires_at))}` : ''}
            </div>
          </div>`;
      }).join('');
    } catch (e) {
      listEl.innerHTML = `<div class="alert-box warn">加载失败：${esc(e.message)}</div>`;
    }
  }

  async function runAction(action, id) {
    if (action === 'confirm') {
      if (!window.confirm('确认保存这条记忆吗？确认后助手会在之后的对话中参考它。')) return;
      await api('POST', '/chat/memories/' + id + '/confirm');
    } else if (action === 'reject') {
      if (!window.confirm('拒绝这条待确认的记忆吗？拒绝后它不会生效。')) return;
      await api('POST', '/chat/memories/' + id + '/reject');
    } else if (action === 'delete') {
      if (!window.confirm('删除这条记忆吗？删除后助手不会再参考它。')) return;
      await api('DELETE', '/chat/memories/' + id);
    } else if (action === 'hard_delete') {
      if (!window.confirm('彻底删除这条记忆吗？此操作不可恢复。')) return;
      await api('DELETE', '/chat/memories/' + id + '?hard=true');
    }
    await loadMemories(status);
  }

  const tabsEl = document.getElementById('memoryTabs');
  if (tabsEl) {
    tabsEl.querySelectorAll('[data-mem-status]').forEach((btn) => {
      btn.addEventListener('click', () => {
        tabsEl.querySelectorAll('[data-mem-status]').forEach((b) => b.classList.remove('active'));
        btn.classList.add('active');
        loadMemories(btn.dataset.memStatus);
      });
    });
  }
  if (listEl) {
    listEl.addEventListener('click', async (ev) => {
      const btn = ev.target.closest('[data-mem-action]');
      if (!btn) return;
      btn.disabled = true;
      try {
        await runAction(btn.dataset.memAction, btn.dataset.memId);
      } catch (e) {
        window.alert(e.message || '操作失败');
        btn.disabled = false;
      }
    });
  }
  const purgeBtn = document.getElementById('memoryPurgeAll');
  if (purgeBtn) {
    purgeBtn.addEventListener('click', async () => {
      if (!window.confirm('确定清空全部记忆和会话摘要吗？此操作不可恢复，但不会删除聊天记录本身。')) return;
      purgeBtn.disabled = true;
      try {
        await api('DELETE', '/chat/memories');
        await loadMemories(status);
      } catch (e) {
        window.alert(e.message || '清空失败');
        purgeBtn.disabled = false;
      }
    });
  }
  await loadMemories(status);
}

/* ============================================================
 * 模块一：学生智能助手对话（学生端）
 * ============================================================ */
async function viewChat() {
  if (!isStudent()) return noAccess();
  mainEl().innerHTML = `
    <div class="chat-layout">
      <aside class="chat-side">
        <div class="chat-side-head">
          <button class="btn primary" id="newChatBtn" style="width:100%">＋ 新对话</button>
          <div class="chat-lang-row">
            <label for="chatLang" id="chatLangLabel">语言</label>
            <select id="chatLang" aria-label="助手语言"></select>
          </div>
        </div>
        <div class="chat-sessions" id="chatSessions"></div>
      </aside>
      <section class="chat-main">
        <div class="chat-msgs" id="chatMsgs"></div>
        <div class="chat-input-bar">
          <div class="chat-suggest" id="chatSuggest">
            <button class="chip" data-suggest="最近压力很大，整夜睡不着">最近压力很大，整夜睡不着</button>
            <button class="chip" data-suggest="帮我看看最近的学业节点">帮我看看最近的学业节点</button>
            <button class="chip" data-suggest="我想了解新加坡的医疗就医">我想了解新加坡的医疗就医</button>
            <button class="chip" data-suggest="查询我的申请进度">查询我的申请进度</button>
            <button class="chip" data-suggest="有哪些提升课程可以推荐">有哪些提升课程可以推荐</button>
            <button class="chip" data-suggest="老带新有什么优惠">老带新有什么优惠</button>
          </div>
          <div class="chat-input-row">
            <textarea id="chatInput" placeholder="和助手说说你的近况、学业、生活或申请问题…（Enter 发送，Shift+Enter 换行）"></textarea>
            <button id="chatSend" class="btn primary">发送</button>
          </div>
          <div class="notice">助手为 AI，不能替代专业心理咨询或医疗诊断；涉及生命安全时会启动人工介入并通知班主任（保密例外）。</div>
        </div>
      </section>
    </div>`;

  const newBtn = document.getElementById('newChatBtn');
  if (newBtn) newBtn.addEventListener('click', () => {
    state.chat.sessionId = null;
    loadSessions();
    renderWelcome();
  });
  const sendBtn = document.getElementById('chatSend');
  if (sendBtn) sendBtn.addEventListener('click', sendChat);
  const input = document.getElementById('chatInput');
  if (input) input.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); sendChat(); }
  });
  const langSel = document.getElementById('chatLang');
  if (langSel) langSel.addEventListener('change', async () => {
    state.chat.language = langSel.value || '';
    await loadChatLanguage();
    if (!state.chat.sessionId) renderWelcome();
  });
  bind(document, '#chatSuggest [data-suggest]', 'click', (el) => {
    const inp = document.getElementById('chatInput');
    if (inp) { inp.value = el.dataset.suggest; inp.focus(); }
  });

  await loadChatLanguage();
  await loadSessions();
  if (state.chat.sessionId) {
    await loadChatMessages();
  } else if (state.chat.sessions.length) {
    state.chat.sessionId = state.chat.sessions[0].id;
    await loadSessions();
    await loadChatMessages();
  } else {
    renderWelcome();
  }
}

const CHAT_UI_LABELS = {
  zh: { send: '发送', sending: '思考中…' },
  en: { send: 'Send', sending: 'Thinking…' },
  de: { send: 'Senden', sending: 'Denkt nach…' },
  fr: { send: 'Envoyer', sending: 'Réflexion…' },
  ja: { send: '送信', sending: '考え中…' },
  ko: { send: '보내기', sending: '생각 중…' },
  es: { send: 'Enviar', sending: 'Pensando…' },
  it: { send: 'Invia', sending: 'Sto pensando…' },
  pt: { send: 'Enviar', sending: 'A pensar…' },
  ru: { send: 'Отправить', sending: 'Думаю…' },
};
function chatUiLabel(key) {
  const code = (state.chat.langData && state.chat.langData.language) || 'zh';
  const row = CHAT_UI_LABELS[code] || CHAT_UI_LABELS.en;
  return row[key] || CHAT_UI_LABELS.zh[key];
}

async function loadChatLanguage() {
  const sel = document.getElementById('chatLang');
  try {
    const q = state.chat.language ? ('?language=' + encodeURIComponent(state.chat.language)) : '';
    const d = await api('GET', '/chat/language' + q);
    state.chat.langData = d;
    if (sel) {
      const opts = (d.options || []).map((o) => `<option value="${esc(o.code)}">${esc(o.native || o.name)}</option>`).join('');
      sel.innerHTML = `<option value="">${esc((d.ui && d.ui.auto_language) || '按留学国家（自动）')}</option>` + opts;
      sel.value = state.chat.language || '';
    }
    const input = document.getElementById('chatInput');
    if (input && d.ui && d.ui.placeholder) input.placeholder = d.ui.placeholder;
    const suggest = document.getElementById('chatSuggest');
    if (suggest && d.ui && (d.ui.suggestions || []).length) {
      suggest.innerHTML = d.ui.suggestions.map((s) => `<button class="chip" data-suggest="${esc(s)}">${esc(s)}</button>`).join('');
    }
    const noticeEl = document.querySelector('.chat-input-bar .notice');
    if (noticeEl && d.ui && d.ui.notice) noticeEl.textContent = d.ui.notice;
    const labelEl = document.getElementById('chatLangLabel');
    if (labelEl && d.ui && d.ui.language_label) labelEl.textContent = d.ui.language_label;
    const sendBtn = document.getElementById('chatSend');
    if (sendBtn && !state.chat.sending) sendBtn.textContent = chatUiLabel('send');
  } catch (e) {
    if (sel && !sel.options.length) sel.innerHTML = '<option value="">中文</option>';
  }
}

function renderWelcome() {
  const box = document.getElementById('chatMsgs');
  if (!box) return;
  const ui = (state.chat.langData && state.chat.langData.ui) || {};
  const template = ui.welcome
    || '你好{name}！我是齐镁学生智能助手，可以陪你聊聊情绪、查学业节点和成绩、看申请进度、解答海外生活问题，也可以介绍提升课程与老带新优惠。你想从哪里开始？';
  const text = template.replace(/\{name\}/g, state.user.real_name || '');
  box.innerHTML = `
    <div class="msg assistant">
      <div class="msg-bubble">${esc(text).replace(/\n/g, '<br>')}</div>
    </div>`;
}

async function loadSessions() {
  const d = await api('GET', '/chat/sessions');
  state.chat.sessions = d.items || [];
  const box = document.getElementById('chatSessions');
  if (!box) return;
  box.innerHTML = state.chat.sessions.length
    ? state.chat.sessions.map((s) => `
        <div class="session-item ${s.id === state.chat.sessionId ? 'active' : ''}" data-session="${s.id}">
          <span>${esc(s.title || '新对话')}</span>
          <span class="s-time">${fmt(s.update_time || s.create_time)}</span>
        </div>`).join('')
    : emptyHtml('还没有对话记录');
  bind(box, '[data-session]', 'click', async (el) => {
    state.chat.sessionId = Number(el.dataset.session);
    $$('.session-item', box).forEach((x) => x.classList.toggle('active', Number(x.dataset.session) === state.chat.sessionId));
    await loadChatMessages();
  });
}

function chatFeedbackHtml(messageId) {
  if (!messageId) return '';
  return `<div class="chat-feedback" data-feedback-box="${messageId}">
    <button type="button" class="fb-btn" data-feedback="1" data-message-id="${messageId}">👍 有帮助</button>
    <button type="button" class="fb-btn" data-feedback="-1" data-message-id="${messageId}">🤔 没帮上</button>
    <span class="fb-tip"></span>
  </div>`;
}

function bindChatFeedback(root) {
  $$('[data-feedback]', root).forEach((el) => el.addEventListener('click', async () => {
    const mid = Number(el.dataset.messageId);
    const rating = Number(el.dataset.feedback);
    const box = el.closest('.chat-feedback');
    try {
      await api('POST', '/chat/feedback', { message_id: mid, rating });
      if (box) {
        $$('[data-feedback]', box).forEach((b) => b.classList.toggle('active', b === el));
        const tip = $('.fb-tip', box);
        if (tip) tip.textContent = rating === 1 ? '谢谢你的反馈～' : '已记录，我们会继续改进';
      }
    } catch (e) { toast(e.message, 'error'); }
  }));
}

async function loadChatMessages() {
  const box = document.getElementById('chatMsgs');
  if (!box || !state.chat.sessionId) return;
  try {
    const d = await api('GET', `/chat/sessions/${state.chat.sessionId}/messages`);
    if (!d.messages.length) { renderWelcome(); return; }
    box.innerHTML = d.messages.map((m) => {
      if (m.role === 'user') {
        return `<div class="msg user"><div class="msg-bubble">${esc(m.content).replace(/\n/g, '<br>')}</div></div>`;
      }
      const intentLabel = INTENT_LABELS[m.intent] || m.intent || '助手';
      return `
        <div class="msg assistant">
          <div class="msg-meta">${esc(intentLabel)} · ${fmt(m.create_time)}</div>
          <div class="msg-bubble">${linkify(m.content)}</div>
          ${chatFeedbackHtml(m.id)}
        </div>`;
    }).join('');
    bindChatFeedback(box);
    box.scrollTop = box.scrollHeight;
  } catch (e) {
    box.innerHTML = emptyHtml(e.message);
  }
}

async function sendChat() {
  const input = document.getElementById('chatInput');
  if (!input) return;
  const text = input.value.trim();
  if (!text) { toast('请输入内容'); return; }
  if (state.chat.sending) return;
  const chat = state.chat;
  const sessionId = chat.sessionId;
  const draft = input.value;
  chat.sending = true;
  const box = document.getElementById('chatMsgs');
  box.querySelector('[data-send-error]')?.remove();
  box.insertAdjacentHTML('beforeend', `<div class="msg user"><div class="msg-bubble">${esc(text).replace(/\n/g, '<br>')}</div></div>`);
  const pending = box.lastElementChild;
  const current = () => state.chat === chat && input.isConnected && pending.isConnected;
  let received = false;
  input.value = '';
  box.scrollTop = box.scrollHeight;
  const sendBtn = document.getElementById('chatSend');
  if (sendBtn) { sendBtn.disabled = true; sendBtn.textContent = chatUiLabel('sending'); }
  try {
    const payload = { content: text, session_id: state.chat.sessionId || undefined };
    if (state.chat.language) payload.language = state.chat.language;
    const res = await api('POST', '/chat/messages', payload);
    received = true;
    if (!current() || chat.sessionId !== sessionId) return;
    state.chat.sessionId = res.session_id;
    if (res.language && res.language !== (state.chat.langData && state.chat.langData.language)) {
      await loadChatLanguage();
    }
    if (!current() || chat.sessionId !== res.session_id) return;
    appendAssistantResult(res);
    await loadSessions();
  } catch (e) {
    if (!current()) return;
    if (received) {
      toast('消息已发送，显示异常，请刷新会话。', 'error');
      return;
    }
    if (chat.sessionId !== sessionId) return;
    if (!input.value) {
      pending.remove();
      input.value = draft;
      input.focus();
    } else {
      const status = document.createElement('div');
      status.className = 'msg-meta';
      status.textContent = '未确认发送成功';
      pending.append(status);
    }
    const error = document.createElement('div');
    error.dataset.sendError = '';
    error.className = 'notice';
    error.setAttribute('role', 'alert');
    error.textContent = e.message + ' 未确认发送成功，请先检查会话记录再重试。';
    box.append(error);
  } finally {
    chat.sending = false;
    if (state.chat === chat) {
      const btn = document.getElementById('chatSend');
      if (btn) { btn.disabled = false; btn.textContent = chatUiLabel('send'); }
      if (box.isConnected) box.scrollTop = box.scrollHeight;
    }
  }
}

function appendAssistantResult(res) {
  const box = document.getElementById('chatMsgs');
  if (!box) return;
  const risk = res.risk || {};
  // 只在情绪关怀/人工转接/高危场景展示心理支持附加内容，避免与问题无关的打扰
  const support = ['emotion_chat', 'human_handover'].includes(res.intent) || !!risk.triggered;
  const actions = (res.actions || []).filter((a) => !a.url || !(res.reply || '').includes(a.url)).map((a) => `<button class="btn small" data-chat-action="${esc(a.url || '')}">${esc(a.label || '查看')}</button>`).join('');
  const seenSuggestions = new Set();
  const suggestions = support ? (res.suggestions || []).filter((text) => {
    const key = String(text).replace(/\s+/g, '').replace(/[。！？.!?；;]+$/, '');
    if (!key || seenSuggestions.has(key) || String(res.reply || '').replace(/\s+/g, '').includes(key)) return false;
    seenSuggestions.add(key);
    return true;
  }).map((s) => `<button class="chip" data-suggest="${esc(s)}">${esc(s)}</button>`).join('') : '';
  const resources = support && (res.resources || []).length
    ? `<details class="resource-box"><summary class="small">心理支持资源（点击展开）</summary>${res.resources.map((r) => `<div class="r-row"><div><b>${esc(r.name)}</b><div class="muted small">${esc(r.desc || '')}</div></div><span class="r-phone">${esc(r.phone || '')}</span></div>`).join('')}</details>`
    : '';
  const notice = support && res.notice ? `<div class="notice">${esc(res.notice)}</div>` : '';
  const recs = (res.data && res.data.forum_recommendations) || res.forum_recommendations || [];
  const recsHtml = recs.length
    ? `<div class="chat-forum-recs">${recs.map((r) => `<button class="chat-forum-rec" data-chat-post="${esc(String(r.id))}">🌏 ${esc(r.title || '')} <span class="muted small">${esc(r.country || '')}</span></button>`).join('')}</div>`
    : '';
  const html = `
    <div class="msg assistant">
      <div class="msg-meta">${esc(res.intent_label || '助手')}</div>
      <div class="msg-bubble">${linkify(res.reply || '')}</div>
      <div class="msg-extra">
        ${recsHtml}
        ${actions ? `<div class="row">${actions}</div>` : ''}
        ${suggestions ? `<div class="chat-suggest">${suggestions}</div>` : ''}
        ${resources}
        ${notice}
        ${chatFeedbackHtml(res.message_id)}
      </div>
    </div>`;
  box.insertAdjacentHTML('beforeend', html);
  bindChatFeedback(box.querySelector('.msg:last-child'));
  const nodes = box.querySelectorAll('.msg:last-child [data-suggest]');
  nodes.forEach((el) => el.addEventListener('click', () => {
    const inp = document.getElementById('chatInput');
    if (inp) { inp.value = el.dataset.suggest; inp.focus(); }
  }));
  const actionNodes = box.querySelectorAll('.msg:last-child [data-chat-action]');
  actionNodes.forEach((el) => el.addEventListener('click', () => {
    const url = el.dataset.chatAction || '';
    const map = { academic: 'academic', progress: 'progress', life: 'life', forum: 'forum', fees: 'fees', upsell: 'upsell', psych: 'psych', chat: 'chat' };
    const key = Object.keys(map).find((k) => url.includes(k));
    if (key) switchView(map[key]); else toast('该链接暂不支持在本页打开');
  }));
  const recNodes = box.querySelectorAll('.msg:last-child [data-chat-post]');
  recNodes.forEach((el) => el.addEventListener('click', async () => {
    const pid = el.dataset.chatPost;
    try {
      Object.assign(state.life.forum, { country: '', category: '', keyword: '', mine: false });
      await switchView('forum');
      if (state.view !== 'forum') return;
      if (!state.life.forum.items.some((item) => String(item.id) === pid)) {
        const post = await api('GET', `/life/forum/posts/${encodeURIComponent(pid)}`);
        if (state.view !== 'forum' || post.visibility !== 'public') return;
        state.life.forum.items.unshift(post);
        renderForumList();
      }
      const card = document.querySelector(`#lifeForumList [data-forum-post="${pid}"]`);
      if (card) {
        card.scrollIntoView({ behavior: 'smooth', block: 'center' });
        card.classList.add('forum-flash');
        setTimeout(() => card.classList.remove('forum-flash'), 1800);
        const rb = card.querySelector('[data-forum-replies]');
        if (rb) rb.click();
      } else {
        toast('帖子可能已被删除，或不在当前筛选列表中');
      }
    } catch (e) { toast(e.message || '跳转失败', 'error'); }
  }));
}

/* ============================================================
 * 模块二：心理关怀
 * ============================================================ */
async function viewPsych() {
  if (isStudent()) return viewPsychStudent();
  if (!isTeacher()) return noAccess();
  return viewPsychStaff();
}

function resourcesBoxHtml(resources) {
  if (!resources || !resources.length) return '';
  return `<div class="resource-box">${resources.map((r) => `
    <div class="r-row"><div><b>${esc(r.name)}</b><div class="muted small">${esc(r.desc || '')}</div></div><span class="r-phone">${esc(r.phone || '')}</span></div>`).join('')}</div>`;
}

async function viewPsychStudent() {
  const d = await api('GET', '/psych/me/overview');
  const p = d.profile || {};
  let html = `
    <div class="card">
      <div class="section-head">
        <h2>我的心理关怀</h2>
        <div class="row">
          <button class="btn primary" id="goChatBtn">和助手聊聊</button>
          <button class="btn small" id="refreshPsychBtn">刷新</button>
        </div>
      </div>
      ${d.has_pending_support ? '<div class="alert-box">老师已收到你的情况，会尽快与你联系，请保持手机畅通。你并不孤单。</div>' : ''}
      <div class="grid grid-3">
        <div class="stat-card"><span class="stat-label">当前情绪</span><span class="stat-num" style="font-size:18px">${esc(p.latest_emotion_tag || '暂无记录')}</span></div>
        <div class="stat-card"><span class="stat-label">情绪评分</span><span class="stat-num">${p.emotion_score ?? '—'}</span></div>
        <div class="stat-card"><span class="stat-label">最近互动</span><span class="stat-num" style="font-size:13px">${fmt(p.last_interaction_time)}</span></div>
      </div>
      ${p.weekly_summary ? `<div class="alert-box info" style="margin-top:12px">本周小结：${esc(p.weekly_summary)}</div>` : ''}
    </div>`;

  if ((d.suggestions || []).length) {
    html += `
      <div class="card">
        <h2>给你的小建议</h2>
        <ul class="tips-list">${d.suggestions.map((s) => `<li>${esc(s)}</li>`).join('')}</ul>
      </div>`;
  }
  html += `
    <div class="card">
      <h2>心理支持资源</h2>
      ${resourcesBoxHtml(d.resources)}
    </div>`;

  const recs = d.recent_records || [];
  html += `
    <div class="card">
      <h2>最近情绪记录</h2>
      ${recs.length ? `
        <div class="table-wrap"><table>
          <thead><tr><th>时间</th><th>情绪</th><th>评分</th><th>关键词</th></tr></thead>
          <tbody>${recs.map((r) => `
            <tr><td>${fmt(r.create_time || r.record_date)}</td><td>${esc(r.emotion_tag || '—')}</td><td>${r.emotion_score ?? '—'}</td><td>${esc((r.keywords || []).join('、') || '—')}</td></tr>`).join('')}
          </tbody>
        </table></div>` : emptyHtml('暂无情绪记录，和助手聊聊吧')}
      <div class="notice">${esc(d.notice || '')}</div>
    </div>`;

  mainEl().innerHTML = html;
  const go = document.getElementById('goChatBtn');
  if (go) go.addEventListener('click', () => switchView('chat'));
  const refresh = document.getElementById('refreshPsychBtn');
  if (refresh) refresh.addEventListener('click', () => switchView('psych'));
}

async function viewPsychStaff() {
  const f = state.psychFilter;
  const qs = new URLSearchParams();
  if (f.status) qs.set('status', f.status);
  if (f.risk_level) qs.set('risk_level', f.risk_level);
  const [stats, students, alerts] = await Promise.all([
    api('GET', '/psych/statistics'),
    api('GET', '/psych/students'),
    api('GET', '/psych/alerts' + (qs.toString() ? '?' + qs.toString() : '')),
  ]);
  state.students = (students.items || []).map((s) => Object.assign({}, s, { id: s.student_id ?? s.id }));
  const items = alerts.items || [];

  let html = `
    <div class="grid grid-4">
      <div class="stat-card"><span class="stat-label">心理预警总数</span><span class="stat-num">${stats.total ?? 0}</span></div>
      <div class="stat-card"><span class="stat-label">待处理</span><span class="stat-num orange">${stats.pending ?? 0}</span></div>
      <div class="stat-card"><span class="stat-label">高风险预警</span><span class="stat-num red">${(stats.by_risk && stats.by_risk.high) || 0}</span></div>
      <div class="stat-card"><span class="stat-label">跟进率</span><span class="stat-num blue">${stats.follow_rate ?? 0}%</span></div>
    </div>`;

  html += `
    <div class="section-title">重点关注学生（${state.students.length} 人）</div>
    <div class="card">
      ${state.students.length ? `
        <div class="table-wrap"><table>
          <thead><tr><th>学生</th><th>学校 / 专业</th><th>情绪 / 评分</th><th>风险</th><th>待处理预警</th><th>最近互动</th><th></th></tr></thead>
          <tbody>${state.students.map((s) => `
            <tr>
              <td><b>${esc(s.name)}</b></td>
              <td>${esc(s.school || '—')}<div class="muted small">${esc(s.major || '')}</div></td>
              <td>${esc(s.latest_emotion_tag || '—')} / ${s.emotion_score ?? '—'}</td>
              <td>${riskBadge(s.risk_level)}</td>
              <td>${s.pending_alerts ? `<span class="badge badge-orange">${s.pending_alerts}</span>` : '0'}</td>
              <td>${fmt(s.last_interaction_time)}</td>
              <td><button class="btn small" data-student-detail="${s.student_id}">查看</button></td>
            </tr>`).join('')}
          </tbody>
        </table></div>` : emptyHtml('暂无在管学生')}
    </div>`;

  html += `
    <div class="section-title">心理预警</div>
    <div class="card">
      <div class="row" style="margin-bottom:10px">
        <label class="row small" style="gap:6px">状态
          <select id="psychStatusFilter" class="input-sm" style="width:auto">
            ${[['', '全部'], ['pending', '待处理'], ['following', '跟进中'], ['resolved', '已解决'], ['dismissed', '已关闭']].map(([v, l]) => `<option value="${v}" ${f.status === v ? 'selected' : ''}>${l}</option>`).join('')}
          </select>
        </label>
        <label class="row small" style="gap:6px">风险级别
          <select id="psychRiskFilter" class="input-sm" style="width:auto">
            ${[['', '全部'], ['high', '高风险'], ['medium', '中风险'], ['low', '低风险']].map(([v, l]) => `<option value="${v}" ${f.risk_level === v ? 'selected' : ''}>${l}</option>`).join('')}
          </select>
        </label>
        <button class="btn small" id="psychApplyFilter">筛选</button>
      </div>
      ${items.length ? items.map(psychAlertCard).join('') : emptyHtml('暂无心理预警')}
    </div>`;

  mainEl().innerHTML = html;

  bind(document, '[data-student-detail]', 'click', (el) => openStudentPsychModal(Number(el.dataset.studentDetail)));
  bind(document, '#psychStatusFilter', 'change', (el) => { state.psychFilter.status = el.value; switchView('psych'); });
  bind(document, '#psychRiskFilter', 'change', (el) => { state.psychFilter.risk_level = el.value; switchView('psych'); });
  bindAlertActions('psych');
}

function psychAlertCard(a) {
  const level = a.risk_level || 'low';
  return `
    <div class="item-card alert-${esc(level)}">
      <div class="item-head">
        <div><span class="item-title">${esc(a.student_name)}</span> ${riskBadge(a.risk_level, a.risk_label)}</div>
        <div>${alertStatusBadge(a.status)}</div>
      </div>
      <div class="item-sub">班主任：${esc(a.class_teacher_name || '—')} · 触发时间：${fmt(a.create_time)}${a.is_false_positive ? ' · 误报' : ''}</div>
      <div>${esc(a.trigger_reason || '')}</div>
      ${a.follow_record ? `<div class="alert-box warn" style="margin-top:8px">跟进记录：${esc(a.follow_record)}${a.resolved_time ? '（' + fmt(a.resolved_time) + '）' : ''}</div>` : ''}
      <details style="margin-top:8px">
        <summary class="small" style="cursor:pointer;color:var(--brand)">填写跟进 / 标记误报</summary>
        <div class="field" style="margin-top:8px"><span>跟进记录</span><textarea data-follow-input="${a.id}">${esc(a.follow_record || '')}</textarea></div>
        <div class="row">
          <select data-follow-status="${a.id}" class="input-sm" style="width:auto">
            ${[['following', '跟进中'], ['resolved', '已解决'], ['dismissed', '已关闭']].map(([v, l]) => `<option value="${v}" ${(a.status === v ? 'selected' : v === 'following' && a.status === 'pending') ? 'selected' : ''}>${l}</option>`).join('')}
          </select>
          <button class="btn primary small" data-follow-psych="${a.id}">保存跟进</button>
          <button class="btn small danger" data-fp-psych="${a.id}">标记误报</button>
        </div>
      </details>
    </div>`;
}

async function openStudentPsychModal(studentId) {
  const d = await api('GET', `/psych/students/${studentId}/overview`);
  const p = d.profile || {};
  const records = d.records || [];
  const alerts = d.alerts || [];
  const html = `
    <div class="row" style="margin-bottom:10px">
      ${riskBadge(p.risk_level, p.risk_label)}
      <span class="badge badge-blue">情绪：${esc(p.latest_emotion_tag || '—')}</span>
      <span class="badge badge-gray">评分：${p.emotion_score ?? '—'}</span>
      <span class="badge badge-gray">最近互动：${fmt(p.last_interaction_time)}</span>
    </div>
    <p class="muted small">${esc(d.student.school || '')} ${esc(d.student.major || '')} ${esc(d.student.abroad_country || '')}</p>
    ${p.weekly_summary ? `<div class="alert-box info">本周小结：${esc(p.weekly_summary)}</div>` : ''}
    <div class="section-title" style="margin-top:12px">情绪记录</div>
    ${records.length ? `
      <div class="table-wrap"><table>
        <thead><tr><th>时间</th><th>情绪</th><th>评分</th><th>关键词</th><th>互动内容</th></tr></thead>
        <tbody>${records.map((r) => `
          <tr><td>${fmt(r.create_time || r.record_date)}</td><td>${esc(r.emotion_tag || '—')}</td><td>${r.emotion_score ?? '—'}</td><td>${esc((r.trigger_keywords || []).join('、') || '—')}</td><td>${esc(r.interaction_content || '—')}</td></tr>`).join('')}
        </tbody>
      </table></div>` : emptyHtml('暂无情绪记录')}
    <div class="section-title" style="margin-top:12px">预警记录</div>
    ${alerts.length ? alerts.map((a) => `
      <div class="item-card alert-${esc(a.risk_level || 'low')}">
        <div class="item-head"><div>${riskBadge(a.risk_level, a.risk_label)}</div>${alertStatusBadge(a.status)}</div>
        <div class="item-sub">触发时间：${fmt(a.create_time)}</div>
        <div>${esc(a.trigger_reason || '')}</div>
        ${a.follow_record ? `<div class="muted small" style="margin-top:6px">跟进：${esc(a.follow_record)}</div>` : ''}
      </div>`).join('') : emptyHtml('暂无预警记录')}`;
  openModal(`${d.student.name || '学生'} · 心理档案`, html);
}

function bindAlertActions(kind) {
  const prefix = kind === 'psych' ? 'psych' : 'risk';
  const base = kind === 'psych' ? '/psych/alerts' : '/risk/business-alerts';
  const reloadView = () => switchView(kind === 'psych' ? 'psych' : 'risk');

  bind(document, `[data-follow-${prefix}]`, 'click', async (el) => {
    const id = el.dataset.followPsych || el.dataset.followRisk;
    const recordEl = document.querySelector(`[data-follow-input="${id}"]`);
    const statusEl = document.querySelector(`[data-follow-status="${id}"]`);
    const record = recordEl ? recordEl.value.trim() : '';
    const status = statusEl ? statusEl.value : 'following';
    if (!record) { toast('请填写跟进记录', 'error'); return; }
    try {
      await api('POST', `${base}/${id}/follow`, { follow_record: record, status, is_false_positive: status === 'dismissed' });
      toast('跟进已保存', 'ok');
      closeModal();
      reloadView();
    } catch (e) { toast(e.message, 'error'); }
  });

  bind(document, `[data-fp-${prefix}]`, 'click', async (el) => {
    const id = el.dataset.fpPsych || el.dataset.fpRisk;
    if (!confirm('确认将该预警标记为误报并关闭吗？')) return;
    try {
      await api('POST', `${base}/${id}/false-positive`, { follow_record: '经核实为误报，标记关闭', status: 'dismissed', is_false_positive: true });
      toast('已标记为误报并关闭', 'ok');
      reloadView();
    } catch (e) { toast(e.message, 'error'); }
  });
}

/* ============================================================
 * 模块三：高危预警（业务高危 + 心理预警汇总）
 * ============================================================ */
async function viewRisk() {
  if (!isTeacher()) return noAccess();
  const f = state.riskFilter;
  const qs = new URLSearchParams();
  if (f.status) qs.set('status', f.status);
  if (f.risk_type) qs.set('risk_type', f.risk_type);
  const [summary, data, students] = await Promise.all([
    api('GET', '/risk/summary'),
    api('GET', '/risk/business-alerts' + (qs.toString() ? '?' + qs.toString() : '')),
    getStudents(),
  ]);
  state.students = students;
  const items = data.items || [];
  const typeLabels = metaLabels('business_risk_type');

  let html = `
    <div class="grid grid-4">
      <div class="stat-card"><span class="stat-label">待处理总数</span><span class="stat-num orange">${summary.pending_total ?? 0}</span></div>
      <div class="stat-card"><span class="stat-label">心理预警待处理</span><span class="stat-num red">${(summary.psych && summary.psych.pending) || 0}</span></div>
      <div class="stat-card"><span class="stat-label">业务风险待处理</span><span class="stat-num red">${(summary.business && summary.business.pending) || 0}</span></div>
      <div class="stat-card"><span class="stat-label">在管学生数</span><span class="stat-num blue">${summary.students_monitored ?? 0}</span></div>
    </div>`;

  html += `
    <div class="section-title">业务高危预警（退费/退单、退学、家庭破产/变故等）</div>
    <div class="card">
      <div class="row" style="margin-bottom:10px">
        <label class="row small" style="gap:6px">状态
          <select id="riskStatusFilter" class="input-sm" style="width:auto">
            ${[['', '全部'], ['pending', '待处理'], ['following', '跟进中'], ['resolved', '已解决'], ['dismissed', '已关闭']].map(([v, l]) => `<option value="${v}" ${f.status === v ? 'selected' : ''}>${l}</option>`).join('')}
          </select>
        </label>
        <label class="row small" style="gap:6px">风险类型
          <select id="riskTypeFilter" class="input-sm" style="width:auto">
            <option value="">全部</option>
            ${Object.entries(typeLabels).map(([k, v]) => `<option value="${k}" ${f.risk_type === k ? 'selected' : ''}>${esc(v)}</option>`).join('')}
          </select>
        </label>
        <button class="btn small" id="riskManualBtn">＋ 手工登记预警</button>
      </div>
      ${items.length ? items.map(businessAlertCard).join('') : emptyHtml('暂无业务高危预警')}
    </div>`;

  html += `
    <div class="card">
      <h2>心理高危预警</h2>
      <p class="muted small">心理预警由学生对话情绪检测自动触发，详细列表与跟进请在「心理关怀」模块查看。</p>
      <div class="row">
        <span class="badge badge-orange">待处理 ${(summary.psych && summary.psych.pending) || 0}</span>
        <span class="badge badge-red">高风险 ${(summary.psych && summary.psych.high) || 0}</span>
        <a href="javascript:void(0)" id="goPsychAlerts">前往心理关怀 →</a>
      </div>
    </div>`;

  mainEl().innerHTML = html;

  bind(document, '#riskStatusFilter', 'change', (el) => { state.riskFilter.status = el.value; switchView('risk'); });
  bind(document, '#riskTypeFilter', 'change', (el) => { state.riskFilter.risk_type = el.value; switchView('risk'); });
  const goPsych = document.getElementById('goPsychAlerts');
  if (goPsych) goPsych.addEventListener('click', () => switchView('psych'));
  const manualBtn = document.getElementById('riskManualBtn');
  if (manualBtn) manualBtn.addEventListener('click', () => openManualRiskModal(students));
  bindAlertActions('risk');
}

function businessAlertCard(a) {
  return `
    <div class="item-card alert-${esc(a.risk_level || 'high')}">
      <div class="item-head">
        <div>
          <span class="item-title">${esc(a.student_name)}</span>
          <span class="badge badge-orange">${esc(a.risk_type_label || a.risk_type)}</span>
          ${riskBadge(a.risk_level, a.risk_label)}
        </div>
        <div>${alertStatusBadge(a.status)}</div>
      </div>
      <div class="item-sub">来源：${esc(a.source || '—')} · 老师通知：${a.notified ? '已通知' : '未通知'} · 触发时间：${fmt(a.create_time)}</div>
      <div>${esc(a.trigger_reason || '')}</div>
      ${a.evidence_message ? `<div class="muted small" style="margin-top:4px">原始消息：${esc(a.evidence_message)}</div>` : ''}
      ${a.follow_record ? `<div class="alert-box warn" style="margin-top:8px">跟进记录：${esc(a.follow_record)}${a.resolved_time ? '（' + fmt(a.resolved_time) + '）' : ''}</div>` : ''}
      <details style="margin-top:8px">
        <summary class="small" style="cursor:pointer;color:var(--brand)">填写跟进 / 标记误报</summary>
        <div class="field" style="margin-top:8px"><span>跟进记录</span><textarea data-follow-input="${a.id}">${esc(a.follow_record || '')}</textarea></div>
        <div class="row">
          <select data-follow-status="${a.id}" class="input-sm" style="width:auto">
            ${[['following', '跟进中'], ['resolved', '已解决'], ['dismissed', '已关闭']].map(([v, l]) => `<option value="${v}" ${a.status === v ? 'selected' : ''}>${l}</option>`).join('')}
          </select>
          <button class="btn primary small" data-follow-risk="${a.id}">保存跟进</button>
          <button class="btn small danger" data-fp-risk="${a.id}">标记误报</button>
        </div>
      </details>
    </div>`;
}

function openManualRiskModal(students) {
  const typeLabels = metaLabels('business_risk_type');
  const body = openModal('手工登记业务高危预警', `
    <form id="manualRiskForm">
      <label class="field"><span>学生</span><select name="student_id" required>${studentOptions(students, { placeholder: '请选择学生' })}</select></label>
      <label class="field"><span>风险类型</span>
        <select name="risk_type">${Object.entries(typeLabels).map(([k, v]) => `<option value="${k}">${esc(v)}</option>`).join('')}</select>
      </label>
      <label class="field"><span>触发原因（必填）</span><textarea name="trigger_reason" required placeholder="例如：学生当面表达退费意愿 / 家长反馈家庭变故"></textarea></label>
      <label class="field"><span>依据说明（可选）</span><input name="evidence_message" type="text" placeholder="如沟通过程、联系方式等"></label>
      <div class="row"><button type="submit" class="btn primary">提交预警</button><button type="button" class="btn" data-close>取消</button></div>
    </form>`);
  const form = body.querySelector('#manualRiskForm');
  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    const fd = new FormData(form);
    try {
      await api('POST', '/risk/business-alerts', {
        student_id: Number(fd.get('student_id')),
        risk_type: fd.get('risk_type'),
        trigger_reason: fd.get('trigger_reason'),
        evidence_message: fd.get('evidence_message') || undefined,
      });
      toast('业务高危预警已登记，已通知班主任', 'ok');
      closeModal();
      switchView('risk');
    } catch (err) { toast(err.message, 'error'); }
  });
}

/* ============================================================
 * 模块四：学业考务
 * ============================================================ */
function deadlineCard(d, staff) {
  const dl = d.days_left;
  let countText = '';
  let countCls = 'badge-blue';
  if (d.status === 'done') { countText = '已完成'; countCls = 'badge-green'; }
  else if (dl < 0) { countText = `逾期 ${-dl} 天`; countCls = 'badge-red'; }
  else if (dl === 0) { countText = '今天截止'; countCls = 'badge-orange'; }
  else { countText = `还有 ${dl} 天`; countCls = dl <= 3 ? 'badge-orange' : 'badge-blue'; }
  const statusCls = d.status === 'done' ? 'badge-green' : d.status === 'missed' ? 'badge-red' : d.status === 'reminded' ? 'badge-orange' : 'badge-blue';
  const rdays = Array.isArray(d.reminder_days) ? d.reminder_days : [];
  return `
    <div class="item-card">
      <div class="item-head">
        <div><span class="item-title">${esc(d.title)}</span> <span class="badge badge-gray">${esc(d.deadline_type_label || d.deadline_type)}</span></div>
        <div class="row"><span class="badge ${countCls}">${countText}</span><span class="badge ${statusCls}">${esc(d.status_label || d.status)}</span></div>
      </div>
      <div class="item-sub">对象：${esc(d.student_name || '—')} · 截止：${fmt(d.deadline)} · 提醒：${d.reminder_enabled ? '开启（提前 ' + rdays.join('、') + ' 天）' : '关闭'}</div>
      ${d.description ? `<div>${esc(d.description)}</div>` : ''}
      <div class="row" style="margin-top:8px">
        <button class="btn small ${d.status === 'done' ? '' : 'primary'}" data-dl-status="${d.id}" data-target="${d.status === 'done' ? 'pending' : 'done'}">${d.status === 'done' ? '重新打开' : '标记已完成'}</button>
        ${!staff ? `<button class="btn small" data-dl-remind-toggle="${d.id}">提醒设置</button>` : ''}
      </div>
      ${!staff ? `
        <div class="dl-remind" id="remind-${d.id}" style="display:none;margin-top:8px;padding-top:8px;border-top:1px dashed var(--line)">
          <label class="row small" style="gap:4px"><input type="checkbox" id="rem-en-${d.id}" ${d.reminder_enabled ? 'checked' : ''} style="width:auto"> 开启提醒</label>
          <div class="row" style="margin:6px 0">
            ${[1, 3, 7].map((n) => `<label class="row small" style="gap:4px"><input type="checkbox" class="rem-day" data-dl="${d.id}" value="${n}" ${rdays.includes(n) ? 'checked' : ''} style="width:auto"> 提前 ${n} 天</label>`).join('')}
          </div>
          <button class="btn primary small" data-dl-save-remind="${d.id}">保存提醒设置</button>
        </div>` : ''}
    </div>`;
}

function scoreCardHtml(sc) {
  const rows = (sc.scores || []).map((s) => `
    <tr><td>${esc(s.course_name)}</td><td>${s.score ?? '—'}</td><td>${esc(s.semester || '—')}</td><td>${s.credit ?? '—'}</td></tr>`).join('');
  return `
    <div class="card">
      <h2>成绩查询与建议</h2>
      <div class="row" style="margin-bottom:8px">
        <span class="badge badge-blue">平均分 ${sc.average ?? '—'}</span>
        <span class="badge ${sc.low_count > 0 ? 'badge-red' : 'badge-green'}">不及格 ${sc.low_count ?? 0} 门</span>
      </div>
      ${rows ? `<div class="table-wrap"><table><thead><tr><th>课程</th><th>成绩</th><th>学期</th><th>学分</th></tr></thead><tbody>${rows}</tbody></table></div>` : emptyHtml('暂无成绩记录')}
      ${sc.advice ? `<div class="alert-box info" style="margin:10px 0 0">学业建议：${esc(sc.advice)}</div>` : ''}
      <div class="notice">成绩由教务系统维护，本页仅提供查询与建议；如有疑问请联系班主任核对。</div>
    </div>`;
}

function serviceRecordsHtml(rec) {
  const items = rec.records || [];
  const rows = items.map((r) => `
    <tr><td>${esc(r.service_type || '')}${r.leave_type ? ' / ' + esc(r.leave_type) : ''}</td><td>${esc(r.reason || '')}</td><td>${esc(r.status || '')}</td><td>${esc(r.approval_comment || '—')}</td><td>${fmt(r.create_time)}</td></tr>`).join('');
  return `
    <div class="card">
      <h2>教务服务记录（只读）</h2>
      ${rec.note ? `<p class="muted small">${esc(rec.note)}</p>` : ''}
      ${rows ? `<div class="table-wrap"><table><thead><tr><th>类型</th><th>事由</th><th>状态</th><th>审批意见</th><th>提交时间</th></tr></thead><tbody>${rows}</tbody></table></div>` : emptyHtml('暂无教务服务记录')}
    </div>`;
}

async function viewAcademic() {
  const staff = !isStudent();
  const tasks = [api('GET', '/academic/summary'), api('GET', '/academic/deadlines?include_done=true')];
  if (isStudent()) {
    tasks.push(api('GET', '/academic/scores'), api('GET', '/academic/service-records'));
  }
  if (staff) tasks.push(getStudents());
  const results = await Promise.all(tasks);
  const summary = results[0];
  const deadlines = results[1].items || [];
  const scores = isStudent() ? results[2] : null;
  const records = isStudent() ? results[3] : null;
  const students = staff ? results[2] : null;

  let html = `
    <div class="grid grid-3">
      <div class="stat-card"><span class="stat-label">待办节点</span><span class="stat-num">${summary.total ?? 0}</span></div>
      <div class="stat-card"><span class="stat-label">7 天内到期</span><span class="stat-num orange">${summary.within7 ?? 0}</span></div>
      <div class="stat-card"><span class="stat-label">已逾期</span><span class="stat-num red">${summary.overdue ?? 0}</span></div>
    </div>`;

  if (staff) {
    html += `
      <div class="section-title">考务节点管理</div>
      <div class="card">
        <div class="section-head">
          <h2>新建考务节点</h2>
          <div class="row">
            <button class="btn small" id="scanRemindersBtn">立即扫描提醒</button>
          </div>
        </div>
        <form id="deadlineForm">
          <div class="grid grid-3">
            <label class="field"><span>对象学生</span>
              <select name="student_id">
                <option value="">全体学生（公开节点）</option>
                ${studentOptions(students, { placeholder: '' })}
              </select>
            </label>
            <label class="field"><span>节点类型</span>
              <select name="deadline_type">
                ${Object.entries(metaLabels('deadline_type')).map(([k, v]) => `<option value="${k}">${esc(v)}</option>`).join('')}
              </select>
            </label>
            <label class="field"><span>截止时间</span><input name="deadline" type="datetime-local" required></label>
          </div>
          <label class="field"><span>节点标题</span><input name="title" type="text" required placeholder="例如：雅思考试报名截止"></label>
          <label class="field"><span>说明（可选）</span><input name="description" type="text"></label>
          <div class="grid grid-2">
            <label class="field"><span>提前提醒天数（逗号分隔）</span><input name="reminder_days" type="text" value="7,3,1"></label>
            <label class="row small" style="gap:6px;align-self:end;padding-bottom:8px"><input name="reminder_enabled" type="checkbox" checked style="width:auto"> 开启提醒</label>
          </div>
          <button type="submit" class="btn primary">创建节点</button>
        </form>
      </div>`;
  } else {
    html += `
      <div class="section-title">我的考务节点</div>`;
  }

  html += `<div class="card">${deadlines.length ? deadlines.map((d) => deadlineCard(d, staff)).join('') : emptyHtml('暂无考务节点')}</div>`;

  if (isStudent()) {
    html += scoreCardHtml(scores) + serviceRecordsHtml(records);
  } else {
    html += `
      <div class="section-title">成绩与教务服务记录</div>
      <div class="card">
        <div class="row" style="margin-bottom:10px">
          <label class="row small" style="gap:6px">选择学生
            <select id="academicStudentSelect" class="input-sm" style="width:auto">
              <option value="" disabled selected>请选择学生</option>
              ${studentOptions(students, { placeholder: '' })}
            </select>
          </label>
          <button class="btn small primary" id="loadAcademicStudentBtn">查询</button>
        </div>
        <div id="staffAcademicResult">${emptyHtml('选择学生后可查看成绩与教务服务记录（只读）')}</div>
      </div>`;
  }

  mainEl().innerHTML = html;

  bind(document, '[data-dl-status]', 'click', async (el) => {
    const id = el.dataset.dlStatus;
    const target = el.dataset.target;
    try {
      await api('PUT', `/academic/deadlines/${id}/status`, { status: target });
      toast(target === 'done' ? '已标记完成' : '已重新打开', 'ok');
      switchView('academic');
    } catch (e) { toast(e.message, 'error'); }
  });
  if (!staff) {
    bind(document, '[data-dl-remind-toggle]', 'click', (el) => {
      const box = document.getElementById('remind-' + el.dataset.dlRemindToggle);
      if (box) box.style.display = box.style.display === 'none' ? 'block' : 'none';
    });
    bind(document, '[data-dl-save-remind]', 'click', async (el) => {
      const id = el.dataset.dlSaveRemind;
      const enabledEl = document.getElementById('rem-en-' + id);
      const days = $$(`.rem-day[data-dl="${id}"]`, document).filter((x) => x.checked).map((x) => Number(x.value));
      try {
        await api('PUT', `/academic/deadlines/${id}/settings`, { enabled: enabledEl ? enabledEl.checked : true, remind_days: days });
        toast('提醒设置已保存', 'ok');
        switchView('academic');
      } catch (e) { toast(e.message, 'error'); }
    });
  }
  if (staff) {
    const form = document.getElementById('deadlineForm');
    if (form) form.addEventListener('submit', async (e) => {
      e.preventDefault();
      const fd = new FormData(form);
      const sid = fd.get('student_id');
      const days = String(fd.get('reminder_days') || '').split(',').map((x) => x.trim()).filter((x) => /^\d+$/.test(x)).map(Number);
      try {
        await api('POST', '/academic/deadlines', {
          student_id: sid ? Number(sid) : null,
          deadline_type: fd.get('deadline_type'),
          title: fd.get('title'),
          description: fd.get('description') || undefined,
          deadline: fd.get('deadline'),
          reminder_enabled: !!fd.get('reminder_enabled'),
          reminder_days: days.length ? days : undefined,
        });
        toast('考务节点已创建', 'ok');
        switchView('academic');
      } catch (err) { toast(err.message, 'error'); }
    });
    const scanBtn = document.getElementById('scanRemindersBtn');
    if (scanBtn) scanBtn.addEventListener('click', async () => {
      try {
        const r = await api('POST', '/academic/reminders/scan');
        toast(`扫描完成：扫描 ${r.scanned} 条，发送 ${r.sent} 条，跳过 ${r.skipped} 条，标记逾期 ${r.missed_marked} 条`, 'ok');
      } catch (e) { toast(e.message, 'error'); }
    });
    const loadBtn = document.getElementById('loadAcademicStudentBtn');
    if (loadBtn) loadBtn.addEventListener('click', async () => {
      const sel = document.getElementById('academicStudentSelect');
      const sid = sel ? sel.value : '';
      const box = document.getElementById('staffAcademicResult');
      if (!sid) { toast('请选择学生'); return; }
      box.innerHTML = '<div class="empty">加载中…</div>';
      try {
        const [sc, rec] = await Promise.all([
          api('GET', '/academic/scores?student_id=' + sid),
          api('GET', '/academic/service-records?student_id=' + sid),
        ]);
        box.innerHTML = scoreCardHtml(sc) + serviceRecordsHtml(rec);
        // 移除嵌套卡片外边距，使结果更紧凑
        $$('.card', box).forEach((c) => { c.style.boxShadow = 'none'; c.style.marginBottom = '10px'; });
      } catch (err) { box.innerHTML = emptyHtml(err.message); }
    });
  }
}

/* ============================================================
 * 模块五：进度追踪
 * ============================================================ */
function progressCard(p, staff) {
  const stageLabels = metaLabels('progress_stage');
  const cur = p.stage_index || 0;
  const steps = STAGES.map((s, i) => {
    const cls = i + 1 < cur ? 'done' : i + 1 === cur ? 'current' : '';
    return `<span class="stage-step ${cls}">${esc(stageLabels[s] || s)}</span>`;
  }).join('');
  return `
    <div class="item-card">
      <div class="item-head">
        <div>
          <span class="item-title">${esc(p.target_school || '—')}</span>
          ${p.target_major ? `<span class="badge badge-gray">${esc(p.target_major)}</span>` : ''}
          <span class="badge badge-blue">${esc(p.stage_label || p.stage)}</span>
        </div>
        <div>
          ${slaBadge(p)}
          ${p.is_stuck ? '<span class="badge badge-orange">存在卡点</span>' : '<span class="badge badge-green">进展正常</span>'}
        </div>
      </div>
      <div class="item-sub">${staff ? '学生：' + esc(p.student_name || '') + ' · ' : ''}最近更新：${fmt(p.last_updated)}${p.deadline ? ' · 预计完成：' + esc(p.deadline) : ''}</div>
      <div class="stage-steps">${steps}</div>
      ${p.progress_detail ? `<div style="margin-top:6px">${esc(p.progress_detail)}</div>` : ''}
      ${p.next_action ? `<div class="alert-box info" style="margin:8px 0 0">下一步：${esc(p.next_action)}</div>` : ''}
      <div class="muted small" style="margin-top:6px">负责人：${p.handler ? esc(p.handler.name || '') + (p.handler.department ? '（' + esc(p.handler.department) + '）' : '') + (p.handler.contact_info ? ' · ' + esc(p.handler.contact_info) : '') : '—'}</div>
      ${p.is_stuck && (p.stuck_tips || []).length ? `<ul class="tips-list" style="color:var(--orange)">${p.stuck_tips.map((t) => `<li>${esc(t)}</li>`).join('')}</ul>` : ''}
      ${(p.events || []).length ? `<div class="timeline" style="margin-top:8px">
        ${p.events.map((ev) => `<div class="tl-item"><span class="tl-dot"></span><div><div class="small"><b>${esc(ev.title || '进展')}</b> <span class="muted">${fmt(ev.create_time)}${ev.operator_name ? ' · ' + esc(ev.operator_name) : ''}</span></div>${ev.detail ? `<div class="muted small">${esc(ev.detail)}</div>` : ''}${(ev.evidence || []).length ? `<div class="small">${ev.evidence.map((x) => x && x.url ? `<a href="${esc(x.url)}" target="_blank" rel="noopener">📎 ${esc(x.name || '证据')}</a>` : '').join(' ')}</div>` : ''}</div></div>`).join('')}
      </div>` : ''}
      ${staff ? `<div class="row" style="margin-top:8px"><button class="btn small" data-progress-edit="${p.id}">更新进度</button></div>` : ''}
    </div>`;
}

function slaBadge(p) {
  if (!p || !p.sla_level || p.sla_level === 'ok') return p && p.stage === 'enrolled' ? '<span class="badge badge-green">已完成</span>' : '<span class="badge badge-green">SLA 正常</span>';
  if (p.sla_level === 'overdue') return `<span class="badge badge-red">SLA 已超时 ${p.elapsed_days || 0} 天</span>`;
  return `<span class="badge badge-orange">SLA 即将超时（${p.elapsed_days || 0}/${p.sla_days || 7} 天）</span>`;
}

function docStatusBadge(status) {
  const map = { pending_student: 'badge-orange', pending_guardian: 'badge-blue', confirmed: 'badge-green', rejected: 'badge-red' };
  const labels = { pending_student: '待学生确认', pending_guardian: '待家长确认', confirmed: '已确认', rejected: '已退回' };
  return `<span class="badge ${map[status] || 'badge-gray'}">${esc(labels[status] || status || '—')}</span>`;
}

function docCard(d, opts) {
  const o = opts || {};
  const canConfirm = o.canConfirm && d.status === (o.role === 'guardian' ? 'pending_guardian' : 'pending_student');
  return `<div class="item-card">
    <div class="item-head">
      <div><span class="item-title">${esc(d.title || '—')}</span> <span class="badge badge-gray">${esc(d.doc_type_label || d.doc_type || '')}</span> <span class="badge badge-gray">v${d.version_no || 1}</span></div>
      <div>${docStatusBadge(d.status)}</div>
    </div>
    <div class="item-sub">${o.showStudent ? '学生：' + esc(d.student_name || '') + ' · ' : ''}提交人：${esc(d.uploaded_by_name || '—')} · ${fmt(d.update_time || d.create_time)}${d.change_note ? ' · 修改说明：' + esc(d.change_note) : ''}</div>
    ${d.content ? `<div class="doc-content" style="margin-top:6px;white-space:pre-wrap">${esc(d.content)}</div>` : ''}
    ${d.file_url ? `<div class="small" style="margin-top:4px"><a href="${esc(d.file_url)}" target="_blank" rel="noopener">📎 查看附件</a></div>` : ''}
    ${d.student_confirmed ? `<div class="muted small" style="margin-top:4px">学生已确认 ${fmt(d.student_confirmed_at)}${d.student_comment ? ' · ' + esc(d.student_comment) : ''}</div>` : ''}
    ${d.guardian_confirmed ? `<div class="muted small" style="margin-top:4px">监护人已确认 ${fmt(d.guardian_confirmed_at)}${d.guardian_comment ? ' · ' + esc(d.guardian_comment) : ''}</div>` : ''}
    ${d.reject_reason ? `<div class="alert-box warn" style="margin-top:6px">退回原因：${esc(d.reject_reason)}</div>` : ''}
    ${canConfirm ? `<div class="row" style="margin-top:8px"><button class="btn primary small" data-doc-confirm="${d.id}" data-doc-role="${o.role || 'student'}">确认通过</button><button class="btn danger small" data-doc-reject="${d.id}" data-doc-role="${o.role || 'student'}">退回修改</button></div>` : ''}
  </div>`;
}

function bindDocConfirm(root, role) {
  const doConfirm = async (id, action, comment) => {
    await api('POST', `/progress/documents/${id}/confirm`, { action, comment: comment || undefined });
  };
  bind(root, '[data-doc-confirm]', 'click', async (el) => {
    try {
      await doConfirm(el.dataset.docConfirm, 'confirm');
      toast('已确认文书', 'ok');
      switchView(role === 'guardian' ? 'guardian' : 'progress');
    } catch (err) { toast(err.message, 'error'); }
  });
  bind(root, '[data-doc-reject]', 'click', (el) => {
    const body = openModal('退回修改', `
      <label class="field"><span>退回原因</span><textarea id="docRejectComment" rows="3" placeholder="请说明需要修改的地方"></textarea></label>
      <div class="row"><button class="btn danger" id="docRejectSubmit">确认退回</button><button class="btn" data-close>取消</button></div>`);
    body.querySelector('#docRejectSubmit').addEventListener('click', async () => {
      const comment = (body.querySelector('#docRejectComment').value || '').trim();
      if (!comment) { toast('请填写退回原因', 'error'); return; }
      try {
        await doConfirm(el.dataset.docReject, 'reject', comment);
        closeModal();
        toast('已退回修改', 'ok');
        switchView(role === 'guardian' ? 'guardian' : 'progress');
      } catch (err) { toast(err.message, 'error'); }
    });
  });
}

async function getStaffList(force = false) {
  if (state.staffList && !force) return state.staffList;
  const d = await api('GET', '/auth/staff');
  state.staffList = d.items || [];
  return state.staffList;
}

async function viewProgress() {
  const staff = isStaff();
  const f = state.progressFilter;
  const query = f.student_id ? '?student_id=' + f.student_id : '';
  const tasks = [api('GET', '/progress' + query), api('GET', '/progress/documents' + query)];
  if (staff) {
    tasks.push(getStudents());
    tasks.push(api('GET', '/progress/sla-alerts'));
    tasks.push(api('GET', '/progress/handovers'));
    tasks.push(getStaffList());
  }
  const results = await Promise.all(tasks);
  const data = results[0];
  const docData = results[1];
  const students = staff ? results[2] : null;
  const slaData = staff ? results[3] : null;
  const handoverData = staff ? results[4] : null;
  const staffList = staff ? results[5] : [];
  const items = data.items || [];
  const docs = docData.items || [];
  const summary = data.summary || {};
  const slaSummary = slaData ? (slaData.summary || {}) : {};
  state.progressItems = items;
  state.progressDocs = docs;
  state.progressSla = slaData ? (slaData.items || []) : [];

  let html = `
    <div class="grid grid-3">
      <div class="stat-card"><span class="stat-label">追踪中的申请</span><span class="stat-num">${summary.total ?? items.length}</span></div>
      <div class="stat-card"><span class="stat-label">存在卡点</span><span class="stat-num orange">${summary.stuck ?? 0}</span></div>
      <div class="stat-card"><span class="stat-label">已入学</span><span class="stat-num green">${(summary.stage_counts && summary.stage_counts['已入学']) || 0}</span></div>
    </div>`;

  if (staff) {
    html += `<div class="grid grid-3">
      <div class="stat-card"><span class="stat-label">SLA 已超时</span><span class="stat-num red">${slaSummary.overdue ?? 0}</span></div>
      <div class="stat-card"><span class="stat-label">SLA 即将超时</span><span class="stat-num orange">${slaSummary.warning ?? 0}</span></div>
      <div class="stat-card"><span class="stat-label">待确认文书</span><span class="stat-num">${docs.filter((d) => d.status !== 'confirmed').length}</span></div>
    </div>`;
  }

  if (staff) {
    html += `
      <div class="section-title">申请进度管理</div>
      <div class="card">
        <div class="row" style="margin-bottom:6px">
          <label class="row small" style="gap:6px">按学生筛选
            <select id="progressFilterSelect" class="input-sm" style="width:auto">
              ${studentOptions(students, { value: f.student_id, includeAll: true })}
            </select>
          </label>
        </div>
        <details>
          <summary class="small" style="cursor:pointer;color:var(--brand)">＋ 新增申请进度</summary>
          <form id="progressCreateForm" style="margin-top:10px">
            <div class="grid grid-3">
              <label class="field"><span>学生</span><select name="student_id" required>${studentOptions(students, { placeholder: '请选择学生' })}</select></label>
              <label class="field"><span>目标院校</span><input name="target_school" type="text" required></label>
              <label class="field"><span>目标专业</span><input name="target_major" type="text"></label>
              <label class="field"><span>当前阶段</span>
                <select name="stage">${Object.entries(metaLabels('progress_stage')).map(([k, v]) => `<option value="${k}">${esc(v)}</option>`).join('')}</select>
              </label>
              <label class="field"><span>预计完成时间</span><input name="deadline" type="date"></label>
              <label class="field"><span>负责人 ID（可选，默认当前登录人）</span><input name="handler_id" type="number" min="1"></label>
              <label class="field"><span>SLA 天数（默认 7）</span><input name="sla_days" type="number" min="1" value="7"></label>
            </div>
            <label class="field"><span>进度说明</span><textarea name="progress_detail" rows="2"></textarea></label>
            <label class="field"><span>下一步行动</span><input name="next_action" type="text"></label>
            <button type="submit" class="btn primary">创建进度</button>
          </form>
        </details>
      </div>`;
  }

  html += `<div class="section-title">${staff ? '学生申请进度' : '我的申请进度'}</div>
    <div>${items.length ? items.map((p) => progressCard(p, staff)).join('') : '<div class="card">' + emptyHtml('暂无申请进度记录') + '</div>'}</div>`;

  if (staff) {
    html += `<div class="section-title">SLA 预警 <button class="btn small" id="slaScanBtn">刷新预警</button></div>
      <div>${state.progressSla.length ? state.progressSla.map((s) => `<div class="item-card">
        <div class="item-head"><div><b>${esc(s.student_name || '')}</b> <span class="badge ${s.sla_level === 'overdue' ? 'badge-red' : 'badge-orange'}">${s.sla_level === 'overdue' ? '已超时' : '即将超时'}</span></div><div class="muted small">已用 ${s.elapsed_days ?? 0} / SLA ${s.sla_days ?? 7} 天</div></div>
        <div class="item-sub">${esc(s.target_school || '')}${s.target_major ? ' · ' + esc(s.target_major) : ''} · 阶段：${esc(s.stage_label || s.stage || '')} · 负责人：${esc(s.handler_name || '—')}</div>
      </div>`).join('') : emptyHtml('暂无 SLA 预警')}</div>`;
  }

  html += `<div class="section-title">文书版本与确认</div>`;
  if (staff) {
    const docTypeLabels = metaLabels('doc_type');
    html += `<div class="card"><details>
      <summary class="small" style="cursor:pointer;color:var(--brand)">＋ 上传 / 更新文书</summary>
      <form id="docCreateForm" style="margin-top:10px">
        <div class="grid grid-3">
          <label class="field"><span>学生</span><select name="student_id" required>${studentOptions(students, { placeholder: '请选择学生' })}</select></label>
          <label class="field"><span>文书类型</span><select name="doc_type">${Object.entries(docTypeLabels).map(([k, v]) => `<option value="${k}">${esc(v)}</option>`).join('')}</select></label>
          <label class="field"><span>标题</span><input name="title" type="text" required placeholder="如：个人陈述"></label>
          <label class="field"><span>修改说明</span><input name="change_note" type="text" placeholder="本版改了什么"></label>
          <label class="field"><span>附件 URL（可选）</span><input name="file_url" type="text"></label>
        </div>
        <label class="field"><span>正文内容</span><textarea name="content" rows="4"></textarea></label>
        <button type="submit" class="btn primary">提交文书</button>
      </form>
    </details></div>`;
  }
  html += `<div>${docs.length ? docs.map((d) => docCard(d, { showStudent: staff, canConfirm: !staff && isStudent(), role: 'student' })).join('') : '<div class="card">' + emptyHtml('暂无文书') + '</div>'}</div>`;

  if (staff) {
    const handovers = (handoverData && handoverData.items) || [];
    const hLabels = metaLabels('handover_status');
    html += `<div class="section-title">顾问交接</div>
      <div class="card"><details>
        <summary class="small" style="cursor:pointer;color:var(--brand)">＋ 发起交接</summary>
        <form id="handoverCreateForm" style="margin-top:10px">
          <div class="grid grid-2">
            <label class="field"><span>学生</span><select name="student_id" required>${studentOptions(students, { placeholder: '请选择学生' })}</select></label>
            <label class="field"><span>接收人</span><select name="to_user_id" required>${staffList.map((s) => `<option value="${s.id}">${esc(s.real_name || s.username)}（${esc(s.role_name || '')}）</option>`).join('')}</select></label>
          </div>
          <label class="field"><span>交接原因</span><textarea name="reason" rows="2"></textarea></label>
          <label class="field"><span>已做工作 / 决策</span><textarea name="decisions" rows="2"></textarea></label>
          <label class="field"><span>待办事项（每行一条）</span><textarea name="todos" rows="2"></textarea></label>
          <label class="field"><span>风险提示</span><textarea name="risk_notes" rows="2"></textarea></label>
          <button type="submit" class="btn primary">提交交接</button>
        </form>
      </details></div>
      <div>${handovers.length ? handovers.map((h) => `<div class="item-card">
        <div class="item-head"><div><b>${esc(h.student_name || '')}</b> <span class="badge ${h.status === 'accepted' ? 'badge-green' : h.status === 'cancelled' ? 'badge-gray' : 'badge-orange'}">${esc(hLabels[h.status] || h.status || '')}</span></div>
        <div class="muted small">${esc(h.from_user_name || '')} → ${esc(h.to_user_name || '')} · ${fmt(h.create_time)}</div></div>
        <div class="item-sub">原因：${esc(h.reason || '—')}</div>
        ${h.snapshot && Object.keys(h.snapshot || {}).length ? `<div class="alert-box info" style="margin-top:6px">交接包：${Object.entries(h.snapshot).filter(([, v]) => v != null && v !== '' && !(Array.isArray(v) && !v.length)).map(([k, v]) => `<span class="badge badge-gray" style="margin:2px">${esc({ stage: '阶段', latest_event: '最近进展', todos: '待办', risk_alerts: '风险', deadlines: '节点', documents: '文书', plan_summary: '方案', decisions: '已做工作', risk_notes: '风险提示' }[k] || k)}：${Array.isArray(v) ? esc(v.length + ' 项') : esc(String(v))}</span>`).join(' ')}</div>` : ''}
        ${h.risk_notes ? `<div class="muted small" style="margin-top:4px">风险提示：${esc(h.risk_notes)}</div>` : ''}
        ${h.status === 'pending' ? `<div class="row" style="margin-top:8px"><button class="btn primary small" data-handover-accept="${h.id}">接收</button><button class="btn small" data-handover-cancel="${h.id}">取消</button></div>` : ''}
      </div>`).join('') : emptyHtml('暂无交接记录')}</div>`;
  }

  mainEl().innerHTML = html;

  if (staff) {
    const filterSel = document.getElementById('progressFilterSelect');
    if (filterSel) filterSel.addEventListener('change', () => {
      state.progressFilter.student_id = filterSel.value;
      switchView('progress');
    });
    const form = document.getElementById('progressCreateForm');
    if (form) form.addEventListener('submit', async (e) => {
      e.preventDefault();
      const fd = new FormData(form);
      const payload = {
        student_id: Number(fd.get('student_id')),
        target_school: fd.get('target_school'),
        target_major: fd.get('target_major') || undefined,
        stage: fd.get('stage'),
        progress_detail: fd.get('progress_detail') || undefined,
        next_action: fd.get('next_action') || undefined,
      };
      if (fd.get('deadline')) payload.deadline = fd.get('deadline');
      if (fd.get('handler_id')) payload.handler_id = Number(fd.get('handler_id'));
      if (fd.get('sla_days')) payload.sla_days = Number(fd.get('sla_days'));
      try {
        await api('POST', '/progress', payload);
        toast('申请进度已创建', 'ok');
        switchView('progress');
      } catch (err) { toast(err.message, 'error'); }
    });
    bind(document, '[data-progress-edit]', 'click', (el) => {
      const p = state.progressItems.find((x) => x.id === Number(el.dataset.progressEdit));
      if (p) openProgressEditModal(p);
    });
    const slaBtn = document.getElementById('slaScanBtn');
    if (slaBtn) slaBtn.addEventListener('click', async () => {
      try {
        const r = await api('POST', '/progress/sla-alerts/scan');
        toast(`SLA 扫描完成：${r.alerts || 0} 条预警，通知 ${r.sent || 0} 条`, 'ok');
        switchView('progress');
      } catch (err) { toast(err.message, 'error'); }
    });
    const docForm = document.getElementById('docCreateForm');
    if (docForm) docForm.addEventListener('submit', async (e) => {
      e.preventDefault();
      const fd = new FormData(docForm);
      const payload = {
        student_id: Number(fd.get('student_id')),
        doc_type: fd.get('doc_type') || 'other',
        title: fd.get('title'),
        change_note: fd.get('change_note') || undefined,
        file_url: fd.get('file_url') || undefined,
        content: fd.get('content') || undefined,
      };
      try {
        await api('POST', '/progress/documents', payload);
        toast('文书已提交，等待学生确认', 'ok');
        switchView('progress');
      } catch (err) { toast(err.message, 'error'); }
    });
    const handoverForm = document.getElementById('handoverCreateForm');
    if (handoverForm) handoverForm.addEventListener('submit', async (e) => {
      e.preventDefault();
      const fd = new FormData(handoverForm);
      const todos = String(fd.get('todos') || '').split('\n').map((x) => x.trim()).filter(Boolean);
      const payload = {
        student_id: Number(fd.get('student_id')),
        to_user_id: Number(fd.get('to_user_id')),
        reason: fd.get('reason') || undefined,
        decisions: fd.get('decisions') || undefined,
        todos,
        risk_notes: fd.get('risk_notes') || undefined,
      };
      try {
        await api('POST', '/progress/handovers', payload);
        toast('交接已发起', 'ok');
        switchView('progress');
      } catch (err) { toast(err.message, 'error'); }
    });
    bind(document, '[data-handover-accept]', 'click', async (el) => {
      try {
        await api('POST', `/progress/handovers/${el.dataset.handoverAccept}/accept`);
        toast('已接收交接', 'ok');
        switchView('progress');
      } catch (err) { toast(err.message, 'error'); }
    });
    bind(document, '[data-handover-cancel]', 'click', async (el) => {
      try {
        await api('POST', `/progress/handovers/${el.dataset.handoverCancel}/cancel`);
        toast('已取消交接', 'ok');
        switchView('progress');
      } catch (err) { toast(err.message, 'error'); }
    });
  }
  bindDocConfirm(document, 'student');
}

function openProgressEditModal(p) {
  const stageLabels = metaLabels('progress_stage');
  const body = openModal(`更新进度 · ${p.target_school || ''}`, `
    <form id="progressEditForm">
      <div class="grid grid-2">
        <label class="field"><span>目标院校</span><input name="target_school" type="text" value="${esc(p.target_school || '')}" required></label>
        <label class="field"><span>目标专业</span><input name="target_major" type="text" value="${esc(p.target_major || '')}"></label>
        <label class="field"><span>当前阶段</span>
          <select name="stage">${Object.entries(stageLabels).map(([k, v]) => `<option value="${k}" ${k === p.stage ? 'selected' : ''}>${esc(v)}</option>`).join('')}</select>
        </label>
        <label class="field"><span>预计完成时间</span><input name="deadline" type="date" value="${esc((p.deadline || '').slice(0, 10))}"></label>
        <label class="field"><span>SLA 天数</span><input name="sla_days" type="number" min="1" value="${p.sla_days || 7}"></label>
      </div>
      <label class="field"><span>进度说明</span><textarea name="progress_detail" rows="3">${esc(p.progress_detail || '')}</textarea></label>
      <label class="field"><span>下一步行动</span><input name="next_action" type="text" value="${esc(p.next_action || '')}"></label>
      <label class="field"><span>本次进展标题（写入时间轴，可选）</span><input name="event_title" type="text" placeholder="如：已提交网申"></label>
      <label class="field"><span>本次进展说明（可选）</span><textarea name="event_detail" rows="2"></textarea></label>
      <label class="field"><span>证据链接（每行一条，格式：名称|链接）</span><textarea name="evidence" rows="2" placeholder="网申确认邮件|https://..."></textarea></label>
      <div class="row"><button type="submit" class="btn primary">保存更新</button><button type="button" class="btn" data-close>取消</button></div>
    </form>`);
  const form = body.querySelector('#progressEditForm');
  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    const fd = new FormData(form);
    const payload = {
      target_school: fd.get('target_school'),
      target_major: fd.get('target_major') || '',
      stage: fd.get('stage'),
      progress_detail: fd.get('progress_detail') || '',
      next_action: fd.get('next_action') || '',
    };
    if (fd.get('deadline')) payload.deadline = fd.get('deadline');
    if (fd.get('sla_days')) payload.sla_days = Number(fd.get('sla_days'));
    if (fd.get('event_title')) payload.event_title = fd.get('event_title');
    if (fd.get('event_detail')) payload.event_detail = fd.get('event_detail');
    const evidenceLines = String(fd.get('evidence') || '').split('\n').map((x) => x.trim()).filter(Boolean);
    if (evidenceLines.length) {
      payload.evidence = evidenceLines.map((line) => {
        const idx = line.indexOf('|');
        return idx >= 0 ? { name: line.slice(0, idx).trim() || '证据', url: line.slice(idx + 1).trim() } : { name: '证据', url: line };
      });
    }
    try {
      await api('PUT', `/progress/${p.id}`, payload);
      toast('进度已更新，已通知学生', 'ok');
      closeModal();
      switchView('progress');
    } catch (err) { toast(err.message, 'error'); }
  });
}

/* ============================================================
 * 监护人视图：仅进度追踪 + 文书确认（只读）
 * ============================================================ */
async function viewGuardian() {
  const childData = await api('GET', '/guardian/children');
  const children = childData.items || [];
  if (!children.length) {
    mainEl().innerHTML = `<div class="card">${emptyHtml('暂无已授权的学生。请联系机构为学生开通监护人授权后再查看。')}</div>`;
    return;
  }
  if (!state.guardianChildId || !children.some((c) => c.student_id === state.guardianChildId)) {
    state.guardianChildId = children[0].student_id;
  }
  const child = children.find((c) => c.student_id === state.guardianChildId);
  const data = await api('GET', `/guardian/children/${state.guardianChildId}/overview`);
  const stu = data.student || {};
  const progress = data.progress || [];
  const docs = data.documents || [];

  mainEl().innerHTML = `
    <div class="card">
      <div class="section-head"><h2>${esc(stu.name || child.student_name || '学生')} 的申请进度</h2><span class="badge badge-blue">监护人只读授权</span></div>
      <div class="row">
        <label class="row small" style="gap:6px">选择学生
          <select id="guardianChildSelect" class="input-sm" style="width:auto">${children.map((c) => `<option value="${c.student_id}" ${c.student_id === state.guardianChildId ? 'selected' : ''}>${esc(c.student_name || ('学生' + c.student_id))}（${esc(c.relation || '监护人')}）</option>`).join('')}</select>
        </label>
      </div>
      <div class="muted small" style="margin-top:6px">${esc(stu.school || '')}${stu.major ? ' · ' + esc(stu.major) : ''}${stu.abroad_country ? ' · 目标国家：' + esc(stu.abroad_country) : ''}${child.expires_at ? ' · 授权有效期至 ' + esc((child.expires_at || '').slice(0, 16)) : ''}</div>
    </div>
    <div class="grid grid-3">
      <div class="stat-card"><span class="stat-label">追踪中的申请</span><span class="stat-num">${progress.length}</span></div>
      <div class="stat-card"><span class="stat-label">文书总数</span><span class="stat-num">${docs.length}</span></div>
      <div class="stat-card"><span class="stat-label">待家长确认</span><span class="stat-num orange">${docs.filter((d) => d.status === 'pending_guardian').length}</span></div>
    </div>
    <div class="section-title">申请进度</div>
    <div>${progress.length ? progress.map((p) => progressCard(p, false)).join('') : '<div class="card">' + emptyHtml('暂无申请进度记录') + '</div>'}</div>
    <div class="section-title">文书版本与确认</div>
    <div>${docs.length ? docs.map((d) => docCard(d, { showStudent: false, canConfirm: true, role: 'guardian' })).join('') : '<div class="card">' + emptyHtml('暂无文书') + '</div>'}</div>
    ${(data.applications || []).length ? `<div class="section-title">申请项目</div><div class="card">${data.applications.map((a) => `<div class="ws-row"><div><strong>${esc(a.target_school || '')}</strong> ${esc(a.target_major || '')} <span class="badge badge-blue">${esc(a.stage_label || a.stage || '')}</span>${a.deadline ? ` <span class="badge badge-orange">截止 ${esc(fmt(a.deadline))}</span>` : ''}</div><div class="muted">${esc(a.progress_detail || a.next_action || '')}</div></div>`).join('')}</div>` : ''}
    ${(data.tasks || []).length ? `<div class="section-title">服务任务</div><div class="card">${data.tasks.map((t) => `<div class="ws-row"><div><strong>${esc(t.title || '')}</strong> <span class="badge">${esc(t.task_type_label || t.task_type || '')}</span> <span class="badge ${t.status === 'done' ? 'badge-green' : t.overdue ? 'badge-red' : 'badge-blue'}">${esc(t.status_label || t.status || '')}</span>${t.due_at ? ` <span class="badge badge-orange">截止 ${esc(fmt(t.due_at))}</span>` : ''}</div><div class="muted">${esc(t.description || '')}</div></div>`).join('')}</div>` : ''}
    ${(data.materials || []).length ? `<div class="section-title">材料版本</div><div class="card">${data.materials.map((m) => `<div class="ws-row"><div><strong>${esc(m.title || '')}</strong> <span class="badge">v${m.version_no || 1}</span> <span class="badge ${m.verify_status === 'verified' ? 'badge-green' : m.verify_status === 'issue' ? 'badge-red' : 'badge-orange'}">${esc(m.verify_status === 'verified' ? '已核验' : m.verify_status === 'issue' ? '疑点' : '待核验')}</span></div><div class="muted">${esc(m.content || '')}${m.verify_note ? ' · ' + esc(m.verify_note) : ''}</div></div>`).join('')}</div>` : ''}
    ${(data.communications || []).length ? `<div class="section-title">沟通纪要</div><div class="card">${data.communications.map((c) => `<div class="ws-row"><div><strong>${esc(c.title || '')}</strong> <span class="badge">${esc(c.channel_label || c.channel || '')}</span> <span class="muted">${esc(fmt(c.occurred_at))}</span></div><div class="muted">${esc(c.content || '')}</div></div>`).join('')}</div>` : ''}
    ${(data.offers || []).length ? `<div class="section-title">录取结果</div><div class="card">${data.offers.map((o) => `<div class="ws-row"><div><strong>${esc(o.school || '')}</strong> ${esc(o.program || '')} <span class="badge badge-blue">${esc(o.result_type_label || o.result_type || '')}</span> <span class="badge ${o.status === 'accepted' ? 'badge-green' : o.status === 'declined' ? 'badge-red' : 'badge-orange'}">${esc(o.status_label || o.status || '')}</span></div><div class="muted">${esc(o.country || '')}${o.scholarship ? ' · 奖学金：' + esc(o.scholarship) : ''}</div></div>`).join('')}</div>` : ''}
    ${(data.predeparture || []).length ? `<div class="section-title">行前准备</div><div class="card">${data.predeparture.map((x) => `<div class="ws-row"><div><strong>${esc(x.title || '')}</strong> <span class="badge">${esc(x.category_label || x.category || '')}</span> <span class="badge ${x.status === 'done' ? 'badge-green' : 'badge-orange'}">${esc(x.status_label || x.status || '')}</span></div><div class="muted">${esc(x.description || '')}</div></div>`).join('')}</div>` : ''}
    ${data.fees ? `<div class="section-title">费用总览</div><div class="card"><div class="ws-kv-grid">${wsLine('合同数量', data.fees.contract_count)}${wsLine('费用合计', data.fees.charge_total)}${wsLine('第三方费用', data.fees.third_party_total)}${wsLine('平均满意度', data.fees.avg_satisfaction)}</div></div>` : ''}
  `;
  const select = document.getElementById('guardianChildSelect');
  if (select) select.addEventListener('change', () => {
    state.guardianChildId = Number(select.value);
    switchView('guardian');
  });
  bindDocConfirm(document, 'guardian');
}

/* ============================================================
 * 模块六：生活支持
 * ============================================================ */
async function viewLife() {
  const countryData = await api('GET', '/life/countries');
  const countries = countryData.items || [];
  if (!state.life.init) {
    state.life.init = true;
    const stuCountry = state.user && state.user.student && state.user.student.abroad_country;
    if (stuCountry && countries.includes(stuCountry)) state.life.country = stuCountry;
  }
  const catLabels = metaLabels('life_category');
  const manage = isTeacher();

  mainEl().innerHTML = `
    <div class="card">
      <div class="section-head">
        <h2>海外生活支持</h2>
        ${manage ? '<button class="btn primary small" id="lifeAddBtn">＋ 新增知识</button>' : ''}
      </div>
      <div class="row" style="margin-bottom:10px">
        <label class="row small" style="gap:6px">国家 / 地区
          <select id="lifeCountry" class="input-sm" style="width:auto">
            <option value="">全部国家</option>
            ${countries.map((c) => `<option value="${esc(c)}" ${c === state.life.country ? 'selected' : ''}>${esc(c)}</option>`).join('')}
          </select>
        </label>
        <div class="row" style="gap:6px" id="lifeKeywordRow">
          <input id="lifeKeyword" class="input-sm" type="text" placeholder="搜索医疗、交通、租房…" value="${esc(state.life.keyword)}" style="width:200px">
          <button class="btn small" id="lifeSearchBtn">搜索</button>
        </div>
      </div>
      <div class="chips" id="lifeCats">
        <button class="chip ${state.life.category === '' ? 'active' : ''}" data-cat="">全部</button>
        ${Object.entries(catLabels).map(([k, v]) => `<button class="chip ${state.life.category === k ? 'active' : ''}" data-cat="${k}">${esc(v)}</button>`).join('')}
      </div>
    </div>
    <div id="lifeEmergency"></div>
    <div class="section-title">生活知识库</div>
    <div id="lifeList"></div>`;

  const countrySel = document.getElementById('lifeCountry');
  if (countrySel) countrySel.addEventListener('change', () => {
    state.life.country = countrySel.value;
    refreshLifeResults();
  });
  const searchBtn = document.getElementById('lifeSearchBtn');
  const keywordInput = document.getElementById('lifeKeyword');
  const doSearch = () => {
    state.life.keyword = keywordInput ? keywordInput.value.trim() : '';
    refreshLifeResults();
  };
  if (searchBtn) searchBtn.addEventListener('click', doSearch);
  if (keywordInput) keywordInput.addEventListener('keydown', (e) => { if (e.key === 'Enter') doSearch(); });
  bind(document, '#lifeCats [data-cat]', 'click', (el) => {
    state.life.category = el.dataset.cat;
    $$('#lifeCats .chip').forEach((c) => c.classList.toggle('active', c.dataset.cat === state.life.category));
    refreshLifeResults();
  });
  if (manage) {
    const addBtn = document.getElementById('lifeAddBtn');
    if (addBtn) addBtn.addEventListener('click', () => openLifeKnowledgeModal(null, countries));
  }
  await refreshLifeResults();
}

/* ---------- 留学圈 ---------- */
async function viewForum() {
  if (!isStudent()) return;
  const data = await api('GET', '/life/forum/countries');
  if (state.view !== 'forum') return;
  const forumCountries = data.items || [];
  state.life.forumCountries = forumCountries;
  const catLabels = metaLabels('life_category');
  const f = state.life.forum;
  mainEl().innerHTML = `
    <section id="lifePanelForum" aria-label="留学圈">
      <div class="card life-filter-card">
        <div class="section-head life-community-head">
          <div><h2>留学圈</h2><div class="muted small">分享当地生活，向同学提问</div></div>
          <div class="row" style="gap:6px">
            <button class="btn small" id="forumInboxBtn">我的私信</button>
            <button class="btn primary small" id="forumNewBtn" disabled>＋ 发帖</button>
          </div>
        </div>
        <div class="life-filter-row">
          <label class="field life-field-country"><span>国家 / 地区</span>
            <select id="forumCountry" class="input-sm">
              <option value="">全部国家和地区</option>
              ${forumCountries.map((c) => `<option value="${esc(c)}" ${c === f.country ? 'selected' : ''}>${esc(c)}</option>`).join('')}
            </select>
          </label>
          <label class="field life-field-search"><span>搜索帖子</span>
            <div class="life-search-box">
              <input id="forumKeyword" class="input-sm" type="text" placeholder="搜索帖子标题、内容…" value="${esc(f.keyword)}">
              <button class="btn small primary" id="forumSearchBtn">搜索</button>
            </div>
          </label>
        </div>
        <div class="life-forum-filter-row">
          <div class="chips" id="forumCats">
            <button class="chip ${f.category === '' ? 'active' : ''}" data-fcat="">全部</button>
            ${Object.entries(catLabels).map(([k, v]) => `<button class="chip ${f.category === k ? 'active' : ''}" data-fcat="${k}">${esc(v)}</button>`).join('')}
          </div>
          <label class="row small" style="gap:4px;white-space:nowrap"><input type="checkbox" id="forumMine" ${f.mine ? 'checked' : ''}>只看我的</label>
        </div>
      </div>
      <div class="alert-box info life-demo-notice">公开内容可被其他同学查看和回复。请勿发布证件号、联系方式等个人信息。</div>
      <div id="lifeForumList"></div>
    </section>`;
  const fCountry = document.getElementById('forumCountry');
  if (fCountry) fCountry.addEventListener('change', () => {
    state.life.forum.country = fCountry.value;
    refreshForum();
  });
  const fKeyword = document.getElementById('forumKeyword');
  const fSearchBtn = document.getElementById('forumSearchBtn');
  const doForumSearch = () => {
    state.life.forum.keyword = fKeyword ? fKeyword.value.trim() : '';
    refreshForum();
  };
  if (fSearchBtn) fSearchBtn.addEventListener('click', doForumSearch);
  if (fKeyword) fKeyword.addEventListener('keydown', (e) => { if (e.key === 'Enter') doForumSearch(); });
  const fMine = document.getElementById('forumMine');
  if (fMine) fMine.addEventListener('change', () => {
    state.life.forum.mine = fMine.checked;
    refreshForum();
  });
  bind(mainEl(), '#forumCats [data-fcat]', 'click', (el) => {
    state.life.forum.category = el.dataset.fcat;
    $$('#forumCats .chip').forEach((c) => c.classList.toggle('active', c.dataset.fcat === state.life.forum.category));
    refreshForum();
  });
  const forumNewBtn = document.getElementById('forumNewBtn');
  if (forumNewBtn) forumNewBtn.addEventListener('click', () => openForumPostModal(null, forumCountries));
  const forumInboxBtn = document.getElementById('forumInboxBtn');
  if (forumInboxBtn) forumInboxBtn.addEventListener('click', () => openForumInbox());

  await refreshForum();
}


function forumTime(v) {
  if (!v) return '—';
  const s = String(v).replace('T', ' ');
  return s.length > 19 ? s.slice(0, 19) : s;
}

async function refreshForum() {
  if (!isStudent()) return;
  const f = state.life.forum;
  const requestId = f.requestId = (f.requestId || 0) + 1;
  const qs = new URLSearchParams();
  if (f.country) qs.set('country', f.country);
  if (f.category) qs.set('category', f.category);
  if (f.keyword) qs.set('keyword', f.keyword);
  if (f.mine) qs.set('mine', 'true');
  qs.set('limit', '100');
  let data;
  try {
    data = await api('GET', '/life/forum/posts?' + qs.toString());
    if (requestId !== f.requestId || state.view !== 'forum') return;
  } catch (e) {
    if (requestId !== f.requestId || state.view !== 'forum') return;
    const box = document.getElementById('lifeForumList');
    if (box) box.innerHTML = `<div class="card">${emptyHtml(e.message || '加载失败')}</div>`;
    return;
  }
  f.publicReady = data.public_ready === true;
  const create = document.getElementById('forumNewBtn');
  if (create) create.disabled = false;
  const notice = document.querySelector('#lifePanelForum .life-demo-notice');
  if (notice) notice.textContent = f.publicReady
    ? '公开内容可被其他同学查看和回复。请勿发布证件号、联系方式等个人信息。'
    : '公开内容审核暂未开启。你可以查看公开帖、发私信，或将新帖保存为仅自己可见。';
  f.items = data.items || [];
  f.total = data.total || 0;
  renderForumList();
}

function renderForumList() {
  const box = document.getElementById('lifeForumList');
  if (!box) return;
  const f = state.life.forum;
  const items = f.items || [];
  if (!items.length) {
    box.innerHTML = `<div class="card">${emptyHtml('还没有帖子，来发第一帖吧～')}</div>`;
    return;
  }
  box.innerHTML = items.map((p) => `
    <div class="item-card forum-card" data-forum-post="${p.id}">
      <div class="item-head">
        <div>
          <span class="item-title">${esc(p.title)}</span>
          <span class="badge badge-gray">${esc(p.country)}</span>
          <span class="badge badge-blue">${esc(p.category_label || p.category)}</span>
          <span class="badge ${p.visibility === 'public' ? 'badge-green' : 'badge-orange'}">${p.visibility === 'public' ? '所有人可见' : '仅自己可见'}</span>
        </div>
        ${p.is_mine ? `<div class="row" style="gap:6px"><button class="btn small" data-forum-edit="${p.id}">编辑</button><button class="btn small danger" data-forum-del="${p.id}">删除</button></div>` : ''}
      </div>
      <div class="forum-meta muted small">${forumAvatar(p, 'post')} ${p.is_mine ? '' : esc(p.nickname || '社区同学')} · ${esc(forumTime(p.update_time || p.create_time))}</div>
      <div class="forum-content" data-forum-body="${p.id}">${esc(p.content).replace(/\n/g, '<br>')}</div>
      <div class="row forum-actions">
        ${p.visibility === 'public' ? `<button class="btn small" data-forum-replies="${p.id}">💬 回复（${p.reply_count || 0}）</button>` : '<span class="muted small">仅自己可见，不接收回复</span>'}
      </div>
      <div class="forum-reply-box" id="forumReplies${p.id}" style="display:none"></div>
    </div>`).join('');

  bind(box, '[data-forum-edit]', 'click', (el) => {
    const p = (f.items || []).find((x) => String(x.id) === String(el.dataset.forumEdit));
    if (p) openForumPostModal(p, state.life.forumCountries || []);
  });
  bind(box, '[data-forum-del]', 'click', async (el) => {
    if (!confirm('确认删除这条帖子吗？该操作不可恢复。')) return;
    try {
      await api('DELETE', `/life/forum/posts/${el.dataset.forumDel}`);
      toast('帖子已删除', 'ok');
      await refreshForum();
    } catch (e) { toast(e.message, 'error'); }
  });
  bind(box, '[data-forum-replies]', 'click', (el) => openForumReplies(el.dataset.forumReplies));
  bindForumProfile(box);
}

function forumAvatar(item, kind) {
  if (item.is_mine) return '<span class="badge badge-gray">我</span>';
  return `<button type="button" class="forum-avatar" data-forum-profile="${esc(String(item.id))}"
          data-kind="${kind}" aria-label="查看同学资料" title="查看同学资料">同</button>`;
}

function bindForumProfile(root) {
  bind(root, '[data-forum-profile]', 'click', (el) => openForumProfile(el.dataset.kind, el.dataset.forumProfile));
}

async function openForumProfile(kind, key) {
  const path = `/life/forum/private/contact/${kind}/${encodeURIComponent(key)}`;
  try {
    const p = await api('GET', path + '/profile');
    const chat = p.chat || {};
    const body = openModal('同学资料', `
      <div class="profile-card">
        <h3>${esc(p.nickname)}</h3>
        <p>公开帖子 ${Number(p.post_count)} 篇</p>
        <div class="notice">仅显示社区昵称与公开发帖数。私信时请保护个人信息，谨防转账诈骗。</div>
        ${chat.can_send ? '<button class="btn primary" id="profileChatBtn">发私信</button>' : ''}
        ${chat.notice ? `<p class="muted">${esc(chat.notice)}</p>` : ''}
        <button class="btn" id="profileInboxBtn">我的私信</button>
      </div>`);
    body.querySelector('#profileInboxBtn').addEventListener('click', openForumInbox);
    const btn = body.querySelector('#profileChatBtn');
    if (btn) btn.addEventListener('click', () => {
      const panel = openModal('给社区同学发私信', `
        <form class="forum-reply-form">
          <textarea name="content" maxlength="2000" rows="4" placeholder="写下你的消息" required></textarea>
          <p class="notice">私信会保留记录。请勿发送验证码、银行卡号等敏感信息。</p>
          <button type="submit" class="btn primary">发送私信</button>
        </form>`);
      const form = panel.querySelector('form');
      form.addEventListener('submit', async (event) => {
        event.preventDefault();
        const content = form.elements.content.value.trim();
        if (!content || form.querySelector('button').disabled) return;
        form.querySelector('button').disabled = true;
        try {
          const result = await api('POST', path, { content });
          if (result.sender_notice) toast(result.sender_notice, 'info');
          closeModal();
          await openPrivateChat(result.peer.student_id);
        } catch (err) {
          form.querySelector('button').disabled = false;
          toast(err.message, 'error');
        }
      });
    });
  } catch (err) { toast(err.message, 'error'); }
}

async function openForumInbox() {
  let d;
  try {
    d = await api('GET', '/life/forum/private/conversations');
  } catch (e) {
    toast(e.message || '加载失败', 'error');
    return;
  }
  const items = d.items || [];
  const body = openModal('同学私信', `
    ${items.length ? items.map((c) => `
      <div class="private-conv" data-conv="${c.student_id}">
        <div>
          <b>${esc(c.username || '同学')}</b>
          ${c.sensitive_count ? `<span class="badge badge-orange">⚠ 含敏感词 ${c.sensitive_count}</span>` : ''}
          <div class="muted small private-preview">${esc(c.last_from_me ? '我：' : '')}${esc(c.last_content || '')}</div>
        </div>
        <span class="muted small">${esc(forumTime(c.last_time))}</span>
      </div>`).join('')
      : '<div class="muted small">暂无私信，去留学圈点击同学头像聊聊吧～</div>'}`);
  body.querySelectorAll('[data-conv]').forEach((el) => {
    el.addEventListener('click', () => openPrivateChat(Number(el.dataset.conv)));
  });
}

/* ---------- 一对一私信（记录同时永久保存在后台本地磁盘 JSONL） ---------- */
async function openPrivateChat(peerId, usernameHint) {
  let d;
  try {
    d = await api('GET', `/life/forum/private/${encodeURIComponent(peerId)}/messages`);
  } catch (e) {
    toast(e.message || '加载失败', 'error');
    return;
  }
  const peer = d.peer || {};
  const items = d.items || [];
  const alerts = d.sensitive_alerts || [];
  const body = openModal(`与 ${peer.username || usernameHint || '同学'} 的私信`, `
    <div class="private-head-row">
      <button class="btn small" id="privateBackBtn">← 私信列表</button>
    </div>
    ${alerts.length ? `<div class="alert-box warn">⚠️ 对方有 ${alerts.length} 条消息包含敏感词，请勿转账、泄露验证码或银行卡信息，谨防诈骗。</div>` : ''}
    <div class="private-msgs" id="privateMsgs">
      ${items.length ? items.map(privateMsgHtml).join('') : '<div class="muted small">还没有私信，打个招呼吧～</div>'}
    </div>
    <form id="privateMsgForm" class="forum-reply-form">
      <textarea name="content" rows="2" maxlength="2000" placeholder="发私信给 ${esc(peer.username || '同学')}…（仅双方可见，记录永久保存）" required></textarea>
      <button type="submit" class="btn primary small">发送</button>
    </form>`);
  const back = body.querySelector('#privateBackBtn');
  if (back) back.addEventListener('click', () => openForumInbox());
  const box = body.querySelector('#privateMsgs');
  if (box) box.scrollTop = box.scrollHeight;
  const form = body.querySelector('#privateMsgForm');
  if (form && peer.can_send === false) {
    form.innerHTML = `<div class="notice">${esc(peer.notice || '暂时无法发送私信')}</div>`;
    return;
  }
  if (form) form.addEventListener('submit', async (ev) => {
    ev.preventDefault();
    const fd = new FormData(form);
    const content = String(fd.get('content') || '').trim();
    if (!content) return;
    try {
      const res = await api('POST', `/life/forum/private/${encodeURIComponent(peerId)}/messages`, { content });
      if (res.sender_notice) toast(res.sender_notice, 'info');
      await openPrivateChat(peerId);
    } catch (e) { toast(e.message || '发送失败', 'error'); }
  });
}

function privateMsgHtml(m) {
  const mine = !!m.is_mine;
  const terms = m.sensitive_terms || [];
  return `<div class="private-msg ${mine ? 'mine' : ''}">
    <div class="private-bubble">${esc(m.content || '').replace(/\n/g, '<br>')}</div>
    ${(!mine && m.warning) ? `<div class="private-warn">${esc(m.warning)}</div>` : ''}
    <div class="private-time muted small">${esc(forumTime(m.create_time))}${(!mine && terms.length) ? ' · ⚠ 含敏感词：' + esc(terms.join('、')) : ''}</div>
  </div>`;
}

async function openForumReplies(postId) {
  const box = document.getElementById('forumReplies' + postId);
  if (!box) return;
  if (box.style.display !== 'none') { box.style.display = 'none'; return; }
  box.style.display = '';
  box.innerHTML = `<div class="muted small forum-loading">加载回复中…</div>`;
  try {
    const detail = await api('GET', `/life/forum/posts/${postId}`);
    renderForumReplies(postId, detail);
  } catch (e) {
    box.innerHTML = `<div class="muted small">${esc(e.message || '加载失败')}</div>`;
  }
}

function renderForumReplies(postId, detail) {
  const box = document.getElementById('forumReplies' + postId);
  if (!box) return;
  const replies = detail.replies || [];
  box.innerHTML = `
    <div class="forum-replies-head muted small">共 ${replies.length} 条回复（所有人可见）</div>
    <div class="forum-replies">
      ${replies.length ? replies.filter((r) => r.status !== 'deleted').map((r) => `
        <div class="forum-reply" data-forum-reply="${r.id}">
          <div class="forum-meta muted small">${forumAvatar(r, 'reply')} ${r.is_mine ? '' : esc(r.nickname || '社区同学')} · ${esc(forumTime(r.create_time))}
            ${r.can_edit && state.life.forum.publicReady ? `<button class="btn small" data-forum-reply-edit="${r.id}">编辑</button>` : ''}
            ${r.can_delete ? `<button class="btn small danger forum-reply-del" data-forum-reply-del="${r.id}">删除</button>` : ''}
          </div>
          <div class="forum-reply-content">${esc(r.content).replace(/\n/g, '<br>')}</div>
        </div>`).join('') : '<div class="muted small">暂无回复，来抢沙发～</div>'}
    </div>
    ${state.life.forum.publicReady ? `<form class="forum-reply-form" data-forum-reply-form="${postId}">
      <textarea name="content" rows="2" maxlength="1000" placeholder="写下公开回复，请勿透露个人信息" required></textarea>
      <button type="submit" class="btn primary small">发送回复</button>
    </form>` : '<p class="muted">审核暂未开启，暂时无法发表公开回复。</p>'}`;

  bindForumProfile(box);
  bind(box, '[data-forum-reply-edit]', 'click', (el) => {
    const reply = replies.find((r) => String(r.id) === el.dataset.forumReplyEdit);
    if (!reply || !reply.can_edit) return;
    const body = openModal('编辑回复', `
      <form class="forum-reply-form">
        <textarea name="content" rows="4" maxlength="1000" required>${esc(reply.content)}</textarea>
        <button class="btn primary" type="submit">保存回复</button>
      </form>`);
    body.querySelector('form').addEventListener('submit', async (event) => {
      event.preventDefault();
      const content = event.currentTarget.elements.content.value.trim();
      if (!content) return;
      try {
        await api('PUT', `/life/forum/replies/${reply.id}`, { content });
        closeModal();
        const d = await api('GET', `/life/forum/posts/${postId}`);
        renderForumReplies(postId, d);
        syncForumReplyCount(postId, d);
      } catch (err) { toast(err.message, 'error'); }
    });
  });
  bind(box, '[data-forum-reply-del]', 'click', async (el) => {
    if (!confirm('确认删除这条回复吗？')) return;
    try {
      await api('DELETE', `/life/forum/replies/${el.dataset.forumReplyDel}`);
      toast('回复已删除', 'ok');
      const d = await api('GET', `/life/forum/posts/${postId}`);
      renderForumReplies(postId, d);
      syncForumReplyCount(postId, d);
    } catch (e) { toast(e.message, 'error'); }
  });

  const form = box.querySelector(`[data-forum-reply-form="${postId}"]`);
  if (form) form.addEventListener('submit', async (e) => {
    e.preventDefault();
    const fd = new FormData(form);
    const content = String(fd.get('content') || '').trim();
    if (!content) return;
    try {
      await api('POST', `/life/forum/posts/${postId}/replies`, { content });
      toast('回复成功', 'ok');
      const d = await api('GET', `/life/forum/posts/${postId}`);
      renderForumReplies(postId, d);
      syncForumReplyCount(postId, d);
    } catch (err) { toast(err.message, 'error'); }
  });
}

function syncForumReplyCount(postId, detail) {
  const f = state.life.forum;
  const item = (f.items || []).find((x) => String(x.id) === String(postId));
  if (item) item.reply_count = (detail.replies || []).length;
  const btn = document.querySelector(`[data-forum-replies="${postId}"]`);
  if (btn) btn.textContent = `💬 回复（${(detail.replies || []).length}）`;
}

function openForumPostModal(item, countries) {
  const editing = !!item;
  const canPublish = state.life.forum.publicReady;
  const catLabels = metaLabels('life_category');
  const candidates = [item && item.country, state.life.country, state.user && state.user.student && state.user.student.abroad_country]
    .concat(countries || []);
  const uniq = Array.from(new Set(candidates.filter(Boolean)));
  const body = openModal(editing ? '编辑帖子' : '发布帖子', `
    <form id="forumPostForm">
      <div class="grid grid-2">
        <label class="field"><span>所在国家 / 地区</span>
          <select name="country" required>
            ${uniq.map((c) => `<option value="${esc(c)}" ${item && item.country === c ? 'selected' : ''}>${esc(c)}</option>`).join('')}
          </select>
        </label>
        <label class="field"><span>话题分类</span>
          <select name="category" required>
            ${Object.entries(catLabels).map(([k, v]) => `<option value="${k}" ${item && item.category === k ? 'selected' : ''}>${esc(v)}</option>`).join('')}
          </select>
        </label>
      </div>
      <label class="field"><span>标题</span><input name="title" type="text" maxlength="100" required value="${esc(item ? item.title : '')}" placeholder="一句话告诉大家你想聊什么"></label>
      <label class="field"><span>内容</span><textarea name="content" rows="6" maxlength="5000" required placeholder="分享你的经验、疑问或求助…">${esc(item ? item.content : '')}</textarea></label>
      <label class="field"><span>可见范围</span>
        <select name="visibility" required>
          <option value="public" ${canPublish ? '' : 'disabled'} ${(item ? item.visibility === 'public' : canPublish) ? 'selected' : ''}>${canPublish ? '公开，其他同学可回复' : '公开（审核暂未开启）'}</option>
          <option value="private" ${(item ? item.visibility === 'private' : !canPublish) ? 'selected' : ''}>仅自己可见</option>
        </select>
      </label>
      <div class="muted small" style="margin-bottom:8px">仅自己可见的帖子不会被推荐，也不接收回复。请勿发布个人隐私信息。</div>
      <div class="row"><button type="submit" class="btn primary">${editing ? '保存修改' : '发布'}</button><button type="button" class="btn" data-close>取消</button></div>
    </form>`);
  const form = body.querySelector('#forumPostForm');
  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    const fd = new FormData(form);
    const payload = {
      country: fd.get('country'),
      category: fd.get('category'),
      title: String(fd.get('title') || '').trim(),
      content: String(fd.get('content') || '').trim(),
      visibility: fd.get('visibility')
    };
    try {
      if (!payload.visibility || (!canPublish && payload.visibility === 'public')) {
        toast('暂时无法发布公开内容，请选择仅自己可见或稍后再试。', 'error');
        return;
      }
      if (editing && item.visibility === 'private' && payload.visibility === 'public'
          && !confirm('改为公开后，其他同学将能看到这篇帖子并回复。确认公开吗？')) return;
      if (editing) await api('PUT', `/life/forum/posts/${item.id}`, payload);
      else await api('POST', '/life/forum/posts', payload);
      toast(editing ? '帖子已更新' : payload.visibility === 'private' ? '已保存，仅自己可见' : '发布成功', 'ok');
      closeModal();
      await refreshForum();
    } catch (err) { toast(err.message, 'error'); }
  });
}

async function refreshLifeResults() {
  const lf = state.life;
  const qs = new URLSearchParams();
  if (lf.country) qs.set('country', lf.country);
  if (lf.category) qs.set('category', lf.category);
  if (lf.keyword) qs.set('keyword', lf.keyword);
  const q = qs.toString() ? '?' + qs.toString() : '';
  const emQs = lf.country ? '?country=' + encodeURIComponent(lf.country) : '';
  const [em, list] = await Promise.all([
    api('GET', '/life/emergency' + emQs),
    api('GET', '/life/knowledge' + q),
  ]);
  const emBox = document.getElementById('lifeEmergency');
  if (emBox) {
    const numbers = em.emergency_numbers || [];
    const emItems = em.items || [];
    emBox.innerHTML = `
      <div class="card" style="border-left:4px solid var(--red)">
        <h2>紧急求助信息${em.country ? ' · ' + esc(em.country) : ''}</h2>
        ${numbers.length ? `<div class="table-wrap"><table><thead><tr><th>机构 / 类型</th><th>电话</th></tr></thead><tbody>${numbers.map((n) => `<tr><td>${esc(n.name)}</td><td><span class="r-phone">${esc(n.number)}</span></td></tr>`).join('')}</tbody></table></div>` : ''}
        ${emItems.length ? `<div class="stack" style="margin-top:8px">${emItems.map((k) => `<div><b>${esc(k.title)}</b><div class="muted small" style="white-space:pre-wrap">${esc(k.content)}</div></div>`).join('')}</div>` : ''}
        <div class="notice">${esc(em.disclaimer || '')}</div>
      </div>`;
  }
  const listBox = document.getElementById('lifeList');
  if (listBox) {
    const items = Array.isArray(list) ? list : [];
    const manage = isTeacher();
    listBox.innerHTML = items.length ? items.map((k) => `
      <div class="item-card">
        <div class="item-head">
          <div><span class="item-title">${esc(k.title)}</span> <span class="badge badge-gray">${esc(k.country)}</span> <span class="badge badge-blue">${esc(k.category_label || k.category)}</span></div>
          ${manage ? `<button class="btn small danger" data-life-del="${k.id}">删除</button>` : ''}
        </div>
        <div style="white-space:pre-wrap">${esc(k.content)}</div>
        <div class="muted small" style="margin-top:6px">更新：${fmt(k.update_time)}</div>
      </div>`).join('') : `<div class="card">${emptyHtml('未找到相关生活知识，换个国家或关键词试试')}</div>`;
    bind(listBox, '[data-life-del]', 'click', async (el) => {
      if (!confirm('确认删除该知识条目吗？（软删除，可不展示）')) return;
      try {
        await api('DELETE', `/life/knowledge/${el.dataset.lifeDel}`);
        toast('已删除', 'ok');
        refreshLifeResults();
      } catch (e) { toast(e.message, 'error'); }
    });
  }
}

function openLifeKnowledgeModal(item, countries) {
  const catLabels = metaLabels('life_category');
  const editing = !!item;
  const body = openModal(editing ? '编辑生活知识' : '新增生活知识', `
    <form id="lifeKnowledgeForm">
      <div class="grid grid-2">
        <label class="field"><span>国家 / 地区</span><input name="country" type="text" required value="${esc(item ? item.country : (state.life.country || ''))}" placeholder="如：新加坡"></label>
        <label class="field"><span>分类</span>
          <select name="category">${Object.entries(catLabels).map(([k, v]) => `<option value="${k}" ${item && item.category === k ? 'selected' : ''}>${esc(v)}</option>`).join('')}</select>
        </label>
      </div>
      <label class="field"><span>标题</span><input name="title" type="text" required value="${esc(item ? item.title : '')}"></label>
      <label class="field"><span>内容</span><textarea name="content" rows="5" required>${esc(item ? item.content : '')}</textarea></label>
      <div class="row"><button type="submit" class="btn primary">${editing ? '保存' : '创建'}</button><button type="button" class="btn" data-close>取消</button></div>
    </form>`);
  const form = body.querySelector('#lifeKnowledgeForm');
  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    const fd = new FormData(form);
    const payload = {
      country: fd.get('country'),
      category: fd.get('category'),
      title: fd.get('title'),
      content: fd.get('content'),
    };
    try {
      if (editing) await api('PUT', `/life/knowledge/${item.id}`, payload);
      else await api('POST', '/life/knowledge', payload);
      toast(editing ? '知识已更新' : '知识已创建', 'ok');
      closeModal();
      refreshLifeResults();
    } catch (err) { toast(err.message, 'error'); }
  });
}

/* ============================================================
 * 模块七：增值转化与老带新
 * ============================================================ */
async function viewUpsell() {
  if (isStudent()) return viewUpsellStudent();
  return viewUpsellStaff();
}

async function viewUpsellStudent() {
  const [consent, recs, leads, referrals] = await Promise.all([
    api('GET', '/upsell/consent'),
    api('GET', '/upsell/recommendations?limit=3'),
    api('GET', '/upsell/leads'),
    api('GET', '/upsell/referrals'),
  ]);
  state.upsellRecs = recs.items || [];
  const leadItems = leads.items || [];
  const referralItems = referrals.items || [];
  const program = referrals.program || (state.meta && state.meta.referral_program) || {};

  let html = `
    <div class="card">
      <div class="section-head">
        <h2>增值服务推荐设置</h2>
        <button class="btn ${consent.consent ? '' : 'primary'}" id="consentToggleBtn">${consent.consent ? '已同意 · 点击退订' : '同意接收推荐'}</button>
      </div>
      <div class="row">
        <span class="badge ${consent.consent ? 'badge-green' : 'badge-gray'}">${consent.consent ? '已同意接收增值服务推荐' : '尚未同意'}</span>
        ${consent.last_prompt_time ? `<span class="muted small">上次设置：${fmt(consent.last_prompt_time)}</span>` : ''}
      </div>
      <p class="muted small" style="margin-top:8px">${esc(consent.policy || '')}</p>
    </div>

    <div class="card">
      <h2>为你匹配的提升项目</h2>
      <div class="alert-box info">${esc(recs.copy || '')}</div>
      ${state.upsellRecs.length ? state.upsellRecs.map((item, idx) => `
        <div class="item-card">
          <div class="item-head">
            <div><span class="item-title">${esc(item.project_name)}</span> <span class="badge badge-blue">${esc(item.category || '')}</span></div>
            <div><span class="badge badge-gray">${item.price != null ? '￥' + esc(item.price) : '价格待定'}</span>${item.duration ? `<span class="badge badge-gray">${esc(item.duration)}</span>` : ''}</div>
          </div>
          <div class="muted small">${esc(item.match_reason || '')}</div>
          <div style="margin-top:6px">${esc(item.description || '')}</div>
          <div class="row" style="margin-top:8px">
            <button class="btn small primary" data-rec-interest="${idx}">感兴趣，联系我</button>
          </div>
        </div>`).join('') : emptyHtml('暂未匹配到合适的项目')}
      <div class="notice">是否了解由你决定，可随时退订。报价与开班时间以顾问确认为准。</div>
    </div>

    <div class="card">
      <h2>我的线索</h2>
      ${leadItems.length ? `
        <div class="table-wrap"><table>
          <thead><tr><th>兴趣类型</th><th>意向国家</th><th>状态</th><th>说明</th><th>时间</th></tr></thead>
          <tbody>${leadItems.map((l) => `
            <tr><td>${esc(l.interest_type || '—')}</td><td>${esc(l.intended_country || '—')}</td><td><span class="badge ${l.status === 'pushed' ? 'badge-green' : l.status === 'opted_out' ? 'badge-gray' : 'badge-orange'}">${esc(l.status_label || l.status)}</span></td><td>${esc(l.push_response || '—')}</td><td>${fmt(l.create_time)}</td></tr>`).join('')}
          </tbody>
        </table></div>` : emptyHtml('还没有提交过线索')}
    </div>

    <div class="section-title">老带新 · 推荐优惠</div>
    <div class="card">
      <div class="grid grid-2">
        <div class="stat-card"><span class="stat-label">推荐人优惠</span><span class="stat-num green">${program.referrer_discount_percent ?? '—'}%</span></div>
        <div class="stat-card"><span class="stat-label">被推荐新同学优惠</span><span class="stat-num green">${program.referee_discount_percent ?? '—'}%</span></div>
      </div>
      <ul class="tips-list" style="margin-top:10px">${(program.rules || []).map((r) => `<li>${esc(r)}</li>`).join('')}</ul>
    </div>

    <div class="card">
      <h2>发起推荐</h2>
      <form id="studentReferralForm">
        <div class="grid grid-2">
          <label class="field"><span>被推荐人姓名</span><input name="referee_name" type="text" required></label>
          <label class="field"><span>被推荐人联系方式</span><input name="referee_contact" type="text" required placeholder="手机号 / 微信"></label>
        </div>
        <label class="field"><span>备注（可选）</span><input name="note" type="text"></label>
        <button type="submit" class="btn primary">提交推荐</button>
      </form>
    </div>

    <div class="card">
      <h2>我的推荐记录</h2>
      ${referralItems.length ? referralItems.map((r) => `
        <div class="item-card">
          <div class="item-head">
            <div><span class="item-title">${esc(r.referee_name)}</span> <span class="badge badge-gray">${esc(r.referral_code || '')}</span></div>
            <span class="badge ${r.status === 'enrolled' ? 'badge-green' : r.status === 'invited' ? 'badge-blue' : r.status === 'registered' ? 'badge-orange' : 'badge-gray'}">${esc(r.status_label || r.status)}</span>
          </div>
          <div class="item-sub">被推荐人联系方式：${esc(r.referee_contact || '—')} · 创建：${fmt(r.create_time)}</div>
          <div class="row">
            <span class="badge badge-blue">推荐人优惠码 ${esc(r.referrer_discount_code || '—')}（${r.referrer_discount_percent}%）</span>
            <span class="badge badge-blue">新同学优惠码 ${esc(r.referee_discount_code || '—')}（${r.referee_discount_percent}%）</span>
          </div>
          <div class="muted small" style="margin-top:6px">${r.status === 'enrolled' ? '已报名，优惠已生效：' + (r.reward_status === 'issued' ? '已发放' : esc(r.reward_status || '')) : '被推荐同学完成报名后自动发放双方优惠码'}</div>
          ${r.note ? `<div class="muted small">备注：${esc(r.note)}</div>` : ''}
        </div>`).join('') : emptyHtml('还没有推荐记录')}
    </div>`;

  mainEl().innerHTML = html;

  const consentBtn = document.getElementById('consentToggleBtn');
  if (consentBtn) consentBtn.addEventListener('click', async () => {
    try {
      const r = await api('PUT', '/upsell/consent', { consent: !consent.consent });
      toast(r.consent ? '已同意接收推荐' : '已退订，不再推送线索', 'ok');
      switchView('upsell');
    } catch (e) { toast(e.message, 'error'); }
  });

  bind(document, '[data-rec-interest]', 'click', async (el) => {
    const item = state.upsellRecs[Number(el.dataset.recInterest)];
    if (!item) return;
    try {
      const r = await api('POST', '/upsell/leads', {
        interest_type: item.project_name,
        note: '来自页面推荐：' + item.project_name,
      });
      toast(r.message || '已记录你的兴趣', 'ok');
      switchView('upsell');
    } catch (e) { toast(e.message, 'error'); }
  });

  const refForm = document.getElementById('studentReferralForm');
  if (refForm) refForm.addEventListener('submit', async (e) => {
    e.preventDefault();
    const fd = new FormData(refForm);
    try {
      const r = await api('POST', '/upsell/referrals', {
        referee_name: fd.get('referee_name'),
        referee_contact: fd.get('referee_contact'),
        note: fd.get('note') || undefined,
      });
      toast(`推荐已创建，推荐码：${r.referral_code || ''}`, 'ok');
      switchView('upsell');
    } catch (err) { toast(err.message, 'error'); }
  });
}

async function viewUpsellStaff() {
  const [leads, referrals, programData, students] = await Promise.all([
    api('GET', '/upsell/leads'),
    api('GET', '/upsell/referrals'),
    api('GET', '/upsell/referral-program'),
    getUpsellStudents(),
  ]);
  const leadItems = leads.items || [];
  const referralItems = referrals.items || [];
  const program = programData || referrals.program || (state.meta && state.meta.referral_program) || {};
  state.upsellStudents = students;

  let html = `
    <div class="section-title">增值线索（CRM 对接：等待 zenan 提供接口，当前为 Mock 等待态）</div>
    <div class="card">
      ${leadItems.length ? `
        <div class="table-wrap"><table>
          <thead><tr><th>学生</th><th>联系方式</th><th>兴趣类型</th><th>意向国家</th><th>状态</th><th>推送结果</th><th>创建时间</th><th></th></tr></thead>
          <tbody>${leadItems.map((l) => `
            <tr>
              <td><b>${esc(l.student_name || '')}</b></td>
              <td>${esc(l.contact || '—')}</td>
              <td>${esc(l.interest_type || '—')}</td>
              <td>${esc(l.intended_country || '—')}</td>
              <td><span class="badge ${l.status === 'pushed' ? 'badge-green' : l.status === 'opted_out' ? 'badge-gray' : l.status === 'push_failed' ? 'badge-red' : 'badge-orange'}">${esc(l.status_label || l.status)}</span></td>
              <td class="small">${esc(l.push_response || '—')}</td>
              <td>${fmt(l.create_time)}</td>
              <td><button class="btn small primary" data-lead-push="${l.id}">推送 CRM</button></td>
            </tr>`).join('')}
          </tbody>
        </table></div>` : emptyHtml('暂无增值线索')}
    </div>

    <div class="section-title">老带新 · 推荐与优惠</div>
    <div class="card">
      <div class="row">
        <span class="badge badge-green">推荐人 ${program.referrer_discount_percent ?? '—'}% 优惠</span>
        <span class="badge badge-green">新同学 ${program.referee_discount_percent ?? '—'}% 优惠</span>
      </div>
      <ul class="tips-list">${(program.rules || []).map((r) => `<li>${esc(r)}</li>`).join('')}</ul>
    </div>

    <div class="card">
      <h2>登记推荐</h2>
      <form id="staffReferralForm">
        <div class="grid grid-3">
          <label class="field"><span>推荐人（老学员）</span><select name="referrer_student_id" required>${studentOptions(students, { placeholder: '请选择学生' })}</select></label>
          <label class="field"><span>被推荐人姓名</span><input name="referee_name" type="text" required></label>
          <label class="field"><span>被推荐人联系方式</span><input name="referee_contact" type="text" required></label>
          <label class="field"><span>推荐人优惠 %（可选，默认 ${program.referrer_discount_percent ?? 5}）</span><input name="referrer_discount_percent" type="number" min="0" max="100" step="1"></label>
          <label class="field"><span>新同学优惠 %（可选，默认 ${program.referee_discount_percent ?? 5}）</span><input name="referee_discount_percent" type="number" min="0" max="100" step="1"></label>
          <label class="field"><span>备注</span><input name="note" type="text"></label>
        </div>
        <button type="submit" class="btn primary">创建推荐记录</button>
      </form>
    </div>

    <div class="card">
      <h2>推荐记录</h2>
      ${referralItems.length ? `
        <div class="table-wrap"><table>
          <thead><tr><th>推荐人</th><th>被推荐人 / 联系方式</th><th>推荐码</th><th>状态</th><th>优惠</th><th>奖励状态</th><th>操作</th></tr></thead>
          <tbody>${referralItems.map((r) => `
            <tr>
              <td>${esc(r.referrer_name || '')}</td>
              <td>${esc(r.referee_name)}<div class="muted small">${esc(r.referee_contact || '')}</div></td>
              <td>${esc(r.referral_code || '—')}</td>
              <td><span class="badge ${r.status === 'enrolled' ? 'badge-green' : r.status === 'invited' ? 'badge-blue' : r.status === 'registered' ? 'badge-orange' : 'badge-gray'}">${esc(r.status_label || r.status)}</span></td>
              <td class="small">推荐人 ${r.referrer_discount_percent}%<br>新同学 ${r.referee_discount_percent}%</td>
              <td class="small">${esc(r.reward_status || '—')}${r.status === 'enrolled' ? `<div>R:${esc(r.referrer_discount_code || '')}<br>N:${esc(r.referee_discount_code || '')}</div>` : ''}</td>
              <td>
                ${r.status === 'invited' || r.status === 'registered' ? `
                  <div class="row" style="gap:4px">
                    ${r.status === 'invited' ? `<button class="btn small" data-ref-status="${r.id}" data-ref-target="registered">已注册</button>` : ''}
                    <button class="btn small primary" data-ref-status="${r.id}" data-ref-target="enrolled">已报名</button>
                    <button class="btn small danger" data-ref-status="${r.id}" data-ref-target="cancelled">取消</button>
                  </div>` : '<span class="muted small">—</span>'}
              </td>
            </tr>`).join('')}
          </tbody>
        </table></div>` : emptyHtml('暂无推荐记录')}
    </div>`;

  mainEl().innerHTML = html;

  bind(document, '[data-lead-push]', 'click', async (el) => {
    try {
      const r = await api('POST', `/upsell/leads/${el.dataset.leadPush}/push`);
      toast(r.message || '已执行推送', r.push_result && r.push_result.success ? 'ok' : 'info');
      switchView('upsell');
    } catch (e) { toast(e.message, 'error'); }
  });

  bind(document, '[data-ref-status]', 'click', async (el) => {
    const id = el.dataset.refStatus;
    const target = el.dataset.refTarget;
    const label = { registered: '已注册', enrolled: '已报名', cancelled: '取消' }[target] || target;
    if (target !== 'registered' && !confirm(`确认将该推荐标记为「${label}」吗？`)) return;
    try {
      const r = await api('PUT', `/upsell/referrals/${id}/status`, { status: target });
      toast(`推荐状态已更新为：${r.status_label || label}`, 'ok');
      switchView('upsell');
    } catch (e) { toast(e.message, 'error'); }
  });

  const form = document.getElementById('staffReferralForm');
  if (form) form.addEventListener('submit', async (e) => {
    e.preventDefault();
    const fd = new FormData(form);
    const payload = {
      referrer_student_id: Number(fd.get('referrer_student_id')),
      referee_name: fd.get('referee_name'),
      referee_contact: fd.get('referee_contact'),
      note: fd.get('note') || undefined,
    };
    if (fd.get('referrer_discount_percent') !== '') payload.referrer_discount_percent = Number(fd.get('referrer_discount_percent'));
    if (fd.get('referee_discount_percent') !== '') payload.referee_discount_percent = Number(fd.get('referee_discount_percent'));
    try {
      const r = await api('POST', '/upsell/referrals', payload);
      toast(`推荐已创建，推荐码：${r.referral_code || ''}`, 'ok');
      switchView('upsell');
    } catch (err) { toast(err.message, 'error'); }
  });
}

/* ============================================================
 * 启动
 * ============================================================ */
/* ============================================================
 * 模块七：后台管理中心（情绪记录 / 知识库 / 推送内容 / 政策 / 视频 / 转人工 / 兴趣 / 监护人）
 * ============================================================ */
const OPS_TABS = [
  ['overview', '总览'], ['emotion', '情绪记录'], ['kb', '情绪知识库'], ['content', '推送内容'],
  ['policy', '升学政策'], ['video', '宣传视频'], ['handover', '人工转接'],
  ['interest', '兴趣线索'], ['guardian', '监护人授权'], ['gaps', '学生提问'],
];

function opsField(f, val) {
  const v = val === undefined || val === null ? (f.default ?? '') : val;
  if (f.type === 'textarea') return `<label class="field"><span>${esc(f.label)}</span><textarea id="op_${f.name}">${esc(v)}</textarea></label>`;
  if (f.type === 'select') {
    return `<label class="field"><span>${esc(f.label)}</span><select id="op_${f.name}">${f.options.map(([k, l]) => `<option value="${esc(k)}" ${String(k) === String(v) ? 'selected' : ''}>${esc(l)}</option>`).join('')}</select></label>`;
  }
  if (f.type === 'checkbox') return `<label class="row small" style="gap:6px;margin:6px 0"><input id="op_${f.name}" type="checkbox" ${v ? 'checked' : ''}/> ${esc(f.label)}</label>`;
  return `<label class="field"><span>${esc(f.label)}</span><input id="op_${f.name}" type="${f.type === 'number' ? 'number' : 'text'}" value="${esc(Array.isArray(v) ? v.join(', ') : v)}" /></label>`;
}

function opsModal(title, fields, data, onSave) {
  const body = openModal(title, `
    ${fields.map((f) => opsField(f, data ? data[f.name] : undefined)).join('')}
    <div class="row" style="margin-top:10px">
      <button class="btn primary" id="opSave">保存</button>
      <button class="btn ghost" data-close>取消</button>
    </div>`);
  body.querySelector('#opSave').addEventListener('click', async () => {
    const payload = {};
    fields.forEach((f) => {
      const el = body.querySelector('#op_' + f.name);
      if (!el) return;
      let v;
      if (f.type === 'checkbox') v = el.checked;
      else v = el.value.trim();
      if (f.type === 'number') v = v === '' ? null : Number(v);
      if (f.type === 'list') v = v ? v.split(/[,，、\s]+/).filter(Boolean) : [];
      if (v === '' && f.optional) return;
      payload[f.name] = v;
    });
    try {
      await onSave(payload);
      closeModal();
      toast('已保存', 'ok');
      renderOpsTab();
    } catch (e) { toast(e.message, 'error'); }
  });
}

async function viewOps() {
  if (!isTeacher()) return noAccess();
  mainEl().innerHTML = `
    <div class="section-title">后台管理中心</div>
    <div class="card">
      <div class="row" id="opsTabs" style="flex-wrap:wrap;gap:6px">
        ${OPS_TABS.map(([k, l]) => `<button class="btn small ${state.opsTab === k ? 'primary' : ''}" type="button" data-ops-tab="${k}">${esc(l)}</button>`).join('')}
      </div>
    </div>
    <div id="opsBody"><div class="card"><div class="empty">加载中…</div></div></div>`;
  bind(document, '[data-ops-tab]', 'click', (el) => { state.opsTab = el.dataset.opsTab; viewOps(); });
  await renderOpsTab();
}

async function renderOpsTab() {
  const box = document.getElementById('opsBody');
  if (!box) return;
  box.innerHTML = '<div class="card"><div class="empty">加载中…</div></div>';
  try {
    if (state.opsTab === 'overview') await renderOpsOverview(box);
    else if (state.opsTab === 'emotion') await renderOpsEmotion(box);
    else if (state.opsTab === 'kb') await renderOpsKb(box);
    else if (state.opsTab === 'content') await renderOpsContent(box);
    else if (state.opsTab === 'policy') await renderOpsPolicies(box);
    else if (state.opsTab === 'video') await renderOpsVideos(box);
    else if (state.opsTab === 'handover') await renderOpsHandovers(box);
    else if (state.opsTab === 'interest') await renderOpsInterests(box);
    else if (state.opsTab === 'guardian') await renderOpsGuardians(box);
    else if (state.opsTab === 'gaps') await renderOpsGaps(box);
  } catch (e) {
    box.innerHTML = `<div class="card"><div class="alert-box warn">${esc(e.message)}</div></div>`;
  }
}

async function renderOpsOverview(box) {
  const d = await api('GET', '/admin/overview');
  const o = d.overview || {};
  box.innerHTML = `
    <div class="grid grid-4">
      <div class="stat-card"><span class="stat-label">情绪知识库</span><span class="stat-num">${o.emotion_kb ?? 0}</span></div>
      <div class="stat-card"><span class="stat-label">推送内容</span><span class="stat-num">${o.wellbeing_content ?? 0}</span></div>
      <div class="stat-card"><span class="stat-label">升学政策</span><span class="stat-num">${o.policies ?? 0}</span></div>
      <div class="stat-card"><span class="stat-label">宣传视频</span><span class="stat-num">${o.promo_videos ?? 0}</span></div>
      <div class="stat-card"><span class="stat-label">人工转接</span><span class="stat-num">${o.handovers ?? 0}</span></div>
      <div class="stat-card"><span class="stat-label">待处理转接</span><span class="stat-num orange">${o.pending_handovers ?? 0}</span></div>
      <div class="stat-card"><span class="stat-label">兴趣线索</span><span class="stat-num">${o.life_interests ?? 0}</span></div>
      <div class="stat-card"><span class="stat-label">监护人授权</span><span class="stat-num">${o.guardian_auths ?? 0}</span></div>
    </div>`;
}

async function renderOpsEmotion(box) {
  const f = state.opsFilter;
  let students = [];
  try { students = await getStudents(); } catch (e) { students = []; }
  const qs = new URLSearchParams();
  if (f.student_id) qs.set('student_id', f.student_id);
  if (f.emotion_degree) qs.set('emotion_degree', f.emotion_degree);
  if (f.keyword) qs.set('keyword', f.keyword);
  const [stats, data] = await Promise.all([
    api('GET', '/admin/psych-records/statistics'),
    api('GET', '/admin/psych-records' + (qs.toString() ? '?' + qs.toString() : '')),
  ]);
  const items = data.items || [];
  const tagSummary = Object.entries(stats.by_tag || {}).map(([k, v]) => `<span class="badge badge-gray">${esc(k)} ${v}</span>`).join(' ');
  box.innerHTML = `
    <div class="grid grid-4">
      <div class="stat-card"><span class="stat-label">情绪记录总数</span><span class="stat-num">${stats.total ?? 0}</span></div>
      <div class="stat-card"><span class="stat-label">今日新增</span><span class="stat-num blue">${stats.today ?? 0}</span></div>
      <div class="stat-card"><span class="stat-label">中度</span><span class="stat-num orange">${(stats.by_degree || {})['中度'] ?? 0}</span></div>
      <div class="stat-card"><span class="stat-label">重度</span><span class="stat-num red">${stats.high_degree ?? 0}</span></div>
    </div>
    <div class="card">
      <div class="row" style="flex-wrap:wrap;gap:8px;margin-bottom:10px">
        <label class="row small" style="gap:6px">学生
          <select id="opsEmoStudent" class="input-sm" style="width:auto">
            <option value="">全部学生</option>
            ${students.map((s) => `<option value="${s.id}" ${String(f.student_id) === String(s.id) ? 'selected' : ''}>${esc(s.name)}</option>`).join('')}
          </select>
        </label>
        <label class="row small" style="gap:6px">程度
          <select id="opsEmoDegree" class="input-sm" style="width:auto">
            ${[['', '全部'], ['轻度', '轻度'], ['中度', '中度'], ['重度', '重度']].map(([v, l]) => `<option value="${v}" ${f.emotion_degree === v ? 'selected' : ''}>${l}</option>`).join('')}
          </select>
        </label>
        <label class="row small" style="gap:6px">关键词
          <input id="opsEmoKeyword" class="input-sm" style="width:150px" value="${esc(f.keyword)}" placeholder="如：成绩、考试" />
        </label>
        <button class="btn primary small" id="opsEmoFilter">筛选</button>
      </div>
      <div class="row" style="flex-wrap:wrap;gap:6px;margin-bottom:10px">${tagSummary || '<span class="muted small">暂无情绪标签统计</span>'}</div>
      ${items.length ? `<div class="table-wrap"><table>
        <thead><tr><th>时间</th><th>学生</th><th>心情状态</th><th>程度</th><th>评分</th><th>关键词</th><th>对话内容</th></tr></thead>
        <tbody>${items.map((r) => `
          <tr>
            <td>${fmt(r.create_time)}</td>
            <td>${esc(r.student_name || r.student_id)}</td>
            <td>${esc(r.emotion_tag || '—')}</td>
            <td>${esc(r.emotion_degree || '轻度')}</td>
            <td>${r.emotion_score ?? '—'}</td>
            <td>${esc((r.keywords || []).join('、') || '—')}</td>
            <td>${esc((r.interaction_content || '').slice(0, 80))}</td>
          </tr>`).join('')}
        </tbody>
      </table></div>` : emptyHtml('暂无情绪记录')}
    </div>`;
  bind(box, '#opsEmoStudent', 'change', (el) => { f.student_id = el.value; renderOpsTab(); });
  bind(box, '#opsEmoDegree', 'change', (el) => { f.emotion_degree = el.value; renderOpsTab(); });
  bind(box, '#opsEmoKeyword', 'keydown', (el, e) => { if (e.key === 'Enter') { f.keyword = el.value.trim(); renderOpsTab(); } });
  bind(box, '#opsEmoFilter', 'click', () => {
    f.student_id = (box.querySelector('#opsEmoStudent') || {}).value || '';
    f.emotion_degree = (box.querySelector('#opsEmoDegree') || {}).value || '';
    f.keyword = ((box.querySelector('#opsEmoKeyword') || {}).value || '').trim();
    renderOpsTab();
  });
}

async function renderOpsKb(box) {
  const d = await api('GET', '/admin/emotion-kb');
  const items = d.items || [];
  const can = isManager();
  box.innerHTML = `
    <div class="card">
      <div class="row" style="justify-content:space-between;margin-bottom:10px">
        <b>情绪判断知识库（${items.length} 条）</b>
        ${can ? '<button class="btn primary small" id="kbAdd">新增条目</button>' : '<span class="muted small">仅管理员可编辑</span>'}
      </div>
      ${items.length ? `<div class="table-wrap"><table>
        <thead><tr><th>编码</th><th>情绪</th><th>大类</th><th>程度</th><th>关键词</th><th>说明</th><th>来源</th><th>状态</th>${can ? '<th></th>' : ''}</tr></thead>
        <tbody>${items.map((k) => `
          <tr>
            <td>${esc(k.code)}</td><td>${esc(k.emotion_tag)}</td><td>${esc(k.category || '—')}</td>
            <td>${esc(k.degree || '—')}</td><td>${esc((k.keywords || []).join('、'))}</td>
            <td>${esc((k.description || '').slice(0, 60))}</td><td>${esc(k.source || '—')}</td>
            <td>${k.status ? '启用' : '停用'}${k.is_crisis ? ' · 危机' : ''}</td>
            ${can ? `<td><button class="btn small" data-kb-edit="${k.id}">编辑</button> <button class="btn small danger" data-kb-del="${k.id}">停用</button></td>` : ''}
          </tr>`).join('')}
        </tbody>
      </table></div>` : emptyHtml('暂无知识库条目')}
    </div>`;
  const fields = [
    { name: 'code', label: '编码（唯一）' },
    { name: 'emotion_tag', label: '情绪标签' },
    { name: 'category', label: '大类', optional: true },
    { name: 'degree', label: '程度', type: 'select', options: [['轻度', '轻度'], ['中度', '中度'], ['重度', '重度']] },
    { name: 'severity', label: '严重度(1-5)', type: 'number', default: 1 },
    { name: 'keywords', label: '关键词（逗号分隔）', type: 'list' },
    { name: 'description', label: '说明', type: 'textarea', optional: true },
    { name: 'suggested_response', label: '建议回复', type: 'textarea', optional: true },
    { name: 'source', label: '来源', optional: true },
    { name: 'source_url', label: '来源链接', optional: true },
    { name: 'is_crisis', label: '危机类', type: 'checkbox' },
  ];
  const openKb = (item) => opsModal(item ? '编辑知识库条目' : '新增知识库条目', fields, item, async (payload) => {
    if (item) await api('PUT', `/admin/emotion-kb/${item.id}`, payload);
    else await api('POST', '/admin/emotion-kb', payload);
  });
  bind(box, '#kbAdd', 'click', () => openKb(null));
  bind(box, '[data-kb-edit]', 'click', (el) => { const it = items.find((x) => String(x.id) === el.dataset.kbEdit); if (it) openKb(it); });
  bind(box, '[data-kb-del]', 'click', async (el) => {
    if (!confirm('确定停用该条目？')) return;
    try { await api('DELETE', `/admin/emotion-kb/${el.dataset.kbDel}`); toast('已停用', 'ok'); renderOpsTab(); } catch (e) { toast(e.message, 'error'); }
  });
}

async function renderOpsContent(box) {
  const d = await api('GET', '/admin/wellbeing-content');
  const items = d.items || [];
  const can = isManager();
  box.innerHTML = `
    <div class="card">
      <div class="row" style="justify-content:space-between;margin-bottom:10px">
        <b>推送内容库（${items.length} 条）</b>
        ${can ? '<button class="btn primary small" id="contentAdd">新增内容</button>' : '<span class="muted small">仅管理员可编辑</span>'}
      </div>
      ${items.length ? `<div class="table-wrap"><table>
        <thead><tr><th>类型</th><th>国家</th><th>标题</th><th>内容</th><th>媒体链接</th><th>状态</th>${can ? '<th></th>' : ''}</tr></thead>
        <tbody>${items.map((c) => `
          <tr>
            <td>${esc(WELLBEING_TYPE_LABELS[c.content_type] || c.content_type)}</td><td>${esc(c.country || '—')}</td>
            <td>${esc(c.title)}</td><td>${esc((c.content || '').slice(0, 60))}</td>
            <td>${c.media_url ? `<a href="${esc(c.media_url)}" target="_blank" rel="noopener">链接</a>` : '—'}</td>
            <td>${c.status ? '启用' : '停用'}</td>
            ${can ? `<td><button class="btn small" data-content-edit="${c.id}">编辑</button> <button class="btn small danger" data-content-del="${c.id}">停用</button></td>` : ''}
          </tr>`).join('')}
        </tbody>
      </table></div>` : emptyHtml('暂无推送内容')}
    </div>`;
  const fields = [
    { name: 'content_type', label: '类型', type: 'select', options: [['greeting', '问候语'], ['meme', '网络热梗'], ['video', '国家宣传视频'], ['encouragement', '鼓励语']] },
    { name: 'country', label: '国家（可空）', optional: true },
    { name: 'title', label: '标题' },
    { name: 'content', label: '内容', type: 'textarea' },
    { name: 'media_url', label: '媒体链接', optional: true },
    { name: 'tags', label: '标签（逗号分隔）', type: 'list' },
  ];
  const openContent = (item) => opsModal(item ? '编辑推送内容' : '新增推送内容', fields, item, async (payload) => {
    if (item) await api('PUT', `/admin/wellbeing-content/${item.id}`, payload);
    else await api('POST', '/admin/wellbeing-content', payload);
  });
  bind(box, '#contentAdd', 'click', () => openContent(null));
  bind(box, '[data-content-edit]', 'click', (el) => { const it = items.find((x) => String(x.id) === el.dataset.contentEdit); if (it) openContent(it); });
  bind(box, '[data-content-del]', 'click', async (el) => {
    if (!confirm('确定停用该内容？')) return;
    try { await api('DELETE', `/admin/wellbeing-content/${el.dataset.contentDel}`); toast('已停用', 'ok'); renderOpsTab(); } catch (e) { toast(e.message, 'error'); }
  });
}

async function renderOpsPolicies(box) {
  const d = await api('GET', '/admin/policies');
  const items = d.items || [];
  const can = isManager();
  box.innerHTML = `
    <div class="card">
      <div class="row" style="justify-content:space-between;margin-bottom:10px">
        <b>升学政策库（${items.length} 条）</b>
        ${can ? '<button class="btn primary small" id="policyAdd">新增政策</button>' : '<span class="muted small">仅管理员可编辑</span>'}
      </div>
      ${items.length ? `<div class="table-wrap"><table>
        <thead><tr><th>国家</th><th>标题</th><th>摘要</th><th>优惠政策</th><th>状态</th>${can ? '<th></th>' : ''}</tr></thead>
        <tbody>${items.map((p) => `
          <tr>
            <td>${esc(p.country)}</td><td>${esc(p.title)}</td><td>${esc((p.summary || '').slice(0, 60))}</td>
            <td>${esc((p.discount_policy || '').slice(0, 40))}</td><td>${p.status ? '启用' : '停用'}</td>
            ${can ? `<td><button class="btn small" data-policy-edit="${p.id}">编辑</button> <button class="btn small danger" data-policy-del="${p.id}">停用</button></td>` : ''}
          </tr>`).join('')}
        </tbody>
      </table></div>` : emptyHtml('暂无升学政策')}
    </div>`;
  const fields = [
    { name: 'country', label: '国家' },
    { name: 'title', label: '标题' },
    { name: 'summary', label: '摘要', type: 'textarea', optional: true },
    { name: 'content', label: '政策正文', type: 'textarea' },
    { name: 'target_audience', label: '适合人群', optional: true },
    { name: 'discount_policy', label: '优惠政策', type: 'textarea', optional: true },
    { name: 'video_url', label: '宣传视频链接', optional: true },
  ];
  const openPolicy = (item) => opsModal(item ? '编辑升学政策' : '新增升学政策', fields, item, async (payload) => {
    if (item) await api('PUT', `/admin/policies/${item.id}`, payload);
    else await api('POST', '/admin/policies', payload);
  });
  bind(box, '#policyAdd', 'click', () => openPolicy(null));
  bind(box, '[data-policy-edit]', 'click', (el) => { const it = items.find((x) => String(x.id) === el.dataset.policyEdit); if (it) openPolicy(it); });
  bind(box, '[data-policy-del]', 'click', async (el) => {
    if (!confirm('确定停用该政策？')) return;
    try { await api('DELETE', `/admin/policies/${el.dataset.policyDel}`); toast('已停用', 'ok'); renderOpsTab(); } catch (e) { toast(e.message, 'error'); }
  });
}

async function renderOpsVideos(box) {
  const d = await api('GET', '/admin/videos');
  const items = d.items || [];
  const can = isManager();
  box.innerHTML = `
    <div class="card">
      <div class="row" style="justify-content:space-between;margin-bottom:10px">
        <b>国家宣传视频（${items.length} 条）</b>
        ${can ? '<button class="btn primary small" id="videoAdd">新增视频</button>' : '<span class="muted small">仅管理员可编辑</span>'}
      </div>
      ${items.length ? `<div class="table-wrap"><table>
        <thead><tr><th>国家</th><th>标题</th><th>视频链接</th><th>简介</th><th>状态</th>${can ? '<th></th>' : ''}</tr></thead>
        <tbody>${items.map((v) => `
          <tr>
            <td>${esc(v.country)}</td><td>${esc(v.title)}</td>
            <td>${v.video_url ? `<a href="${esc(v.video_url)}" target="_blank" rel="noopener">打开</a>` : '—'}</td>
            <td>${esc((v.description || '').slice(0, 60))}</td><td>${v.status ? '启用' : '停用'}</td>
            ${can ? `<td><button class="btn small" data-video-edit="${v.id}">编辑</button> <button class="btn small danger" data-video-del="${v.id}">停用</button></td>` : ''}
          </tr>`).join('')}
        </tbody>
      </table></div>` : emptyHtml('暂无宣传视频')}
    </div>`;
  const fields = [
    { name: 'country', label: '国家' },
    { name: 'title', label: '标题' },
    { name: 'video_url', label: '视频链接' },
    { name: 'cover_url', label: '封面链接', optional: true },
    { name: 'description', label: '简介', type: 'textarea', optional: true },
  ];
  const openVideo = (item) => opsModal(item ? '编辑宣传视频' : '新增宣传视频', fields, item, async (payload) => {
    if (item) await api('PUT', `/admin/videos/${item.id}`, payload);
    else await api('POST', '/admin/videos', payload);
  });
  bind(box, '#videoAdd', 'click', () => openVideo(null));
  bind(box, '[data-video-edit]', 'click', (el) => { const it = items.find((x) => String(x.id) === el.dataset.videoEdit); if (it) openVideo(it); });
  bind(box, '[data-video-del]', 'click', async (el) => {
    if (!confirm('确定停用该视频？')) return;
    try { await api('DELETE', `/admin/videos/${el.dataset.videoDel}`); toast('已停用', 'ok'); renderOpsTab(); } catch (e) { toast(e.message, 'error'); }
  });
}

async function renderOpsHandovers(box) {
  const d = await api('GET', '/admin/handovers');
  const items = d.items || [];
  box.innerHTML = `
    <div class="card">
      <div class="row" style="justify-content:space-between;margin-bottom:10px"><b>人工转接记录（${items.length} 条）</b></div>
      ${items.length ? `<div class="table-wrap"><table>
        <thead><tr><th>时间</th><th>学生</th><th>来源</th><th>原因</th><th>接收人</th><th>状态</th><th></th></tr></thead>
        <tbody>${items.map((h) => `
          <tr>
            <td>${fmt(h.create_time)}</td>
            <td>${esc(h.student_name || h.student_id)}</td>
            <td>${esc(HANDOVER_SOURCE_LABELS[h.source_type] || h.source_label || h.source_type)}</td>
            <td>${esc((h.reason || '').slice(0, 60))}</td>
            <td>${esc(h.handover_user_name || '未分配')}<div class="muted small">${esc(h.handover_role_label || '')}</div></td>
            <td>${esc(h.status)}</td>
            <td>${h.status !== 'closed' ? `<button class="btn small" data-ho-close="${h.id}">标记已关闭</button>` : '—'}</td>
          </tr>`).join('')}
        </tbody>
      </table></div>` : emptyHtml('暂无转接记录')}
    </div>`;
  bind(box, '[data-ho-close]', 'click', async (el) => {
    try { await api('POST', `/admin/handovers/${el.dataset.hoClose}/close`, { status: 'closed' }); toast('已关闭', 'ok'); renderOpsTab(); } catch (e) { toast(e.message, 'error'); }
  });
}

async function renderOpsInterests(box) {
  const d = await api('GET', '/admin/interests');
  const items = d.items || [];
  box.innerHTML = `
    <div class="card">
      <div class="row" style="justify-content:space-between;margin-bottom:10px"><b>学生兴趣线索（${items.length} 条）</b></div>
      ${items.length ? `<div class="table-wrap"><table>
        <thead><tr><th>时间</th><th>学生</th><th>关键词</th><th>推荐政策</th><th>是否感兴趣</th><th>偏好国家</th><th>状态</th><th>顾问</th></tr></thead>
        <tbody>${items.map((i) => `
          <tr>
            <td>${fmt(i.create_time)}</td><td>${esc(i.student_name || i.student_id)}</td>
            <td>${esc(i.keyword || '—')}</td><td>${esc(i.matched_policy_title || '—')}</td>
            <td>${i.interested === true ? '感兴趣' : i.interested === false ? '不感兴趣' : '待确认'}</td>
            <td>${esc(i.preferred_country || '—')}</td><td>${esc(i.status_label || i.status || '—')}</td>
            <td>${esc(i.consultant_name || '—')}</td>
          </tr>`).join('')}
        </tbody>
      </table></div>` : emptyHtml('暂无兴趣线索')}
    </div>`;
}

async function renderOpsGuardians(box) {
  const [d, students] = await Promise.all([
    api('GET', '/admin/guardians'),
    getStudents().catch(() => []),
  ]);
  const items = d.items || [];
  const can = isManager();
  box.innerHTML = `
    <div class="card">
      <div class="row" style="justify-content:space-between;margin-bottom:10px">
        <b>监护人授权（${items.length} 条）</b>
        ${can ? '<button class="btn primary small" id="guardianAdd">新增授权</button>' : '<span class="muted small">仅管理员可编辑</span>'}
      </div>
      ${items.length ? `<div class="table-wrap"><table>
        <thead><tr><th>学生</th><th>监护人</th><th>关系</th><th>范围</th><th>状态</th><th>到期时间</th>${can ? '<th></th>' : ''}</tr></thead>
        <tbody>${items.map((g) => `
          <tr>
            <td>${esc(g.student_name || g.student_id)}</td>
            <td>${esc(g.guardian_name || g.guardian_username || g.guardian_user_id)}</td>
            <td>${esc(g.relation || '—')}</td><td>${esc(g.scope || 'read')}</td>
            <td>${esc(g.status)}</td><td>${fmt(g.expires_at)}</td>
            ${can ? `<td>${g.status === 'active' ? `<button class="btn small danger" data-guardian-revoke="${g.id}">撤销</button>` : '—'}</td>` : ''}
          </tr>`).join('')}
        </tbody>
      </table></div>` : emptyHtml('暂无监护人授权')}
    </div>`;
  bind(box, '#guardianAdd', 'click', () => {
    const fields = [
      { name: 'student_id', label: '学生', type: 'select', options: students.map((s) => [s.id, s.name]) },
      { name: 'guardian_user_id', label: '监护人用户ID', type: 'number' },
      { name: 'relation', label: '关系（如母亲/父亲）', optional: true },
      { name: 'expires_at', label: '到期时间（YYYY-MM-DD，可空）', optional: true },
    ];
    opsModal('新增监护人授权', fields, null, async (payload) => {
      await api('POST', '/admin/guardians', payload);
    });
  });
  bind(box, '[data-guardian-revoke]', 'click', async (el) => {
    if (!confirm('确定撤销该授权？')) return;
    try { await api('POST', `/admin/guardians/${el.dataset.guardianRevoke}/revoke`); toast('已撤销', 'ok'); renderOpsTab(); } catch (e) { toast(e.message, 'error'); }
  });
}

async function renderOpsGaps(box) {
  const [gapData, fbData, cpData] = await Promise.all([
    api('GET', '/admin/knowledge-gaps'),
    api('GET', '/admin/chat-feedback?limit=50'),
    api('GET', '/admin/complaints?limit=50'),
  ]);
  const gaps = gapData.items || [];
  const fbs = fbData.items || [];
  const complaints = cpData.items || [];
  box.innerHTML = `
    <div class="card">
      <div class="section-title">智能助手投诉/反馈（最近 50 条）</div>
      ${complaints.length ? complaints.map((c) => `
        <div class="ops-item" style="padding:10px 0">
          <div class="row" style="justify-content:space-between">
            <b>${esc(c.student_name || '学生')}</b>
            <span class="badge ${c.status === 'pending' ? 'badge-orange' : 'badge-green'}">${c.status === 'pending' ? '待处理' : '已处理'}</span>
          </div>
          <div class="small muted">${esc(c.create_time || '')} · ${esc(c.category || '其他')} · ${c.summary_source === 'm4_03' ? 'M4-03 摘要' : '本地摘要'}</div>
          <div class="muted" style="margin:4px 0">${esc(c.summary || '')}</div>
          <details><summary>学生原文</summary><div style="white-space:pre-wrap;margin-top:4px">${esc(c.content || '')}</div></details>
          ${c.handle_note ? `<div class="small muted">处理备注：${esc(c.handle_note)}</div>` : ''}
          ${c.handler_name ? `<div class="small muted">处理人：${esc(c.handler_name)}</div>` : ''}
          ${c.status === 'pending' ? `<div class="row" style="margin-top:6px"><button class="btn small" type="button" data-complaint-handle="${c.id}">标记已处理</button></div>` : ''}
        </div>`).join('<hr/>') : emptyHtml('暂无投诉/反馈')}
    </div>
    <div class="card">
      <div class="section-title">学生提问待确认（${gaps.length}）</div>
      ${gaps.length ? gaps.map((g) => `
        <div class="ops-item" data-gap="${g.id}" style="padding:10px 0">
          <div class="row" style="justify-content:space-between">
            <b>${esc(g.student_name || '学生')}</b>
            <span class="badge ${g.status === 'pending' ? 'badge-orange' : 'badge-green'}">${g.status === 'pending' ? '待确认' : '已回复'}</span>
          </div>
          <div class="small muted">${esc(g.create_time || '')}</div>
          <div class="muted" style="margin:6px 0;white-space:pre-wrap">${esc(g.question || '')}</div>
          ${g.answer ? `<div class="alert-box ok">老师回复：${esc(g.answer)}</div>` : `
          <div class="row">
            <input type="text" id="gapAnswer_${g.id}" placeholder="回复学生（学生将收到通知）" style="flex:1;min-width:200px" />
            <button class="btn small primary" data-gap-send="${g.id}">回复学生</button>
          </div>`}
        </div>`).join('<hr/>') : emptyHtml('暂无学生提问')}
    </div>
    <div class="card">
      <div class="section-title">学生反馈（最近 50 条）</div>
      ${fbs.length ? fbs.map((f) => `
        <div class="ops-item" style="padding:10px 0">
          <div class="row" style="justify-content:space-between">
            <b>${esc(f.student_name || '学生')}</b>
            <span class="badge ${f.rating === 1 ? 'badge-green' : 'badge-red'}">${f.rating === 1 ? '有帮助' : '没帮上'}</span>
          </div>
          <div class="small muted">${esc(f.create_time || '')}</div>
          <div class="muted" style="margin:4px 0;white-space:pre-wrap">${esc((f.reply || '').slice(0, 200))}</div>
          ${f.comment ? `<div>${esc(f.comment)}</div>` : ''}
        </div>`).join('<hr/>') : emptyHtml('暂无反馈')}
    </div>`;
  bind(box, '[data-gap-send]', 'click', async (el) => {
    const id = el.dataset.gapSend;
    const inp = document.getElementById('gapAnswer_' + id);
    const answer = (inp && inp.value || '').trim();
    if (!answer) { toast('请输入回复内容'); return; }
    try {
      await api('POST', `/admin/knowledge-gaps/${id}/answer`, { answer });
      toast('已回复学生', 'ok');
      renderOpsTab();
    } catch (e) { toast(e.message, 'error'); }
  });
  bind(box, '[data-complaint-handle]', 'click', async (el) => {
    const note = prompt('处理备注（可选）', '');
    if (note === null) return;
    try {
      await api('POST', `/admin/complaints/${el.dataset.complaintHandle}/handle`, { status: 'handled', note });
      toast('已标记处理', 'ok');
      renderOpsTab();
    } catch (e) { toast(e.message, 'error'); }
  });
}

async function boot() {
  const hint = document.getElementById('apiHint');
  if (hint) hint.textContent = 'API 地址：' + (API_ROOT || location.origin) + P;
  try {
    state.meta = await api('GET', '/meta');
  } catch (e) {
    showLoginError('无法连接后端服务：' + e.message);
  }
  renderDemoUsers();

  const loginBtn = document.getElementById('loginBtn');
  if (loginBtn) loginBtn.addEventListener('click', () => {
    const input = document.getElementById('loginUsername');
    const username = input ? input.value.trim() : '';
    if (!username) { showLoginError('请输入用户名'); return; }
    loginUser(username);
  });
  const usernameInput = document.getElementById('loginUsername');
  if (usernameInput) usernameInput.addEventListener('keydown', (e) => {
    if (e.key === 'Enter') {
      e.preventDefault();
      const username = usernameInput.value.trim();
      if (username) loginUser(username);
    }
  });
  const logoutBtn = document.getElementById('logoutBtn');
  if (logoutBtn) logoutBtn.addEventListener('click', () => doLogout());

  const saved = localStorage.getItem('qimei_token');
  if (saved) {
    state.token = saved;
    try {
      const me = await api('GET', '/auth/me');
      state.user = me;
      enterApp();
      return;
    } catch (e) {
      state.token = null;
      localStorage.removeItem('qimei_token');
    }
  }
  showLogin();
}

document.addEventListener('DOMContentLoaded', boot);
