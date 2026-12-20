import { action, button, docTypes, el, errorNote, hub, managementLabels, scopeAction, selector, stages } from '../portal/hub-ui.js'
import { guides } from '../portal/lifecycle-hub.js'

const required = (key,label,type = 'text') => [key,label,type,true]
const title = required('title','标题')
const content = required('content','内容','memo')
const country = required('country','国家或地区')
const date = ['due_at','截止时间','datetime-local']
const docType = ['doc_type','文书类型',docTypes]
const stage = ['stage','交付阶段',stages]
const one = item => [item]
const workflow = {document_prep:'文书准备',submitted:'已递交',under_review:'审核中',offer_received:'收到录取',visa_processing:'签证办理',enrolled:'已入学'}
const edit = (label,path,fields,fixed) => action(label,path,fields,'PUT',fixed)

function applications({student,create,manager,mine}) {
  student('当前阶段','lifecycle/overview',{rows:d => [d.lifecycle],name:r => r.current_stage_label,
    actions:r => [edit('更新阶段','lifecycle/overview',[['current_stage','阶段',stages],['notes','进度说明','memo']],{student_id:r.student_id})]})
  student('申请档案','workspace/profile',{rows:d => d.detail?.id ? [d.detail] : [],name:() => '学生申请档案',note:d => d.notice})
  student('申请院校','workspace/applications',{
    add:[create('新增申请','workspace/applications',[required('target_school','院校'),['target_major','专业'],country,['intake','入学季'],['deadline','截止日期','date']])],
    actions:r => [edit('更新进度','workspace/applications/'+r.id,[['stage','阶段',workflow],['progress_detail','进度说明','memo'],['next_action','下一步'],['deadline','截止日期','date']])]})
  student('申请任务','workspace/tasks',{
    add:[create('分配任务','workspace/tasks',[title,['description','要求','memo'],['task_type','类型',{follow_up:'跟进',material:'材料',document:'文书',application:'网申'}],
      ['owner_id','负责人用户编号（默认本人）','number'],['priority','优先级',{normal:'普通',urgent:'紧急',high:'高',low:'低'}],
      date,['student_visible','学生可见','checkbox']])],
    actions:r => manager || mine(r.owner_id) || mine(r.created_by) ?
      [edit('更新任务','workspace/tasks/'+r.id,[['status','状态',{todo:'待办',in_progress:'进行中',done:'已完成',cancelled:'取消'}],date,['result','处理结果','memo']])] : []})
  student('材料核验','workspace/materials',{actions:r => [action('核验材料','workspace/materials/'+r.id+'/verify',[
    ['verify_status','结果',{verified:'通过',issue:'需要补充'}],required('verify_note','核验意见','memo')])]})
  student('竞争力评估','doc-ai/competitiveness',{add:[create('生成评估','doc-ai/competitiveness',[])],
    actions:r => [r.status === 'draft' && action('确认评估','doc-ai/competitiveness/'+r.id+'/confirm')]})
  student('选校与文书策略','doc-ai/strategies',{name:r => '策略 '+r.id+' · '+(r.core_theme || r.doc_type_label || '文书'),add:[create('制定策略','doc-ai/strategies',[docType,required('core_theme','核心主题'),['target_abilities','目标能力，用逗号分隔','list'],content])],
    actions:r => [r.status === 'draft' && action('确认策略','doc-ai/strategies/'+r.id+'/confirm')]})
  student('AI 文书','doc-ai/documents',{add:[create('生成文书','doc-ai/documents/generate',[title,docType,['strategy_id','已确认策略编号','number'],['outline','提纲','memo'],['instructions','生成要求','memo']])],
    actions:r => [action('AI 审阅','doc-ai/documents/'+r.id+'/review'),
      action('润色新稿','doc-ai/documents/'+r.id+'/polish',[required('instruction','润色要求','memo')]),
      r.status === 'ai_draft' && action('审核并发布','doc-ai/documents/'+r.id+'/publish',[content,['change_note','修订说明']])]})
  student('真实性校验','doc-ai/authenticity',{actions:r => [
    action('辅助核对','doc-ai/authenticity/'+r.id+'/ai-check'),
    action('人工复核','doc-ai/authenticity/'+r.id+'/resolve',[['status','结论',{passed:'通过',issue:'存在疑点'}],['issue_detail','复核说明','memo']])]})
  student('阶段交付物','lifecycle/deliverables',{add:[create('新增交付物','lifecycle/deliverables',[title,stage,['description','说明','memo'],['acceptance_criteria','验收标准']])],
    actions:r => [['pending','rejected'].includes(r.status) && action('提交验收','lifecycle/deliverables/'+r.id+'/deliver',[['evidence_url','凭据链接','url']],'POST',{revision:r.revision})]})
  const offer = [required('school','院校'),['program','项目'],['result_type','结果',{offer:'录取',conditional:'有条件录取',waitlist:'候补',reject:'未录取',interview:'面试'}],
    ['acceptance_deadline','接受截止日期','date'],['offer_url','录取链接','url'],['notes','备注','memo']]
  student('录取结果','lifecycle/offers',{add:[create('登记 Offer','lifecycle/offers',offer)],
    actions:r => [r.status === 'pending' && edit('更新录取记录','lifecycle/offers/'+r.id,offer,{revision:r.revision})]})
  student('行前清单','lifecycle/predeparture',{add:[create('新增事项','lifecycle/predeparture',[title,date,['description','说明','memo']])],
    actions:r => [edit('更新事项','lifecycle/predeparture/'+r.id,[['status','状态',{pending:'待办',in_progress:'办理中',done:'已完成'}],date])]})
  student('服务团队','workspace/team')
  student('沟通纪要','workspace/communications',{add:[create('记录沟通','workspace/communications',[title,content])],
    actions:r => [action('生成摘要','workspace/communications/'+r.id+'/summary')]})
  student('申请邮箱','workspace/email-auths')
  student('邮件摘要','workspace/email-digests')
  student('操作日志','workspace/logs')
}

