import { api } from './api.js'
import { action, button, display, documentActions, el, errorNote, heading, hub, line, link, scopes, scopeAction, selector } from './hub-ui.js'

const text = (key, label) => [key,label,'text',true]
const memo = (key, label) => [key,label,'memo',true]
const single = data => [data]
const zones = {'Asia/Shanghai':'北京','Asia/Singapore':'新加坡','Europe/Berlin':'柏林','Europe/London':'伦敦',
  'Asia/Tokyo':'东京','America/New_York':'纽约'}
const zone = ['timezone','时区',zones]
const materials = [text('title','材料名称'),['material_type','类型',{transcript:'成绩单',language_score:'语言成绩',
  recommendation:'推荐信',cv:'简历',ps:'个人陈述',certificate:'证书',other:'其他'}],['file_url','材料链接','url'],memo('content','材料说明')]
const declaration = row => row.declaration_target && action('声明内容真实准确','doc-ai/authenticity/declare',
  [memo('declaration_text','请说明材料或文书的真实性及依据')], 'POST', row.declaration_target)
function docs(row) {
  return [...(row.status === 'pending_student' && row.is_current !== false ? documentActions(row) : []), declaration(row)]
}
const deliver = row => row.status !== 'delivered' ? [] : [
  action('确认验收','lifecycle/deliverables/' + row.id + '/accept'),
  action('退回交付物','lifecycle/deliverables/' + row.id + '/reject',[memo('reject_reason','退回原因')],'POST',{revision:row.revision})]
function bill(row, contract) {
  if (contract ? row.status !== 'pending_student' : row.status !== 'notified' || !row.notified_before_charge) return []
  const path = contract ? 'fees/contracts/' + row.id + '/confirm' : 'fees/charges/' + row.id + '/ack'
  return [action(contract ? '同意合同' : '确认知悉费用',path,[],'POST',{revision:row.revision,action:contract?'agree':'ack'}),
    action('提出异议',path,[],'POST',{revision:row.revision,action:'dispute'})]
}
function taskOps(row) {
  if (!['todo','in_progress'].includes(row.status)) return []
  return [row.task_type === 'material' && action('提交对应材料','workspace/materials',materials,'POST',
    {task_id:row.id,application_id:row.application_id}), action('完成任务','workspace/tasks/' + row.id + '/complete',[['result','办理结果','memo']])]
}
function deadline(row) {
  const base = 'academic/deadlines/' + row.id
  return [action('提醒设置',base + '/settings',[
    ['enabled','开启提醒','checkbox',false,row.reminder_enabled],['remind_days','提前天数，用英文逗号分隔','days',false,row.reminder_days]
  ],'PUT'), row.student_id && action(row.status === 'done' ? '恢复待办' : '标记完成',base + '/status',[],'PUT',
    {status:row.status === 'done' ? 'pending' : 'done'})]
}
function client({token,signal}) {
  return (path,options) => api(path.startsWith('/') ? path : '/api/qimei/' + path,
    {...options, token, signal:AbortSignal.any([signal, AbortSignal.timeout(30000)])})
}

