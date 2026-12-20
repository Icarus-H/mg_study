// 从仓库根执行。所有齐镁写入都由浏览器拦截，演示登录与读取使用本地网关。
import {createRequire} from 'node:module'
import {join} from 'node:path'
const require = createRequire(import.meta.url)
const {chromium} = require(process.env.PLAYWRIGHT_PATH || join(process.env.APPDATA,'npm/node_modules/@playwright/cli/node_modules/playwright'))
const base = 'http://127.0.0.1:8000'
const b = await chromium.launch()
try {
  const assert = require('node:assert/strict')
  const errors = [], writes = [], qimei = new Set()
  let checks = 0, captured = 0, replies = 0
  const widths = [1440,390]
  async function open(width,path) {
    const page = await b.newPage({viewport:{width,height:width===390?844:900}, reducedMotion:'reduce'})
    page.setDefaultTimeout(8000)
    page.on('pageerror',e=>errors.push('pageerror '+e.name))
    page.on('console',m=>{if(m.type()==='error')errors.push('console error')})
    page.on('response',r=>{
      const url = new URL(r.url()).pathname
      if(r.status()>=400) errors.push(r.status()+' '+url)
      if(url.startsWith('/api/qimei/') && r.status()===200) qimei.add(url)
    })
    await page.route('**/api/qimei/**', route=>{
      if(route.request().method()==='GET')return route.continue()
      writes.push(new URL(route.request().url()).pathname)
      return route.fulfill({json:{code:0,data:{status:'active'}}})
    })
    await page.goto(base+path)
    return page
  }
  async function check(p,where) {
    await p.waitForFunction(()=>!Array.from(document.querySelectorAll('.hub p')).some(n=>n.textContent==='正在读取…'))
    const issues = await p.evaluate(()=>{
      const result=[]
      if(document.documentElement.scrollWidth>innerWidth)result.push('overflow')
      const modal = document.querySelector('dialog.hub-drawer[open]')
      if(modal && (modal.scrollWidth>modal.clientWidth || modal.getBoundingClientRect().right>innerWidth))result.push('drawer overflow')
      if(modal && (!modal.contains(document.activeElement) || !modal.getAttribute('aria-label') ||
        modal.getAttribute('aria-modal')!=='true'))result.push('drawer focus or label')
      for(const e of document.querySelectorAll('.hub-error'))result.push(e.closest('section')?.querySelector('h3')?.textContent||'load')
      if(document.querySelector('.hub pre'))result.push('raw data')
      if(innerWidth === 390) {
        const selectors = '.hub :is(a,button,select,summary,input,textarea), .hub-tools button, .hub-select select, #student nav a'
        for (const control of document.querySelectorAll(selectors)) {
          const box = (control.closest('.hub-check') || control).getBoundingClientRect()
          if (box.width && (box.width < 44 || box.height < 44)) result.push('small '+control.localName+' '+control.className)
        }
      }
      return result
    })
    errors.push(...issues.map(issue=>where+' '+issue))
    checks++
  }
  async function drawer(p,selector,mask=false) {
    const row=p.locator(selector).first()
    await row.click()
    await p.locator('dialog.hub-drawer[open]').waitFor()
    await check(p,'drawer')
    if(mask) await p.mouse.click(10,200)
    else await p.keyboard.press('Escape')
    await p.locator('.hub-drawer').waitFor({state:'detached'})
    assert(await row.evaluate(el=>el===document.activeElement))
  }
  async function student(w) {
    const p=await open(w,'/portal/')
    await check(p,'public')
    await p.locator('#user button').first().click()
    await p.locator('.demo-login button').filter({hasText:'正式学生'}).click()
    await p.locator('#user .primary').waitFor()
    assert.equal(new URL(p.url()).hash,'')
    await p.locator('#user .primary').click()
    await p.locator('#center textarea').first().waitFor()
    await check(p,'butler')
    for(const key of ['overview','applications','academic','life','fees','progress','leave','feedback','scores']){
      await p.evaluate(key=>location.hash='student/'+key,key)
      await p.waitForFunction(k=>location.hash==='#student/'+k&&document.querySelector('.ledger-back'),key)
      await p.waitForLoadState('networkidle')
      await check(p,key)
      if(key==='overview'){
        assert.equal(await p.locator('#student nav a').count(),5)
        assert.equal(await p.locator('.hub-track li').count(),6)
        assert(await p.locator('.hub-queue .hub-line').count()<=5)
        await drawer(p,'.hub-queue .hub-line')
        if(w===1440)await drawer(p,'.hub-queue .hub-line',true)
      }
      if(['applications','academic','life','fees'].includes(key))await drawer(p,'.hub-line')
      if(key==='academic'){
        await p.getByText('添加提醒',{exact:true}).click()
        await p.locator('.hub-drawer input[name=title]').fill('测试提醒')
        await p.locator('.hub-drawer input[name=remind_at]').fill('2030-12-21T17:30')
        await p.getByText('预览变更').click()
        await p.locator('.hub-preview').waitFor()
        await check(p,'reminder-preview')
        await p.keyboard.press('Escape')
      }
      if(key==='life'){
        assert(!/emotion_score|keywords|risk_level|psych_alert|来源：沟通记录 #/.test(await p.locator('.hub').innerText()))
        await p.route('**/api/qimei/upsell/referrals/respond',route=>{
          const req=route.request()
          if(req.method()!=='POST'||JSON.stringify(req.postDataJSON())!==JSON.stringify({code:'TEST',consent:true}))errors.push('invite payload')
          replies++
          return route.fulfill({json:{code:0,data:{status:'registered'}}})
        })
        await p.getByText('回应邀请',{exact:true}).click()
        await p.locator('dialog [name=code]').fill('TEST')
        await p.locator('dialog [name=consent]').check()
        await p.getByText('预览变更').click()
        await check(p,'invite-preview')
        await p.getByText('确认提交',{exact:true}).click()
        await p.locator('.hub-receipt').waitFor()
        await p.keyboard.press('Escape')
        await p.locator('.hub-drawer').waitFor({state:'detached'})
        await p.waitForLoadState('networkidle')
      }
      console.log(w,key)
    }
    await p.route('**/api/qimei/workspace/guardians',route=>route.fulfill({json:{code:0,data:{items:[
      {id:77,guardian_name:'测试授权',visible_scopes:['tasks'],can_confirm_documents:false,state:'active'}]}}}))
    await p.locator('a[href="#student/fees"]').click()
    await p.getByText('测试授权',{exact:true}).click()
    await p.getByText('撤销全部授权',{exact:true}).click()
    assert.match(await p.locator('.hub-preview').innerText(),/变更前[\s\S]*任务[\s\S]*变更后[\s\S]*不开放任何板块/)
    await check(p,'revoke-preview')
    await p.keyboard.press('Escape')
    await p.locator('.hub-drawer').waitFor({state:'detached'})
    await p.getByText('测试授权',{exact:true}).click()
    await p.getByText('调整授权范围').click()
    await p.locator('[name=fees]').check()
    await p.getByText('预览变更').click()
    await p.locator('.hub-preview').getByText('返回修改').click()
    await p.locator('.hub-drawer').getByText('取消',{exact:true}).click()
    assert.equal(writes.length,0)
    await p.getByText('调整授权范围').click()
    assert.equal(await p.locator('dialog input[type=checkbox]').count(),10)
    await check(p,'scope-inputs')
    await p.locator('[name=documents]').check()
    await p.locator('[name=can_confirm_documents]').check()
    await p.getByText('预览变更').click()
    await p.locator('.hub-preview').waitFor()
    assert((await p.locator('.hub-preview').innerText()).includes('变更后'))
    await check(p,'A3')
    assert.equal(writes.length,0)
    await p.route('**/api/qimei/workspace/guardians/77/scope', route=>{
      captured++
      const req = route.request()
      if(req.method() !== 'POST' || JSON.stringify(req.postDataJSON()) !== JSON.stringify({visible_scopes:['documents','tasks'],can_confirm_documents:true})) errors.push('scope payload')
      return route.fulfill({json:{code:0,data:{state:'active'}}})
    })
    await p.getByText('确认提交',{exact:true}).click()
    await p.locator('.hub-receipt').waitFor()
    await p.keyboard.press('Escape')
    await p.close()
  }
  async function staff(w,i) {
    const p=await open(w,'/workbench/')
    const role = ['系统管理员','部门经理','班主任','留学顾问'][i]
    await p.locator('.demo-login button').filter({hasText:role}).click()
    await p.locator('a[href="#lifecycle"]').click()
    const sel=p.locator('.hub-select select')
    await sel.waitFor()
    const tabs=p.locator('.hub-tools > button')
    const count=await tabs.count()
    assert.equal(count,[8,8,5,3][i])
    const content=await p.locator('main').textContent()
    assert.equal(content.includes('后台管理中心'),i<=1)
    assert.equal(content.includes('预警与交接'),i<=2)
    await check(p,'staff')
    await drawer(p,'.hub-line')
    await p.getByText('新增申请',{exact:true}).click()
    await p.locator('[name=target_school]').fill('测试院校')
    await p.locator('[name=country]').fill('测试地区')
    await p.getByText('预览变更').click()
    await p.locator('.hub-preview').waitFor()
    await check(p,'staff-preview')
    await p.keyboard.press('Escape')
    await sel.selectOption({index:1})
    const saved=await sel.inputValue()
    for(let n=0;n<count;n++){
      await tabs.nth(n).click()
      await check(p,'staff'+i+' tab'+n)
      assert.equal(await sel.inputValue(),saved)
      const text=await p.locator('main').textContent()
      if(i>1)assert(!/后台管理中心|服务质量指标|监护人授权管理/.test(text))
      if(i===3)assert(!/心理关怀预警|业务高危预警|交接快照|考务申请/.test(text))
    }
    const other = {id:73,student_id:Number(saved),status:'pending'}
    for(const [path,item] of [
      ['workspace/tasks',{...other,title:'他人任务',owner_id:-1,created_by:-2}],
      ['admin/handovers',{...other,title:'他人转接',handover_user_id:-1}],
      ['progress/handovers',{...other,title:'他人交接',from_user_id:-1,to_user_id:-2}],
      ['academic/deadlines',{id:74,title:'公共节点',student_id:null,status:'pending'}]
    ])await p.route('**/api/qimei/'+path+'*',r=>r.request().method()==='GET' ?
      r.fulfill({json:{code:0,data:{items:[item]}}}) : r.fallback())
    for(const n of [0,1,3,4]){
        if(n>=count)continue
        await tabs.nth(n).click()
        const [title,ops]=({0:['他人任务',/更新任务/],1:['他人转接',/接收转接/],
          3:['他人交接',/接收交接|取消交接/],4:['公共节点',/更新状态/]})[n]
        await p.locator('.hub-line').filter({hasText:title}).click()
        const modal=p.locator('.hub-drawer')
        assert.equal(await modal.locator('button').filter({hasText:ops}).count(),n===4?1:n===1||i>1?0:n===3?2:1)
        if(n===4){
          await modal.getByText('更新状态').click()
          await modal.getByText('预览变更').click()
          assert.match(await modal.locator('.hub-preview').innerText(),/影响全体学生/)
        }
        await check(p,'staff-actions')
        await p.keyboard.press('Escape')
        await modal.waitFor({state:'detached'})
    }
    await p.locator('a[href="#today"]').click()
    await p.locator('a[href="#lifecycle"]').click()
    await sel.waitFor()
    assert.equal(await sel.inputValue(),saved)
    await check(p,'staff-restore')
    console.log(w,'role',i,count,'tabs')
    await p.close()
  }
  async function guardian(w) {
    const p=await open(w,'/portal/#guardian')
    await p.locator('.hub-guardian').waitFor()
    await check(p,'guardian-guest')
    let sign=false
    await p.route('**/api/junqin/auth/me',r=>r.fulfill({json:{code:0,data:{role_code:'guardian',visible_modules:[],capabilities:[]}}}))
    await p.route('**/api/qimei/guardian/children',r=>r.fulfill({json:{code:0,data:{items:[{student_id:11,student_name:'测试学生'}]}}}))
    await p.route('**/api/qimei/guardian/children/11/overview',r=>r.fulfill({json:{code:0,data:{
      visible_scopes:['documents'],can_confirm_documents:sign,documents:[{id:1,title:'会签测试',status:'pending_guardian',
        description:'来源：沟通记录 #1', kpis:{avg_satisfaction:4},emotion_score:3,keywords:['内部词']}],fees:{title:'禁止显示'}}}}))
    await p.evaluate(()=>sessionStorage.setItem('portal:session','fixture'))
    for(sign of [false,true]){
      await p.reload()
      await p.locator('.hub-line').first().click()
      assert.equal(await p.getByText('确认文书',{exact:true}).count(),Number(sign))
      assert.equal(await p.locator('.hub-block').count(),1)
      assert(!/禁止显示|来源：沟通记录|平均满意度|内部词/.test(await p.locator('.hub-guardian').textContent()))
      await check(p,'guardian')
    }
    await p.close()
  }
  for(const w of widths) {
    await student(w)
    await guardian(w)
    await Promise.all([0,1,2,3].map(i=>staff(w,i)))
  }
  console.log({checks,successfulPaths:qimei.size,errors,writes,captured,replies})
  assert.equal(replies,2)
  assert.equal(captured,2)
  assert.equal(errors.length+writes.length,0)
} finally {
  await b.close()
}
