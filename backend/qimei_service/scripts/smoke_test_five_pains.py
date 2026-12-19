import json, urllib.request, urllib.error

BASE = 'http://127.0.0.1:8006/api/qimei'

def call(method, path, body=None, token=None):
    data = json.dumps(body or {}).encode('utf-8') if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method)
    req.add_header('Content-Type', 'application/json')
    if token:
        req.add_header('Authorization', 'Bearer ' + token)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read().decode('utf-8'))
    except urllib.error.HTTPError as e:
        try:
            return json.loads(e.read().decode('utf-8'))
        except Exception:
            return {'code': -1, 'msg': 'HTTP %s' % e.code}

def login(username):
    r = call('POST', '/auth/dev-login', {'username': username})
    return (r.get('data') or {}).get('token'), r

def ok(r, label, expect=0):
    good = r.get('code') in expect if isinstance(expect, (tuple, list)) else r.get('code') == expect
    print(('PASS' if good else 'FAIL'), label, '|', (r.get('msg') or '')[:60], '' if good else json.dumps(r, ensure_ascii=False)[:300])
    return good

results = []
t_teacher, r = login('teacher_lin'); ok(r, 'login teacher')
t_student, r = login('stu_zhangmingyu'); ok(r, 'login student')
t_parent, r = login('parent_test'); ok(r, 'login parent_test')
sid = 1

def D(r):
    return r.get('data') or {}

# 1. profile
results.append(ok(call('GET', '/workspace/profile?student_id=%d' % sid, token=t_teacher), 'GET profile (teacher)'))
results.append(ok(call('PUT', '/workspace/profile', {'student_id': sid, 'gpa': '3.8', 'target_country': '德国', 'target_major': '计算机', 'strengths': '编程竞赛', 'weaknesses': '科研经历少', 'language_scores': {'IELTS': '7.0'}, 'experiences': [{'name': 'ACM', 'role': '队长'}]}, token=t_teacher), 'PUT profile'))
results.append(ok(call('GET', '/workspace/profile', token=t_student), 'GET profile (student self)'))
results.append(ok(call('POST', '/workspace/profile/confirm', token=t_student), 'POST profile confirm (student)'))
results.append(ok(call('GET', '/workspace/ai-summary?student_id=%d' % sid, token=t_teacher), 'GET ai-summary'))

# 2. team
r = call('GET', '/auth/staff', token=t_teacher)
staff = D(r).get('items') or []
results.append(ok(r, 'GET auth/staff'))
teacher_id = None
for u in staff:
    if u.get('username') == 'teacher_lin':
        teacher_id = u.get('id')
if teacher_id:
    results.append(ok(call('POST', '/workspace/team', {'student_id': sid, 'user_id': teacher_id, 'team_role': 'teacher', 'is_primary': False}, token=t_teacher), 'POST team (or already exists)', expect=(0, 4001)))
results.append(ok(call('GET', '/workspace/team?student_id=%d' % sid, token=t_teacher), 'GET team'))

# 3. applications
r = call('POST', '/workspace/applications', {'student_id': sid, 'target_school': '慕尼黑工业大学', 'target_major': '计算机科学', 'country': '德国', 'degree': '硕士', 'intake': '2026秋季', 'stage': 'document_prep', 'deadline': '2027-01-15', 'sla_days': 7, 'portal_url': 'https://example.edu/portal'}, token=t_teacher)
results.append(ok(r, 'POST application'))
app_id = (D(r)).get('id') or (D(r).get('application') or {}).get('id')
print('app_id=', app_id)
results.append(ok(call('GET', '/workspace/applications?student_id=%d' % sid, token=t_student), 'GET applications (student)'))
if app_id:
    results.append(ok(call('PUT', '/workspace/applications/%s' % app_id, {'stage': 'submitted', 'progress_detail': '已提交网申', 'next_action': '等待审核'}, token=t_teacher), 'PUT application stage'))
    results.append(ok(call('GET', '/workspace/applications/%s' % app_id, token=t_student), 'GET application detail'))

# 4. tasks
r = call('POST', '/workspace/tasks', {'student_id': sid, 'title': '完成PS初稿', 'task_type': 'document', 'description': '提交个人陈述初稿', 'owner_id': teacher_id, 'due_at': '2026-12-30T18:00:00', 'priority': 'high', 'student_visible': 1}, token=t_teacher)
results.append(ok(r, 'POST task'))
task_id = (D(r)).get('id')
results.append(ok(call('GET', '/workspace/tasks?student_id=%d' % sid, token=t_student), 'GET tasks (student)'))
if task_id:
    results.append(ok(call('PUT', '/workspace/tasks/%s' % task_id, {'status': 'in_progress'}, token=t_teacher), 'PUT task'))

