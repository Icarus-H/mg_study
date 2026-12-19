import { describe, expect, it } from 'vitest'
import type { Period } from './types'
import {
  addDays,
  axisNumber,
  formatValue,
  formatValueParts,
  fullDateLabel,
  historyDates,
  isGrowthMetric,
  isIsoDate,
  isPercentLike,
  numberOrNull,
  periodFullLabel,
  periodShortLabel,
  rangeLabel,
  shiftMonths,
} from './utils'

describe('展示数字保持原值、不截断', () => {
  it('带正负号展示环比与周环比，并保留两位小数', () => {
    expect(formatValueParts(133.33, '%', 'customer_new_leads_mom_rate')).toMatchObject({ prefix: '+', number: '133.33', suffix: '%', full: '+133.33%' })
    expect(formatValueParts(-12.5, '百分点', 'weekly_submission_rate_wow')).toMatchObject({ prefix: '', number: '-12.5', suffix: 'pp', full: '-12.5 个百分点' })
    expect(formatValueParts(0, '%', 'complaint_mom_change_rate').prefix).toBe('')
    expect(isGrowthMetric('weekly_submission_rate_wow')).toBe(true)
    expect(isGrowthMetric('customer_lead_conversion_rate')).toBe(false)
    expect(formatValueParts(51.95, '%', 'weekly_submission_rate').full).toBe('51.95%')
  })

  it('不把普通占比或均值误加增长符号', () => {
    expect(formatValueParts(45.45, '%', 'complaint_satisfaction_avg').prefix).toBe('')
    expect(formatValueParts(31.04, '天', 'customer_avg_conversion_days').full).toBe('31.04天')
    expect(formatValueParts(120, '次', 'customer_follow_up_count').full).toBe('120次')
  })

  it('空值与非法数字显示占位，不伪造 0', () => {
    expect(formatValueParts(null, '%', 'complaint_mom_change_rate').full).toBe('暂无数据')
    expect(formatValueParts(undefined, '条', 'x').full).toBe('暂无数据')
    expect(formatValueParts(Number.NaN, '条', 'x').full).toBe('暂无数据')
    expect(formatValue('', '条', 'x')).toBe('暂无数据')
    expect(numberOrNull('0')).toBe(0)
    expect(numberOrNull('abc')).toBeNull()
    expect(numberOrNull(null)).toBeNull()
  })

  it('格式化坐标轴与单位别名', () => {
    expect(axisNumber(100.6)).toBe('101')
    expect(axisNumber(3.14159)).toBe('3.1')
    expect(axisNumber(12000)).toBe('12k')
    expect(axisNumber(1)).toBe('1')
    expect(isPercentLike('%')).toBe(true)
    expect(isPercentLike('百分点')).toBe(true)
    expect(isPercentLike('天')).toBe(false)
  })
})

describe('观察日与自然周期', () => {
  it('严格校验 ISO 日期，拒绝被自动进位的假日期', () => {
    expect(isIsoDate('2026-11-08')).toBe(true)
    expect(isIsoDate('2026-02-29')).toBe(false)
    expect(isIsoDate('2026-02-31')).toBe(false)
    expect(isIsoDate('2026-13-01')).toBe(false)
    expect(isIsoDate('2026-1-8')).toBe(false)
    expect(isIsoDate('')).toBe(false)
  })

  it('日期增减跨月、跨年且保留本地观察日语义', () => {
    expect(addDays('2026-11-08', -7)).toBe('2026-11-01')
    expect(addDays('2026-12-28', 7)).toBe('2027-01-04')
    expect(shiftMonths('2026-11-18', -5)).toBe('2026-06-18')
    expect(shiftMonths('2026-01-31', 1)).toBe('2026-02-28')
    expect(shiftMonths('2026-03-31', -1)).toBe('2026-02-28')
    expect(shiftMonths('2026-12-31', 2)).toBe('2027-02-28')
  })

  it('趋势固定请求六个周期，顺序从早到晚，且不越过当前观察日', () => {
    expect(historyDates('2026-11-08', 'weekly_summary', 6)).toEqual([
      '2026-10-04', '2026-10-11', '2026-10-18', '2026-10-25', '2026-11-01', '2026-11-08',
    ])
    expect(historyDates('2026-11-18', 'customer_ops', 6)).toEqual([
      '2026-06-18', '2026-07-18', '2026-08-18', '2026-09-18', '2026-10-18', '2026-11-18',
    ])
    expect(historyDates('2026-12-13', 'psych_weekly', 6)).toEqual([
      '2026-11-08', '2026-11-15', '2026-11-22', '2026-11-29', '2026-12-06', '2026-12-13',
    ])
  })

  it('周期标签反映自然周与自然月口径', () => {
    const week: Period = { start_date: '2026-11-02', end_date: '2026-11-08' }
    const month: Period = { start_date: '2026-11-01', end_date: '2026-11-30' }
    expect(periodShortLabel(week, 'weekly_summary')).toBe('11/02')
    expect(periodShortLabel(month, 'customer_ops')).toBe('2026.11')
    expect(periodShortLabel({ start_date: '' }, 'weekly_summary')).toBe('')
    expect(periodFullLabel(week, 'complaint_weekly')).toBe('11.02 – 11.08')
    expect(periodFullLabel(month, 'customer_ops')).toBe('2026 年 11 月')
    expect(rangeLabel(week)).toBe('2026.11.02 — 2026.11.08')
    expect(rangeLabel(undefined)).toBe('—')
    expect(fullDateLabel('2026-11-08')).toBe('2026 年 11 月 8 日')
    expect(fullDateLabel('invalid')).toBe('invalid')
  })
})
