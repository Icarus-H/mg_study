/* 齐镁（qimei）五大痛点扩展前端：申请中心 / 数字档案与团队 / AI 文书 / 全链路进度 / 透明收费
 * 依赖 app.js 提供的全局：state、api、esc、fmt、toast、openModal、closeModal、bind、mainEl、
 * getUpsellStudents、getStaffList、studentOptions、isStudent、isStaff、isTeacher、isManager、VIEWS、TAB_ICONS。
 */
'use strict';

state.workspaceTab = 'profile';
state.workspaceStudentId = '';
state.docAiTab = 'analysis';
state.lifecycleTab = 'overview';
state.feesTab = 'overview';

const WS_TABS = [
  ['profile', '档案'], ['team', '团队'], ['apps', '申请中心'], ['tasks', '任务'],
  ['materials', '材料'], ['email', '邮箱'], ['comms', '沟通纪要'], ['guardians', '授权范围'], ['audit', '留痕'],
];
const WS_STAGES = [
  ['document_prep', '准备材料'], ['submitted', '已提交'], ['under_review', '审核中'],
  ['offer_received', '已录取'], ['visa_processing', '签证办理'], ['enrolled', '已入学'],
];
const LC_STAGES = [
  ['planning', '规划定位'], ['background', '背景提升'], ['application_prep', '申请准备'],
  ['application_followup', '申请跟进'], ['pre_departure', '入学准备'], ['overseas_growth', '海外成长'],
];
const WS_TEAM_ROLES = [
  ['main_consultant', '主顾问'], ['writer', '文书顾问'], ['application_consultant', '申请顾问'],
  ['consultant', '顾问'], ['teacher', '班主任'], ['ai_assistant', 'AI 助手'],
];
const WS_MATERIAL_TYPES = [
  ['transcript', '成绩单'], ['language_score', '语言成绩'], ['recommendation', '推荐信'],
  ['cv', '简历'], ['ps', '个人陈述'], ['certificate', '证书'], ['other', '其他'],
];
const WS_TASK_TYPES = [
  ['document', '文书'], ['material', '材料'], ['application', '网申'], ['communication', '沟通'],
  ['follow_up', '跟进'], ['deadline', '节点'], ['other', '其他'],
];
const WS_PRIORITIES = [['low', '低'], ['normal', '普通'], ['high', '高'], ['urgent', '紧急']];
const WS_TASK_STATUS = [['todo', '待办'], ['in_progress', '进行中'], ['done', '已完成'], ['cancelled', '已取消']];
const WS_CHANNELS = [['wechat', '微信'], ['meeting', '面谈'], ['phone', '电话'], ['email', '邮件'], ['other', '其他']];
const WS_MAIL_CATS = [
  ['deadline', '截止提醒'], ['interview', '面试'], ['offer', '录取/结果'], ['material', '补件/材料'], ['visa', '签证'], ['other', '其他'],
];
const WS_DOC_TYPES = [
  ['personal_statement', '个人陈述 PS'], ['motivation_letter', '动机信'], ['cv', '简历 CV'],
  ['study_plan', '学习计划'], ['recommendation', '推荐信'], ['other', '其他'],
];
const WS_AUTH_SCOPES = [
  ['progress', '申请进度'], ['documents', '文书确认'], ['tasks', '任务'], ['materials', '材料'],
  ['applications', '申请项目'], ['communications', '沟通纪要'], ['offers', '录取结果'],
  ['predeparture', '行前准备'], ['fees', '费用与合同'],
];

function wsIsStaff() { return !isStudent() && isStaff(); }
function wsQ(extra) {
  const pairs = [];
  if (wsIsStaff() && state.workspaceStudentId) pairs.push('student_id=' + encodeURIComponent(state.workspaceStudentId));
  if (extra) pairs.push(extra);
  return pairs.length ? '?' + pairs.join('&') : '';
}
function wsStudentBody(data) {
  const body = Object.assign({}, data);
  if (wsIsStaff() && state.workspaceStudentId) body.student_id = Number(state.workspaceStudentId);
  return body;
}
function wsStudentPicker() {
  if (!wsIsStaff()) return '';
  const students = state.upsellStudents || [];
  return `
    <div class="ws-bar">
      <span class="muted">当前学生：</span>
      <select id="wsStudentSelect" style="min-width:220px">${studentOptions(students, { value: state.workspaceStudentId, placeholder: '请选择学生' })}</select>
      <span class="muted">（仅可查看本人负责/有访问权限的学生）</span>
    </div>`;
}
function bindWsStudent(root) {
  const sel = root.querySelector('#wsStudentSelect');
  if (sel) sel.addEventListener('change', () => {
    state.workspaceStudentId = sel.value;
    wsRenderCurrentTab();
  });
}
function wsNeedStudent() {
  if (wsIsStaff() && !state.workspaceStudentId) {
    return `<div class="card"><div class="empty">请先在上方选择一名学生。</div></div>`;
  }
  return '';
}

/* ---------------- 通用表单弹窗 ---------------- */
function wsFieldHtml(f) {
  const id = 'wsf_' + f.key;
  const val = f.value === undefined || f.value === null ? '' : f.value;
  if (f.type === 'select') {
    const opts = (f.options || []).map(([v, label]) =>
      `<option value="${esc(v)}" ${String(v) === String(val) ? 'selected' : ''}>${esc(label)}</option>`).join('');
    return `<div class="form-field"><label>${esc(f.label)}</label><select id="${id}" ${f.required ? 'required' : ''}>${f.placeholder ? `<option value="">${esc(f.placeholder)}</option>` : ''}${opts}</select></div>`;
  }
  if (f.type === 'textarea') {
    return `<div class="form-field"><label>${esc(f.label)}</label><textarea id="${id}" rows="${f.rows || 3}" placeholder="${esc(f.placeholder || '')}">${esc(val)}</textarea></div>`;
  }
  if (f.type === 'checkbox') {
    return `<div class="form-field"><label><input type="checkbox" id="${id}" ${val ? 'checked' : ''}/> ${esc(f.label)}</label></div>`;
  }
  return `<div class="form-field"><label>${esc(f.label)}</label><input id="${id}" type="${f.type || 'text'}" value="${esc(val)}" placeholder="${esc(f.placeholder || '')}" ${f.required ? 'required' : ''}/></div>`;
}
function wsReadFields(root, fields) {
  const out = {};
  fields.forEach((f) => {
    const el = root.querySelector('#wsf_' + f.key);
    if (!el) return;
    if (f.type === 'checkbox') out[f.key] = el.checked;
    else if (f.type === 'number') out[f.key] = el.value === '' ? null : Number(el.value);
    else if (f.type === 'json') {
      const raw = el.value.trim();
      if (!raw) out[f.key] = f.default === undefined ? null : f.default;
      else {
        try { out[f.key] = JSON.parse(raw); } catch (e) { throw new Error(f.label + ' 不是合法 JSON'); }
      }
    } else out[f.key] = el.value === '' ? null : el.value;
  });
  return out;
}
function wsFormModal(title, fields, onSubmit, submitLabel = '保存') {
  const html = `<div class="form-grid">${fields.map(wsFieldHtml).join('')}</div>
    <div style="margin-top:14px;display:flex;gap:10px;justify-content:flex-end">
      <button class="btn ghost" id="wsFormCancel" type="button">取消</button>
      <button class="btn primary" id="wsFormSave" type="button">${esc(submitLabel)}</button>
    </div>`;
  const body = openModal(title, html);
  const closeBtn = body.querySelector('#wsFormCancel');
  if (closeBtn) closeBtn.addEventListener('click', () => closeModal());
  const saveBtn = body.querySelector('#wsFormSave');
  saveBtn.addEventListener('click', async () => {
    saveBtn.disabled = true;
    try {
      const data = wsReadFields(body, fields);
      fields.forEach((f) => {
        if (f.required && (data[f.key] === null || data[f.key] === '')) throw new Error('请填写：' + f.label);
      });
      await onSubmit(data);
      closeModal();
      toast('已保存', 'success');
      wsRenderCurrentTab();
    } catch (e) {
      toast(e.message || '操作失败', 'error');
    } finally {
      saveBtn.disabled = false;
    }
  });
}
function wsJsonText(v) {
  if (v === undefined || v === null || v === '') return '';
  if (typeof v === 'string') return v;
  try { return JSON.stringify(v, null, 2); } catch (e) { return String(v); }
}
function wsLine(label, value) {
  if (value === undefined || value === null || value === '') return '';
  return `<div class="ws-kv"><span class="ws-k">${esc(label)}</span><span class="ws-v">${esc(typeof value === 'object' ? wsJsonText(value) : String(value))}</span></div>`;
}
function wsArrText(arr) {
  if (!Array.isArray(arr)) return arr ? String(arr) : '';
  return arr.map((x) => (typeof x === 'object' ? Object.values(x).filter(Boolean).join(' ') : String(x))).join('；');
}

/* ---------------- 申请中心（Workspace） ---------------- */
async function viewWorkspace() {
  if (isGuardian()) return noAccess();
  const students = wsIsStaff() ? await getUpsellStudents().catch(() => []) : [];
  if (wsIsStaff() && !state.workspaceStudentId && students.length) state.workspaceStudentId = String(students[0].id);
  const tabs = WS_TABS.filter(([k]) => k !== 'guardians' || wsIsStaff());
  if (!tabs.some(([k]) => k === state.workspaceTab)) state.workspaceTab = tabs[0][0];
  mainEl().innerHTML = `
    <div class="card ws-head">
      <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px">
        <div>
          <h2 style="margin:0">📋 申请中心 · 全程透明</h2>
          <div class="muted">档案 · 团队 · 申请项目 · 任务 · 材料版本 · 邮箱往来 · 沟通纪要 · 操作留痕，每一步可查可确认。</div>
        </div>
        <button class="btn ghost sm" id="wsRefresh">刷新</button>
      </div>
      ${wsStudentPicker()}
      <div class="ws-tabs" id="wsTabs">
        ${tabs.map(([k, label]) => `<button type="button" class="nav-tab ${state.workspaceTab === k ? 'active' : ''}" data-tab="${k}">${esc(label)}</button>`).join('')}
      </div>
    </div>
    <div id="wsBody"><div class="card"><div class="empty">加载中…</div></div></div>`;
  bind(document.getElementById('wsTabs'), '[data-tab]', 'click', (el) => {
    state.workspaceTab = el.dataset.tab;
    document.querySelectorAll('#wsTabs .nav-tab').forEach((b) => b.classList.toggle('active', b.dataset.tab === state.workspaceTab));
    wsRenderCurrentTab();
  });
  const rf = document.getElementById('wsRefresh');
  if (rf) rf.addEventListener('click', () => viewWorkspace());
  bindWsStudent(document);
  await wsRenderCurrentTab();
}
async function wsRenderCurrentTab() {
  const root = document.getElementById('wsBody');
  if (!root) return;
  root.innerHTML = '<div class="card"><div class="empty">加载中…</div></div>';
  try {
    const need = wsNeedStudent();
    if (need) { root.innerHTML = need; return; }
    const fn = WS_RENDER[state.workspaceTab] || WS_RENDER.profile;
    await fn(root);
  } catch (e) {
    root.innerHTML = `<div class="card"><div class="alert-box warn">${esc(e.message || '加载失败')}</div></div>`;
  }
}