function overview(root, ctx, inspect, section) {
  const {request,publicMessage} = ctx
  const track = el('section','','hub-track')
  const queue = el('section','','hub-queue')
  root.prepend(track,queue)
  async function progress() {
    track.replaceChildren(el('p','正在读取进度…'))
    try {
      const {lifecycle:life} = await request('lifecycle/overview')
      const list = el('ol')
      const current = life.stages.findIndex(s => s.code === life.current_stage)
      life.stages.forEach(({label}, i) => {
        const item = el('li',label)
        if (i === current) item.setAttribute('aria-current','step')
        if (i < current) item.className = 'hub-past'
        list.append(item)
      })
      track.replaceChildren(el('h3',life.current_stage_label),list,el('p',life.stage_explanation))
    } catch (err) {
      track.replaceChildren()
      errorNote(track,err,progress)
    }
  }
  progress()
  const sources = [
    ['文书','progress/documents',r => r.status === 'pending_student' && r.is_current !== false,docs],
    ['交付物','lifecycle/deliverables',r => r.status === 'delivered',deliver],
    ['合同','fees/contracts',r => r.status === 'pending_student' && !r.decision,r => bill(r,true)],
    ['费用','fees/charges',r => r.status === 'notified' && !r.decision,r => bill(r,false)],
    ['截止日','academic/deadlines',r => ['pending','reminded'].includes(r.status) && Number.isFinite(r.days_left) && r.days_left <= 14,deadline],
    ['任务','workspace/tasks?mine=true',r => taskOps(r).length,taskOps],
    ['待办','/api/junqin/todos',r => publicMessage(r) && ['pending','in_progress'].includes(r.status),() => []]
  ]
  async function pending() {
    queue.replaceChildren(el('h3','待我处理'),el('p','正在整理事项…'))
    const items = [], failed = []
    await Promise.all(sources.map(async ([title,path,include,actions],rank) => {
      try {
        const data = await request(path)
        for (const row of (data.items ?? data).filter(include)) {
          const due = row.deadline || row.due_at || row.due_time || ''
          const priority = {urgent:0,high:1,normal:2,low:3}[row.priority] ?? 2
          items.push({row,title,due,actions,rank,priority})
        }
      } catch { failed.push(title) }
    }))
    if (!queue.isConnected) return
    items.sort((a,b) => a.rank-b.rank || a.priority-b.priority || (a.due || '9999').localeCompare(b.due || '9999'))
    const bar = el('div','','hub-head')
    bar.append(el('h3','待我处理'),el('span',items.length > 5 ? '优先显示 5 / ' + items.length + ' 项' : items.length + ' 项'))
    queue.replaceChildren(bar)
    for (const {row,title,due,actions} of items.slice(0,5)) {
      queue.append(line(heading(row,title), title + (due ? ' · ' + due.slice(0,10) : ''), b => inspect(b,title,row,actions(row))))
    }
    if (failed.length) errorNote(queue,{reason:failed.join('、') + '暂时无法读取。'},pending)
    else if (!items.length) queue.append(el('p','目前没有需要处理的事项。'))
  }
  pending()
  section('站内通知','/api/junqin/notifications',{rows:data => data.filter(publicMessage)})
  section('全部待办','/api/junqin/todos',{rows:data => data.filter(publicMessage)})
}

function applications(section,ctx) {
  section('个人档案','workspace/profile',{rows:d => [{title:'我的申请档案',...d.detail}],note:d => d.detail?.id ? d.notice : '请先填写个人申请档案。',name:() => '我的申请档案',
    actions:r => [action('编辑档案','workspace/profile',[
      ['gpa','平均绩点'],['academic_background','教育背景','memo'],['target_country','意向地区'],['target_major','目标专业'],
      ['career_goal','职业目标'],['strengths','个人优势','memo'],['weaknesses','待提升','memo'],['source_notes','补充说明','memo']
    ],'PUT'),r.id && !r.confirmed_by_student && action('确认档案','workspace/profile/confirm')]})
  section('服务团队','workspace/team')
  section('申请院校','workspace/applications',{more:async r => [(await ctx.request('workspace/applications/'+r.id)).application,[]]})
  // 学生投影没有 owner_id，由服务端的 mine 筛选决定哪些任务可办理。
  section('任务',async () => {
    const [all,mine] = await Promise.all([ctx.request('workspace/tasks'),ctx.request('workspace/tasks?mine=true')])
    const owned = new Set(mine.items.map(r => r.id))
    return all.items.map(r => ({...r,mine:owned.has(r.id)}))
  },{actions:r => r.mine ? taskOps(r) : []})
  section('材料','workspace/materials',{add:[action('提交材料','workspace/materials',materials)],
    actions:r => [declaration(r),action('提交新版本','workspace/materials',materials.filter(([key]) => key !== 'material_type'),'POST',{previous_id:r.id,application_id:r.application_id})]})
  section('申请邮箱','workspace/email-auths',{add:[action('登记邮箱','workspace/email-auths',[
    ['email_address','邮箱地址','email',true],text('authorization_scope','协助范围')])],
    actions:r => [action('修改协助范围','workspace/email-auths/'+r.id,[text('authorization_scope','协助范围')],'PUT',{revision:r.revision}),
      action(r.authorization_status === 'authorized' ? '撤销授权' : '确认授权',
      'workspace/email-auths/'+r.id,[],'PUT',{revision:r.revision,authorization_status:r.authorization_status === 'authorized'?'revoked':'authorized'})]})
  section('邮件摘要','workspace/email-digests',{actions:r => [!r.acknowledged && action('确认已读','workspace/email-digests/'+r.id+'/ack')]})
  section('沟通纪要','workspace/communications',{add:[action('记录沟通','workspace/communications',[
    text('title','主题'),['channel','方式',{wechat:'微信',meeting:'面谈',phone:'电话',email:'邮件',other:'其他'}],memo('content','内容')])]})
  section('竞争力评估','doc-ai/competitiveness')
  section('选校与文书策略','doc-ai/strategies')
  section('AI 文书','doc-ai/documents',{actions:docs})
  section('其他文书','progress/documents',{rows:d => d.items.filter(r => r.generation_source !== 'ai'),actions:r => docs({...r,declaration_target:r.is_current && ['pending_student','pending_guardian','confirmed'].includes(r.status) ? {target_type:'document',target_id:r.id,version_no:r.version_no} : null})})
  section('真实性校验','doc-ai/authenticity',{empty:'暂无核验记录。请在当前版本的材料或 AI 文书中提交声明。'})
  section('阶段交付物','lifecycle/deliverables',{actions:deliver})
  section('录取结果','lifecycle/offers',{actions:r => {
    if (!['offer','conditional'].includes(r.result_type)) return []
    const pending = r.status === 'pending'
    if (pending ? !r.actions?.length : !r.change_request_path) return []
    return ['accept','decline'].filter(v => pending ? r.actions.includes(v) : (v === 'accept') !== (r.status === 'accepted')).map(decision =>
      action((pending ? '' : '申请改为') + (decision === 'accept'?'接受录取':'拒绝录取'),
        'lifecycle/offers/'+r.id+(pending?'/decide':'/changes'),[],'POST',{decision,revision:r.revision,...(pending ? {} : {confirmed:true})}))
  }})
  section('录取改选申请','lifecycle/offer-changes',{actions:r => [r.status === 'pending' &&
    action('撤回申请','lifecycle/offer-changes/'+r.id+'/withdraw')]})
  section('行前清单','lifecycle/predeparture',{note:d => d.items.length ? '本人可完成录取关联事项，人工登记的事项请联系顾问更新。' : '',actions:r => [['pending','in_progress'].includes(r.status) &&
    action('完成录取关联事项','workspace/predeparture/'+r.id+'/complete')]})
  section('操作日志','workspace/logs')
}

