import { useId, useState, type CSSProperties } from 'react'
import type { ChartType, EvaluatedMetric, SeriesPoint } from '../types'
import {
  axisNumber,
  CHART_EN,
  CHART_LABELS,
  clamp,
  formatValue,
  formatValueParts,
  isPercentLike,
} from '../utils'
import { Icon } from './Icons'

interface ChartProps {
  metric: EvaluatedMetric
  accent: string
}

interface MetricCardProps extends ChartProps {
  chartType: ChartType
  series: SeriesPoint[]
  seriesLoading: boolean
  seriesError: string | null
  onRetrySeries?: () => void
}

function cleanId(value: string): string {
  return value.replace(/[^a-zA-Z0-9_-]/g, '-')
}

function EmptyPlot({ height = 196, text = '所选周期暂无可用数据' }: { height?: number; text?: string }) {
  return (
    <div className="plot-empty" style={{ height }}>
      <span className="empty-dash" aria-hidden="true" />
      <span>{text}</span>
    </div>
  )
}

function ChartPending() {
  return (
    <div className="chart-pending" aria-label="正在读取趋势数据">
      <div className="pending-bars">
        <span />
        <span />
        <span />
        <span />
        <span />
        <span />
      </div>
      <p>正在沿时间轴取数…</p>
    </div>
  )
}

function LinePlot({ metric, accent, series }: ChartProps & { series: SeriesPoint[] }) {
  const gradientId = `area-${cleanId(useId())}`
  const [hover, setHover] = useState<number | null>(null)
  const usable = series.filter((point): point is SeriesPoint & { value: number } => point.value !== null)
  const width = 560
  const height = 222
  const margins = { left: 46, right: 24, top: 20, bottom: 34 }
  const innerW = width - margins.left - margins.right
  const innerH = height - margins.top - margins.bottom
  const values = usable.map((point) => point.value)
  const dataMin = Math.min(...values)
  const dataMax = Math.max(...values)
  let min = dataMin
  let max = dataMax
  if (dataMin === dataMax) {
    const pad = Math.max(Math.abs(dataMin) * 0.12, 1)
    min = dataMin === 0 ? 0 : dataMin - pad
    max = dataMax + pad
  } else {
    const pad = (max - min) * 0.14
    min -= pad
    max += pad
  }
  // 非负业务指标（人数、次数、评分）从零起画，避免把留白误读为负值。
  if (dataMin >= 0) min = 0
  else if (min > 0) min = 0
  const x = (index: number) => margins.left + (series.length <= 1 ? innerW / 2 : (index / (series.length - 1)) * innerW)
  const y = (value: number) => margins.top + innerH - ((value - min) / (max - min)) * innerH
  const linePath = series
    .map((point, index) => (point.value === null ? null : `${x(index)},${y(point.value)}`))
    .filter(Boolean)
    .map((pair, index) => `${index === 0 ? 'M' : 'L'}${pair}`)
    .join(' ')
  const firstIndex = series.findIndex((point) => point.value !== null)
  const lastIndex = series.length - 1 - [...series].reverse().findIndex((point) => point.value !== null)
  const areaPath =
    linePath && firstIndex >= 0 && lastIndex >= 0
      ? `${linePath} L${x(lastIndex)},${margins.top + innerH} L${x(firstIndex)},${margins.top + innerH} Z`
      : ''
  const gridValues = Array.from({ length: 4 }, (_, index) => max - ((max - min) * index) / 3)
  const hoverPoint = hover !== null ? series[hover] : undefined

  return (
    <div className="line-wrap">
      <svg viewBox={`0 0 ${width} ${height}`} role="img" aria-label={`${metric.label}趋势折线图`}>
        <title>{`${metric.label}：${usable.map((point) => `${point.fullLabel} ${formatValue(point.value, metric.unit, metric.metric_key)}`).join('，')}`}</title>
        <defs>
          <linearGradient id={gradientId} x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor={accent} stopOpacity="0.24" />
            <stop offset="100%" stopColor={accent} stopOpacity="0.01" />
          </linearGradient>
        </defs>
        {gridValues.map((tick, index) => (
          <g key={index}>
            <line
              x1={margins.left}
              x2={width - margins.right}
              y1={y(tick)}
              y2={y(tick)}
              stroke="#d9d7d0"
              strokeWidth="1"
              strokeDasharray={index === 0 ? '0' : '3 6'}
            />
            <text x={margins.left - 10} y={y(tick) + 4} textAnchor="end" className="axis-text">
              {axisNumber(tick)}
            </text>
          </g>
        ))}
        {series.map((point, index) => (
          <text key={`${point.date}-${index}`} x={x(index)} y={height - 10} textAnchor="middle" className="axis-text">
            {point.shortLabel}
          </text>
        ))}
        {areaPath && <path d={areaPath} fill={`url(#${gradientId})`} />}
        {linePath && <path d={linePath} fill="none" stroke={accent} strokeWidth="2.6" strokeLinejoin="round" strokeLinecap="round" />}
        {usable.map((point, index) => {
          const originalIndex = series.indexOf(point)
          const active = hover === originalIndex
          return (
            <g key={`${point.date}-dot`}>
              {active && <line x1={x(originalIndex)} x2={x(originalIndex)} y1={margins.top} y2={margins.top + innerH} stroke={accent} strokeOpacity="0.25" strokeDasharray="3 4" />}
              <circle cx={x(originalIndex)} cy={y(point.value)} r={active ? 5.8 : 3.8} fill="#fffdf8" stroke={accent} strokeWidth={active ? 3 : 2.3} />
              <circle cx={x(originalIndex)} cy={y(point.value)} r="14" fill="transparent" onMouseEnter={() => setHover(originalIndex)} onMouseLeave={() => setHover(null)}>
                <title>{`${point.fullLabel} · ${formatValue(point.value, metric.unit, metric.metric_key)}`}</title>
              </circle>
            </g>
          )
        })}
        {series.length > 0 && (
          <rect
            x={margins.left}
            y={margins.top}
            width={innerW}
            height={innerH}
            fill="transparent"
            onMouseLeave={() => setHover(null)}
            onMouseMove={(event) => {
              const svg = event.currentTarget.ownerSVGElement
              if (!svg) return
              const box = svg.getBoundingClientRect()
              const localX = ((event.clientX - box.left) / box.width) * width
              const ratio = clamp((localX - margins.left) / innerW, 0, 1)
              const index = Math.round(ratio * (series.length - 1))
              setHover(series[index]?.value === null ? null : index)
            }}
          />
        )}
      </svg>
      {hoverPoint && hoverPoint.value !== null && (
        <div
          className="chart-tooltip"
          style={{ left: `${(x(hover ?? 0) / width) * 100}%`, top: `${Math.max(8, (y(hoverPoint.value) / height) * 100 - 15)}%` }}
          role="status"
        >
          <span>{hoverPoint.fullLabel}</span>
          <strong>{formatValue(hoverPoint.value, metric.unit, metric.metric_key)}</strong>
        </div>
      )}
    </div>
  )
}