async function wsRenderProfile(root) {
  const d = await api('GET', '/workspace/profile' + wsQ());
  const p = d.detail || {};
  const canEdit = wsIsStaff() || isStudent();
  root.innerHTML = `
    <div class="card">
      <div class="sec-head">
        <h3>学生数字档案</h3>
        <div class="sec-actions">
          ${canEdit ? `<button class="btn primary sm" id="wsProfileEdit">编辑档案</button>` : ''}
          ${isStudent() ? `<button class="btn sm" id="wsProfileConfirm">确认档案</button>` : ''}
          <button class="btn ghost sm" id="wsAiSummary">AI 档案摘要</button>
        </div>
      </div>
      ${d.notice ? `<div class="muted" style="margin-bottom:8px">${esc(d.notice)}</div>` : ''}
      <div class="ws-kv-grid">
        ${wsLine('GPA', p.gpa)}
        ${wsLine('目标国家', p.target_country)}
        ${wsLine('目标专业', p.target_major)}
        ${wsLine('职业目标', p.career_goal)}
        ${wsLine('学术背景', p.academic_background)}
        ${wsLine('语言成绩', p.language_scores)}
        ${wsLine('经历', p.experiences)}
        ${wsLine('优势', p.strengths)}
        ${wsLine('短板', p.weaknesses)}
        ${wsLine('信息来源', p.source_notes)}
        ${wsLine('更新时间', fmt(p.update_time))}
      </div>
      <div class="muted" style="margin-top:8px">${p.confirmed_by_student ? `✅ 学生已确认（${esc(fmt(p.confirmed_at))}）` : '⏳ 待学生确认'}</div>
    </div>
    <div class="card">
      <div class="sec-head"><h3>我的服务团队</h3></div>
      <div id="wsTeamInline"><div class="empty">加载中…</div></div>
    </div>`;
  const btnEdit = root.querySelector('#wsProfileEdit');
  if (btnEdit) btnEdit.addEventListener('click', () => {
    wsFormModal('编辑学生档案', [
      { key: 'gpa', label: 'GPA', value: p.gpa || '' },
      { key: 'target_country', label: '目标国家', value: p.target_country || '' },
      { key: 'target_major', label: '目标专业', value: p.target_major || '' },
      { key: 'career_goal', label: '职业目标', value: p.career_goal || '' },
      { key: 'academic_background', label: '学术背景', type: 'textarea', value: p.academic_background || '' },
      { key: 'strengths', label: '优势', type: 'textarea', value: p.strengths || '' },
      { key: 'weaknesses', label: '短板', type: 'textarea', value: p.weaknesses || '' },
      { key: 'source_notes', label: '信息来源', value: p.source_notes || '' },
      { key: 'language_scores', label: '语言成绩（JSON，如 {"IELTS":"7.0"}）', type: 'json', value: wsJsonText(p.language_scores || {}), default: {} },
      { key: 'experiences', label: '经历（JSON 数组）', type: 'json', value: wsJsonText(p.experiences || []), default: [] },
    ], async (data) => {
      await api('PUT', '/workspace/profile', wsStudentBody(data));
    }, '保存档案');
  });
  const btnConfirm = root.querySelector('#wsProfileConfirm');
  if (btnConfirm) btnConfirm.addEventListener('click', async () => {
    try { await api('POST', '/workspace/profile/confirm' + wsQ()); toast('档案已确认', 'success'); wsRenderCurrentTab(); } catch (e) { toast(e.message, 'error'); }
  });
  const btnAi = root.querySelector('#wsAiSummary');
  if (btnAi) btnAi.addEventListener('click', async () => {
    try {
      const r = await api('GET', '/workspace/ai-summary' + wsQ());
      openModal('AI 档案摘要', `<div class="ws-pre">${esc(r.summary || wsJsonText(r))}</div><div class="muted" style="margin-top:8px">${esc(r.notice || 'AI 内容仅供辅助，请人工核对。')}</div>`);
    } catch (e) { toast(e.message, 'error'); }
  });
  await wsBindTeamInline(root.querySelector('#wsTeamInline'));
}

async function wsBindTeamInline(el) {
  if (!el) return;
  try {
    const d = await api('GET', '/workspace/team' + wsQ());
    const items = d.items || [];
    el.innerHTML = items.length ? items.map((m) => `
      <div class="ws-row">
        <div><strong>${esc(m.role_label || m.role_name || m.team_role || '')}</strong> · ${esc(m.name || m.user_name || m.real_name || ('用户#' + (m.user_id || '')))}</div>
        <div class="muted">${esc(m.note || '')} ${m.status ? '· ' + esc(m.status === 'active' ? '在任' : m.status) : ''}</div>
      </div>`).join('') : `<div class="empty">暂未添加服务团队成员${wsIsStaff() ? '，可在"团队"页签中添加。' : '。'}</div>`;
  } catch (e) {
    el.innerHTML = `<div class="alert-box warn">${esc(e.message)}</div>`;
  }
}

async function wsRenderTeam(root) {
  const d = await api('GET', '/workspace/team' + wsQ(wsIsStaff() ? 'include_inactive=true' : ''));
  const items = d.items || [];
  root.innerHTML = `
    <div class="card">
      <div class="sec-head">
        <h3>服务团队</h3>
        ${wsIsStaff() ? `<button class="btn primary sm" id="wsTeamAdd">添加成员</button>` : ''}
      </div>
      ${items.length ? items.map((m) => `
        <div class="ws-row">
          <div>
            <strong>${esc(m.role_label || m.role_name || m.team_role || '')}</strong> · ${esc(m.name || m.user_name || m.real_name || ('用户#' + (m.user_id || '')))}
            ${m.is_primary ? '<span class="badge badge-blue">主责</span>' : ''}
            ${m.status && m.status !== 'active' ? '<span class="badge badge-orange">已离任</span>' : ''}
          </div>
          <div class="muted">${esc(m.note || '')}</div>
          ${wsIsStaff() && m.status !== 'inactive' ? `<button class="btn ghost sm" data-remove-team="${m.id}">移除</button>` : ''}
        </div>`).join('') : '<div class="empty">暂无团队成员。</div>'}
    </div>`;
  const add = root.querySelector('#wsTeamAdd');
  if (add) add.addEventListener('click', async () => {
    const staff = await getStaffList?.().catch(() => []) || [];
    wsFormModal('添加服务团队成员', [
      { key: 'user_id', label: '成员', type: 'select', required: true, options: staff.map((u) => [u.id, (u.real_name || u.username || ('#' + u.id)) + ' · ' + (u.role_name || u.role_code || '')]) },
      { key: 'team_role', label: '角色', type: 'select', options: WS_TEAM_ROLES },
      { key: 'is_primary', label: '设为主顾问（主责）', type: 'checkbox', value: false },
      { key: 'note', label: '备注', type: 'textarea', value: '' },
    ], async (data) => {
      await api('POST', '/workspace/team', wsStudentBody(data));
    }, '添加');
  });
  bind(root, '[data-remove-team]', 'click', async (el) => {
    if (!window.confirm('确认移除该团队成员？')) return;
    try { await api('DELETE', '/workspace/team/' + el.dataset.removeTeam); toast('已移除', 'success'); wsRenderCurrentTab(); } catch (e) { toast(e.message, 'error'); }
  });
}

async function wsRenderApps(root) {
  const d = await api('GET', '/workspace/applications' + wsQ());
  const items = d.items || [];
  root.innerHTML = `
    <div class="card">
      <div class="sec-head">
        <h3>申请项目（${items.length}）</h3>
        ${wsIsStaff() ? `<button class="btn primary sm" id="wsAppAdd">新增申请项目</button>` : ''}
      </div>
      ${items.length ? items.map((a) => `
        <div class="ws-row">
          <div>
            <strong>${esc(a.target_school || '')}</strong> ${esc(a.target_major || '')}
            <span class="badge">${esc(a.country || '')}</span>
            <span class="badge badge-blue">${esc(a.stage_label || a.stage || '')}</span>
            ${a.deadline ? `<span class="badge badge-orange">截止 ${esc(fmt(a.deadline))}</span>` : ''}
          </div>
          <div class="muted">${esc(a.progress_detail || a.next_action || '')}</div>
          <div class="sec-actions">
            ${wsIsStaff() ? `<button class="btn sm" data-edit-app="${a.id}">更新进度</button>` : ''}
          </div>
        </div>`).join('') : '<div class="empty">暂无申请项目。</div>'}
    </div>`;
  const add = root.querySelector('#wsAppAdd');
  if (add) add.addEventListener('click', () => {
    wsFormModal('新增申请项目', [
      { key: 'target_school', label: '目标学校', required: true },
      { key: 'target_major', label: '目标专业' },
      { key: 'country', label: '国家' },
      { key: 'degree', label: '学位' },
      { key: 'intake', label: '入学季' },
      { key: 'stage', label: '当前阶段', type: 'select', options: WS_STAGES },
      { key: 'deadline', label: '截止日期', type: 'date' },
      { key: 'sla_days', label: '更新 SLA 天数', type: 'number', value: 7 },
      { key: 'portal_url', label: '网申地址', type: 'url' },
      { key: 'application_no', label: '申请编号' },
      { key: 'progress_detail', label: '进度说明', type: 'textarea' },
      { key: 'next_action', label: '下一步行动', type: 'textarea' },
    ], async (data) => { await api('POST', '/workspace/applications', wsStudentBody(data)); }, '创建');
  });
  bind(root, '[data-edit-app]', 'click', async (el) => {
    try {
      const detail = await api('GET', '/workspace/applications/' + el.dataset.editApp);
      const a = detail.application || {};
      wsFormModal('更新申请进度：' + (a.target_school || ''), [
        { key: 'stage', label: '阶段', type: 'select', options: WS_STAGES, value: a.stage || 'document_prep' },
        { key: 'progress_detail', label: '进度说明', type: 'textarea', value: a.progress_detail || '' },
        { key: 'next_action', label: '下一步行动', type: 'textarea', value: a.next_action || '' },
        { key: 'deadline', label: '截止日期', type: 'date', value: a.deadline ? String(a.deadline).slice(0, 10) : '' },
        { key: 'evidence', label: '证据链接（JSON 数组，如 [{"name":"回执","url":"https://..."}]）', type: 'json', value: wsJsonText(a.evidence || []), default: [] },
      ], async (data) => { await api('PUT', '/workspace/applications/' + a.id, data); }, '保存');
    } catch (e) { toast(e.message, 'error'); }
  });
}

