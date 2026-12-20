import assert from 'node:assert/strict'
import test from 'node:test'
import { api } from '../api.js'

function intercept(t, payload = {code:0,data:{ok:true}}) {
  globalThis.location = {origin:'https://example.test'}
  t.after(() => { delete globalThis.location })
  return t.mock.method(globalThis,'fetch',async () => Response.json(payload))
}

test('员工专属资源、错误方法和站外地址不会发出请求',async t => {
  const fetch = intercept(t)
  const blocked = [
    'admin/guardians','admin/handovers','risk/business-alerts','psych/students','psych/students/3/overview',
    'psych/alerts','psych/statistics','fees/quality-metrics','fees/quality-metrics?student_id=3',
    'workspace/access-logs','auth/staff','progress/handovers','doc-ai/documents/generate',
    'workspace/materials/3/verify','doc-ai/strategies/3/confirm','lifecycle/overview/../offers/3',
    'workspace/applications/2/','guardian/children/3/overview/','guardian/children/a/overview'
  ]
  for (const method of ['GET','POST','PUT','PATCH','DELETE']) {
    for (const path of blocked) await assert.rejects(api('/api/qimei/'+path,{method}),/接口地址无效/)
  }
  for (const [path,method] of [['workspace/tasks','POST'],['workspace/guardians/3/scope','GET'],
    ['life/forum/private/settings','PUT'],['academic/deadlines','POST'],['fees/services','POST'],
    ['guardian/children','PATCH'],['psych/care-preferences','DELETE'],['workspace/profile','PATCH']]) {
    await assert.rejects(api('/api/qimei/'+path,{method}),/接口地址无效/)
  }
  await assert.rejects(api('/api/qimei/academic/scores',{method:'GET',body:{}}))
  await assert.rejects(api('https://elsewhere.test/api/qimei/guardian/children'))
  assert.equal(fetch.mock.callCount(),0)
})

test('按方法与路径放行，JSON、版本号和查询参数保持原样',async t => {
  const fetch = intercept(t)
  const calls = [
    ['GET','guardian/children/3/overview'],
    ['POST','workspace/guardians/3/scope',{visible_scopes:['documents'],can_confirm_documents:true}],
    ['POST','academic/exam-applications/5/reschedule?exam_date=2030-03-21'],
    ['PUT','workspace/email-auths/2',{revision:2,authorization_status:'authorized'}],
    ['PATCH','life/forum/private/settings',{enabled:false}],
    ['DELETE','life/forum/private/blocks/7']
  ]
  for (const [method,path,body] of calls) {
    assert.deepEqual(await api('/api/qimei/'+path,{method,body}),{ok:true})
    const [url,options] = fetch.mock.calls.at(-1).arguments
    assert.equal(url.pathname+url.search,'/api/qimei/'+path)
    assert.equal(options.method,method)
    assert.equal(options.headers['Content-Type'],body===undefined?undefined:'application/json')
    assert.equal(options.body,JSON.stringify(body))
  }
})

test('非 JSON 错误响应保留 HTTP 状态，不显示代理响应正文',async t => {
  const fetch = intercept(t)
  fetch.mock.mockImplementation(async () => new Response('proxy error',{status:502}))
  await assert.rejects(api('/api/qimei/lifecycle/overview'),
    err => err.status===502 && !err.reason && err.message==='请求未完成')
})

test('社区审核门禁保留业务码并提示未发布',async t => {
  intercept(t,{code:4001,message:'公开内容审核渠道尚未启用，暂时无法发布'})
  await assert.rejects(api('/api/qimei/life/forum/posts',{body:{}}),
    err => err.code === 4001 && err.reason.includes('尚未启用'))
})
