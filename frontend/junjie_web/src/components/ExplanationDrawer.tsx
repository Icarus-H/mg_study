import { useEffect } from 'react'
import type { EvaluatedMetric, Period, ReportType } from '../types'
import { formatValue, rangeLabel, REPORT_META } from '../utils'
import { Icon } from './Icons'

interface ExplanationDrawerProps {
  open: boolean
  onClose: () => void
  metrics: EvaluatedMetric[]
  period: Period | undefined
  reportType: ReportType
  title: string
}

export function ExplanationDrawer({ open, onClose, metrics, period, reportType, title }: ExplanationDrawerProps) {
  useEffect(() => {
    if (!open) return
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [open, onClose])

  if (!open) return null
  const meta = REPORT_META[reportType]
  return (
    <div className="drawer-layer">
      <button type="button" className="drawer-backdrop" aria-label="关闭指标口径抽屉" onClick={onClose} />
      <aside className="explain-drawer" role="dialog" aria-modal="true" aria-labelledby="explain-title">
        <header className="drawer-header">
          <div>
            <span className="eyebrow">METRIC BOOK · 指标口径</span>
            <h2 id="explain-title">这些数字从哪里来？</h2>
          </div>
          <button type="button" className="icon-btn" onClick={onClose} aria-label="关闭口径说明">
            <Icon name="close" />
          </button>
        </header>
        <div className="drawer-scroll">
          <div className="drawer-context">
            <div className="drawer-context-glyph" style={{ background: meta.soft, color: meta.color }}>{meta.glyph}</div>
            <div>
              <strong>{title}</strong>
              <span>{meta.full} · {meta.cadence}</span>
              <span>观察区间 {rangeLabel(period)}</span>
            </div>
          </div>
          <div className="drawer-principle">
            <Icon name="shield" size={18} />
            <p>页面上的每个值都来自 <strong>已注册指标</strong> 的参数化只读 SQL。周期口径、均值和占比均由数据库计算；前端只负责呈现，不会向 AI 发送指标数值让它重算。</p>
          </div>
          <div className="drawer-section-head">
            <h3>本看板使用的指标</h3>
            <span>{metrics.length} 项 · 按渲染顺序</span>
          </div>
          <ol className="metric-book">
            {metrics.map((metric, index) => (
              <li key={metric.widget_id || metric.metric_key}>
                <div className="metric-book-head">
                  <span className="metric-book-index">{String(index + 1).padStart(2, '0')}</span>
                  <div>
                    <h4>{metric.widget_title || metric.label}</h4>
                    <code>{metric.metric_key}</code>
                  </div>
                  <strong className="metric-book-value">{formatValue(metric.value, metric.unit, metric.metric_key)}</strong>
                </div>
                {metric.description && <p className="metric-book-desc">{metric.description}</p>}
                <dl className="metric-book-dl">
                  <div>
                    <dt>计算口径</dt>
                    <dd>{metric.formula || '见指标注册表定义'}</dd>
                  </div>
                  <div>
                    <dt>读取表</dt>
                    <dd className="book-tags">{metric.source_tables.map((table) => <code key={table}>{table}</code>)}</dd>
                  </div>
                </dl>
                <details className="sql-details">
                  <summary><Icon name="table" size={14} />查看参数化 SQL 模板</summary>
                  <pre><code>{metric.sql_template}</code></pre>
                  {metric.params && metric.params.length > 0 && (
                    <p className="sql-params">绑定参数：{metric.params.map((param) => `%(${param})s`).join(' · ')}</p>
                  )}
                </details>
              </li>
            ))}
          </ol>
          <footer className="drawer-footnote">
            <Icon name="info" size={15} />
            <p>本页面未注册临时指标或自定义 SQL。需要新增指标时，应先补充后端注册表与参数化只读模板，再回到编辑器中绑定。</p>
          </footer>
        </div>
      </aside>
    </div>
  )
}