async function wsRenderTasks(root) {
  const d = await api('GET', '/workspace/tasks' + wsQ());
  const items = d.items || [];
  const s = d.summary || {};
  root.innerHTML = `
    <div class="card">
      <div class="sec-head">
        <h3>服务任务</h3>
        <div style="display:flex;gap:8px;flex-wrap:wrap">
          <span class="badge">待办 ${s.todo || 0}</span><span class="badge badge-blue">进行中 ${s.in_progress || 0}</span>
          <span class="badge badge-green">已完成 ${s.done || 0}</span><span class="badge badge-red">逾期 ${s.overdue || 0}</span>
          ${wsIsStaff() ? `<button class="btn primary sm" id="wsTaskAdd">新建任务</button>` : ''}
        </div>
      </div>
      ${items.length ? items.map((t) => `
        <div class="ws-row">
          <div>
            <strong>${esc(t.title)}</strong>
            <span class="badge">${esc(t.task_type_label || '')}</span>
            <span class="badge ${t.status === 'done' ? 'badge-green' : t.overdue ? 'badge-red' : 'badge-blue'}">${esc(t.status_label || t.status)}</span>
            ${t.due_at ? `<span class="badge ${t.overdue ? 'badge-red' : 'badge-orange'}">截止 ${esc(fmt(t.due_at))}</span>` : ''}
          </div>
          <div class="muted">${esc(t.description || '')}${t.owner_name ? ' · 负责人：' + esc(t.owner_name) : ''}</div>
          ${wsIsStaff() ? `<div class="sec-actions"><button class="btn sm" data-edit-task="${t.id}">更新</button></div>` : ''}
        </div>`).join('') : '<div class="empty">暂无任务。</div>'}
    </div>`;
  const add = root.querySelector('#wsTaskAdd');
  if (add) add.addEventListener('click', async () => {
    const staff = await getStaffList?.().catch(() => []) || [];
    wsFormModal('新建服务任务', [
      { key: 'title', label: '任务标题', required: true },
      { key: 'task_type', label: '任务类型', type: 'select', options: WS_TASK_TYPES },
      { key: 'description', label: '任务说明', type: 'textarea' },
      { key: 'owner_id', label: '负责人', type: 'select', options: staff.map((u) => [u.id, u.real_name || u.username || ('#' + u.id)]) },
      { key: 'due_at', label: '截止时间', type: 'datetime-local' },
      { key: 'priority', label: '优先级', type: 'select', options: WS_PRIORITIES },
      { key: 'student_visible', label: '对学生可见', type: 'checkbox', value: true },
    ], async (data) => { data.student_visible = data.student_visible ? 1 : 0; await api('POST', '/workspace/tasks', wsStudentBody(data)); }, '创建');
  });
  bind(root, '[data-edit-task]', 'click', async (el) => {
    try {
      const d2 = await api('GET', '/workspace/tasks' + wsQ());
      const t = (d2.items || []).find((x) => String(x.id) === String(el.dataset.editTask));
      if (!t) return;
      wsFormModal('更新任务：' + t.title, [
        { key: 'status', label: '状态', type: 'select', options: WS_TASK_STATUS, value: t.status },
        { key: 'priority', label: '优先级', type: 'select', options: WS_PRIORITIES, value: t.priority },
        { key: 'due_at', label: '截止时间', type: 'datetime-local', value: t.due_at ? String(t.due_at).slice(0, 16) : '' },
        { key: 'result', label: '完成结果/备注', type: 'textarea', value: t.result || '' },
      ], async (data) => { await api('PUT', '/workspace/tasks/' + t.id, data); }, '保存');
    } catch (e) { toast(e.message, 'error'); }
  });
}

async function wsRenderMaterials(root) {
  const d = await api('GET', '/workspace/materials' + wsQ());
  const items = d.items || [];
  root.innerHTML = `
    <div class="card">
      <div class="sec-head">
        <h3>材料版本库</h3>
        <button class="btn primary sm" id="wsMatAdd">${wsIsStaff() ? '登记材料' : '上传材料'}</button>
      </div>
      ${items.length ? items.map((m) => `
        <div class="ws-row">
          <div>
            <strong>${esc(m.title)}</strong> <span class="badge">v${m.version_no || 1}</span>
            <span class="badge">${esc(m.material_type_label || m.material_type || '')}</span>
            <span class="badge ${m.verify_status === 'verified' ? 'badge-green' : m.verify_status === 'issue' ? 'badge-red' : 'badge-orange'}">${esc(m.verify_status === 'verified' ? '已核验' : m.verify_status === 'issue' ? '疑点' : '待核验')}</span>
            ${m.file_url ? `<a class="link" href="${esc(m.file_url)}" target="_blank" rel="noopener">查看文件</a>` : ''}
          </div>
          <div class="muted">${esc(m.content || '')}${m.verify_note ? ' · 核验备注：' + esc(m.verify_note) : ''}</div>
          ${wsIsStaff() ? `<div class="sec-actions"><button class="btn sm" data-verify-mat="${m.id}">核验</button></div>` : ''}
        </div>`).join('') : '<div class="empty">暂无材料。</div>'}
    </div>`;
  const add = root.querySelector('#wsMatAdd');
  if (add) add.addEventListener('click', () => {
    wsFormModal('上传/登记材料', [
      { key: 'title', label: '材料标题', required: true },
      { key: 'material_type', label: '材料类型', type: 'select', options: WS_MATERIAL_TYPES },
      { key: 'file_url', label: '文件链接', type: 'url' },
      { key: 'content', label: '内容/说明', type: 'textarea' },
      { key: 'submit_deadline', label: '提交截止', type: 'date' },
    ], async (data) => { await api('POST', '/workspace/materials', wsStudentBody(data)); }, '提交');
  });
  bind(root, '[data-verify-mat]', 'click', (el) => {
    wsFormModal('材料核验', [
      { key: 'verify_status', label: '核验结果', type: 'select', options: [['pending', '待核验'], ['verified', '通过'], ['issue', '有疑点/需补充']] },
      { key: 'verify_note', label: '核验备注', type: 'textarea' },
      { key: 'submit_status', label: '提交状态', type: 'select', options: [['not_submitted', '未提交'], ['submitted', '已提交']], placeholder: '不修改' },
    ], async (data) => {
      if (!data.submit_status) delete data.submit_status;
      await api('POST', '/workspace/materials/' + el.dataset.verifyMat + '/verify', data);
    }, '提交核验');
  });
}

async function wsRenderEmail(root) {
  const [a, dg] = await Promise.all([
    api('GET', '/workspace/email-auths' + wsQ()),
    api('GET', '/workspace/email-digests' + wsQ()),
  ]);
  const auths = a.items || [];
  const digests = dg.items || [];
  root.innerHTML = `
    <div class="card">
      <div class="sec-head">
        <h3>申请邮箱授权</h3>
        <button class="btn primary sm" id="wsMailAuthAdd">${isStudent() ? '申请/登记申请邮箱' : '发起邮箱协作'}</button>
      </div>
      ${auths.length ? auths.map((x) => `
        <div class="ws-row">
          <div><strong>${esc(x.email_address_masked || x.email_address || '')}</strong>
            <span class="badge ${x.authorization_status === 'authorized' ? 'badge-green' : x.authorization_status === 'revoked' ? 'badge-red' : 'badge-orange'}">${esc(x.authorization_status || '')}</span>
            <span class="muted">${esc(x.authorization_scope || '')}</span>
          </div>
          <div class="muted">授权时间：${esc(fmt(x.authorized_at))} · 撤销时间：${esc(fmt(x.revoked_at))}</div>
          ${isStudent() && x.authorization_status === 'pending' ? `<div class="sec-actions"><button class="btn sm" data-mail-auth="${x.id}" data-mail-status="authorized">同意授权</button><button class="btn ghost sm" data-mail-auth="${x.id}" data-mail-status="revoked">拒绝</button></div>` : ''}
          ${wsIsStaff() && x.authorization_status === 'pending' ? `<div class="sec-actions"><button class="btn ghost sm" data-mail-auth="${x.id}" data-mail-status="revoked">撤销</button></div>` : ''}
        </div>`).join('') : '<div class="empty">暂无邮箱授权记录。</div>'}
    </div>
    <div class="card">
      <div class="sec-head">
        <h3>邮件摘要</h3>
        <button class="btn primary sm" id="wsDigestAdd">${wsIsStaff() ? '录入邮件摘要' : '同步/登记邮件摘要'}</button>
      </div>
      ${digests.length ? digests.map((m) => `
        <div class="ws-row">
          <div><strong>${esc(m.subject || '')}</strong>
            <span class="badge">${esc(m.category_label || m.category || '')}</span>
            ${m.action_required ? '<span class="badge badge-orange">需处理</span>' : ''}
            ${m.acked ? '<span class="badge badge-green">已确认</span>' : ''}
          </div>
          <div class="muted">${esc(m.summary || m.body_excerpt || '')} · 收件：${esc(fmt(m.received_at))} · ${esc(m.source || '')}</div>
          ${!m.acked ? `<div class="sec-actions"><button class="btn sm" data-ack-digest="${m.id}">确认已读</button></div>` : ''}
        </div>`).join('') : '<div class="empty">暂无邮件摘要。</div>'}
    </div>`;
  const authAdd = root.querySelector('#wsMailAuthAdd');
  if (authAdd) authAdd.addEventListener('click', () => {
    wsFormModal('申请邮箱授权', [
      { key: 'email_address', label: '邮箱地址', type: 'email', required: true },
      { key: 'authorization_scope', label: '授权范围', value: '协助查看申请往来、同步重要截止/面试/补件信息' },
    ], async (data) => { await api('POST', '/workspace/email-auths', wsStudentBody(data)); }, '提交');
  });
  bind(root, '[data-mail-auth]', 'click', async (el) => {
    try {
      await api('PUT', '/workspace/email-auths/' + el.dataset.mailAuth, { authorization_status: el.dataset.mailStatus });
      toast('已更新', 'success'); wsRenderCurrentTab();
    } catch (e) { toast(e.message, 'error'); }
  });
  const digAdd = root.querySelector('#wsDigestAdd');
  if (digAdd) digAdd.addEventListener('click', () => {
    wsFormModal('录入邮件摘要', [
      { key: 'subject', label: '邮件主题', required: true },
      { key: 'sender', label: '发件人' },
      { key: 'email_account', label: '接收邮箱' },
      { key: 'category', label: '分类', type: 'select', options: WS_MAIL_CATS },
      { key: 'summary', label: '摘要', type: 'textarea', required: true },
      { key: 'body_excerpt', label: '正文摘录', type: 'textarea' },
      { key: 'action_required', label: '需要学生/顾问处理', type: 'checkbox', value: false },
    ], async (data) => { data.action_required = data.action_required ? 1 : 0; await api('POST', '/workspace/email-digests', wsStudentBody(data)); }, '保存');
  });
  bind(root, '[data-ack-digest]', 'click', async (el) => {
    try { await api('POST', '/workspace/email-digests/' + el.dataset.ackDigest + '/ack'); toast('已确认', 'success'); wsRenderCurrentTab(); } catch (e) { toast(e.message, 'error'); }
  });
}