function academic(section) {
  section('学业截止日','academic/deadlines',{actions:deadline,hint:r => r.deadline?.slice(0,10) + ' · ' + r.status_label})
  section('考务申请','academic/exam-applications',{add:[action('登记考试','academic/exam-applications',[
    text('country','国家或地区'),text('exam_name','考试名称'),['exam_date','考试日期','date',true],['exam_location','考点'],['notes','备注']])],
    actions:r => r.status !== 'submitted' ? [] : [
      {...action('改期','',[['exam_date','新考试日期','date',true]]),
        request:p => ['academic/exam-applications/'+r.id+'/reschedule?exam_date='+encodeURIComponent(p.exam_date)]},
      action('取消登记','academic/exam-applications/'+r.id+'/cancel')]})
  section('自定义提醒','academic/custom-reminders',{add:[action('添加提醒','academic/custom-reminders',[
    text('title','提醒内容'),['remind_at','提醒时间','datetime-local',true],['repeat_rule','重复',{once:'一次',daily:'每天',weekdays:'周一至周五'}],zone])],
    actions:r => [r.status === 'pending' && action('取消提醒','academic/custom-reminders/'+r.id+'/cancel')]})
  section('课程成绩','academic/scores',{rows:d => d.scores,hint:r => r.score == null ? '待发布' : String(r.score)})
  section('教务服务记录','academic/service-records',{rows:d => d.records})
}

function fees(section) {
  section('监护人授权','workspace/guardians',{empty:'尚未关联监护人。请联系服务团队登记监护人账号，再由你选择可见范围。',
    actions:r => ['expired','revoked','superseded'].includes(r.state) ? [] : [scopeAction(r),
      {...action('撤销全部授权','workspace/guardians/'+r.id+'/scope',[],'POST',{status:'revoked'}),revokeScope:true}]})
  section('服务合同','fees/contracts',{actions:r => bill(r,true)})
  section('费用明细','fees/charges',{actions:r => bill(r,false)})
  section('服务项目','fees/services')
  section('满意度评价','fees/satisfaction',{add:[action('提交评价','fees/satisfaction',[
    ['survey_type','评价对象',{service:'服务',consultant:'顾问',document:'文书',other:'其他'}],
    ['score','满意度（1 至 5）','rating',true],['comment','反馈','memo']])],name:r => display(r.survey_type)+' · '+r.score+' 分'})
}