# 5. materials
r = call('POST', '/workspace/materials', {'student_id': sid, 'title': '成绩单', 'material_type': 'transcript', 'file_url': 'https://example.com/transcript.pdf', 'content': '本科成绩单'}, token=t_student)
results.append(ok(r, 'POST material (student)'))
mat_id = D(r)['material']['id']
if mat_id:
    results.append(ok(call('POST', '/workspace/materials/%s/verify' % mat_id, {'verify_status': 'verified', 'verify_note': '与原件一致', 'submit_status': 'submitted'}, token=t_teacher), 'POST material verify'))
results.append(ok(call('GET', '/workspace/materials?student_id=%d' % sid, token=t_teacher), 'GET materials'))

# 6. email
r = call('POST', '/workspace/email-auths', {'student_id': sid, 'application_id': app_id, 'email_address': 'stu1@example.com', 'authorization_scope': '申请往来邮件'}, token=t_student)
results.append(ok(r, 'POST email-auth (student)'))
auth_id = D(r)['email_auth']['id']
if auth_id:
    results.append(ok(call('PUT', '/workspace/email-auths/%s' % auth_id, {'authorization_status': 'authorized', 'revision': D(r)['email_auth']['revision']}, token=t_student), 'PUT email-auth authorized'))
r = call('POST', '/workspace/email-digests', {'student_id': sid, 'application_id': app_id, 'due_at': '2027-01-02 16:00:00', 'related_email_id': auth_id, 'subject': '补交材料通知', 'sender': 'admissions@example.edu', 'category': 'material', 'summary': '需在3日内补交课程描述', 'action_required': 1}, token=t_teacher)
results.append(ok(r, 'POST email-digest'))
digest_id = D(r)['digest']['id']
if digest_id:
    results.append(ok(call('POST', '/workspace/email-digests/%s/ack' % digest_id, token=t_student), 'POST digest ack (student)'))
results.append(ok(call('GET', '/workspace/email-auths?student_id=%d' % sid, token=t_teacher), 'GET email-auths'))
results.append(ok(call('GET', '/workspace/email-digests?student_id=%d' % sid, token=t_teacher), 'GET email-digests'))

# 7. communications
r = call('POST', '/workspace/communications', {'student_id': sid, 'title': '选校沟通', 'channel': 'wechat', 'content': '确定德国三所目标院校，下周完成PS初稿', 'participants': '张明宇,林老师', 'occurred_at': '2026-12-18T10:00:00'}, token=t_teacher)
results.append(ok(r, 'POST communication'))
comm_id = (D(r)).get('id')
if comm_id:
    results.append(ok(call('POST', '/workspace/communications/%s/summary' % comm_id, {}, token=t_teacher), 'POST comm summary'))
    results.append(ok(call('POST', '/workspace/communications/%s/confirm-summary' % comm_id, {'confirmed': True}, token=t_teacher), 'POST comm confirm-summary'))
    results.append(ok(call('POST', '/workspace/communications/%s/extract-todos' % comm_id, {}, token=t_teacher), 'POST comm extract-todos'))
results.append(ok(call('GET', '/workspace/communications?student_id=%d' % sid, token=t_student), 'GET communications'))

# 8. workspace logs / archive / access
results.append(ok(call('GET', '/workspace/logs?student_id=%d&limit=20' % sid, token=t_teacher), 'GET logs'))
results.append(ok(call('GET', '/workspace/access-logs?limit=20', token=t_teacher), 'GET access-logs'))
results.append(ok(call('GET', '/workspace/archive?student_id=%d' % sid, token=t_teacher), 'GET archive'))

# 9. doc-ai
r = call('POST', '/doc-ai/competitiveness', {'student_id': sid}, token=t_teacher)
results.append(ok(r, 'POST competitiveness'))
ana_id = (D(r)).get('id') or (D(r).get('analysis') or {}).get('id')
if ana_id:
    results.append(ok(call('POST', '/doc-ai/competitiveness/%s/confirm' % ana_id, token=t_teacher), 'POST competitiveness confirm'))
results.append(ok(call('GET', '/doc-ai/competitiveness?student_id=%d' % sid, token=t_student), 'GET competitiveness (student)'))
r = call('POST', '/doc-ai/strategies', {'student_id': sid, 'doc_type': 'personal_statement', 'core_theme': '用技术解决真实问题', 'target_abilities': ['研究能力', '领导力'], 'evidence': [{'name': 'ACM', 'detail': '区域赛银牌'}], 'content': '围绕竞赛经历展开'}, token=t_teacher)
results.append(ok(r, 'POST strategy'))
strat_id = (D(r)).get('id') or (D(r).get('strategy') or {}).get('id')
if strat_id:
    results.append(ok(call('POST', '/doc-ai/strategies/%s/confirm' % strat_id, token=t_teacher), 'POST strategy confirm'))
