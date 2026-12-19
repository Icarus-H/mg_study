import { useEffect, useMemo, useState } from 'react'
import { api, ApiError } from '../api'
import type {
  ChartType,
  DashboardConfig,
  DashboardRow,
  MetricSpec,
  PreviewResult,
  ReportType,
  Widget,
} from '../types'
import {
  CHART_LABELS,
  formatValue,
  isPercentLike,
  REPORT_META,
  REPORT_ORDER,
} from '../utils'
import { Icon } from './Icons'

interface EditorModalProps {
  mode: 'create' | 'edit'
  sessionToken: string
  dashboardId: number | null
  initial: DashboardConfig | null
  registry: MetricSpec[]
  onClose: () => void
  onSaved: (row: DashboardRow, mode: 'create' | 'edit') => void
}

const CHART_TYPES: ChartType[] = ['number', 'line', 'bar', 'pie', 'table']
const REFRESH_PRESETS = [0, 60, 300, 600, 1800]

function prettyRefresh(seconds: number): string {
  if (seconds === 0) return '仅手动'
  if (seconds < 60) return `${seconds} 秒`
  if (seconds % 3600 === 0) return `${seconds / 3600} 小时`
  return `${seconds / 60} 分钟`
}

function defaultWidget(metric: MetricSpec, widgetId: string, chartType: ChartType = 'line'): Widget {
  const safeChart = chartType === 'pie' && !isPercentLike(metric.unit) ? 'number' : chartType
  return {
    widget_id: widgetId,
    title: metric.label,
    metric_key: metric.metric_key,
    chart_type: safeChart,
    description: metric.description,
  }
}

function normalizeInitial(initial: DashboardConfig): DashboardConfig {
  return {
    title: initial.title,
    description: initial.description ?? '',
    report_type: initial.report_type,
    widgets: initial.widgets.map((widget) => ({ ...widget })),
    filters: ['report_date'],
    refresh_interval_seconds: initial.refresh_interval_seconds ?? 300,
  }
}

function makeWidgetId(used: Set<string>): string {
  let index = 0
  let candidate = ''
  do {
    index += 1
    candidate = `widget-${Date.now().toString(36)}-${index}`
  } while (used.has(candidate))
  return candidate
}