function outreach({student,section,sid,manager,mine}) {
  student('增值线索','upsell/leads',{hint:r => r.status === 'waiting_api' ? 'waiting_api' : r.status_label,note:() => '泽南 CRM 返回 waiting_api 时表示等待接口接入，尚未送达。',
    actions:r => [['pending_push','push_failed','waiting_api'].includes(r.status) && action('推送至泽南 CRM','upsell/leads/'+r.id+'/push')]})
  section('人工转接','admin/handovers',{rows:d => d.items.filter(r => r.student_id === sid).map(r =>
    manager || !/psych|risk/.test(r.source_type) ? r : {id:r.id,student_name:r.student_name,status:r.status,handover_user_id:r.handover_user_id}),
    actions:r => [mine(r.handover_user_id) && ['pending','accepted'].includes(r.status) && action(r.status === 'pending'?'接收转接':'结束转接',
      'admin/handovers/'+r.id+'/close',[],'POST',{status:r.status === 'pending'?'accepted':'closed'})]})
}

function alerts({student,section,sid,create,manager,mine}) {
  for (const [name,path] of [['心理关怀预警','psych/alerts'],['业务高危预警','risk/business-alerts']]) {
    student(name,path,{name:r => r.trigger_reason || r.student_name,
      actions:r => ['resolved','dismissed'].includes(r.status)?[]:[
        action('跟进处置',path+'/'+r.id+'/follow',[required('follow_record','跟进记录','memo'),['status','状态',{following:'跟进中',resolved:'已解决'}]]),
        action('标记误报',path+'/'+r.id+'/false-positive',[required('follow_record','误报说明','memo')])]})
  }
  section('7 天沉默学生召回','admin/silence-recalls',{rows:d => d.items.filter(r => r.student_id === sid),
    name:r => '召回跟进 · '+r.student_no, hint:() => '记录联系结果',
    actions:r => [action('反馈联系结果','admin/silence-recalls/'+r.event_id+'/feedback',[
      ['outcome','联系结果',r.stage === 'manager'?{contacted:'已联系'}:{contacted:'已联系',unreachable:'未联系上'}]])]})
  section('接收员工目录','auth/staff',{name:r => r.real_name, hint:r => r.role_name,
    rows:d => d.items.map(r => ({...r,title:r.real_name,note:'接收编号 '+r.id}))})
  student('交接快照','progress/handovers',{add:[create('发起交接','progress/handovers',[
    required('to_user_id','接收员工用户编号','number'),required('reason','交接原因'),['plan_summary','方案摘要','memo'],['todos','待办，用逗号分隔','list']])],
    actions:r => r.status !== 'pending' ? [] : [
      (manager || mine(r.to_user_id)) && action('接收交接','progress/handovers/'+r.id+'/accept'),
      (manager || mine(r.to_user_id) || mine(r.from_user_id)) && action('取消交接','progress/handovers/'+r.id+'/cancel')]})
}