async function wsRenderComms(root) {
  const d = await api('GET', '/workspace/communications' + wsQ());
  const items = d.items || [];
  root.innerHTML = `
    <div class="card">
      <div class="sec-head">
        <h3>${isStudent() ? '我记录的沟通' : '沟通记录与 AI 纪要'}</h3>
        <button class="btn primary sm" id="wsCommAdd">记录沟通</button>
      </div>
      ${items.length ? items.map((c) => `
        <div class="ws-row">
          <div><strong>${esc(c.title || '')}</strong>
            <span class="badge">${esc(c.channel_label || c.channel || '')}</span>
            <span class="muted">${esc(fmt(c.occurred_at))}</span>
          </div>
          <div class="muted">${esc(c.content || '')}</div>
          ${c.summary ? `<div class="ws-summary"><strong>AI 纪要：</strong>${esc(c.summary)} ${c.summary_confirmed ? '<span class="badge badge-green">已核对</span>' : '<span class="badge badge-orange">待核对</span>'}</div>` : ''}
          ${wsIsStaff() ? `<div class="sec-actions">
            <button class="btn sm" data-comm-summary="${c.id}">生成纪要</button>
            ${c.summary && !c.summary_confirmed ? `<button class="btn sm" data-comm-confirm="${c.id}">核对确认纪要</button>` : ''}
            <button class="btn ghost sm" data-comm-todos="${c.id}">提取待办</button>
          </div>` : ''}
        </div>`).join('') : '<div class="empty">暂无沟通记录。</div>'}
    </div>`;
  const add = root.querySelector('#wsCommAdd');
  if (add) add.addEventListener('click', () => {
    wsFormModal('记录沟通', [
      { key: 'title', label: '沟通主题', required: true },
      { key: 'channel', label: '沟通方式', type: 'select', options: WS_CHANNELS },
      { key: 'occurred_at', label: '沟通时间', type: 'datetime-local' },
      { key: 'participants', label: '参与人（逗号分隔）' },
      { key: 'content', label: '沟通内容', type: 'textarea', required: true },
    ], async (data) => { await api('POST', '/workspace/communications', wsStudentBody(data)); }, '保存');
  });
  bind(root, '[data-comm-summary]', 'click', async (el) => {
    try {
      const r = await api('POST', '/workspace/communications/' + el.dataset.commSummary + '/summary');
      openModal('AI 沟通纪要', `<div class="ws-pre">${esc(r.summary || wsJsonText(r))}</div><div class="muted" style="margin-top:8px">${esc(r.notice || '')}</div>`);
      wsRenderCurrentTab();
    } catch (e) { toast(e.message, 'error'); }
  });
  bind(root, '[data-comm-confirm]', 'click', async (el) => {
    try { await api('POST', '/workspace/communications/' + el.dataset.commConfirm + '/confirm-summary', { confirmed: true }); toast('纪要已核对确认', 'success'); wsRenderCurrentTab(); } catch (e) { toast(e.message, 'error'); }
  });
  bind(root, '[data-comm-todos]', 'click', async (el) => {
    try {
      const r = await api('POST', '/workspace/communications/' + el.dataset.commTodos + '/extract-todos');
      openModal('已提取待办', `<pre class="ws-pre">${esc(wsJsonText(r.tasks || r))}</pre>`);
      wsRenderCurrentTab();
    } catch (e) { toast(e.message, 'error'); }
  });
}

async function wsRenderGuardians(root) {
  if (!wsIsStaff()) { root.innerHTML = '<div class="card"><div class="empty">仅工作人员可查看监护人授权。</div></div>'; return; }
  const d = await api('GET', '/workspace/guardians');
  const items = d.items || [];
  root.innerHTML = `
    <div class="card">
      <div class="sec-head"><h3>监护人访问授权范围</h3><span class="muted">默认不授权；授权后监护人仅可按可见范围只读查看，不可查询其他学生。</span></div>
      ${items.length ? items.map((g) => `
        <div class="ws-row">
          <div><strong>${esc(g.guardian_name || g.guardian_user_id || '')}</strong>
            <span class="badge ${g.status === 'active' ? 'badge-green' : 'badge-red'}">${esc(g.status || '')}</span>
            <span class="muted">学生：${esc(g.student_name || ('#' + g.student_id))} · 关系：${esc(g.relation || '')}</span>
          </div>
          <div>可见范围：${(g.visible_scopes || []).map((s) => `<span class="badge badge-blue">${esc(s)}</span>`).join('') || '<span class="muted">无</span>'}</div>
          <div class="sec-actions"><button class="btn sm" data-edit-scope="${g.id}" data-scopes="${esc(JSON.stringify(g.visible_scopes || []))}">调整范围</button></div>
        </div>`).join('') : '<div class="empty">暂无监护人授权记录。可在"后台管理 → 监护人"中创建。</div>'}
    </div>`;
  bind(root, '[data-edit-scope]', 'click', (el) => {
    const current = JSON.parse(el.dataset.scopes || '[]');
    const checks = WS_AUTH_SCOPES.map(([k, label]) =>
      `<label style="display:block;margin:4px 0"><input type="checkbox" data-scope="${k}" ${current.includes(k) ? 'checked' : ''}/> ${esc(label)}</label>`).join('');
    const body = openModal('调整监护人可见范围', `<div>${checks}</div>
      <div style="margin-top:12px"><button class="btn primary" id="scopeSave">保存</button></div>`);
    body.querySelector('#scopeSave').addEventListener('click', async () => {
      const scopes = Array.from(body.querySelectorAll('[data-scope]:checked')).map((x) => x.dataset.scope);
      try {
        await api('POST', '/workspace/guardians/' + el.dataset.editScope + '/scope', { visible_scopes: scopes });
        closeModal(); toast('已保存', 'success'); wsRenderCurrentTab();
      } catch (e) { toast(e.message, 'error'); }
    });
  });
}

async function wsRenderAudit(root) {
  const [logs, access] = await Promise.all([
    api('GET', '/workspace/logs' + wsQ('limit=100')),
    api('GET', '/workspace/access-logs?limit=50'),
  ]);
  const items = logs.items || logs.logs || logs || [];
  const accesses = access.items || access.logs || access || [];
  root.innerHTML = `
    <div class="card">
      <div class="sec-head"><h3>操作留痕</h3><button class="btn ghost sm" id="wsArchiveBtn">档案汇总</button></div>
      ${Array.isArray(items) && items.length ? items.map((l) => `
        <div class="ws-row"><div><strong>${esc(l.action || '')}</strong> <span class="muted">${esc(l.target_table || '')}#${esc(l.target_id ?? '')}</span></div>
        <div class="muted">${esc(fmt(l.create_time))} · ${esc(l.operator_name || '')} · ${esc(l.detail || '')}</div></div>`).join('') : '<div class="empty">暂无操作记录。</div>'}
    </div>
    <div class="card">
      <h3>访问日志</h3>
      ${Array.isArray(accesses) && accesses.length ? accesses.slice(0, 50).map((l) => `
        <div class="ws-row"><div><strong>${esc(l.action || l.resource || '')}</strong> <span class="muted">${esc(l.resource || '')}</span></div>
        <div class="muted">${esc(fmt(l.create_time))} · ${esc(l.user_name || l.user_id || '')}</div></div>`).join('') : '<div class="empty">暂无访问记录。</div>'}
    </div>`;
  const ab = root.querySelector('#wsArchiveBtn');
  if (ab) ab.addEventListener('click', async () => {
    try {
      const r = await api('GET', '/workspace/archive' + wsQ());
      openModal('学生数字档案汇总', `<pre class="ws-pre" style="max-height:60vh;overflow:auto">${esc(wsJsonText(r))}</pre>`);
    } catch (e) { toast(e.message, 'error'); }
  });
}

const WS_RENDER = {
  profile: wsRenderProfile, team: wsRenderTeam, apps: wsRenderApps, tasks: wsRenderTasks,
  materials: wsRenderMaterials, email: wsRenderEmail, comms: wsRenderComms,
  guardians: wsRenderGuardians, audit: wsRenderAudit,
};

/* ---------------- AI 文书（竞争力 / 策略 / 文书 / 真实性） ---------------- */
async function viewDocAi() {
  if (isGuardian()) return noAccess();
  const students = wsIsStaff() ? await getUpsellStudents().catch(() => []) : [];
  if (wsIsStaff() && !state.workspaceStudentId && students.length) state.workspaceStudentId = String(students[0].id);
  const tabs = [['analysis', '竞争力分析'], ['strategies', '文书策略'], ['documents', '文书草稿'], ['authenticity', '真实性核对']];
  if (!tabs.some(([k]) => k === state.docAiTab)) state.docAiTab = tabs[0][0];
  mainEl().innerHTML = `
    <div class="card">
      <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px">
        <div><h2 style="margin:0">✍️ AI 文书工作台</h2><div class="muted">AI 只做辅助：所有建议附依据与不确定性，须人工审核确认，学生确认后发布；禁止编造经历。</div></div>
        <button class="btn ghost sm" id="daRefresh">刷新</button>
      </div>
      ${wsStudentPicker()}
      <div class="ws-tabs" id="daTabs">${tabs.map(([k, label]) => `<button type="button" class="nav-tab ${state.docAiTab === k ? 'active' : ''}" data-tab="${k}">${esc(label)}</button>`).join('')}</div>
    </div>
    <div id="daBody"><div class="card"><div class="empty">加载中…</div></div></div>`;
  bind(document.getElementById('daTabs'), '[data-tab]', 'click', (el) => {
    state.docAiTab = el.dataset.tab;
    document.querySelectorAll('#daTabs .nav-tab').forEach((b) => b.classList.toggle('active', b.dataset.tab === state.docAiTab));
    wsRenderCurrentTab();
  });
  document.getElementById('daRefresh')?.addEventListener('click', () => viewDocAi());
  const sel = document.getElementById('wsStudentSelect');
  if (sel) sel.addEventListener('change', () => { state.workspaceStudentId = sel.value; wsRenderCurrentTab(); });
  const render = { analysis: daRenderAnalysis, strategies: daRenderStrategies, documents: daRenderDocuments, authenticity: daRenderAuthenticity }[state.docAiTab];
  await render();
}

