import { afterEach, describe, expect, it, vi } from 'vitest'
import { api, dashboardPayload } from './api'
import type { DashboardConfig } from './types'

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('看板保存载荷', () => {
  it('剥离读回的 schema 版本元数据，只发送后端声明的可编辑字段', () => {
    const stored: DashboardConfig = {
      title: '  自定义周看板  ',
      description: '  关注提交与风险  ',
      report_type: 'weekly_summary',
      schema_version: 'junjie.m5-08.dashboard.v1',
      registry_schema_version: 'junjie.m5-08.metrics.v1',
      filters: ['report_date'],
      refresh_interval_seconds: 300.9,
      widgets: [
        { widget_id: 'submitted', title: '  本周已提交  ', metric_key: 'weekly_submitted_count', chart_type: 'number', description: '  人次  ' },
        { widget_id: 'trend', title: '提交率走势', metric_key: 'weekly_submission_rate', chart_type: 'line', description: '' },
      ],
    }
    const payload = dashboardPayload(stored)
    expect(Object.keys(payload).sort()).toEqual(['description', 'filters', 'refresh_interval_seconds', 'report_type', 'title', 'widgets'])
    expect(payload.title).toBe('自定义周看板')
    expect(payload.description).toBe('关注提交与风险')
    expect(payload.refresh_interval_seconds).toBe(300)
    expect(payload.filters).toEqual(['report_date'])
    expect(payload.widgets[0].title).toBe('本周已提交')
    expect(payload.widgets[0].description).toBe('人次')
    expect(payload).not.toHaveProperty('schema_version')
    expect(payload).not.toHaveProperty('registry_schema_version')
    expect(payload.widgets[0]).not.toHaveProperty('report_type')
  })

  it('不修改调用方传入的草稿对象', () => {
    const draft: DashboardConfig = {
      title: ' 原值 ',
      description: '',
      report_type: 'customer_ops',
      filters: ['report_date'],
      refresh_interval_seconds: 60,
      widgets: [{ widget_id: 'w1', title: ' 线索 ', metric_key: 'customer_total_leads', chart_type: 'line', description: '' }],
    }
    const payload = dashboardPayload(draft)
    expect(payload).not.toBe(draft)
    expect(draft.title).toBe(' 原值 ')
    expect(draft.widgets[0].title).toBe(' 线索 ')
  })
})

describe('报告接口会话鉴权', () => {
  it('受保护请求只携带统一会话令牌，不发送自报用户编号', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(
        JSON.stringify({
          code: 0,
          message: 'ok',
          data: {
            items: [],
            total: 0,
            page: 1,
            page_size: 100,
            pages: 0,
            viewer: { id: 1, real_name: '测试管理员', department: '测试部门', role_code: 'admin' },
          },
        }),
        { status: 200, headers: { 'Content-Type': 'application/json' } },
      ),
    )
    vi.stubGlobal('fetch', fetchMock)
    const result = await api.dashboards('  session-value  ')
    const [url, init] = fetchMock.mock.calls[0]
    expect(String(url)).toBe('/api/junjie/report/m5-08/dashboards?page=1&page_size=100')
    expect(init.headers['X-Session-Token']).toBe('session-value')
    expect(init.headers).not.toHaveProperty('X-User-Id')
    expect(result.viewer.role_code).toBe('admin')
  })

  it('写操作同样走会话令牌，身份不放入请求体', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ code: 0, message: 'ok', data: {} }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      }),
    )
    vi.stubGlobal('fetch', fetchMock)
    const draft: DashboardConfig = {
      title: '看板',
      description: '',
      report_type: 'customer_ops',
      filters: ['report_date'],
      refresh_interval_seconds: 60,
      widgets: [{ widget_id: 'w1', title: '线索', metric_key: 'customer_total_leads', chart_type: 'line', description: '' }],
    }
    await api.createDashboard('mock_admin', draft)
    const [, init] = fetchMock.mock.calls[0]
    expect(init.method).toBe('POST')
    expect(init.headers['X-Session-Token']).toBe('mock_admin')
    expect(init.headers).not.toHaveProperty('X-User-Id')
    expect(JSON.parse(init.body)).not.toHaveProperty('actor_id')
    expect(JSON.parse(init.body)).not.toHaveProperty('user_id')
  })
})