function community(section, request) {
  const forum = 'life/forum/', posts = forum+'posts', chat = forum+'private/'
  const postFields = [text('country','国家或地区'),['category','分类',{daily_life:'日常生活',medical:'就医',transport:'交通',emergency:'应急',other:'其他'}],
    text('title','主题'),memo('content','正文')]
  const message = [['content','消息内容','memo',true,'']]
  const contact = (kind,r) => !r.is_mine && action('私信作者',chat+'contact/'+kind+'/'+r.id,message)
  section('同学社区',posts,{add:[action('发布帖子',posts,postFields,'POST',{visibility:'public'})],
    more:async row => {
      const path = posts+'/'+row.id
      const post = await request(path)
      return [post, [post.visibility === 'public' && action('回复帖子',path+'/replies',[['content','回复内容','memo',true,'']]),
        contact('post',post),post.can_edit && action('编辑帖子',path,postFields,'PUT'),
        post.can_delete && action('删除帖子',path,[],'DELETE')].filter(Boolean),
      (post.replies || []).map(r => [r,[contact('reply',r),r.can_delete && action('删除回复',forum+'replies/'+r.id,[],'DELETE')].filter(Boolean)])]
    }})
  section('私信',chat+'conversations',{more:async row => {
    const path = chat+row.student_id
    const messages = await request(path+'/messages')
    const lastReceived = messages.items.findLast(r => !r.is_mine)
    return [{...row,notice:messages.peer?.notice},[
      messages.peer?.can_send !== false && action('发送私信',path+'/messages',message),
      lastReceived && row.unread_count > 0 && action('标为已读',path+'/read',[],'POST',{message_id:lastReceived.id}),
      action('屏蔽对方',chat+'blocks/'+row.student_id,[],'PUT')],
      messages.items.map(r => [r,[]])]
  }})
  section('私信设置',chat+'settings',{rows:single,name:r => r.enabled?'允许接收私信':'私信已关闭',
    actions:() => [action('调整设置',chat+'settings',[['enabled','允许私信','checkbox'],['anti_harassment','防骚扰','checkbox'],
      ['show_online','显示在线状态','checkbox']],'PATCH')]})
  section('已屏蔽同学',chat+'blocks',{name:r => '社区同学 · '+r.student_id,
    actions:r => [action('解除屏蔽',chat+'blocks/'+r.student_id,[],'DELETE')]})
}

export function guides(section, request) {
  section('国家指南','life/countries',{hint:() => '查看当地指南',more:async r => {
    const q = '?country='+encodeURIComponent(r.name)
    const [items, emergency] = await Promise.all([request('life/knowledge'+q),request('life/emergency'+q)])
    return [{...r,emergency_numbers:emergency.emergency_numbers,disclaimer:emergency.disclaimer},[],items.map(i => [i,[]])]
  }})
  section('紧急联系','life/emergency',{rows:r => [{...r.resource,emergency_numbers:r.emergency_numbers,disclaimer:r.disclaimer}]})
  section('生活知识库','life/knowledge')
  section('海外资源','lifecycle/resources')
  section('政策','life/policies')
  section('视频','life/videos')
}
function life(section, ctx) {
  // 学生关怀只投影公开的自助建议与自述，不把内部分析传入抽屉。
  section('自助关怀','psych/me/overview',{rows:r => [{
    title:'我的支持建议', last_interaction_time:r.profile?.last_interaction_time,
    suggestions:r.suggestions,resources:r.resources,notice:r.notice
  }, ...(r.recent_records || []).map(({self_report,record_date}) => ({title:record_date,self_report}))]})
  section('关怀偏好','psych/care-preferences',{rows:single,name:r => '关怀频率 · '+display(r.mode),
    actions:() => [action('修改偏好','psych/care-preferences',[
      ['mode','频率',{normal:'常规',weekly:'每周',paused:'暂停'}],zone,['quiet_start','免打扰开始时（0 至 23）','hour'],
      ['quiet_end','免打扰结束时（0 至 23）','hour'],['use_scores','允许参考成绩','checkbox']
    ],'PUT'),action('跳过今天的关怀','psych/care-preferences',[],'PUT',{skip_today:true})]})
  guides(section,ctx.request)
  section('政策意向','life/interests',{name:r => r.matched_policy_title || r.country || '意向记录',
    actions:r => [
      action('感兴趣','life/interests/'+r.id+'/decision',[],'POST',{interested:true}),
      action('不感兴趣','life/interests/'+r.id+'/decision',[],'POST',{interested:false}),
      action('选择意向国家','life/interests/'+r.id+'/country',[text('country','国家或地区')])
    ]})
  community(section,ctx.request)
  section('增值服务授权','upsell/consent',{rows:single,name:r => r.consent?'允许推荐':'未开启推荐',
    actions:() => [action('修改授权','upsell/consent',[['consent','同意接收增值服务推荐','checkbox'],['contact_preference','联系偏好']],'PUT')]})
  section('成长推荐','upsell/recommendations',{
    query:[['current_degree','当前学历'],['target_degree','目标学历'],['stage','完成阶段'],['country','目标国家'],
      ['ielts','雅思成绩（可选）'],['intake','入学季（可选）'],['major','专业（可选）']],
    note:d => d.copy, name:r => r.project_name,
    actions:r => [action('登记咨询意向','upsell/leads',[['note','补充说明','memo']],'POST',{interest_type:r.project_name})]
  })
  section('我的意向','upsell/leads',{add:[action('登记意向','upsell/leads',[text('interest_type','感兴趣的服务'),['intended_country','意向地区'],['note','备注']])]})
  section('邀请规则','upsell/referral-program',{rows:single})
  section('同学邀请','upsell/referrals',{add:[action('生成邀请码','upsell/referrals'),
    action('回应邀请','upsell/referrals/respond',[text('code','邀请码'),['consent','同意关联邀请（取消勾选将撤回已有关联）','checkbox']])]})
}