function academic({student,create}) {
  const fields = [title,['deadline_type','节点类型',{exam:'考试',paper:'论文',application:'申请',visa:'签证',other:'其他'}],
    required('deadline','截止时间','datetime-local'),['exam_name','考试名称'],['description','说明','memo'],['reminder_days','提前天数，用英文逗号分隔','days']]
  student('截止日管理','academic/deadlines',{add:[create('新增节点','academic/deadlines',fields)],
    actions:r => [edit('修改节点','academic/deadlines/'+r.id,fields),edit('更新状态','academic/deadlines/'+r.id+'/status',[['status','状态',{pending:'待办',done:'已完成'}]])]
      .map(op => ({...op,allStudents:r.student_id == null}))})
  student('考务申请','academic/exam-applications',{actions:r => [['submitted','processing'].includes(r.status) && edit('办理申请','academic/exam-applications/'+r.id+'/status',[
    ['status','办理状态',{processing:'处理中',approved:'已通过',rejected:'已驳回',cancelled:'已取消'}],['notes','办理说明','memo']])]})
  student('课程成绩','academic/scores',{rows:d => d.scores})
  student('教务服务记录','academic/service-records',{rows:d => d.records})
  student('自定义提醒','academic/custom-reminders',{actions:r => [r.status === 'pending' && action('取消提醒','academic/custom-reminders/'+r.id+'/cancel')]})
}

function fees({section,student,create}) {
  student('服务质量指标','fees/quality-metrics',{rows:one,name:() => '当前学生服务质量'})
  section('服务目录','fees/services',{global:true,add:[action('新增服务','fees/services',[required('service_code','服务编码'),required('name','服务名称'),['unit_price','单价','money'],['description','说明','memo']])]})
  student('合同管理','fees/contracts',{add:[create('创建合同','fees/contracts',[required('service_name','服务名称'),required('total_amount','总额（人民币）','money'),
    ['contains','服务内容','memo'],['refund_terms','退款条款','memo'],['status','状态',{draft:'草稿',pending_student:'待学生确认'}]])],
    actions:r => [r.status === 'draft' && edit('提交学生确认','fees/contracts/'+r.id,[],{status:'pending_student',revision:r.revision})]})
  student('费用明细','fees/charges',{add:[create('登记费用','fees/charges',[required('item_name','费用名称'),required('amount','金额（人民币）','money'),
    ['charge_type','收费类型',{service:'服务费',third_party:'第三方',extra:'额外费用'}],['trigger_condition','收费条件'],['note','说明']])]})
  student('满意度评价','fees/satisfaction')
}

function admin({section,student,create}) {
  for (const [name,path,fields] of [
    ['情绪库','admin/emotion-kb',[required('code','条目编码'),required('emotion_tag','情绪名称'),['keywords','关键词，用逗号分隔','list'],['suggested_response','回复建议','memo']]],
    ['问候语','admin/wellbeing-content',[title,['content_type','类型',{greeting:'问候语',encouragement:'鼓励语',video:'视频',meme:'表情'}],content]],
    ['政策管理','admin/policies',[country,title,content,['summary','摘要']]],
    ['视频管理','admin/videos',[country,title,required('video_url','视频链接','url'),['description','说明']]]
  ]) {
    section(name,path,{global:true,name:r => r.title || r.emotion_tag,add:[action('新增'+name,path,fields)],actions:r => [
      edit('编辑',path+'/'+r.id,fields),action('移除条目',path+'/'+r.id,[],'DELETE')]})
  }
  student('知识缺口','admin/knowledge-gaps',{actions:r => [action('回复提问','admin/knowledge-gaps/'+r.id+'/answer',[required('answer','回复内容','memo')])]})
  student('监护人授权管理','admin/guardians',{add:[create('关联监护人','admin/guardians',[
    required('guardian_user_id','监护人用户编号','number'),required('relation','关系'),['expires_at','授权到期时间','datetime-local']])],
    actions:r => ['revoked','expired','superseded'].includes(r.state || r.status) ? [] : [scopeAction(r),
      {...action('撤销授权','admin/guardians/'+r.id+'/revoke'),revokeScope:true}]})
}