export function EditorModal({ mode, sessionToken, dashboardId, initial, registry, onClose, onSaved }: EditorModalProps) {
  const [draft, setDraft] = useState<DashboardConfig>(() =>
    initial
      ? normalizeInitial(initial)
      : {
          title: '我的自定义经营看板',
          description: '从已注册指标中挑选组件，按自己的关注顺序观察变化。',
          report_type: 'customer_ops',
          widgets: [],
          filters: ['report_date'],
          refresh_interval_seconds: 300,
        },
  )
  const [step, setStep] = useState<'edit' | 'preview'>('edit')
  const [preview, setPreview] = useState<PreviewResult | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const typeMetrics = useMemo(
    () => registry.filter((metric) => metric.report_type === draft.report_type),
    [registry, draft.report_type],
  )

  useEffect(() => {
    if (draft.widgets.length === 0 && typeMetrics.length > 0) {
      setDraft((current) => ({
        ...current,
        widgets: [defaultWidget(typeMetrics[0], makeWidgetId(new Set()))],
      }))
    }
  }, [draft.widgets.length, typeMetrics])

  useEffect(() => {
    const previousOverflow = document.body.style.overflow
    document.body.style.overflow = 'hidden'
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && !busy) onClose()
    }
    window.addEventListener('keydown', onKeyDown)
    return () => {
      document.body.style.overflow = previousOverflow
      window.removeEventListener('keydown', onKeyDown)
    }
  }, [busy, onClose])

  function patchDraft(patch: Partial<DashboardConfig>) {
    setDraft((current) => ({ ...current, ...patch }))
    setPreview(null)
    setError(null)
  }

  function changeType(nextType: ReportType) {
    if (nextType === draft.report_type) return
    const first = registry.find((metric) => metric.report_type === nextType)
    setStep('edit')
    setPreview(null)
    setError(null)
    setDraft((current) => ({
      ...current,
      report_type: nextType,
      widgets: first ? [defaultWidget(first, makeWidgetId(new Set(current.widgets.map((w) => w.widget_id))), 'line')] : [],
    }))
  }

  function updateWidget(widgetId: string, patch: Partial<Widget>) {
    patchDraft({ widgets: draft.widgets.map((widget) => (widget.widget_id === widgetId ? { ...widget, ...patch } : widget)) })
  }

  function changeWidgetMetric(widget: Widget, nextKey: string) {
    const nextMetric = typeMetrics.find((metric) => metric.metric_key === nextKey)
    if (!nextMetric) return
    const previousMetric = typeMetrics.find((metric) => metric.metric_key === widget.metric_key)
    const titleWasAuto = !widget.title.trim() || widget.title === previousMetric?.label
    const chartType = widget.chart_type === 'pie' && !isPercentLike(nextMetric.unit) ? 'number' : widget.chart_type
    updateWidget(widget.widget_id, {
      metric_key: nextKey,
      title: titleWasAuto ? nextMetric.label : widget.title,
      description: nextMetric.description,
      chart_type: chartType,
    })
  }

  function moveWidget(index: number, direction: -1 | 1) {
    const target = index + direction
    if (target < 0 || target >= draft.widgets.length) return
    const widgets = [...draft.widgets]
    ;[widgets[index], widgets[target]] = [widgets[target], widgets[index]]
    patchDraft({ widgets })
  }

  function removeWidget(index: number) {
    if (draft.widgets.length <= 1) return
    patchDraft({ widgets: draft.widgets.filter((_, item) => item !== index) })
  }

  function addWidget() {
    if (draft.widgets.length >= 24 || typeMetrics.length === 0) return
    const used = new Set(draft.widgets.map((widget) => widget.metric_key))
    const nextMetric = typeMetrics.find((metric) => !used.has(metric.metric_key))
    if (!nextMetric) return
    const cycle: ChartType[] = ['bar', 'line', 'number', 'table']
    const chartType = cycle[draft.widgets.length % cycle.length]
    setStep('edit')
    setPreview(null)
    setError(null)
    setDraft((current) => ({
      ...current,
      widgets: [...current.widgets, defaultWidget(nextMetric, makeWidgetId(new Set(current.widgets.map((w) => w.widget_id))), chartType)],
    }))
  }

  function localValidation(): string | null {
    if (!draft.title.trim()) return '请填写看板标题'
    if (draft.widgets.length === 0) return '至少保留一个指标组件'
    if (draft.widgets.some((widget) => !widget.title.trim())) return '每个组件都需要标题'
    if (!Number.isInteger(draft.refresh_interval_seconds) || draft.refresh_interval_seconds < 0 || draft.refresh_interval_seconds > 86400) {
      return '自动刷新间隔需为 0–86400 之间的整数秒'
    }
    return null
  }

  async function handlePreview() {
    const problem = localValidation()
    if (problem) {
      setError(problem)
      return
    }
    setBusy(true)
    setError(null)
    try {
      const result = await api.previewDashboard(sessionToken, draft)
      setPreview(result)
      setStep('preview')
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : '预览校验失败，请稍后重试')
    } finally {
      setBusy(false)
    }
  }

  async function handleSave() {
    if (!preview) return
    setBusy(true)
    setError(null)
    try {
      const row =
        mode === 'create'
          ? await api.createDashboard(sessionToken, draft)
          : await api.updateDashboard(sessionToken, dashboardId as number, draft)
      onSaved(row, mode)
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : '保存看板失败，请稍后重试')
    } finally {
      setBusy(false)
    }
  }

  const usedMetrics = new Set(draft.widgets.map((widget) => widget.metric_key))
  const errorBox = error && (
    <div className="inline-error" role="alert">
      <Icon name="warning" size={17} />
      <span>{error}</span>
    </div>
  )

  return (
    <div
      className="modal-backdrop"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget && !busy) onClose()
      }}
    >
      <section className="editor-modal" role="dialog" aria-modal="true" aria-labelledby="editor-heading">
        <header className="editor-header">
          <div>
            <span className="eyebrow">M5-08 · BOARD STUDIO</span>
            <h2 id="editor-heading">{mode === 'create' ? '搭建一块新看板' : '调整看板配置'}</h2>
          </div>
          <button type="button" className="icon-btn" onClick={onClose} disabled={busy} aria-label="关闭编辑器">
            <Icon name="close" />
          </button>
        </header>
        <div className="editor-steps" aria-label="编辑步骤">
          <span className={step === 'edit' ? 'active' : 'done'}><b>01</b> 配置组件</span>
          <i />
          <span className={step === 'preview' ? 'active' : ''}><b>02</b> 预览确认</span>
        </div>

        {step === 'edit' ? (
          <div className="editor-body">
            <section className="form-section">
              <div className="form-section-title"><h3>基本信息</h3><span>先确定看板服务哪个业务域</span></div>
              <div className="field-grid">
                <label className="form-field wide">
                  <span>看板标题 <em>必填</em></span>
                  <input
                    type="text"
                    value={draft.title}
                    maxLength={128}
                    autoFocus
                    placeholder="例如：我的月度经营看板"
                    onChange={(event) => patchDraft({ title: event.target.value })}
                  />
                </label>
                <label className="form-field wide">
                  <span>一句话说明 <small>{draft.description.length}/500</small></span>
                  <textarea
                    rows={2}
                    value={draft.description}
                    maxLength={500}
                    placeholder="这块看板想回答什么问题？"
                    onChange={(event) => patchDraft({ description: event.target.value })}
                  />
                </label>
              </div>
              <fieldset className="domain-picker">
                <legend>数据域</legend>
                {REPORT_ORDER.map((type) => {
                  const meta = REPORT_META[type]
                  const available = registry.some((metric) => metric.report_type === type)
                  return (
                    <button
                      key={type}
                      type="button"
                      disabled={!available}
                      className={`domain-choice ${draft.report_type === type ? 'selected' : ''}`}
                      style={{ ['--choice-color' as string]: meta.color, ['--choice-soft' as string]: meta.soft }}
                      onClick={() => changeType(type)}
                    >
                      <span className="domain-glyph">{meta.glyph}</span>
                      <span><strong>{meta.full}</strong><small>{meta.cadence} · {registry.filter((metric) => metric.report_type === type).length} 项已注册指标</small></span>
                      {draft.report_type === type && <Icon name="check" size={16} />}
                    </button>
                  )
                })}
              </fieldset>
              <p className="form-hint"><Icon name="info" size={14} />切换数据域会按该域的已注册指标重置组件列表。</p>
            </section>

            <section className="form-section">
              <div className="form-section-title">
                <h3>组件编排 <span className="count-badge">{draft.widgets.length} 个</span></h3>
                <span>调整顺序会直接改变看板的渲染顺序</span>
              </div>
              <div className="widget-editor-list">
                {draft.widgets.map((widget, index) => {
                  const metric = typeMetrics.find((item) => item.metric_key === widget.metric_key)
                  const isPieUnsupported = !metric || !isPercentLike(metric.unit)
                  return (
                    <article className="widget-editor-card" key={widget.widget_id}>
                      <div className="widget-editor-index">
                        <span>{String(index + 1).padStart(2, '0')}</span>
                        <div className="widget-order-btns">
                          <button type="button" aria-label="上移组件" disabled={index === 0} onClick={() => moveWidget(index, -1)}><Icon name="arrowUp" size={14} /></button>
                          <button type="button" aria-label="下移组件" disabled={index === draft.widgets.length - 1} onClick={() => moveWidget(index, 1)}><Icon name="arrowDown" size={14} /></button>
                        </div>
                        <button type="button" className="remove-widget" aria-label="删除组件" disabled={draft.widgets.length <= 1} onClick={() => removeWidget(index)}><Icon name="trash" size={15} /></button>
                      </div>
                      <div className="widget-editor-fields">
                        <div className="field-grid three">
                          <label className="form-field">
                            <span>组件标题 <em>必填</em></span>
                            <input type="text" maxLength={100} value={widget.title} onChange={(event) => updateWidget(widget.widget_id, { title: event.target.value })} />
                          </label>
                          <label className="form-field">
                            <span>绑定已注册指标</span>
                            <select value={widget.metric_key} onChange={(event) => changeWidgetMetric(widget, event.target.value)}>
                              {typeMetrics.map((item) => (
                                <option key={item.metric_key} value={item.metric_key} disabled={item.metric_key !== widget.metric_key && usedMetrics.has(item.metric_key)}>
                                  {item.label} · {item.metric_key}
                                </option>
                              ))}
                            </select>
                          </label>
                          <label className="form-field">
                            <span>可视化方式</span>
                            <select value={widget.chart_type} onChange={(event) => updateWidget(widget.widget_id, { chart_type: event.target.value as ChartType })}>
                              {CHART_TYPES.map((type) => (
                                <option key={type} value={type} disabled={type === 'pie' && isPieUnsupported}>{CHART_LABELS[type]}{type === 'pie' && isPieUnsupported ? '（仅百分比指标）' : ''}</option>
                              ))}
                            </select>
                          </label>
                          <label className="form-field span-three">
                            <span>组件说明 <small>{widget.description.length}/300</small></span>
                            <input type="text" maxLength={300} value={widget.description} placeholder="告诉读者这张图应该怎么看" onChange={(event) => updateWidget(widget.widget_id, { description: event.target.value })} />
                          </label>
                        </div>
                        {metric && (
                          <details className="widget-formula">
                            <summary>口径 · {metric.label} {metric.unit && <code>{metric.unit}</code>}</summary>
                            <p>{metric.formula || metric.description}</p>
                            <div className="source-tags">{metric.source_tables.map((table) => <span key={table}>{table}</span>)}</div>
                          </details>
                        )}
                      </div>
                    </article>
                  )
                })}
              </div>
              <button
                type="button"
                className="add-widget-btn"
                onClick={addWidget}
                disabled={draft.widgets.length >= 24 || draft.widgets.length >= typeMetrics.length || typeMetrics.length === 0}
              >
                <Icon name="plus" size={17} />
                {draft.widgets.length >= typeMetrics.length ? '该数据域的已注册指标已全部使用' : '再加一个组件'}
              </button>
            </section>

            <section className="form-section compact">
              <div className="form-section-title"><h3>筛选与刷新</h3><span>数值只在请求时计算，不落地缓存</span></div>
              <div className="prefs-grid">
                <div className="filter-fixed">
                  <span>筛选维度</span>
                  <p><Icon name="calendar" size={16} /> 观察日 <code>report_date</code> <i>自然周 / 自然月自动归属</i></p>
                </div>
                <label className="form-field refresh-field">
                  <span>自动刷新间隔 <small>秒 · 0 表示仅手动刷新</small></span>
                  <div className="refresh-input-row">
                    <input
                      type="number"
                      min={0}
                      max={86400}
                      step={1}
                      value={draft.refresh_interval_seconds}
                      onChange={(event) => patchDraft({ refresh_interval_seconds: event.target.value === '' ? 0 : Number(event.target.value) })}
                    />
                    <span className="refresh-readable">{prettyRefresh(Number.isFinite(draft.refresh_interval_seconds) ? draft.refresh_interval_seconds : 0)}</span>
                  </div>
                  <div className="preset-row">
                    {REFRESH_PRESETS.map((seconds) => (
                      <button key={seconds} type="button" className={draft.refresh_interval_seconds === seconds ? 'active' : ''} onClick={() => patchDraft({ refresh_interval_seconds: seconds })}>
                        {prettyRefresh(seconds)}
                      </button>
                    ))}
                  </div>
                </label>
              </div>
            </section>
            {errorBox}
          </div>
        ) : (
          <div className="editor-body preview-body">
            <div className="preview-intro">
              <span className="preview-check"><Icon name="check" size={20} /></span>
              <div><h3>配置已通过服务端校验，尚未写入</h3><p>请确认以下渲染顺序与组件绑定。保存后才会成为真正的看板配置。</p></div>
            </div>
            <div className="preview-board" style={{ ['--accent' as string]: REPORT_META[draft.report_type].color, ['--soft' as string]: REPORT_META[draft.report_type].soft }}>
              <div className="preview-board-head">
                <span>{REPORT_META[draft.report_type].full}</span>
                <h3>{preview?.config.title || draft.title}</h3>
                <p>{preview?.config.description || draft.description || '暂无说明'}</p>
                <div className="preview-meta"><span>每 {prettyRefresh(draft.refresh_interval_seconds)} 刷新</span><span>{draft.widgets.length} 个组件</span><span>按此顺序渲染</span></div>
              </div>
              <ol className="preview-widget-list">
                {(preview?.config.widgets ?? draft.widgets).map((widget, index) => {
                  const metric = (preview?.widget_metrics ?? typeMetrics).find((item) => item.metric_key === widget.metric_key)
                  return (
                    <li key={widget.widget_id}>
                      <span className="preview-order">{String(index + 1).padStart(2, '0')}</span>
                      <span className="preview-chart-icon"><Icon name={widget.chart_type === 'line' ? 'trend' : widget.chart_type === 'bar' ? 'bars' : widget.chart_type === 'pie' ? 'ring' : widget.chart_type === 'table' ? 'table' : 'hash'} size={16} /></span>
                      <span className="preview-widget-name"><strong>{widget.title}</strong><small>{widget.metric_key} · {CHART_LABELS[widget.chart_type]}</small></span>
                      {metric && <span className="preview-widget-unit">{metric.unit || '数值'}</span>}
                    </li>
                  )
                })}
              </ol>
              <div className="preview-sample-note"><Icon name="info" size={15} /><span>这里是结构预览，不执行指标查询。保存并关闭后，看板会按所选观察日拉取真实 SQL 聚合结果。</span></div>
            </div>
            {preview && preview.widget_metrics.length > 0 && (
              <p className="preview-bind-note">已通过注册表校验 {preview.widget_metrics.length} 项指标；未注册、跨域、重复绑定都会被服务端拒绝。</p>
            )}
            {errorBox}
          </div>
        )}

        <footer className="editor-footer">
          <span className="editor-safety"><Icon name="shield" size={15} />仅写入看板配置，不改动业务源表</span>
          <div className="editor-actions">
            {step === 'edit' ? (
              <>
                <button type="button" className="btn btn-quiet" onClick={onClose} disabled={busy}>取消</button>
                <button type="button" className="btn btn-primary" onClick={handlePreview} disabled={busy}>
                  {busy ? <Icon name="spinner" size={17} /> : <Icon name="sparkles" size={17} />}
                  {busy ? '正在校验…' : '预览配置'}
                </button>
              </>
            ) : (
              <>
                <button type="button" className="btn btn-quiet" onClick={() => { setStep('edit'); setError(null) }} disabled={busy}>
                  <Icon name="edit" size={16} />返回修改
                </button>
                <button type="button" className="btn btn-primary" onClick={handleSave} disabled={busy || !preview}>
                  {busy ? <Icon name="spinner" size={17} /> : <Icon name="check" size={17} />}
                  {busy ? '正在保存…' : mode === 'create' ? '确认并创建看板' : '确认并更新看板'}
                </button>
              </>
            )}
          </div>
        </footer>
      </section>
    </div>
  )
}

/** 预览/结果共用的一行紧凑摘要格式，保留给子组件复用。 */
export function widgetValueHint(metric: MetricSpec | undefined, value: unknown): string {
  if (!metric) return '—'
  return formatValue(value, metric.unit, metric.metric_key)
}