export function renderLifecycle(root, props) {
  const labels = {events:'进展记录',tasks:'关联任务',materials:'材料',email_digests:'邮件摘要',communications:'沟通纪要'}
  const ctx = {...props, labels, request:client(props), refresh:() => {
    root.replaceChildren()
    renderLifecycle(root,props)
  }}
  const tools = el('div','','hub-tools')
  for (const [key,title] of props.links) {
    if (props.page === 'overview' || props.page === ({scores:'academic',leave:'academic',feedback:'life',progress:'applications'})[key]) {
      tools.append(link(title,'#student/'+key))
    }
  }
  if (tools.childElementCount) root.append(tools)
  const {section,inspect} = hub(root,ctx)
  if (ctx.page === 'overview') return overview(root,ctx,inspect,section)
  ;({applications,academic,fees,life})[ctx.page](section,ctx)
}

export function renderGuardian(root, props) {
  const request = client(props)
  const panel = el('section','','hub hub-guardian')
  panel.append(el('h1','监护人中心'),link('返回官网','./'))
  root.append(panel)
  if (!props.authorized) {
    panel.append(el('p','请使用已获学生授权的监护人账号登录。'),button('监护人登录',props.login))
    return
  }
  const body = el('div')
  panel.append(body)
  async function load() {
    body.replaceChildren(el('p','正在读取授权…'))
    try {
      const {items} = await request('guardian/children')
      body.replaceChildren()
      if (!items.length) return body.append(el('p','暂无有效授权，请联系学生核对。'))
      const page = el('div')
      let current
      async function choose(id) {
        const view = el('div')
        page.replaceChildren(view)
        current = id
        try {
          const data = await request('guardian/children/'+id+'/overview')
          if (!view.isConnected) return
          const {section} = hub(view,{request,refresh:() => choose(current)})
          const allowed = Array.isArray(data.visible_scopes) ? data.visible_scopes : []
          for (const [key,label] of Object.entries(scopes)) {
            if (!allowed.includes(key)) continue
            const rows = data[key] || []
            section(label,async () => Array.isArray(rows)?rows:[rows],{
              actions:r => key === 'documents' && data.can_confirm_documents === true &&
                r.status === 'pending_guardian' && r.is_current !== false ? documentActions(r) : []
            })
          }
          if (!view.childElementCount) view.append(el('p','暂未开放查看权限。'))
        } catch (err) { errorNote(view,err,() => choose(id)) }
      }
      body.append(selector('当前学生',items.map(r => [r.student_id,r.student_name]),items[0].student_id,choose),page)
      choose(items[0].student_id)
    } catch (err) { errorNote(body,err,load) }
  }
  load()
}