async function daRenderAnalysis() {
  const root = document.getElementById('daBody');
  root.innerHTML = '<div class="card"><div class="empty">加载中…</div></div>';
  try {
    const d = await api('GET', '/doc-ai/competitiveness' + wsQ());
    const items = d.items || [];
    root.innerHTML = `
      <div class="card">
        <div class="sec-head"><h3>竞争力分析</h3>${wsIsStaff() ? '<button class="btn primary sm" id="daAnalysisAdd">生成分析</button>' : ''}</div>
        ${items.length ? items.map((a) => `
          <div class="ws-row">
            <div><strong>${esc(a.summary || '竞争力分析')}</strong>
              <span class="badge ${a.status === 'confirmed' ? 'badge-green' : 'badge-orange'}">${esc(a.status_label || a.status)}</span>
              <span class="badge">${a.is_fallback ? '规则兜底' : 'LLM'}</span>
            </div>
            <div class="muted">依据：${esc(wsArrText(a.basis))}</div>
            <div class="muted">不确定性：${esc(a.uncertainty || '')}</div>
            <pre class="ws-pre">${esc(wsJsonText(a.result || {}))}</pre>
            ${wsIsStaff() && a.status !== 'confirmed' ? `<div class="sec-actions"><button class="btn sm" data-confirm-analysis="${a.id}">确认</button></div>` : ''}
          </div>`).join('') : '<div class="empty">暂无分析记录。</div>'}
      </div>`;
    document.getElementById('daAnalysisAdd')?.addEventListener('click', () => {
      wsFormModal('生成竞争力分析', [
        { key: 'application_id', label: '关联申请项目ID（可选）', type: 'number' },
      ], async (data) => { await api('POST', '/doc-ai/competitiveness', wsStudentBody(data)); }, '开始分析');
    });
    bind(root, '[data-confirm-analysis]', 'click', async (el) => {
      try { await api('POST', '/doc-ai/competitiveness/' + el.dataset.confirmAnalysis + '/confirm'); toast('已确认', 'success'); daRenderAnalysis(); } catch (e) { toast(e.message, 'error'); }
    });
  } catch (e) { root.innerHTML = `<div class="card"><div class="alert-box warn">${esc(e.message)}</div></div>`; }
}

async function daRenderStrategies() {
  const root = document.getElementById('daBody');
  root.innerHTML = '<div class="card"><div class="empty">加载中…</div></div>';
  try {
    const d = await api('GET', '/doc-ai/strategies' + wsQ());
    const items = d.items || [];
    root.innerHTML = `
      <div class="card">
        <div class="sec-head"><h3>文书策略</h3>${wsIsStaff() ? '<button class="btn primary sm" id="daStrategyAdd">新建策略</button>' : ''}</div>
        ${items.length ? items.map((s) => `
          <div class="ws-row">
            <div><strong>${esc(s.core_theme || '文书策略')}</strong> <span class="badge">${esc(s.doc_type || '')}</span>
              <span class="badge ${s.status === 'confirmed' ? 'badge-green' : 'badge-orange'}">${esc(s.status_label || s.status)}</span></div>
            <div class="muted">目标能力：${esc(wsArrText(s.target_abilities))}</div>
            <div class="muted">素材依据：${esc(wsArrText(s.evidence))}</div>
            <div>${esc(s.content || '')}</div>
            ${wsIsStaff() && s.status !== 'confirmed' ? `<div class="sec-actions"><button class="btn sm" data-confirm-strategy="${s.id}">确认策略</button></div>` : ''}
          </div>`).join('') : '<div class="empty">暂无文书策略。</div>'}
      </div>`;
    document.getElementById('daStrategyAdd')?.addEventListener('click', () => {
      wsFormModal('新建文书策略', [
        { key: 'doc_type', label: '文书类型', type: 'select', options: WS_DOC_TYPES },
        { key: 'core_theme', label: '核心主题', required: true },
        { key: 'target_abilities', label: '目标能力（逗号分隔）' },
        { key: 'evidence', label: '素材依据（JSON 数组）', type: 'json', default: [] },
        { key: 'avoid_duplication', label: '避免重复/规避点', type: 'textarea' },
        { key: 'content', label: '策略正文', type: 'textarea', required: true },
      ], async (data) => {
        data.target_abilities = data.target_abilities ? data.target_abilities.split(',').map((x) => x.trim()).filter(Boolean) : [];
        await api('POST', '/doc-ai/strategies', wsStudentBody(data));
      }, '创建');
    });
    bind(root, '[data-confirm-strategy]', 'click', async (el) => {
      try { await api('POST', '/doc-ai/strategies/' + el.dataset.confirmStrategy + '/confirm'); toast('已确认', 'success'); daRenderStrategies(); } catch (e) { toast(e.message, 'error'); }
    });
  } catch (e) { root.innerHTML = `<div class="card"><div class="alert-box warn">${esc(e.message)}</div></div>`; }
}

async function daRenderDocuments() {
  const root = document.getElementById('daBody');
  root.innerHTML = '<div class="card"><div class="empty">加载中…</div></div>';
  try {
    const d = await api('GET', '/doc-ai/documents' + wsQ());
    const items = d.items || [];
    root.innerHTML = `
      <div class="card">
        <div class="sec-head"><h3>文书草稿与版本</h3>${wsIsStaff() ? '<button class="btn primary sm" id="daDocAdd">生成草稿</button>' : ''}</div>
        ${items.length ? items.map((x) => `
          <div class="ws-row">
            <div><strong>${esc(x.title || '')}</strong> <span class="badge">${esc(x.doc_type || '')}</span>
              <span class="badge">v${x.version_no || 1}</span>
              <span class="badge ${x.status === 'confirmed' || x.status === 'published' ? 'badge-green' : 'badge-orange'}">${esc(x.status || '')}</span>
              ${x.ai_generated ? '<span class="badge badge-blue">AI 草稿</span>' : ''}
            </div>
            <div class="muted">${esc(fmt(x.update_time))} ${x.change_note ? '· ' + esc(x.change_note) : ''}</div>
            <pre class="ws-pre" style="max-height:220px;overflow:auto">${esc(x.content || '')}</pre>
            <div class="sec-actions">
              ${wsIsStaff() ? `<button class="btn sm" data-da-publish="${x.id}">审核发布</button><button class="btn ghost sm" data-da-polish="${x.id}">AI 润色</button>` : ''}
              <button class="btn ghost sm" data-da-review="${x.id}">AI 审核意见</button>
            </div>
          </div>`).join('') : '<div class="empty">暂无文书草稿。</div>'}
      </div>`;
    document.getElementById('daDocAdd')?.addEventListener('click', () => {
      wsFormModal('生成文书草稿', [
        { key: 'doc_type', label: '文书类型', type: 'select', options: WS_DOC_TYPES },
        { key: 'title', label: '标题', required: true },
        { key: 'strategy_id', label: '关联策略ID（可选）', type: 'number' },
        { key: 'outline', label: '大纲', type: 'textarea' },
        { key: 'instructions', label: '补充要求', type: 'textarea' },
      ], async (data) => { await api('POST', '/doc-ai/documents/generate', wsStudentBody(data)); }, '生成草稿');
    });
    bind(root, '[data-da-publish]', 'click', (el) => {
      wsFormModal('审核发布文书', [
        { key: 'change_note', label: '审核/修改说明', type: 'textarea', required: true },
      ], async (data) => { await api('POST', '/doc-ai/documents/' + el.dataset.daPublish + '/publish', data); }, '发布');
    });
    bind(root, '[data-da-polish]', 'click', (el) => {
      wsFormModal('AI 润色', [
        { key: 'instructions', label: '润色要求', type: 'textarea', required: true },
      ], async (data) => { await api('POST', '/doc-ai/documents/' + el.dataset.daPolish + '/polish', data); }, '润色');
    });
    bind(root, '[data-da-review]', 'click', async (el) => {
      try {
        const r = await api('POST', '/doc-ai/documents/' + el.dataset.daReview + '/review');
        openModal('AI 审核意见', `<pre class="ws-pre">${esc(wsJsonText(r.review || r))}</pre><div class="muted">${esc(r.notice || '')}</div>`);
      } catch (e) { toast(e.message, 'error'); }
    });
  } catch (e) { root.innerHTML = `<div class="card"><div class="alert-box warn">${esc(e.message)}</div></div>`; }
}

async function daRenderAuthenticity() {
  const root = document.getElementById('daBody');
  root.innerHTML = '<div class="card"><div class="empty">加载中…</div></div>';
  try {
    const d = await api('GET', '/doc-ai/authenticity' + wsQ());
    const items = d.items || [];
    root.innerHTML = `
      <div class="card">
        <div class="sec-head"><h3>真实性声明与一致性核对</h3><button class="btn primary sm" id="daAuthAdd">提交真实性声明</button></div>
        ${items.length ? items.map((c) => `
          <div class="ws-row">
            <div><strong>${esc(c.target_type || '')} #${esc(c.target_id ?? '')}</strong>
              <span class="badge ${c.consistency_status === 'consistent' ? 'badge-green' : c.consistency_status === 'inconsistent' ? 'badge-red' : 'badge-orange'}">${esc(c.consistency_status_label || c.consistency_status || '')}</span>
              <span class="badge">${esc(c.status_label || c.status || '')}</span>
            </div>
            <div class="muted">${esc(c.declaration_text || '')}</div>
            ${c.issue_detail ? `<div class="alert-box warn">${esc(c.issue_detail)}</div>` : ''}
            <div class="sec-actions">
              ${wsIsStaff() ? `<button class="btn sm" data-auth-check="${c.id}">AI 一致性核对</button>` : ''}
              <button class="btn ghost sm" data-auth-resolve="${c.id}">处理完成</button>
            </div>
          </div>`).join('') : '<div class="empty">暂无真实性检查记录。</div>'}
      </div>`;
    document.getElementById('daAuthAdd')?.addEventListener('click', () => {
      wsFormModal('提交真实性声明', [
        { key: 'target_type', label: '对象类型（document/material 等）', required: true },
        { key: 'target_id', label: '对象ID', type: 'number', required: true },
        { key: 'declaration_text', label: '声明内容', type: 'textarea', value: '本人声明所提交的文书/材料内容真实、准确，无伪造、篡改或代考代写。' },
      ], async (data) => { await api('POST', '/doc-ai/authenticity/declare', wsStudentBody(data)); }, '提交');
    });
    bind(root, '[data-auth-check]', 'click', async (el) => {
      try { await api('POST', '/doc-ai/authenticity/' + el.dataset.authCheck + '/ai-check'); toast('核对完成', 'success'); daRenderAuthenticity(); } catch (e) { toast(e.message, 'error'); }
    });
    bind(root, '[data-auth-resolve]', 'click', (el) => {
      wsFormModal('处理真实性检查', [
        { key: 'note', label: '处理说明', type: 'textarea' },
      ], async (data) => { await api('POST', '/doc-ai/authenticity/' + el.dataset.authResolve + '/resolve', data); }, '提交');
    });
  } catch (e) { root.innerHTML = `<div class="card"><div class="alert-box warn">${esc(e.message)}</div></div>`; }
}