function BarPlot({ metric, accent, series }: ChartProps & { series: SeriesPoint[] }) {
  const [hover, setHover] = useState<number | null>(null)
  const width = 560
  const height = 218
  const margins = { left: 42, right: 18, top: 22, bottom: 34 }
  const innerW = width - margins.left - margins.right
  const innerH = height - margins.top - margins.bottom
  const values = series.map((point) => point.value ?? 0)
  const rawMin = Math.min(0, ...values)
  const rawMax = Math.max(1, ...values)
  // 取易读的轴上限，把留白放到刻度上方而不是产生奇怪的小数刻度。
  const roughStep = (rawMax - rawMin) / 4
  const magnitude = 10 ** Math.floor(Math.log10(Math.max(roughStep, 0.0001)))
  const niceStep = [1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10].map((factor) => factor * magnitude).find((step) => step >= roughStep) ?? roughStep
  const min = rawMin < 0 ? rawMin : 0
  const max = min + niceStep * 4
  const zeroY = margins.top + innerH - ((0 - min) / (max - min)) * innerH
  const slot = innerW / Math.max(series.length, 1)
  const barWidth = Math.min(48, slot * 0.46)
  const y = (value: number) => margins.top + innerH - ((value - min) / (max - min)) * innerH
  const step = (max - min) / 4
  const ticks = Array.from({ length: 5 }, (_, index) => min + step * index)

  return (
    <svg viewBox={`0 0 ${width} ${height}`} role="img" aria-label={`${metric.label}柱状图`} className="bar-svg">
      <title>{`${metric.label}：${series.map((point) => `${point.fullLabel} ${point.value === null ? '无数据' : formatValue(point.value, metric.unit, metric.metric_key)}`).join('，')}`}</title>
      {ticks.map((tick, index) => (
        <g key={index}>
          <line
            x1={margins.left}
            x2={width - margins.right}
            y1={y(tick)}
            y2={y(tick)}
            stroke="#d9d7d0"
            strokeDasharray={Math.abs(tick) < 0.0001 ? '0' : '3 6'}
          />
          <text x={margins.left - 9} y={y(tick) + 4} textAnchor="end" className="axis-text">
            {axisNumber(tick)}
          </text>
        </g>
      ))}
      {series.map((point, index) => {
        const center = margins.left + slot * index + slot / 2
        const value = point.value
        const active = hover === index
        const top = value === null ? zeroY : Math.min(y(value), zeroY)
        const barHeight = value === null ? 0 : Math.max(2, Math.abs(zeroY - y(value)))
        return (
          <g key={`${point.date}-bar`} onMouseEnter={() => setHover(index)} onMouseLeave={() => setHover(null)}>
            <rect x={center - slot / 2} y={margins.top} width={slot} height={innerH} fill="transparent" />
            {value !== null && (
              <rect
                x={center - barWidth / 2}
                y={top}
                width={barWidth}
                height={barHeight}
                rx="5"
                fill={accent}
                fillOpacity={index === series.length - 1 ? 0.96 : active ? 0.84 : 0.38}
                className="bar-rect"
              >
                <title>{`${point.fullLabel} · ${formatValue(value, metric.unit, metric.metric_key)}`}</title>
              </rect>
            )}
            {value === null && <rect x={center - barWidth / 2} y={zeroY - 2} width={barWidth} height="2" rx="1" fill="#d0cec7" />}
            <text x={center} y={height - 10} textAnchor="middle" className="axis-text" fill={index === series.length - 1 ? '#272d3a' : undefined} fontWeight={index === series.length - 1 ? 700 : undefined}>
              {point.shortLabel}
            </text>
            {active && value !== null && (
              <g>
                <rect x={clamp(center - 40, margins.left, width - 88)} y={Math.max(0, top - 27)} width="88" height="22" rx="7" fill="#20283a" />
                <text x={clamp(center - 40, margins.left, width - 88) + 44} y={Math.max(0, top - 27) + 15} textAnchor="middle" fill="#fff" fontSize="11" fontWeight="650">
                  {formatValue(value, metric.unit, metric.metric_key)}
                </text>
              </g>
            )}
          </g>
        )
      })}
    </svg>
  )
}

