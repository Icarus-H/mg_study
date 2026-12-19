import assert from 'node:assert/strict'
import { mkdirSync, writeFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { spawnSync } from 'node:child_process'
import { fileURLToPath } from 'node:url'
import { chromium } from 'playwright-core'

const HERE = dirname(fileURLToPath(import.meta.url))
const WEB = process.env.E2E_WEB_URL || 'http://127.0.0.1:5178'
const API = process.env.E2E_API_URL || 'http://127.0.0.1:8005/api/junjie/report'
const EDGE = process.env.E2E_BROWSER_PATH || 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe'
const EVIDENCE = process.env.E2E_EVIDENCE_DIR || resolve(HERE, '../e2e-artifacts')
const PYTHON = process.env.E2E_PYTHON || 'python'
mkdirSync(EVIDENCE, { recursive: true })

const browser = await chromium.launch({ executablePath: EDGE, headless: true })
const context = await browser.newContext({ viewport: { width: 1440, height: 1000 }, deviceScaleFactor: 1 })
await context.addInitScript(() => { localStorage.clear() })
const page = await context.newPage()
const consoleErrors = []
const failedRequests = []
let abortedRequests = 0
const checks = []
const created = { id: null }
page.on('console', (message) => { if (message.type() === 'error') consoleErrors.push(message.text()) })
page.on('pageerror', (error) => consoleErrors.push(String(error)))
page.on('requestfailed', (request) => {
  // React effects intentionally abort obsolete history/detail requests on navigation, date or actor change.
  if (request.failure()?.errorText === 'net::ERR_ABORTED') abortedRequests += 1
  else failedRequests.push(`${request.method()} ${request.url()} :: ${request.failure()?.errorText}`)
})

function ok(condition, label, detail = '') {
  assert.ok(condition, `${label}${detail ? ` :: ${detail}` : ''}`)
  checks.push(label)
}

async function apiGet(path) {
  const response = await page.request.get(`${API}${path}`, { headers: { 'X-User-Id': '1' } })
  const body = await response.json()
  assert.equal(body.code, 0, `${path} API code ${body.code}`)
  return body.data
}

async function listRows() {
  return (await apiGet('/m5-08/dashboards?actor_id=1&page=1&page_size=100')).items
}

async function waitTitle(title) {
  await page.waitForFunction((expected) => document.querySelector('h1')?.textContent === expected, title, { timeout: 15000 })
}

async function waitCards(count) {
  await page.waitForFunction((expected) => document.querySelectorAll('.metric-card').length === expected && !document.querySelector('.skeleton-board'), count, { timeout: 15000 })
}

const cleanup = (...args) => spawnSync(PYTHON, ['-X', 'utf8', resolve(HERE, 'cleanup-acceptance.py'), ...args], { encoding: 'utf8' })

try {
  const baseline = await listRows()
  assert.equal(baseline.length, 4, 'baseline dashboards must be four')
  console.log('baseline', baseline.map((row) => `${row.id}:${row.report_type}:${row.schedule_name}`).join(' | '))

  await page.goto(WEB, { waitUntil: 'networkidle' })
  await waitCards(8)
  await waitTitle('全域客户经营月报')
  ok((await page.title()) === 'junjie · 洞察看板', '页面标题正确')
  ok((await page.locator('.board-nav-item').count()) === 4, '侧栏展示四块种子看板')
  const order = await page.locator('.board-nav-item strong').allTextContents()
  ok(order[0] === '全域客户经营月报' && order[1] === '员工日报周度运营' && order[2] === '投诉服务质效周报' && order[3] === '学生心理关怀周报', '四域按业务顺序排列', order.join(' / '))
  ok((await page.locator('.metric-number.is-kpi .kpi-value').first().innerText()).replace(/\s+/g, '').includes('+133.33'), 'KPI 原始增速带正号')
  const axisLabels = await page.locator('.metric-line .axis-text').allTextContents()
  ok(axisLabels.every((label) => !label.trim().startsWith('-')), '非负趋势折线无负轴刻度', axisLabels.join(','))
  const barLabels = await page.locator('.metric-bar .axis-text').allTextContents()
  ok(barLabels.includes('120') && barLabels.every((label) => !label.trim().startsWith('-')), '柱状图取易读上限且无负轴刻度', barLabels.join(','))
  ok((await page.getByRole('button', { name: /AI 解读本页/ }).count()) === 1, '管理员可见 AI 解读入口')
  ok((await page.getByRole('button', { name: '编辑看板', exact: true }).count()) === 1, '管理员可见编辑入口')
  ok((await page.getByRole('button', { name: '新建看板', exact: true }).count()) === 1, '管理员可见新建入口')
  await page.screenshot({ path: `${EVIDENCE}/desktop-customer-ops.png`, fullPage: true })

  // 其余三个域逐个从侧栏切换，验证配置数量、标题与图表加载。
  for (const row of baseline.filter((item) => item.report_type !== 'customer_ops').sort((a, b) => ['customer_ops', 'weekly_summary', 'complaint_weekly', 'psych_weekly'].indexOf(a.report_type) - ['customer_ops', 'weekly_summary', 'complaint_weekly', 'psych_weekly'].indexOf(b.report_type))) {
    const expectedCount = row.dashboard_config.widgets.length
    await page.locator('.board-nav-item', { hasText: row.schedule_name }).click()
    await waitTitle(row.schedule_name)
    await waitCards(expectedCount)
    await page.waitForTimeout(450)
    ok((await page.locator('.plot-error').count()) === 0, `${row.report_type} 无图表错误`)
    const cardClasses = await page.locator('.metric-card').evaluateAll((nodes) => nodes.map((node) => node.className))
    const expectedTypes = row.dashboard_config.widgets.map((widget) => `metric-${widget.chart_type}`)
    ok(expectedTypes.every((type, index) => cardClasses[index].includes(type)), `${row.report_type} 按配置顺序渲染组件类型`, cardClasses.join(' | '))
    const activeCount = await page.locator('.board-nav-item.active').count()
    ok(activeCount === 1, `${row.report_type} 单侧栏项激活`)
  }
  await page.screenshot({ path: `${EVIDENCE}/desktop-psych-weekly.png`, fullPage: true })

  // 回到客户经营月报，验证观察日与回到锚点。
  await page.locator('.board-nav-item', { hasText: '全域客户经营月报' }).click()
  await waitTitle('全域客户经营月报')
  await waitCards(8)
  let dataResponse = page.waitForResponse((response) => response.url().includes('/m5-08/dashboards/9/data?report_date=2026-11-30'))
  await page.locator('#observe-date').fill('2026-11-30')
  await dataResponse
  await page.waitForFunction(() => document.querySelector('.board-heading p span')?.textContent === '2026 年 11 月 30 日' && !document.querySelector('.skeleton-board') && document.querySelector('.metric-number.is-kpi .kpi-value')?.textContent?.includes('+133.33'))
  ok((await page.locator('.anchor-btn').count()) === 1, '修改观察日后出现回到演示锚点')
  ok((await page.locator('.metric-card').first().innerText()).includes('+133.33'), '同月内换观察日仍取该月口径')
  dataResponse = page.waitForResponse((response) => response.url().includes('/m5-08/dashboards/9/data?report_date=2026-11-18'))
  await page.locator('.anchor-btn').click()
  await dataResponse
  await page.waitForFunction(() => document.querySelector('.board-heading p span')?.textContent === '2026 年 11 月 18 日')
  ok((await page.locator('.anchor-btn').count()) === 0, '回到锚点后恢复原观察日')

  // 口径说明抽屉。
  await page.getByRole('button', { name: '查看指标口径说明' }).click()
  const drawer = page.getByRole('dialog')
  await drawer.waitFor({ state: 'visible' })
  const drawerText = await drawer.innerText()
  ok(drawerText.includes('customer_new_leads_mom_rate') && drawerText.includes('线索环比增速'), '口径抽屉列出指标与指标键')
  ok(drawerText.includes('只读 SQL'), '口径抽屉展示只读 SQL 原则')
  await drawer.locator('details.sql-details summary').first().click()
  const expandedDrawerText = await drawer.innerText()
  ok(/SELECT/i.test(expandedDrawerText) && expandedDrawerText.includes('%('), '展开后可读参数化 SQL 模板')
  await page.screenshot({ path: `${EVIDENCE}/desktop-explanation-drawer.png` })
  await page.keyboard.press('Escape')
  await drawer.waitFor({ state: 'detached' })

  // AI 未配置时降级，不应伪造解读或遮住真实指标。
  await page.getByRole('button', { name: /AI 解读本页/ }).click()
  await page.locator('.ai-panel.ai-unavailable').waitFor({ state: 'visible' })
  const aiText = await page.locator('.ai-panel').innerText()
  ok(aiText.includes('AI 解读暂未启用') && aiText.includes('DIFY_M5_08_API_URL'), '未配置 AI 时显示明确降级说明')
  ok((await page.locator('.metric-card').count()) === 8, 'AI 降级后 SQL 看板仍完整显示')
  await page.screenshot({ path: `${EVIDENCE}/desktop-ai-unconfigured.png` })
  await page.getByRole('button', { name: '关闭 AI 解读面板' }).click()
  await page.locator('.ai-panel').waitFor({ state: 'detached' })

  // 经理只读身份：能读四块看板，但不能编辑或新建。
  let actorResponse = page.waitForResponse((response) => response.url().endsWith('/m5-08/dashboards?page=1&page_size=100') && response.request().headers()['x-user-id'] === '2')
  await page.locator('select[aria-label="切换演示身份"]').selectOption('2')
  await actorResponse
  await page.waitForFunction(() => document.querySelector('.hero-meta .readonly-badge')?.textContent?.includes('只读视图'))
  await waitCards(8)
  ok((await page.locator('.board-nav-item').count()) === 3 && (await page.locator('.board-nav-item', { hasText: '学生心理关怀周报' }).count()) === 0, '经理只见前三块获授权看板，不含心理周报')
  ok((await page.getByRole('button', { name: '编辑看板', exact: true }).count()) === 0 && (await page.getByRole('button', { name: '新建看板', exact: true }).count()) === 0, '经理只读不显示编辑与新建')

  // 回到管理员，进入新建向导。
  actorResponse = page.waitForResponse((response) => response.url().endsWith('/m5-08/dashboards?page=1&page_size=100') && response.request().headers()['x-user-id'] === '1')
  await page.locator('select[aria-label="切换演示身份"]').selectOption('1')
  await actorResponse
  await page.waitForFunction(() => document.querySelector('.topbar .actor-control')?.textContent?.includes('系统管理员'))
  await waitCards(8)
  await page.getByRole('button', { name: '新建看板', exact: true }).click()
  const editor = page.getByRole('dialog', { name: '搭建一块新看板' })
  await editor.waitFor({ state: 'visible' })
  await editor.getByPlaceholder('例如：我的月度经营看板').fill('E2E 验收看板')
  await editor.getByPlaceholder('这块看板想回答什么问题？').fill('用于验收创建、预览、保存、更新与清理的临时看板。')
  let cards = editor.locator('.widget-editor-card')
  assert.equal(await cards.count(), 1)
  await cards.nth(0).locator('select').nth(0).selectOption('customer_new_leads_mom_rate')
  await cards.nth(0).locator('select').nth(1).selectOption('number')
  await cards.nth(0).locator('input[type=text]').nth(0).fill('E2E 线索环比')
  await editor.getByRole('button', { name: '再加一个组件' }).click()
  await editor.getByRole('button', { name: '再加一个组件' }).click()
  cards = editor.locator('.widget-editor-card')
  assert.equal(await cards.count(), 3)
  await cards.nth(1).locator('select').nth(0).selectOption('customer_signed_leads')
  await cards.nth(1).locator('select').nth(1).selectOption('bar')
  await cards.nth(1).locator('input[type=text]').nth(0).fill('E2E 新增签约')
  await cards.nth(2).locator('select').nth(0).selectOption('customer_lead_conversion_rate')
  await cards.nth(2).locator('select').nth(1).selectOption('pie')
  await cards.nth(2).locator('input[type=text]').nth(0).fill('E2E 签约转化率')
  await editor.getByRole('spinbutton').fill('180')
  ok((await editor.locator('.count-badge').innerText()).includes('3 个'), '编辑器显示三个已编排组件')
  await page.screenshot({ path: `${EVIDENCE}/desktop-editor.png` })

  // 预览只校验不落库；保存前仍只有四块。
  let previewResponse = page.waitForResponse((response) => response.url().includes('/dashboards/preview') && response.request().method() === 'POST')
  await editor.getByRole('button', { name: '预览配置' }).click()
  const previewBody = await (await previewResponse).json()
  ok(previewBody.code === 0 && previewBody.data.persisted === false && previewBody.data.confirmed === false, '预览返回未持久化、未确认状态')
  await editor.getByText('配置已通过服务端校验，尚未写入').waitFor({ state: 'visible' })
  const previewOrder = await editor.locator('.preview-widget-list .preview-widget-name strong').allTextContents()
  ok(previewOrder.join('|') === 'E2E 线索环比|E2E 新增签约|E2E 签约转化率', '预览按编排顺序展示', previewOrder.join('|'))
  ok((await listRows()).length === 4, '预览后数据库仍为四块看板')
  await page.screenshot({ path: `${EVIDENCE}/desktop-editor-preview.png` })

  // 确认创建。
  let createResponse = page.waitForResponse((response) => /\/m5-08\/dashboards$/.test(new URL(response.url()).pathname) && response.request().method() === 'POST')
  await editor.getByRole('button', { name: '确认并创建看板' }).click()
  const createBody = await (await createResponse).json()
  ok(createBody.code === 0 && createBody.data.id > 8, '创建接口成功并回读新看板', JSON.stringify(createBody).slice(0, 220))
  created.id = createBody.data.id
  await editor.waitFor({ state: 'detached' })
  await waitTitle('E2E 验收看板')
  await waitCards(3)
  await page.waitForTimeout(500)
  ok((await page.locator('.board-nav-item').count()) === 5, '创建后侧栏回读五块看板')
  const createdCards = await page.locator('.metric-card').evaluateAll((nodes) => nodes.map((node) => ({ cls: node.className, text: node.textContent.replace(/\s+/g, ' ').trim() })))
  ok(createdCards[0].cls.includes('metric-number') && createdCards[0].text.includes('+133.33%'), '新建 KPI 真实回读')
  ok(createdCards[1].cls.includes('metric-bar') && createdCards[1].text.includes('12条'), '新建柱状组件真实回读')
  ok(createdCards[2].cls.includes('metric-pie') && createdCards[2].text.includes('21.43%'), '新建环形组件真实回读')
  const createdRow = (await listRows()).find((row) => row.id === created.id)
  const createdConfig = typeof createdRow.dashboard_config === 'string' ? JSON.parse(createdRow.dashboard_config) : createdRow.dashboard_config
  ok(createdConfig.title === 'E2E 验收看板' && createdConfig.widgets.length === 3 && createdConfig.refresh_interval_seconds === 180, '数据库回读标题、组件数、刷新间隔')
  ok(createdConfig.widgets.map((widget) => widget.metric_key).join('|') === 'customer_new_leads_mom_rate|customer_signed_leads|customer_lead_conversion_rate', '数据库回读组件绑定顺序')
  ok(createdConfig.widgets.map((widget) => widget.chart_type).join('|') === 'number|bar|pie', '数据库回读图表类型')
  ok(createdRow.config_kind === 'dashboard' && createdRow.status === 1, '数据库行以 dashboard 配置类型隔离')
  await page.screenshot({ path: `${EVIDENCE}/desktop-created-dashboard.png`, fullPage: true })

  // 编辑自定义看板：重排 + 改标题 + 刷新间隔。
  await page.getByRole('button', { name: '编辑看板', exact: true }).click()
  const edit = page.getByRole('dialog', { name: '调整看板配置' })
  await edit.waitFor({ state: 'visible' })
  await edit.getByPlaceholder('例如：我的月度经营看板').fill('E2E 验收看板（已更新）')
  await edit.locator('.widget-editor-card').nth(0).getByRole('button', { name: '下移组件' }).click()
  await edit.getByRole('spinbutton').fill('60')
  previewResponse = page.waitForResponse((response) => response.url().includes('/dashboards/preview') && response.request().method() === 'POST')
  await edit.getByRole('button', { name: '预览配置' }).click()
  await previewResponse
  await edit.getByText('配置已通过服务端校验，尚未写入').waitFor({ state: 'visible' })
  const editPreviewOrder = await edit.locator('.preview-widget-list .preview-widget-name strong').allTextContents()
  ok(editPreviewOrder.join('|') === 'E2E 新增签约|E2E 线索环比|E2E 签约转化率', '更新预览反映重排', editPreviewOrder.join('|'))
  let updateResponse = page.waitForResponse((response) => response.url().includes(`/m5-08/dashboards/${created.id}`) && response.request().method() === 'PUT')
  await edit.getByRole('button', { name: '确认并更新看板' }).click()
  const updateBody = await (await updateResponse).json()
  ok(updateBody.code === 0, '更新接口成功')
  await edit.waitFor({ state: 'detached' })
  await waitTitle('E2E 验收看板（已更新）')
  await waitCards(3)
  await page.waitForTimeout(550)
  const afterUpdateCards = await page.locator('.metric-card').evaluateAll((nodes) => nodes.map((node) => ({ cls: node.className, text: node.textContent.replace(/\s+/g, ' ').trim() })))
  ok(afterUpdateCards[0].cls.includes('metric-bar') && afterUpdateCards[0].text.includes('12条'), '重排后首卡变为签约柱状图')
  ok(afterUpdateCards[1].cls.includes('metric-number') && afterUpdateCards[1].text.includes('+133.33%'), '重排后第二卡为环比 KPI')
  const afterUpdateRow = (await listRows()).find((row) => row.id === created.id)
  const afterUpdateConfig = typeof afterUpdateRow.dashboard_config === 'string' ? JSON.parse(afterUpdateRow.dashboard_config) : afterUpdateRow.dashboard_config
  ok(afterUpdateConfig.title === 'E2E 验收看板（已更新）' && afterUpdateConfig.refresh_interval_seconds === 60, '数据库回读更新后的标题与刷新间隔')
  ok(afterUpdateConfig.widgets.map((widget) => widget.metric_key).join('|') === 'customer_signed_leads|customer_new_leads_mom_rate|customer_lead_conversion_rate', '数据库回读重排结果')
  ok((await page.locator('.auto-toggle').innerText()).includes('每 1 分钟自动刷新'), '更新后控制条展示新刷新节奏')
  await page.screenshot({ path: `${EVIDENCE}/desktop-updated-dashboard.png`, fullPage: true })

  // 响应式：桌面/平板/手机均无整页横向溢出，窄屏保留指标与顺序。
  for (const width of [1024, 768, 390]) {
    await page.setViewportSize({ width, height: width <= 390 ? 844 : 1000 })
    await page.waitForTimeout(350)
    const layout = await page.evaluate(() => ({
      overflow: document.documentElement.scrollWidth - document.documentElement.clientWidth,
      cards: document.querySelectorAll('.metric-card').length,
      bodyWidth: document.body.getBoundingClientRect().width,
      sidebar: !!document.querySelector('.sidebar'),
    }))
    ok(layout.overflow <= 1 && layout.cards === 3 && layout.sidebar, `视口 ${width}px 无横向溢出并保留三卡`, JSON.stringify(layout))
    if (width === 390) await page.screenshot({ path: `${EVIDENCE}/mobile-updated-dashboard.png`, fullPage: true })
  }

  // 自定义看板不应出现在调度列表；看板生成行不进入 APScheduler。
  const schedules = await apiGet('/schedules?actor_id=1&page=1&page_size=100')
  ok(!schedules.items.some((row) => Number(row.id) === created.id), '看板行不出现在报告调度列表')
  const health = await (await page.request.get('http://127.0.0.1:8005/health')).json()
  ok(health.data.report_scheduler.running === true && health.data.report_scheduler.job_count === 2, '看板写入不改变既有 APScheduler 调度任务数')

  ok(consoleErrors.length === 0, '浏览器控制台无错误', consoleErrors.join(' | '))
  ok(failedRequests.length === 0, '没有失败的网络请求', failedRequests.join(' | '))
  writeFileSync(`${EVIDENCE}/e2e-result.json`, JSON.stringify({ checks: checks.length, createdId: created.id, consoleErrors, failedRequests, abortedRequests, passed: checks }, null, 2))
  console.log(`E2E OK checks=${checks.length} createdId=${created.id}`)
} finally {
  // 只清理由本脚本创建且名称匹配的测试看板。
  if (created.id != null) {
    const removed = cleanup('delete', String(created.id))
    console.log('cleanup', removed.stdout.trim(), removed.stderr.trim())
  }
  await browser.close()
}