/* ---------------- 全链路进度（阶段 / 交付物 / 录取 / 行前 / 资源） ---------------- */
async function viewLifecycle() {
  if (isGuardian()) return noAccess();
  const students = wsIsStaff() ? await getUpsellStudents().catch(() => []) : [];
  if (wsIsStaff() && !state.workspaceStudentId && students.length) state.workspaceStudentId = String(students[0].id);
  const tabs = [['overview', '阶段总览'], ['deliverables', '交付物验收'], ['offers', '录取结果'], ['predeparture', '行前准备'], ['resources', '海外资源']];
  if (!tabs.some(([k]) => k === state.lifecycleTab)) state.lifecycleTab = tabs[0][0];
  mainEl().innerHTML = `
    <div class="card">
      <div><h2 style="margin:0">🛤️ 全链路生命周期</h2><div class="muted">规划 → 背景 → 申请 → 跟进 → 行前 → 海外，阶段交付物可验收，第三方费用与责任边界清晰。</div></div>
      ${wsStudentPicker()}
      <div class="ws-tabs" id="lcTabs">${tabs.map(([k, label]) => `<button type="button" class="nav-tab ${state.lifecycleTab === k ? 'active' : ''}" data-tab="${k}">${esc(label)}</button>`).join('')}</div>
    </div>
    <div id="lcBody"><div class="card"><div class="empty">加载中…</div></div></div>`;
  bind(document.getElementById('lcTabs'), '[data-tab]', 'click', (el) => {
    state.lifecycleTab = el.dataset.tab;
    document.querySelectorAll('#lcTabs .nav-tab').forEach((b) => b.classList.toggle('active', b.dataset.tab === state.lifecycleTab));
    lcRenderCurrentTab();
  });
  const sel = document.getElementById('wsStudentSelect');
  if (sel) sel.addEventListener('change', () => { state.workspaceStudentId = sel.value; lcRenderCurrentTab(); });
  await lcRenderCurrentTab();
}
async function lcRenderCurrentTab() {
  const root = document.getElementById('lcBody');
  if (!root) return;
  root.innerHTML = '<div class="card"><div class="empty">加载中…</div></div>';
  try {
    const need = wsNeedStudent();
    if (need) { root.innerHTML = need; return; }
    const fn = { overview: lcRenderOverview, deliverables: lcRenderDeliverables, offers: lcRenderOffers, predeparture: lcRenderPredeparture, resources: lcRenderResources }[state.lifecycleTab];
    await fn(root);
  } catch (e) { root.innerHTML = `<div class="card"><div class="alert-box warn">${esc(e.message)}</div></div>`; }
}
async function lcRenderOverview(root) {
  const d = await api('GET', '/lifecycle/overview' + wsQ());
  const lc = d.lifecycle || {};
  const stages = lc.stages || [];
  root.innerHTML = `
    <div class="card">
      <div class="sec-head"><h3>当前阶段</h3>${wsIsStaff() || isStudent() ? '<button class="btn primary sm" id="lcStageEdit">更新阶段</button>' : ''}</div>
      <div style="display:flex;flex-wrap:wrap;gap:8px;margin:8px 0">${stages.map((s) => `<span class="badge ${s.code === lc.current_stage ? 'badge-blue' : ''}">${esc(s.label)}</span>`).join('')}</div>
      <div class="muted">${esc(lc.notes || '')} · 更新时间：${esc(fmt(lc.update_time))}</div>
    </div>`;
  const btn = root.querySelector('#lcStageEdit');
  if (btn) btn.addEventListener('click', () => {
    wsFormModal('更新服务阶段', [
      { key: 'current_stage', label: '当前阶段', type: 'select', options: (stages.length ? stages.map((s) => [s.code, s.label]) : LC_STAGES), value: lc.current_stage },
      { key: 'notes', label: '备注', type: 'textarea', value: lc.notes || '' },
    ], async (data) => { await api('PUT', '/lifecycle/overview', wsStudentBody(data)); }, '保存');
  });
}
async function lcRenderDeliverables(root) {
  const d = await api('GET', '/lifecycle/deliverables' + wsQ());
  const items = d.items || [];
  root.innerHTML = `
    <div class="card">
      <div class="sec-head"><h3>阶段交付物与验收</h3>${wsIsStaff() ? '<button class="btn primary sm" id="lcDelAdd">新增交付物</button>' : ''}</div>
      ${items.length ? items.map((x) => `
        <div class="ws-row">
          <div><strong>${esc(x.title || '')}</strong> <span class="badge">${esc(x.stage_label || '')}</span>
            <span class="badge ${x.status === 'accepted' ? 'badge-green' : x.status === 'rejected' ? 'badge-red' : 'badge-orange'}">${esc(x.status_label || x.status)}</span>
          </div>
          <div class="muted">${esc(x.description || '')}${x.acceptance_criteria ? ' · 验收标准：' + esc(x.acceptance_criteria) : ''}</div>
          <div class="sec-actions">
            ${wsIsStaff() && x.status !== 'accepted' ? `<button class="btn sm" data-del-deliver="${x.id}">标记已交付</button>` : ''}
            ${isStudent() && x.status === 'delivered' ? `<button class="btn sm" data-del-accept="${x.id}">验收通过</button><button class="btn ghost sm" data-del-reject="${x.id}">退回</button>` : ''}
          </div>
        </div>`).join('') : '<div class="empty">暂无交付物。</div>'}
    </div>`;
  document.getElementById('lcDelAdd')?.addEventListener('click', () => {
    wsFormModal('新增阶段交付物', [
      { key: 'stage', label: '阶段', type: 'select', options: LC_STAGES },
      { key: 'title', label: '交付物名称', required: true },
      { key: 'description', label: '说明', type: 'textarea' },
      { key: 'acceptance_criteria', label: '验收标准', type: 'textarea' },
      { key: 'evidence_url', label: '证据链接', type: 'url' },
    ], async (data) => { await api('POST', '/lifecycle/deliverables', wsStudentBody(data)); }, '创建');
  });
  bind(root, '[data-del-deliver]', 'click', async (el) => {
    try { await api('POST', '/lifecycle/deliverables/' + el.dataset.delDeliver + '/deliver', {}); toast('已标记交付', 'success'); lcRenderCurrentTab(); } catch (e) { toast(e.message, 'error'); }
  });
  bind(root, '[data-del-accept]', 'click', async (el) => {
    try { await api('POST', '/lifecycle/deliverables/' + el.dataset.delAccept + '/accept'); toast('已验收', 'success'); lcRenderCurrentTab(); } catch (e) { toast(e.message, 'error'); }
  });
  bind(root, '[data-del-reject]', 'click', (el) => {
    wsFormModal('退回交付物', [{ key: 'reason', label: '退回原因', type: 'textarea', required: true }], async (data) => {
      await api('POST', '/lifecycle/deliverables/' + el.dataset.delReject + '/reject', { reason: data.reason, reject_reason: data.reason });
    }, '提交');
  });
}
async function lcRenderOffers(root) {
  const d = await api('GET', '/lifecycle/offers' + wsQ());
  const items = d.items || [];
  root.innerHTML = `
    <div class="card">
      <div class="sec-head"><h3>录取结果（Offer）</h3>${wsIsStaff() ? '<button class="btn primary sm" id="lcOfferAdd">登记录取</button>' : ''}</div>
      ${items.length ? items.map((o) => `
        <div class="ws-row">
          <div><strong>${esc(o.school || '')}</strong> ${esc(o.program || '')} <span class="badge">${esc(o.result_type_label || o.result_type || '')}</span>
            <span class="badge ${o.status === 'accepted' ? 'badge-green' : o.status === 'declined' ? 'badge-red' : 'badge-orange'}">${esc(o.status_label || o.status)}</span>
          </div>
          <div class="muted">${esc(o.country || '')}${o.scholarship ? ' · 奖学金：' + esc(o.scholarship) : ''}${o.acceptance_deadline ? ' · 接受截止：' + esc(fmt(o.acceptance_deadline)) : ''}</div>
          <div class="sec-actions">
            ${isStudent() && o.status === 'pending' ? `<button class="btn sm" data-offer-decide="${o.id}" data-offer-choice="accept">接受</button><button class="btn ghost sm" data-offer-decide="${o.id}" data-offer-choice="decline">拒绝</button>` : ''}
          </div>
        </div>`).join('') : '<div class="empty">暂无录取结果。</div>'}
    </div>`;
  document.getElementById('lcOfferAdd')?.addEventListener('click', () => {
    wsFormModal('登记录取结果', [
      { key: 'school', label: '学校', required: true },
      { key: 'program', label: '项目/专业' },
      { key: 'country', label: '国家' },
      { key: 'result_type', label: '结果类型', type: 'select', options: [['offer', '录取'], ['conditional_offer', '有条件录取'], ['waitlist', '候补'], ['interview', '面试'], ['rejected', '拒绝']] },
      { key: 'scholarship', label: '奖学金' },
      { key: 'acceptance_deadline', label: '接受截止日期', type: 'date' },
      { key: 'deposit_deadline', label: '押金截止日期', type: 'date' },
      { key: 'offer_url', label: 'Offer链接', type: 'url' },
      { key: 'notes', label: '备注', type: 'textarea' },
    ], async (data) => { await api('POST', '/lifecycle/offers', wsStudentBody(data)); }, '登记');
  });
  bind(root, '[data-offer-decide]', 'click', async (el) => {
    try { await api('POST', '/lifecycle/offers/' + el.dataset.offerDecide + '/decide', { decision: el.dataset.offerChoice }); toast('已提交决定', 'success'); lcRenderCurrentTab(); } catch (e) { toast(e.message, 'error'); }
  });
}
async function lcRenderPredeparture(root) {
  const d = await api('GET', '/lifecycle/predeparture' + wsQ());
  const items = d.items || [];
  root.innerHTML = `
    <div class="card">
      <div class="sec-head"><h3>行前准备</h3>${wsIsStaff() ? '<button class="btn primary sm" id="lcPreAdd">新增事项</button>' : ''}</div>
      ${items.length ? items.map((x) => `
        <div class="ws-row">
          <div><strong>${esc(x.title || '')}</strong> <span class="badge">${esc(x.category_label || x.category || '')}</span>
            <span class="badge ${x.status === 'done' ? 'badge-green' : 'badge-orange'}">${esc(x.status_label || x.status)}</span>
            ${x.is_third_party ? '<span class="badge badge-orange">第三方</span>' : ''}
          </div>
          <div class="muted">${esc(x.description || '')}${x.provider ? ' · 提供方：' + esc(x.provider) : ''}${x.estimated_cost ? ' · 预估费用：' + esc(x.estimated_cost) : ''}${x.responsibility_note ? ' · 责任边界：' + esc(x.responsibility_note) : ''}</div>
          ${wsIsStaff() ? `<div class="sec-actions"><button class="btn sm" data-pre-done="${x.id}">标记完成</button></div>` : ''}
        </div>`).join('') : '<div class="empty">暂无行前事项。</div>'}
    </div>`;
  document.getElementById('lcPreAdd')?.addEventListener('click', () => {
    wsFormModal('新增行前事项', [
      { key: 'category', label: '类别', type: 'select', options: [['visa', '签证'], ['health', '体检/健康'], ['housing', '住宿'], ['finance', '资金'], ['travel', '出入境'], ['other', '其他']] },
      { key: 'title', label: '事项', required: true },
      { key: 'description', label: '说明', type: 'textarea' },
      { key: 'due_at', label: '截止日期', type: 'date' },
      { key: 'provider', label: '提供方' },
      { key: 'estimated_cost', label: '预估费用', type: 'number' },
      { key: 'is_third_party', label: '第三方服务', type: 'checkbox', value: false },
      { key: 'responsibility_note', label: '责任边界说明', type: 'textarea' },
    ], async (data) => { data.is_third_party = data.is_third_party ? 1 : 0; await api('POST', '/lifecycle/predeparture', wsStudentBody(data)); }, '创建');
  });
  bind(root, '[data-pre-done]', 'click', async (el) => {
    try { await api('PUT', '/lifecycle/predeparture/' + el.dataset.preDone, { status: 'done' }); toast('已完成', 'success'); lcRenderCurrentTab(); } catch (e) { toast(e.message, 'error'); }
  });
}
async function lcRenderResources(root) {
  const d = await api('GET', '/lifecycle/resources');
  const items = d.items || [];
  root.innerHTML = `
    <div class="card">
      <div class="sec-head"><h3>海外阶段资源库</h3>${wsIsStaff() ? '<button class="btn primary sm" id="lcResAdd">新增资源</button>' : ''}</div>
      ${items.length ? items.map((r) => `
        <div class="ws-row">
          <div><strong>${esc(r.title || '')}</strong> <span class="badge">${esc(r.country || '')}</span>
            <span class="badge">${esc(r.category_label || r.category || '')}</span>
            ${r.is_third_party ? '<span class="badge badge-orange">第三方</span>' : ''}
          </div>
          <div class="muted">${esc(r.summary || r.content || '')}${r.provider ? ' · ' + esc(r.provider) : ''}${r.cost_note ? ' · ' + esc(r.cost_note) : ''}</div>
          ${r.url ? `<a class="link" href="${esc(r.url)}" target="_blank" rel="noopener">查看详情</a>` : ''}
        </div>`).join('') : '<div class="empty">暂无资源。</div>'}
    </div>`;
  document.getElementById('lcResAdd')?.addEventListener('click', () => {
    wsFormModal('新增海外资源', [
      { key: 'country', label: '国家', required: true },
      { key: 'category', label: '类别', type: 'select', options: [['academic', '学业'], ['career', '职业'], ['living', '生活'], ['health', '健康'], ['other', '其他']] },
      { key: 'title', label: '标题', required: true },
      { key: 'summary', label: '摘要', type: 'textarea' },
      { key: 'content', label: '内容', type: 'textarea' },
      { key: 'url', label: '链接', type: 'url' },
      { key: 'provider', label: '提供方' },
      { key: 'cost_note', label: '费用说明' },
      { key: 'is_third_party', label: '第三方资源', type: 'checkbox', value: false },
    ], async (data) => { data.is_third_party = data.is_third_party ? 1 : 0; await api('POST', '/lifecycle/resources', data); }, '创建');
  });
}

