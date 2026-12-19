export type ReportType = 'customer_ops' | 'weekly_summary' | 'complaint_weekly' | 'psych_weekly'
export type ChartType = 'number' | 'line' | 'bar' | 'pie' | 'table'

export interface Actor {
  id: number
  real_name: string
  department: string
  role_code: 'admin' | 'manager' | string
  role_name: string
}

export interface WorkspaceSetup {
  actors: Actor[]
  report_types: ReportType[]
  chart_types: ChartType[]
  max_widgets: number
  ai_summary_available: boolean
  auth_note: string
}

export interface Widget {
  widget_id: string
  title: string
  metric_key: string
  chart_type: ChartType
  description: string
}

export interface DashboardConfig {
  title: string
  description: string
  report_type: ReportType
  widgets: Widget[]
  filters: ['report_date'] | string[]
  refresh_interval_seconds: number
  schema_version?: string
  registry_schema_version?: string
}

export interface DashboardRow {
  id: number
  report_type: ReportType
  schedule_name: string
  config_kind: 'dashboard'
  dashboard_config: DashboardConfig
  create_time?: string
  update_time?: string
}

export interface DashboardList {
  items: DashboardRow[]
  total: number
  page: number
  page_size: number
  pages: number
  viewer: {
    id: number
    real_name: string
    department: string | null
    role_code: string | null
  }
}

export interface MetricSpec {
  metric_key: string
  report_type: ReportType
  label: string
  unit: string
  description: string
  formula: string
  source_tables: string[]
  params: string[]
  value_mode: string
  sql_template: string
}

export interface RegistryResponse {
  schema_version: string
  total: number
  metrics: MetricSpec[]
}

export interface Period {
  report_type?: string
  report_date?: string
  window_type?: string
  start_date: string
  end_date: string
  start_at?: string
  end_at?: string
  prev_start_date?: string
  prev_end_date?: string
  timezone?: string
  [key: string]: unknown
}

export interface EvaluatedMetric extends Omit<MetricSpec, 'report_type'> {
  value: number | string | null
  time_range?: string
  widget_id?: string
  widget_title?: string
  chart_type?: ChartType
}

export interface DashboardEvaluation {
  dashboard: {
    id: number
    title: string
    description: string
    report_type: ReportType
    widgets: Widget[]
    filters: string[]
    refresh_interval_seconds: number
  }
  report_date: string
  period: Period
  metrics: EvaluatedMetric[]
  refreshed_at: string
}

export interface MetricEvaluation {
  registry_schema_version: string
  report_type: ReportType
  report_date: string
  period: Period
  metrics: EvaluatedMetric[]
}

export interface SeriesPoint {
  date: string
  value: number | null
  shortLabel: string
  fullLabel: string
}

export interface PreviewResult {
  persisted: false
  confirmed: false
  requires_confirmation: true
  config: DashboardConfig
  widget_metrics: MetricSpec[]
  next_action: string
}

export interface SummaryResponse {
  available: true
  summary: string
  dashboard_id: number
  report_date: string
  period: Period
  triggered_at: string
  workflow_run_id?: string
  elapsed_time?: number
  total_tokens?: number
}