r = call('POST', '/doc-ai/documents/generate', {'student_id': sid, 'doc_type': 'personal_statement', 'title': 'PS初稿', 'strategy_id': strat_id, 'outline': '动机-经历-规划', 'instructions': '突出竞赛经历'}, token=t_teacher)
results.append(ok(r, 'POST doc generate'))
doc_id = (D(r)).get('id') or (D(r).get('document') or {}).get('id')
if doc_id:
    results.append(ok(call('POST', '/doc-ai/documents/%s/polish' % doc_id, {'instructions': '更简洁'}, token=t_teacher), 'POST doc polish'))
    results.append(ok(call('POST', '/doc-ai/documents/%s/review' % doc_id, {}, token=t_teacher), 'POST doc review'))
    results.append(ok(call('POST', '/doc-ai/documents/%s/publish' % doc_id, {'change_note': '人工审核发布'}, token=t_teacher), 'POST doc publish'))
results.append(ok(call('GET', '/doc-ai/documents?student_id=%d' % sid, token=t_student), 'GET doc documents'))
r = call('POST', '/doc-ai/authenticity/declare', {'student_id': sid, 'target_type': 'document', 'target_id': doc_id or 1, 'declaration_text': '本人声明内容真实'}, token=t_student)
results.append(ok(r, 'POST authenticity declare'))
auth2_id = (D(r)).get('id') or (D(r).get('record') or {}).get('id')
if auth2_id:
    results.append(ok(call('POST', '/doc-ai/authenticity/%s/ai-check' % auth2_id, {}, token=t_teacher), 'POST authenticity ai-check'))
    results.append(ok(call('POST', '/doc-ai/authenticity/%s/resolve' % auth2_id, {'note': '已人工核实'}, token=t_teacher), 'POST authenticity resolve'))
results.append(ok(call('GET', '/doc-ai/authenticity?student_id=%d' % sid, token=t_teacher), 'GET authenticity'))

# 10. lifecycle
results.append(ok(call('GET', '/lifecycle/overview?student_id=%d' % sid, token=t_student), 'GET lifecycle overview'))
results.append(ok(call('PUT', '/lifecycle/overview', {'student_id': sid, 'current_stage': 'application_prep', 'notes': '进入申请准备阶段'}, token=t_teacher), 'PUT lifecycle overview'))
r = call('POST', '/lifecycle/deliverables', {'student_id': sid, 'stage': 'application_prep', 'title': '选校方案', 'description': '3-5所梯度选校清单', 'acceptance_criteria': '含保底/匹配/冲刺'}, token=t_teacher)
results.append(ok(r, 'POST deliverable'))
del_id = D(r)['deliverable']['id']
if del_id:
    results.append(ok(call('POST', '/lifecycle/deliverables/%s/deliver' % del_id, {}, token=t_teacher), 'POST deliverable deliver'))
    results.append(ok(call('POST', '/lifecycle/deliverables/%s/accept' % del_id, token=t_student), 'POST deliverable accept (student)'))
r = call('POST', '/lifecycle/offers', {'student_id': sid, 'school': '慕尼黑工业大学', 'program': '计算机科学', 'country': '德国', 'result_type': 'offer', 'scholarship': '免学费', 'acceptance_deadline': '2027-05-01'}, token=t_teacher)
results.append(ok(r, 'POST offer'))
offer_id = D(r)['offer']['id']
if offer_id:
    results.append(ok(call('POST', '/lifecycle/offers/%s/decide' % offer_id, {'decision': 'accept', 'revision': D(r)['offer']['revision']}, token=t_student), 'POST offer decide (student)'))
r = call('POST', '/lifecycle/predeparture', {'student_id': sid, 'category': 'visa', 'title': '递签预约', 'description': '预约使馆递签', 'due_at': '2027-07-01', 'provider': '第三方签证中心', 'estimated_cost': 800, 'is_third_party': 1, 'responsibility_note': '机构协助材料，签证中心收费'}, token=t_teacher)
results.append(ok(r, 'POST predeparture'))
pre_id = (D(r)).get('id')
if pre_id:
    results.append(ok(call('PUT', '/lifecycle/predeparture/%s' % pre_id, {'status': 'in_progress'}, token=t_teacher), 'PUT predeparture'))