/* ---------------- 透明收费与服务标准化 ---------------- */
async function viewFees() {
  if (isGuardian()) return noAccess();
  const students = wsIsStaff() ? await getUpsellStudents().catch(() => []) : [];
  if (wsIsStaff() && !state.workspaceStudentId && students.length) state.workspaceStudentId = String(students[0].id);
  const tabs = [['overview', '我的账单'], ['services', '服务目录'], ['contracts', '合同条款'], ['charges', '费用明细'], ['satisfaction', '满意度'], ['quality', '质量指标']];
  if (!tabs.some(([k]) => k === state.feesTab)) state.feesTab = tabs[0][0];
  mainEl().innerHTML = `
    <div class="card">
      <div><h2 style="margin:0">💳 透明收费与服务标准化</h2><div class="muted">服务内容、交付数量、修改次数、第三方费用、额外收费规则、退费条款全部明示，学生逐项确认。</div></div>
      ${wsStudentPicker()}
      <div class="ws-tabs" id="feeTabs">${tabs.map(([k, label]) => `<button type="button" class="nav-tab ${state.feesTab === k ? 'active' : ''}" data-tab="${k}">${esc(label)}</button>`).join('')}</div>
    </div>
    <div id="feeBody"><div class="card"><div class="empty">加载中…</div></div></div>`;
  bind(document.getElementById('feeTabs'), '[data-tab]', 'click', (el) => {
    state.feesTab = el.dataset.tab;
    document.querySelectorAll('#feeTabs .nav-tab').forEach((b) => b.classList.toggle('active', b.dataset.tab === state.feesTab));
    feeRenderCurrentTab();
  });
  const sel = document.getElementById('wsStudentSelect');
  if (sel) sel.addEventListener('change', () => { state.workspaceStudentId = sel.value; feeRenderCurrentTab(); });
  await feeRenderCurrentTab();
}
async function feeRenderCurrentTab() {
  const body = document.getElementById('feeBody');
  if (!body) return;
  // 每次切换单独渲染，延迟返回的旧账单不能覆盖当前内容。
  const student = isStudent();
  const root = student ? document.createElement('div') : body;
  if (student) body.replaceChildren(root);
  root.innerHTML = '<div class="card"><div class="empty">加载中…</div></div>';
  try {
    const need = wsNeedStudent();
    if (need) { root.innerHTML = need; return; }
    const fn = { overview: feeRenderOverview, services: feeRenderServices, contracts: feeRenderContracts, charges: feeRenderCharges, satisfaction: feeRenderSatisfaction, quality: feeRenderQuality }[state.feesTab];
    await fn(root);
  } catch (e) {
    if (!root.isConnected) return;
    if (student && state.feesTab === 'overview') {
      const denied = e.status === 403;
      const message = denied ? '无法查看账单，请联系服务人员核对账号与学生档案。' : '账单加载失败，请稍后重试。';
      root.innerHTML = `<div class="card"><div class="alert-box warn" role="alert">${message}</div>
        ${denied ? '' : '<button type="button" class="btn primary sm">重新加载账单</button>'}</div>`;
      root.querySelector('button')?.addEventListener('click', feeRenderCurrentTab);
      return;
    }
    root.innerHTML = `<div class="card"><div class="alert-box warn">${esc(e.message)}</div></div>`;
  }
}
async function feeRenderOverview(root) {
  const d = await api('GET', '/fees/overview' + wsQ());
  if (!root.isConnected) return;
  if (isStudent()) {
    if (!d?.summary || !Array.isArray(d.contracts) || !Array.isArray(d.charges)) {
      throw new Error('账单数据不完整');
    }
    if (!d.contracts.length && !d.charges.length) {
      root.innerHTML = '<div class="card"><div class="empty" role="status">暂无账单。合同或费用产生后会在这里显示。</div></div>';
      return;
    }
  }
  const s = d.summary || {};
  root.innerHTML = `
    <div class="card">
      <div class="sec-head"><h3>费用总览</h3>${wsIsStaff() ? '<button class="btn primary sm" id="feeChargeAdd">新增费用项</button>' : ''}</div>
      <div class="ws-kv-grid">
        ${wsLine('合同数量', s.contract_count)}${wsLine('合同金额合计', s.contract_final_total)}
        ${wsLine('费用合计', s.charge_total)}${wsLine('第三方费用合计', s.third_party_total)}
        ${wsLine('待学生确认的额外收费', s.extra_pending_ack)}${wsLine('未付清合同', s.unpaid_contracts)}
        ${wsLine('平均满意度', s.avg_satisfaction)}
      </div>
    </div>`;
  document.getElementById('feeChargeAdd')?.addEventListener('click', () => openChargeModal());
}
async function feeRenderServices(root) {
  const d = await api('GET', '/fees/services');
  const items = d.items || [];
  root.innerHTML = `
    <div class="card">
      <div class="sec-head"><h3>服务目录（标准化）</h3>${wsIsStaff() ? '<button class="btn primary sm" id="feeSvcAdd">新增服务</button>' : ''}</div>
      ${items.length ? items.map((s) => `
        <div class="ws-row">
          <div><strong>${esc(s.name || '')}</strong> <span class="badge">${esc(s.service_code || '')}</span> <span class="badge">${esc(s.category || '')}</span> ${s.active ? '' : '<span class="badge badge-red">已停用</span>'}</div>
          <div class="muted">${esc(s.description || '')}</div>
          <div class="muted">交付物：${esc(wsArrText(s.deliverables))} · 数量上限：${esc(s.quantity_limit ?? '—')} · 修改次数：${esc(s.revision_limit ?? '—')} · 单价：${esc(s.unit_price)}</div>
          <div class="muted">第三方费用：${esc(s.third_party_fee_note || '无')} · 退费条款：${esc(s.refund_policy || '无')} · 验收标准：${esc(s.acceptance_criteria || '无')}</div>
        </div>`).join('') : '<div class="empty">暂无服务目录。</div>'}
    </div>`;
  document.getElementById('feeSvcAdd')?.addEventListener('click', () => {
    wsFormModal('新增服务目录项', [
      { key: 'service_code', label: '服务编码', required: true },
      { key: 'name', label: '服务名称', required: true },
      { key: 'category', label: '分类', type: 'select', options: [['planning', '规划'], ['application', '申请'], ['document', '文书'], ['visa', '签证'], ['predeparture', '行前'], ['other', '其他']] },
      { key: 'description', label: '服务内容', type: 'textarea' },
      { key: 'deliverables', label: '交付物（JSON 数组）', type: 'json', default: [] },
      { key: 'quantity_limit', label: '数量上限' },
      { key: 'revision_limit', label: '修改次数上限' },
      { key: 'unit_price', label: '单价', type: 'number', value: 0 },
      { key: 'third_party_fee_note', label: '第三方费用说明', type: 'textarea' },
      { key: 'refund_policy', label: '退费条款', type: 'textarea' },
      { key: 'acceptance_criteria', label: '验收标准', type: 'textarea' },
      { key: 'service_period', label: '服务周期' },
    ], async (data) => { await api('POST', '/fees/services', data); }, '创建');
  });
}
async function feeRenderContracts(root) {
  const d = await api('GET', '/fees/contracts' + wsQ());
  const items = d.items || [];
  root.innerHTML = `
    <div class="card">
      <div class="sec-head"><h3>合同条款与确认</h3>${wsIsStaff() ? '<button class="btn primary sm" id="feeContractAdd">新建合同</button>' : ''}</div>
      ${items.length ? items.map((c) => `
        <div class="ws-row">
          <div><strong>${esc(c.service_name || '')}</strong> <span class="badge">${esc(c.contract_no || '')}</span>
            <span class="badge ${c.student_confirmed ? 'badge-green' : 'badge-orange'}">${c.student_confirmed ? '学生已确认' : '待确认'}</span>
            <span class="badge">${esc(c.payment_status_label || c.payment_status || '')}</span>
          </div>
          <div class="muted">金额：${esc(c.total_amount)} / 优惠：${esc(c.discount_amount)} / 实付：${esc(c.final_amount)} · 服务期：${esc(fmt(c.start_date))} ~ ${esc(fmt(c.end_date))}</div>
          <div class="muted">包含：${esc(wsArrText(c.contains))} · 不包含：${esc(wsArrText(c.excludes))}</div>
          <div class="muted">额外收费规则：${esc(c.extra_charge_rules || '无')} · 第三方费用：${esc(c.third_party_fee_note || '无')} · 退费：${esc(c.refund_terms || '无')}</div>
          <div class="sec-actions">
            ${isStudent() && !c.student_confirmed ? `<button class="btn sm" data-contract-confirm="${c.id}">确认合同条款</button>` : ''}
          </div>
        </div>`).join('') : '<div class="empty">暂无合同。</div>'}
    </div>`;
  document.getElementById('feeContractAdd')?.addEventListener('click', () => {
    wsFormModal('新建服务合同', [
      { key: 'service_name', label: '服务名称', required: true },
      { key: 'contract_no', label: '合同编号（留空自动生成）' },
      { key: 'total_amount', label: '合同金额', type: 'number', value: 0 },
      { key: 'discount_amount', label: '优惠金额', type: 'number', value: 0 },
      { key: 'final_amount', label: '实付金额', type: 'number' },
      { key: 'start_date', label: '开始日期', type: 'date' },
      { key: 'end_date', label: '结束日期', type: 'date' },
      { key: 'payment_status', label: '支付状态', type: 'select', options: [['unpaid', '未支付'], ['partial', '部分支付'], ['paid', '已支付'], ['refunded', '已退款']] },
      { key: 'contains', label: '包含内容（JSON 数组）', type: 'json', default: [] },
      { key: 'excludes', label: '不包含内容（JSON 数组）', type: 'json', default: [] },
      { key: 'extra_charge_rules', label: '额外收费规则', type: 'textarea' },
      { key: 'third_party_fee_note', label: '第三方费用说明', type: 'textarea' },
      { key: 'refund_terms', label: '退费条款', type: 'textarea' },
      { key: 'acceptance_criteria', label: '验收标准', type: 'textarea' },
    ], async (data) => { await api('POST', '/fees/contracts', wsStudentBody(data)); }, '创建');
  });
  bind(root, '[data-contract-confirm]', 'click', async (el) => {
    try { await api('POST', '/fees/contracts/' + el.dataset.contractConfirm + '/confirm'); toast('已确认', 'success'); feeRenderCurrentTab(); } catch (e) { toast(e.message, 'error'); }
  });
}
function openChargeModal() {
  wsFormModal('新增费用项', [
    { key: 'item_name', label: '费用名称', required: true },
    { key: 'charge_type', label: '类型', type: 'select', options: [['service', '服务费'], ['extra', '额外费用'], ['third_party', '第三方费用'], ['refund', '退款']] },
    { key: 'amount', label: '金额', type: 'number', required: true },
    { key: 'trigger_condition', label: '触发条件', type: 'textarea' },
    { key: 'evidence_url', label: '凭证链接', type: 'url' },
    { key: 'note', label: '备注', type: 'textarea' },
  ], async (data) => { await api('POST', '/fees/charges', wsStudentBody(data)); }, '创建');
}
async function feeRenderCharges(root) {
  const d = await api('GET', '/fees/charges' + wsQ());
  const items = d.items || [];
  root.innerHTML = `
    <div class="card">
      <div class="sec-head"><h3>费用明细</h3>${wsIsStaff() ? '<button class="btn primary sm" id="feeChargeAdd2">新增费用项</button>' : ''}</div>
      ${items.length ? items.map((c) => `
        <div class="ws-row">
          <div><strong>${esc(c.item_name || '')}</strong> <span class="badge">${esc(c.charge_type_label || c.charge_type || '')}</span>
            <span class="badge ${c.student_ack ? 'badge-green' : 'badge-orange'}">${c.student_ack ? '学生已确认' : '待确认'}</span>
            <span class="muted">￥${esc(c.amount)}</span>
          </div>
          <div class="muted">${esc(c.trigger_condition || '')}${c.note ? ' · ' + esc(c.note) : ''}</div>
          ${isStudent() && !c.student_ack && c.status !== 'cancelled' ? `<div class="sec-actions"><button class="btn sm" data-charge-ack="${c.id}">确认知情</button></div>` : ''}
        </div>`).join('') : '<div class="empty">暂无费用明细。</div>'}
    </div>`;
  document.getElementById('feeChargeAdd2')?.addEventListener('click', () => openChargeModal());
  bind(root, '[data-charge-ack]', 'click', async (el) => {
    try { await api('POST', '/fees/charges/' + el.dataset.chargeAck + '/ack'); toast('已确认知情', 'success'); feeRenderCurrentTab(); } catch (e) { toast(e.message, 'error'); }
  });
}
async function feeRenderSatisfaction(root) {
  const d = await api('GET', '/fees/satisfaction' + wsQ());
  const items = d.items || [];
  root.innerHTML = `
    <div class="card">
      <div class="sec-head"><h3>服务满意度</h3><button class="btn primary sm" id="feeSatAdd">提交满意度</button></div>
      ${items.length ? items.map((s) => `
        <div class="ws-row">
          <div><strong>${esc(s.score)} 分</strong> <span class="badge">${esc(s.survey_type_label || s.survey_type || '')}</span> <span class="muted">${esc(fmt(s.create_time))}</span></div>
          <div class="muted">${esc(s.comment || '')}</div>
        </div>`).join('') : '<div class="empty">暂无满意度评价。</div>'}
    </div>`;
  document.getElementById('feeSatAdd')?.addEventListener('click', () => {
    wsFormModal('提交服务满意度', [
      { key: 'score', label: '评分（1-5）', type: 'number', value: 5, required: true },
      { key: 'survey_type', label: '评价类型', type: 'select', options: [['service', '服务'], ['stage', '阶段'], ['overall', '整体'], ['complaint', '投诉/建议']] },
      { key: 'comment', label: '评价内容', type: 'textarea' },
    ], async (data) => { await api('POST', '/fees/satisfaction', wsStudentBody(data)); }, '提交');
  });
}
async function feeRenderQuality(root) {
  const d = await api('GET', '/fees/quality-metrics' + wsQ());
  const k = d.kpis || {};
  root.innerHTML = `
    <div class="card">
      <h3>服务质量指标${d.scope ? '（' + esc(d.scope) + '）' : ''}</h3>
      <div class="ws-kv-grid">
        ${wsLine('任务按时完成率', k.task_on_time_rate)}${wsLine('材料疑点率', k.material_issue_rate)}
        ${wsLine('进度更新及时率', k.progress_update_timeliness)}${wsLine('平均满意度', k.avg_satisfaction)}
        ${wsLine('交付物验收完成率', k.delivery_completeness)}${wsLine('真实性疑点率', k.compliance_issue_rate)}
        ${wsLine('投诉响应时长（分钟）', k.complaint_response_minutes)}
      </div>
    </div>`;
}

