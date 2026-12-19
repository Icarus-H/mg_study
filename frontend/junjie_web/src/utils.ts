import type { ChartType, Period, ReportType } from './types'

export const REPORT_META: Record<
  ReportType,
  { short: string; full: string; cadence: string; color: string; soft: string; glyph: string }
> = {
  customer_ops: {
    short: '客户经营',
    full: '全域客户经营',
    cadence: '自然月',
    color: '#0f7b8f',
    soft: '#e4f4f5',
    glyph: '客',
  },
  weekly_summary: {
    short: '员工日报',
    full: '员工日报周度运营',
    cadence: '自然周',
    color: '#3467d6',
    soft: '#eaf0ff',
    glyph: '报',
  },
  complaint_weekly: {
    short: '投诉服务',
    full: '投诉服务质效',
    cadence: '自然周',
    color: '#bd6534',
    soft: '#fff1e7',
    glyph: '诉',
  },
  psych_weekly: {
    short: '心理关怀',
    full: '学生心理关怀',
    cadence: '自然周',
    color: '#7a5bbd',
    soft: '#f1edfb',
    glyph: '心',
  },
}

export const REPORT_ORDER: ReportType[] = [
  'customer_ops',
  'weekly_summary',
  'complaint_weekly',
  'psych_weekly',
]

/** 本地验收数据中最适合观察各域全貌的自然周期锚点；可随时用日期选择器覆盖。 */
export const OBSERVATION_DATES: Record<ReportType, string> = {
  customer_ops: '2026-11-18',
  weekly_summary: '2026-11-08',
  complaint_weekly: '2026-11-29',
  psych_weekly: '2026-12-13',
}

export const CHART_LABELS: Record<ChartType, string> = {
  number: '指标卡',
  line: '趋势线',
  bar: '柱状图',
  pie: '环形占比',
  table: '明细表',
}

export const CHART_EN: Record<ChartType, string> = {
  number: 'KPI',
  line: 'TREND',
  bar: 'BARS',
  pie: 'SHARE',
  table: 'TABLE',
}

export function isGrowthMetric(metricKey: string): boolean {
  return /(?:mom_change_rate|new_leads_mom_rate|rate_wow)$/.test(metricKey)
}

export function isPercentLike(unit: string): boolean {
  return unit === '%' || unit === '百分点' || unit === 'pp'
}

export function numberOrNull(value: unknown): number | null {
  if (value === null || value === undefined || value === '') return null
  const numeric = typeof value === 'number' ? value : Number(value)
  return Number.isFinite(numeric) ? numeric : null
}

function compactNumber(numeric: number, maximumFractionDigits = 2): string {
  return numeric.toLocaleString('zh-CN', {
    useGrouping: true,
    minimumFractionDigits: 0,
    maximumFractionDigits,
  })
}

export interface ValueParts {
  prefix: string
  number: string
  suffix: string
  full: string
  numeric: number | null
}

export function formatValueParts(value: unknown, unit: string, metricKey: string): ValueParts {
  const numeric = numberOrNull(value)
  if (numeric === null) return { prefix: '', number: '—', suffix: '', full: '暂无数据', numeric: null }
  const signed = isGrowthMetric(metricKey)
  const prefix = signed && numeric > 0 ? '+' : ''
  const suffix = unit === '百分点' ? 'pp' : unit
  const text = compactNumber(numeric)
  const full = unit === '百分点' ? `${prefix}${text} 个百分点` : `${prefix}${text}${unit}`
  return { prefix, number: text, suffix, full, numeric }
}

export function formatValue(value: unknown, unit: string, metricKey: string): string {
  return formatValueParts(value, unit, metricKey).full
}

export function axisNumber(value: number): string {
  const abs = Math.abs(value)
  if (abs >= 10000) return `${compactNumber(value / 1000, 0)}k`
  if (abs >= 100) return compactNumber(value, 0)
  return compactNumber(value, abs < 10 && !Number.isInteger(value) ? 1 : 0)
}

export function clamp(value: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, value))
}

export function isIsoDate(value: string): boolean {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(value)) return false
  const date = utcFromIso(value)
  return !Number.isNaN(date.getTime()) && isoFromUtc(date) === value
}

export function todayIso(): string {
  const now = new Date()
  const y = now.getFullYear()
  const m = String(now.getMonth() + 1).padStart(2, '0')
  const d = String(now.getDate()).padStart(2, '0')
  return `${y}-${m}-${d}`
}

function isoFromUtc(date: Date): string {
  return `${date.getUTCFullYear()}-${String(date.getUTCMonth() + 1).padStart(2, '0')}-${String(date.getUTCDate()).padStart(2, '0')}`
}

function utcFromIso(value: string): Date {
  const [year, month, day] = value.split('-').map(Number)
  return new Date(Date.UTC(year, month - 1, day))
}

export function addDays(value: string, days: number): string {
  const date = utcFromIso(value)
  date.setUTCDate(date.getUTCDate() + days)
  return isoFromUtc(date)
}

export function shiftMonths(value: string, months: number): string {
  const [year, month, day] = value.split('-').map(Number)
  const totalMonths = year * 12 + (month - 1) + months
  const targetYear = Math.floor(totalMonths / 12)
  const targetMonth = ((totalMonths % 12) + 12) % 12
  const lastDay = new Date(Date.UTC(targetYear, targetMonth + 1, 0)).getUTCDate()
  return `${targetYear}-${String(targetMonth + 1).padStart(2, '0')}-${String(Math.min(day, lastDay)).padStart(2, '0')}`
}

/** 返回升序的 n 个周期锚点，最后一项为当前观察日。 */
export function historyDates(reportDate: string, reportType: ReportType, count = 6): string[] {
  const dates: string[] = []
  for (let offset = count - 1; offset >= 0; offset -= 1) {
    dates.push(
      reportType === 'customer_ops' ? shiftMonths(reportDate, -offset) : addDays(reportDate, -7 * offset),
    )
  }
  return dates
}

export function periodShortLabel(period: Period, reportType: ReportType): string {
  const start = String(period.start_date || '')
  if (!/^\d{4}-\d{2}-\d{2}$/.test(start)) return ''
  if (reportType === 'customer_ops') return `${start.slice(0, 4)}.${start.slice(5, 7)}`
  return `${start.slice(5, 7)}/${start.slice(8, 10)}`
}

export function periodFullLabel(period: Period, reportType: ReportType): string {
  const start = String(period.start_date || '')
  const end = String(period.end_date || '')
  if (!/^\d{4}-\d{2}-\d{2}$/.test(start)) return ''
  if (reportType === 'customer_ops') return `${start.slice(0, 4)} 年 ${Number(start.slice(5, 7))} 月`
  return `${start.slice(5, 7)}.${start.slice(8, 10)} – ${end.slice(5, 7)}.${end.slice(8, 10)}`
}

export function fullDateLabel(value: string): string {
  if (!isIsoDate(value)) return value
  return `${value.slice(0, 4)} 年 ${Number(value.slice(5, 7))} 月 ${Number(value.slice(8, 10))} 日`
}

export function rangeLabel(period: Period | undefined): string {
  if (!period?.start_date || !period?.end_date) return '—'
  return `${String(period.start_date).replaceAll('-', '.')} — ${String(period.end_date).replaceAll('-', '.')}`
}

export function refreshedAtLabel(value: string | undefined): string {
  if (!value) return '—'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  return date.toLocaleTimeString('zh-CN', { hour12: false, hour: '2-digit', minute: '2-digit', second: '2-digit' })
}