r = call('POST', '/lifecycle/resources', {'country': '德国', 'category': 'living', 'title': '德国生活指南', 'summary': '住宿/注册/银行', 'content': '到达后先办落户登记', 'url': 'https://example.de/guide', 'is_third_party': 0}, token=t_teacher)
results.append(ok(r, 'POST resource'))
res_id = (D(r)).get('id')
results.append(ok(call('GET', '/lifecycle/resources', token=t_student), 'GET resources'))
if res_id:
    results.append(ok(call('DELETE', '/lifecycle/resources/%s' % res_id, token=t_teacher), 'DELETE resource'))

# 11. fees
r = call('POST', '/fees/services', {'service_code': 'PS-001', 'name': '文书服务', 'category': 'document', 'description': 'PS 2轮修改', 'deliverables': ['PS'], 'quantity_limit': 1, 'revision_limit': 2, 'unit_price': 3000, 'third_party_fee_note': '不含签证费', 'refund_policy': '按阶段退费', 'acceptance_criteria': '学生确认'}, token=t_teacher)
results.append(ok(r, 'POST service catalog (or exists)', expect=(0, 4001)))
results.append(ok(call('GET', '/fees/services', token=t_student), 'GET services'))
r = call('POST', '/fees/contracts', {'student_id': sid, 'status': 'pending_student', 'service_name': '全程申请服务', 'total_amount': 30000, 'discount_amount': 2000, 'final_amount': 28000, 'start_date': '2026-12-01', 'end_date': '2027-09-01', 'contains': ['选校', '文书', '申请'], 'excludes': ['签证费'], 'extra_charge_rules': '加申一校1000元', 'third_party_fee_note': '签证/认证费自理', 'refund_terms': '按合同阶段退费'}, token=t_teacher)
results.append(ok(r, 'POST contract'))
contract_id = D(r)['contract']['id']
if contract_id:
    results.append(ok(call('POST', '/fees/contracts/%s/confirm' % contract_id, {"action":"agree", "revision":D(r)["contract"]["revision"]}, token=t_student), 'POST contract confirm (student)'))
r = call('POST', '/fees/charges', {'student_id': sid, 'item_name': '加申学校费', 'charge_type': 'extra', 'amount': 1000, 'trigger_condition': '超出合同3所后每所1000元', 'note': '加申1所'}, token=t_teacher)
results.append(ok(r, 'POST charge'))
charge_id = D(r)['charge']['id']
if charge_id:
    results.append(ok(call('POST', '/fees/charges/%s/ack' % charge_id, token=t_student), 'POST charge ack (student)'))
r = call('POST', '/fees/satisfaction', {'student_id': sid, 'score': 5, 'survey_type': 'service', 'comment': '服务及时'}, token=t_student)
results.append(ok(r, 'POST satisfaction'))
results.append(ok(call('GET', '/fees/charges?student_id=%d' % sid, token=t_student), 'GET charges'))
results.append(ok(call('GET', '/fees/contracts?student_id=%d' % sid, token=t_teacher), 'GET contracts'))
results.append(ok(call('GET', '/fees/satisfaction?student_id=%d' % sid, token=t_teacher), 'GET satisfaction'))
results.append(ok(call('GET', '/fees/overview?student_id=%d' % sid, token=t_teacher), 'GET fees overview'))
results.append(ok(call('GET', '/fees/quality-metrics?student_id=%d' % sid, token=t_teacher), 'GET quality metrics'))

# 12. guardian
r = call('GET', '/guardian/children', token=t_parent)
results.append(ok(r, 'GET guardian children'))
r = call('GET', '/guardian/children/1/overview', token=t_parent)
d = D(r)
print('guardian overview keys:', list(d.keys()))
results.append(ok(r, 'GET guardian overview'))
results.append(ok(call('GET', '/workspace/profile?student_id=%d' % sid, token=t_parent), 'GET workspace profile (guardian blocked 4001)', expect=4001))
results.append(ok(call('GET', '/guardian/children/1/overview', token=t_teacher), 'GET guardian overview as teacher'))

# 13. frontend assets
for path in ['/qimei/', '/qimei/app.js', '/qimei/workspace.js', '/qimei/styles.css']:
    try:
        with urllib.request.urlopen('http://127.0.0.1:8006' + path, timeout=10) as resp:
            body = resp.read().decode('utf-8', 'replace')
            print('PASS asset', path, resp.status, len(body))
    except Exception as e:
        print('FAIL asset', path, e)

print('\nTOTAL', len(results), 'PASS', sum(1 for x in results if x), 'FAIL', sum(1 for x in results if not x))