function DonutPlot({ metric, accent }: ChartProps) {
  const percent = isPercentLike(metric.unit) && typeof metric.value === 'number' ? metric.value : null
  const clamped = percent === null ? 0 : clamp(percent, 0, 100)
  const radius = 58
  const circumference = 2 * Math.PI * radius
  const parts = formatValueParts(metric.value, metric.unit, metric.metric_key)
  return (
    <div className="donut-wrap">
      <svg viewBox="0 0 164 164" role="img" aria-label={`${metric.label}环形图`}>
        <title>{`${metric.label}：${parts.full}`}</title>
        <circle cx="82" cy="82" r={radius} fill="none" stroke="#eceae3" strokeWidth="17" />
        {percent !== null && (
          <circle
            cx="82"
            cy="82"
            r={radius}
            fill="none"
            stroke={accent}
            strokeWidth="17"
            strokeLinecap="round"
            strokeDasharray={`${(circumference * clamped) / 100} ${circumference}`}
            transform="rotate(-90 82 82)"
            className="donut-arc"
          />
        )}
        <circle cx="82" cy="82" r="38" fill="#fffdf9" />
        <text x="82" y="79" textAnchor="middle" className="donut-value" fill="#242b39">
          {parts.prefix}
          {parts.number}
        </text>
        <text x="82" y="99" textAnchor="middle" className="donut-unit">
          {parts.suffix || (percent === null ? '当前数值' : '')}
        </text>
      </svg>
      <div className="donut-legend">
        <span className="legend-dot" style={{ background: accent }} />
        <span>{metric.label}</span>
        {percent === null && <small>非占比指标，以当前值展示</small>}
      </div>
    </div>
  )
}

function TablePlot({
  metric,
  accent,
  series,
}: ChartProps & { series: SeriesPoint[] }) {
  const numericValues = series.map((point) => point.value).filter((value): value is number => value !== null)
  const maxAbs = Math.max(...numericValues.map((value) => Math.abs(value)), 1)
  return (
    <div className="metric-table-wrap">
      <table className="metric-table">
        <thead>
          <tr>
            <th scope="col">观察周期</th>
            <th scope="col">分布</th>
            <th scope="col" className="align-right">指标值</th>
          </tr>
        </thead>
        <tbody>
          {[...series].reverse().map((point, reverseIndex) => {
            const latest = reverseIndex === 0
            return (
              <tr key={point.date} className={latest ? 'latest-row' : ''}>
                <td>
                  <span className="table-date">{point.fullLabel}</span>
                  {latest && <span className="latest-tag">当前</span>}
                </td>
                <td>
                  <span className="micro-bar-track">
                    <span
                      className="micro-bar-fill"
                      style={{
                        width: point.value === null ? '0%' : `${Math.max(3, (Math.abs(point.value) / maxAbs) * 100)}%`,
                        background: latest ? accent : `${accent}66`,
                      }}
                    />
                  </span>
                </td>
                <td className={`align-right table-number ${latest ? 'strong' : ''}`}>
                  {point.value === null ? '—' : formatValue(point.value, metric.unit, metric.metric_key)}
                </td>
              </tr>
            )
          })}
        </tbody>
      </table>
    </div>
  )
}