/* ---------------- 注册到主框架 ---------------- */
Object.assign(VIEWS, { workspace: viewWorkspace, docai: viewDocAi, lifecycle: viewLifecycle, fees: viewFees });
Object.assign(TAB_ICONS, { workspace: '📋', docai: '✍️', lifecycle: '🛤️', fees: '💳' });

window.tabsForUser = function tabsForUser() {
  if (isGuardian()) return [['guardian', '进度与文书']];
  const ext = [['workspace', '申请中心'], ['docai', 'AI文书'], ['lifecycle', '全链路'], ['fees', '透明收费']];
  if (isStudent()) {
    return [
      ['chat', '学生智能助手'], ['psych', '心理关怀'], ['academic', '学业考务'],
      ['progress', '进度追踪'], ...ext, ['life', '生活支持'], ['forum', '留学圈'], ['upsell', '增值转化'],
    ];
  }
  if (isTeacher()) {
    return [
      ['psych', '心理关怀'], ['risk', '高危预警'], ['academic', '学业考务'], ['progress', '进度追踪'],
      ...ext, ['life', '生活支持'], ['upsell', '增值转化'], ['ops', '后台管理'],
    ];
  }
  return [['workspace', '申请中心'], ...ext, ['progress', '进度追踪'], ['upsell', '增值转化'], ['life', '生活支持']];
};