export async function qimeiHub(root,{api,role,userId,signal}) {
  const manager = ['manager','admin'].includes(role)
  const teacher = manager || role === 'team_leader'
  const mine = id => Number.isSafeInteger(id) && id === Number(userId)
  const request = (path,opts) => api('/api/qimei/'+path,opts)
  const key = 'workbench:student:'+userId+':'+role
  const views = [
    ['学生申请中心',applications],['线索与人工转接',outreach],['海外生活',({section}) => guides(section,request)],
    ...(teacher ? [['预警与交接',alerts],['考务与学业',academic]] : []),
    ...(manager ? [['学生全景',({student}) => student('学生档案','workspace/archive',{rows:one,name:r => r.student.name})],
      ['透明收费',fees],['后台管理中心',admin]] : [])
  ]
  let current = views[0]
  const body = el('div')
  const nav = el('div','','hub-tools')
  const tabs = views.map(view => button(view[0],() => {current = view; render()}))
  nav.append(...tabs)
  let sid, choices
  function render() {
    tabs.forEach((tab,i) => tab.setAttribute('aria-pressed',String(views[i] === current)))
    const area = el('div')
    body.replaceChildren(area)
    const labels = {generated_at:'生成时间',progress:'申请进度',upcoming_deadlines:'临近截止日',student:'学生信息',profile:'档案',team:'团队',lifecycle:'当前阶段',current_stage:'阶段',applications:'院校',tasks:'任务',
      documents:'文书',materials:'材料',offers:'录取',communications:'沟通',predeparture:'行前',fees:'费用',scores:'成绩',
      ...(manager ? managementLabels : {}),
      ...(teacher?{follow_record:'跟进记录',trigger_reason:'触发原因',risk_label:'紧急程度',snapshot:'交接快照',from_user_name:'移交人',to_user_name:'接收人'}:{})}
    const {section} = hub(area,{request,refresh:render,labels,studentName:choices.find(([id]) => id === sid)?.[1]})
    const student = (title,path,options) => section(title,path+'?student_id='+sid,options)
    const create = (label,path,fields) => action(label,path,fields,'POST',{student_id:sid})
    current[1]({section,student,create,sid,manager,mine})
  }
  async function load() {
    root.replaceChildren(el('p','正在读取学生范围…'))
    try {
      const [roster,progress,tasks,assigned,leads] = await Promise.all([
        request('upsell/students'),
        !teacher ? request('progress') : {items:[]},
        !teacher ? request('workspace/tasks') : {items:[]},
        teacher && !manager ? request('psych/students') : {items:[]},
        !teacher ? request('upsell/leads') : {items:[]}
      ])
      if (signal.aborted) return
      const ids = new Set([...progress.items,...tasks.items,...assigned.items,...leads.items].map(r => r.student_id))
      choices = roster.items.filter(r => manager || ids.has(r.id)).map(r => [r.id,[r.name,r.school].filter(Boolean).join(' · ')])
      if (!choices.length) return root.replaceChildren(el('p','暂无可查看的学生档案。'))
      const previous = Number(sessionStorage.getItem(key))
      sid = choices.some(([id]) => id === previous) ? previous : choices[0][0]
      root.replaceChildren(selector('当前学生',choices,sid,value => {
        sid = Number(value)
        sessionStorage.setItem(key,value)
        render()
      }),nav,body)
      render()
    } catch (err) {
      root.replaceChildren()
      if (!signal.aborted) errorNote(root,err,load)
    }
  }
  load()
}