function KpiPlot({ metric, accent, index }: ChartProps & { index: number }) {
  const parts = formatValueParts(metric.value, metric.unit, metric.metric_key)
  const numeric = parts.numeric
  const sign = numeric === null ? 0 : Math.sign(numeric)
  const growth = /(?:mom_change_rate|new_leads_mom_rate|rate_wow)$/.test(metric.metric_key)
  return (
    <div className={`kpi-main kpi-tone-${index % 4}`} style={{ '--accent': accent } as CSSProperties}>
      <div className="kpi-topline">
        <span className="kpi-index">{String(index + 1).padStart(2, '0')}</span>
        <span className="kpi-kind">实时聚合</span>
      </div>
      <div className="kpi-value-row">
        <span className="kpi-value" title={parts.full}>
          {parts.prefix}
          {parts.number}
        </span>
        {parts.suffix && <span className="kpi-suffix">{parts.suffix}</span>}
      </div>
      <div className="kpi-foot">
        <span className="kpi-foot-dot" />
        <span>{growth ? (sign > 0 ? '正向变动' : sign < 0 ? '负向变动' : '与上期持平') : 'SQL 口径实时值'}</span>
        <span className="kpi-metric-key">{metric.metric_key.replaceAll('_', '-')}</span>
      </div>
    </div>
  )
}

export function MetricCard({
  metric,
  accent,
  chartType,
  series,
  seriesLoading,
  seriesError,
  onRetrySeries,
  index,
}: MetricCardProps & { index: number }) {
  const title = metric.widget_title || metric.label
  const isKpi = chartType === 'number'
  return (
    <article className={`metric-card metric-${chartType} ${isKpi ? 'is-kpi' : 'is-panel'}`} style={{ '--accent': accent } as CSSProperties}>
      <header className="metric-head">
        <div className="metric-title-block">
          {!isKpi && <span className="metric-glyph"><Icon name={chartType === 'line' ? 'trend' : chartType === 'bar' ? 'bars' : chartType === 'pie' ? 'ring' : 'table'} size={15} /></span>}
          <div>
            <h3>{title}</h3>
            {metric.widget_title && metric.widget_title !== metric.label && <p className="metric-original-label">{metric.label}</p>}
          </div>
        </div>
        {!isKpi && <span className="chart-badge">{CHART_LABELS[chartType]}<i>{CHART_EN[chartType]}</i></span>}
      </header>
      {isKpi ? (
        <>
          <KpiPlot metric={metric} accent={accent} index={index} />
          {metric.description && <p className="kpi-desc">{metric.description}</p>}
        </>
      ) : (
        <>
          {chartType === 'pie' ? (
            <DonutPlot metric={metric} accent={accent} />
          ) : seriesLoading ? (
            <ChartPending />
          ) : seriesError ? (
            <div className="plot-error" role="alert">
              <Icon name="warning" size={17} />
              <span>{seriesError}</span>
              {onRetrySeries && <button type="button" className="text-btn" onClick={onRetrySeries}>重试</button>}
            </div>
          ) : series.length === 0 ? (
            <EmptyPlot height={chartType === 'table' ? 184 : 214} />
          ) : chartType === 'line' ? (
            <LinePlot metric={metric} accent={accent} series={series} />
          ) : chartType === 'bar' ? (
            <BarPlot metric={metric} accent={accent} series={series} />
          ) : (
            <TablePlot metric={metric} accent={accent} series={series} />
          )}
          <p className="metric-description">{metric.description || '该指标已注册，但目前没有补充说明。'}</p>
        </>
      )}
    </article>
  )
}

export function SkeletonBoard() {
  return (
    <div className="board-skeleton" aria-label="看板加载中">
      <div className="skeleton-kpis">
        {[0, 1, 2, 3].map((item) => <div key={item} className="skeleton-block skeleton-kpi" />)}
      </div>
      <div className="skeleton-panels">
        {[0, 1].map((item) => <div key={item} className="skeleton-block skeleton-panel" />)}
      </div>
    </div>
  )
}
