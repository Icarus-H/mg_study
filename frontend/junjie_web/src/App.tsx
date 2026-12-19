import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent } from 'react'
import { api, ApiError } from './api'
import { MetricCard, SkeletonBoard } from './components/Charts'
import { EditorModal } from './components/EditorModal'
import { ExplanationDrawer } from './components/ExplanationDrawer'
import { BrandMark, Icon } from './components/Icons'
import type {
  ChartType,
  DashboardEvaluation,
  DashboardRow,
  RegistryResponse,
  SeriesPoint,
  SummaryResponse,
  WorkspaceSetup,
} from './types'
import {
  fullDateLabel,
  historyDates,
  isIsoDate,
  numberOrNull,
  OBSERVATION_DATES,
  periodFullLabel,
  periodShortLabel,
  rangeLabel,
  refreshedAtLabel,
  REPORT_META,
  REPORT_ORDER,
} from './utils'

interface SeriesEntry {
  points: SeriesPoint[]
  loading: boolean
  error: string | null
}

type AiState =
  | { phase: 'loading' }
  | { phase: 'success'; data: SummaryResponse }
  | { phase: 'unavailable'; message: string }
  | { phase: 'error'; message: string }
  | null

interface EditorState {
  mode: 'create' | 'edit'
  row: DashboardRow | null
}

const SESSION_STORAGE_KEY = 'junjie.report.session'

interface Viewer {
  id: number
  real_name: string
  department: string | null
  role_code: string | null
}

function readSessionToken(): string | null {
  try {
    const saved = window.sessionStorage.getItem(SESSION_STORAGE_KEY)?.trim()
    return saved || null
  } catch {
    return null
  }
}

function errorMessage(error: unknown, fallback: string): string {
  return error instanceof ApiError ? error.message : fallback
}

function prettySummary(text: string): string {
  const trimmed = text.trim()
  try {
    return JSON.stringify(JSON.parse(trimmed), null, 2)
  } catch {
    return trimmed
  }
}

function roleLabel(roleCode: string): string {
  if (roleCode === 'admin') return '系统管理员'
  if (roleCode === 'manager') return '部门经理'
  return roleCode
}

export default function App() {
  const [boot, setBoot] = useState<{ workspace: WorkspaceSetup; registry: RegistryResponse } | null>(null)
  const [bootError, setBootError] = useState<string | null>(null)
  const [bootAttempt, setBootAttempt] = useState(0)
  // 会话令牌只保存在当前标签页，不写入 localStorage，也不由前端自报 user_id。
  const [sessionToken, setSessionToken] = useState<string | null>(() => readSessionToken())
  const [viewer, setViewer] = useState<Viewer | null>(null)
  const [tokenDraft, setTokenDraft] = useState('')
  const [dashboards, setDashboards] = useState<DashboardRow[]>([])
  const [listLoading, setListLoading] = useState(false)
  const [listError, setListError] = useState<string | null>(null)
  const [listAttempt, setListAttempt] = useState(0)
  const [selectedId, setSelectedId] = useState<number | null>(null)
  const [reportDate, setReportDate] = useState('')
  const [dateDraft, setDateDraft] = useState('')
  const [refreshTick, setRefreshTick] = useState(0)
  const [evaluation, setEvaluation] = useState<DashboardEvaluation | null>(null)
  const [evalLoading, setEvalLoading] = useState(false)
  const [evalError, setEvalError] = useState<string | null>(null)
  const [seriesMap, setSeriesMap] = useState<Record<string, SeriesEntry>>({})
  const [autoRefresh, setAutoRefresh] = useState(true)
  const [explainOpen, setExplainOpen] = useState(false)
  const [editor, setEditor] = useState<EditorState | null>(null)
  const [aiState, setAiState] = useState<AiState>(null)
  const aiSequence = useRef(0)

  useEffect(() => {
    let active = true
    setBootError(null)
    Promise.all([api.workspace(), api.registry()])
      .then(([workspace, registry]) => {
        if (!active) return
        setBoot({ workspace, registry })
      })
      .catch((error) => {
        if (active) setBootError(errorMessage(error, '工作台初始化失败，请稍后重试'))
      })
    return () => {
      active = false
    }
  }, [bootAttempt])

  useEffect(() => {
    if (!boot || !sessionToken) return
    const controller = new AbortController()
    const token = sessionToken
    setListLoading(true)
    setListError(null)
    api
      .dashboards(token, controller.signal)
      .then((result) => {
        if (controller.signal.aborted) return
        setViewer(result.viewer)
        try {
          window.sessionStorage.setItem(SESSION_STORAGE_KEY, token)
        } catch {
          // 会话存储不可用时仍可在当前页面使用，刷新后需重新输入令牌。
        }
        setDashboards(result.items)
        setSelectedId((current) => {
          if (current != null && result.items.some((item) => item.id === current)) return current
          const preferred = result.items.find((item) => item.report_type === 'customer_ops') ?? result.items[0]
          return preferred?.id ?? null
        })
      })
      .catch((error) => {
        if (controller.signal.aborted) return
        setListError(errorMessage(error, '读取看板列表失败'))
        setViewer(null)
        setDashboards([])
        setSelectedId(null)
        setEvaluation(null)
        try {
          window.sessionStorage.removeItem(SESSION_STORAGE_KEY)
        } catch {
          // 忽略无法清理的浏览器存储。
        }
      })
      .finally(() => {
        if (!controller.signal.aborted) setListLoading(false)
      })
    return () => controller.abort()
  }, [boot, sessionToken, listAttempt])

  useEffect(() => {
    if (selectedId == null) {
      setEvaluation(null)
      return
    }
    const selected = dashboards.find((item) => item.id === selectedId)
    if (!selected) return
    const anchor = OBSERVATION_DATES[selected.report_type]
    setReportDate(anchor)
    setDateDraft(anchor)
    setEvaluation(null)
    setSeriesMap({})
    setExplainOpen(false)
    aiSequence.current += 1
    setAiState(null)
    // 只在主动切换看板时重置观察日；同一看板的保存刷新保留当前日期。
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedId])

  useEffect(() => {
    if (!boot || !sessionToken || selectedId == null || !reportDate) return
    const controller = new AbortController()
    const token = sessionToken
    let active = true
    setEvalLoading(true)
    setEvalError(null)
    setEvaluation(null)
    setSeriesMap({})
    aiSequence.current += 1
    setAiState(null)

    const load = async () => {
      const data = await api.dashboardData(token, selectedId, reportDate, controller.signal)
      if (!active) return
      setEvaluation(data)
      setEvalLoading(false)

      const chartWidgets = data.dashboard.widgets.filter(
        (widget) => widget.chart_type === 'line' || widget.chart_type === 'bar' || widget.chart_type === 'table',
      )
      const initial: Record<string, SeriesEntry> = {}
      for (const widget of chartWidgets) initial[widget.widget_id] = { points: [], loading: true, error: null }
      setSeriesMap(initial)
      if (chartWidgets.length === 0) return

      const reportType = data.dashboard.report_type
      const history = historyDates(data.report_date, reportType, 6)
      await Promise.all(
        chartWidgets.map(async (widget) => {
          try {
            const responses = await Promise.all(
              history.map(async (date) => {
                const result = await api.metricSeriesPoint(token, reportType, date, widget.metric_key, controller.signal)
                const metric = result.metrics[0]
                if (!metric) throw new Error('empty-metric')
                return {
                  date,
                  value: numberOrNull(metric.value),
                  shortLabel: periodShortLabel(result.period, reportType) || date.slice(5),
                  fullLabel: periodFullLabel(result.period, reportType) || date,
                } satisfies SeriesPoint
              }),
            )
            if (!active) return
            setSeriesMap((previous) => ({
              ...previous,
              [widget.widget_id]: { points: responses, loading: false, error: null },
            }))
          } catch (error) {
            if (!active || controller.signal.aborted) return
            setSeriesMap((previous) => ({
              ...previous,
              [widget.widget_id]: {
                points: [],
                loading: false,
                error: errorMessage(error, '时间序列读取失败'),
              },
            }))
          }
        }),
      )
    }

    load().catch((error) => {
      if (!active || controller.signal.aborted) return
      setEvalError(errorMessage(error, '看板数据加载失败，请稍后重试'))
      setEvalLoading(false)
    })
    return () => {
      active = false
      controller.abort()
    }
    // boot 对象只在初始化时变化；以 sessionToken/selectedId/reportDate/refreshTick 驱动取数。
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [boot, sessionToken, selectedId, reportDate, refreshTick])

  useEffect(() => {
    if (!evaluation || !autoRefresh) return
    const intervalSeconds = evaluation.dashboard.refresh_interval_seconds
    if (!Number.isFinite(intervalSeconds) || intervalSeconds <= 0) return
    const timer = window.setInterval(() => setRefreshTick((tick) => tick + 1), intervalSeconds * 1000)
    return () => window.clearInterval(timer)
  }, [evaluation, autoRefresh])

  const sortedDashboards = useMemo(
    () =>
      [...dashboards].sort((left, right) => {
        const byType = REPORT_ORDER.indexOf(left.report_type) - REPORT_ORDER.indexOf(right.report_type)
        return byType !== 0 ? byType : left.id - right.id
      }),
    [dashboards],
  )

  const selectedRow = useMemo(
    () => dashboards.find((item) => item.id === selectedId) ?? null,
    [dashboards, selectedId],
  )
  const isAdmin = viewer?.role_code === 'admin'
  const activeMeta = selectedRow ? REPORT_META[selectedRow.report_type] : null

  const handleLogin = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    const next = tokenDraft.trim()
    if (!next || listLoading) return
    setListError(null)
    setViewer(null)
    setTokenDraft('')
    setSessionToken(next)
    // 同一令牌在临时鉴权故障后重试时状态值不变，也需要重新触发列表请求。
    setListAttempt((attempt) => attempt + 1)
  }

  const handleLogout = () => {
    try {
      window.sessionStorage.removeItem(SESSION_STORAGE_KEY)
    } catch {
      // 忽略无法清理的浏览器存储。
    }
    setSessionToken(null)
    setViewer(null)
    setTokenDraft('')
    setDashboards([])
    setSelectedId(null)
    setEvaluation(null)
    setSeriesMap({})
    setEditor(null)
    setAiState(null)
    setListError(null)
    setListLoading(false)
  }

  const retryLoad = useCallback(() => setRefreshTick((tick) => tick + 1), [])

  const handleAskAi = async () => {
    if (!sessionToken || selectedId == null || !reportDate || aiState?.phase === 'loading') return
    const sequence = ++aiSequence.current
    setAiState({ phase: 'loading' })
    try {
      const result = await api.summarizeDashboard(sessionToken, selectedId, reportDate)
      if (aiSequence.current === sequence) setAiState({ phase: 'success', data: result })
    } catch (error) {
      if (aiSequence.current !== sequence) return
      if (error instanceof ApiError && error.code === 4004) {
        setAiState({ phase: 'unavailable', message: error.message })
      } else {
        setAiState({ phase: 'error', message: errorMessage(error, 'AI 解读生成失败，请稍后重试') })
      }
    }
  }

  const handleSaved = (row: DashboardRow, mode: 'create' | 'edit') => {
    setEditor(null)
    setDashboards((previous) => {
      const exists = previous.some((item) => item.id === row.id)
      return exists ? previous.map((item) => (item.id === row.id ? row : item)) : [...previous, row]
    })
    setSelectedId(row.id)
    setListAttempt((attempt) => attempt + 1)
    setRefreshTick((tick) => tick + 1)
    if (mode === 'create') setExplainOpen(false)
  }

  const handleRefreshList = () => {
    setListAttempt((attempt) => attempt + 1)
    setRefreshTick((tick) => tick + 1)
  }

  if (!boot) {
    return (
      <div className="boot-screen">
        <div className="boot-card">
          <BrandMark />
          <span className="eyebrow">JUNJIE · SMART REPORTING</span>
          <h1>{bootError ? '工作台没能加载出来' : '正在整理你的洞察看板'}</h1>
          {bootError ? (
            <>
              <p>{bootError}</p>
              <button type="button" className="btn btn-primary" onClick={() => setBootAttempt((attempt) => attempt + 1)}>
                <Icon name="refresh" size={17} />重新加载
              </button>
            </>
          ) : (
            <div className="boot-loader"><span /><span /><span /></div>
          )}
        </div>
      </div>
    )
  }

  if (!viewer) {
    return (
      <div className="boot-screen">
        <div className="boot-card session-card">
          <BrandMark />
          <span className="eyebrow">JUNJIE · SMART REPORTING</span>
          <h1>连接你的洞察看板</h1>
          <p>请输入统一登录后取得的工作台会话令牌。令牌仅保存在当前浏览器标签页，由后端校验真实身份与报告权限。</p>
          {listError && <p className="session-error" role="alert">{listError}</p>}
          <form className="session-form" onSubmit={handleLogin}>
            <label htmlFor="session-token">工作台会话令牌</label>
            <input
              id="session-token"
              name="token"
              type="password"
              autoComplete="off"
              spellCheck={false}
              required
              placeholder="粘贴会话令牌"
              value={tokenDraft}
              onChange={(event) => setTokenDraft(event.target.value)}
              disabled={listLoading}
            />
            <button type="submit" className="btn btn-primary" disabled={listLoading || !tokenDraft.trim()}>
              {listLoading ? '正在验证会话…' : '进入工作台'}
            </button>
          </form>
          <p className="session-hint">本地联调时，后端开启 MOCK_BASE_SERVICES=true 后可分别填写 mock_admin 或 mock_manager 验证两种看板角色；真实环境必须关闭 Mock 并使用正式会话。</p>
        </div>
      </div>
    )
  }

  const metrics = evaluation?.metrics ?? []
  const aiBusy = aiState?.phase === 'loading'
  const autoInterval = evaluation?.dashboard.refresh_interval_seconds ?? selectedRow?.dashboard_config.refresh_interval_seconds ?? 300

  return (
    <div className="app-shell">
      <aside className="sidebar">
        <div className="brand">
          <BrandMark />
          <div><strong>junjie</strong><span>智能报告工作台</span></div>
        </div>
        <div className="sidebar-caption"><span>REPORT COLLECTION</span><i /></div>
        <nav className="board-nav" aria-label="看板列表">
          {listLoading && dashboards.length === 0 ? (
            <div className="nav-skeleton">{[0, 1, 2, 3].map((item) => <span key={item} />)}</div>
          ) : listError && dashboards.length === 0 ? (
            <div className="nav-error">
              <Icon name="warning" size={17} />
              <span>{listError}</span>
              <button type="button" onClick={handleRefreshList}>重新读取</button>
            </div>
          ) : sortedDashboards.length === 0 ? (
            <div className="nav-error"><Icon name="info" size={17} /><span>当前身份没有可见的看板。</span></div>
          ) : (
            sortedDashboards.map((row) => {
              const meta = REPORT_META[row.report_type]
              const active = row.id === selectedId
              return (
                <button
                  key={row.id}
                  type="button"
                  className={`board-nav-item ${active ? 'active' : ''}`}
                  style={{ ['--nav-color' as string]: meta.color, ['--nav-soft' as string]: meta.soft }}
                  onClick={() => {
                    if (!active) setSelectedId(row.id)
                  }}
                  aria-current={active ? 'page' : undefined}
                >
                  <span className="nav-glyph">{meta.glyph}</span>
                  <span className="nav-copy">
                    <small>{meta.short} · {meta.cadence}</small>
                    <strong>{row.schedule_name}</strong>
                    <em>{row.dashboard_config.widgets.length} 个组件</em>
                  </span>
                  <span className="nav-arrow"><Icon name="chevronRight" size={15} /></span>
                </button>
              )
            })
          )}
        </nav>
        <div className="sidebar-bottom">
          <div className="sidebar-seal"><Icon name="shield" size={17} /><div><strong>只读 SQL 驱动</strong><span>指标必须先在注册表登记</span></div></div>
          <div className="sidebar-version"><span>M5-08 · INSIGHT BOARD</span><span>v0.5</span></div>
        </div>
      </aside>

      <div className="main-column">
        <header className="topbar">
          <div className="breadcrumb"><span>智能报告</span><Icon name="chevronRight" size={13} /><span>M5-08</span><Icon name="chevronRight" size={13} /><strong>洞察看板</strong></div>
          <div className="topbar-right">
            <span className="live-badge"><i />只读聚合 · 实时计算</span>
            <div className="actor-control session-control">
              <span className="actor-avatar">{viewer.real_name.slice(0, 1) || '?'}</span>
              <label>
                <small>当前身份 · {roleLabel(viewer.role_code ?? '')}</small>
                <strong>{viewer.real_name}{viewer.department ? ` · ${viewer.department}` : ''}</strong>
              </label>
              <button type="button" className="session-exit" onClick={handleLogout}>退出</button>
            </div>
          </div>
        </header>

        <main className="main-content">
          <>
              <section
                className="hero"
                style={{ ['--accent' as string]: activeMeta?.color ?? '#0f7b8f', ['--soft' as string]: activeMeta?.soft ?? '#e4f4f5' }}
              >
                <div className="hero-copy">
                  <span className="eyebrow">M5-08 · INSIGHT BOARD <i>/</i> {selectedRow ? REPORT_META[selectedRow.report_type].cadence.toUpperCase() : 'OVERVIEW'}</span>
                  <h1>{evaluation?.dashboard.title ?? selectedRow?.schedule_name ?? (listLoading ? '正在打开看板…' : '暂无可展示的看板')}</h1>
                  <p>{evaluation?.dashboard.description ?? selectedRow?.dashboard_config.description ?? '从左侧选择一个业务域，查看由已注册指标实时聚合的运营视图。'}</p>
                  <div className="hero-meta">
                    {selectedRow && <span className="hero-cadence"><i />{activeMeta?.full} · {activeMeta?.cadence}观察</span>}
                    {evaluation && <span>最近取数 {refreshedAtLabel(evaluation.refreshed_at)}</span>}
                    {!isAdmin && <span className="readonly-badge"><Icon name="lock" size={13} />只读视图</span>}
                  </div>
                </div>
                <div className="hero-actions">
                  <button type="button" className="btn btn-ai" onClick={handleAskAi} disabled={!evaluation || evalLoading || aiBusy || !reportDate}>
                    {aiBusy ? <Icon name="spinner" size={17} /> : <Icon name="sparkles" size={17} />}
                    {aiBusy ? '正在生成解读…' : 'AI 解读本页'}
                  </button>
                  {isAdmin && selectedRow && (
                    <button
                      type="button"
                      className="btn btn-outline"
                      onClick={() => setEditor({ mode: 'edit', row: selectedRow })}
                      disabled={!boot.registry.metrics.length}
                    >
                      <Icon name="edit" size={16} />编辑看板
                    </button>
                  )}
                  {isAdmin && boot.registry.metrics.length > 0 && (
                    <button
                      type="button"
                      className="btn btn-outline"
                      onClick={() => setEditor({ mode: 'create', row: null })}
                    >
                      <Icon name="plus" size={16} />新建看板
                    </button>
                  )}
                </div>
                <div className="hero-watermark" aria-hidden="true">{activeMeta?.glyph ?? '报'}</div>
                <div className="hero-period-mark" aria-hidden="true"><span>PERIOD</span><strong>{evaluation ? rangeLabel(evaluation.period).split(' — ')[0].slice(0, 7) : '—'}</strong></div>
              </section>

              {selectedRow && (
                <section className="control-strip" aria-label="看板控制与筛选">
                  <div className="date-field">
                    <label htmlFor="observe-date">观察日</label>
                    <div className="date-input-wrap">
                      <Icon name="calendar" size={17} />
                      <input
                        id="observe-date"
                        type="date"
                        value={dateDraft}
                        onChange={(event) => {
                          const next = event.target.value
                          setDateDraft(next)
                          if (isIsoDate(next)) setReportDate(next)
                        }}
                        onBlur={() => {
                          if (!isIsoDate(dateDraft)) setDateDraft(reportDate)
                        }}
                      />
                    </div>
                    {dateDraft !== OBSERVATION_DATES[selectedRow.report_type] && (
                      <button type="button" className="anchor-btn" onClick={() => { const anchor = OBSERVATION_DATES[selectedRow.report_type]; setReportDate(anchor); setDateDraft(anchor) }}>
                        回到演示锚点
                      </button>
                    )}
                  </div>
                  <div className="period-field">
                    <Icon name={selectedRow.report_type === 'customer_ops' ? 'hash' : 'calendar'} size={16} />
                    <div>
                      <small>统计区间 · {activeMeta?.cadence}</small>
                      <strong>{evaluation ? periodFullLabel(evaluation.period, selectedRow.report_type) : '正在解析日期…'}</strong>
                    </div>
                    {evaluation && <span className="period-range">{rangeLabel(evaluation.period)}</span>}
                  </div>
                  <div className="control-spacer" />
                  <button
                    type="button"
                    className={`auto-toggle ${autoRefresh && autoInterval > 0 ? 'on' : ''}`}
                    aria-pressed={autoRefresh && autoInterval > 0}
                    disabled={autoInterval <= 0}
                    onClick={() => setAutoRefresh((value) => !value)}
                    title={autoInterval <= 0 ? '该看板配置为仅手动刷新' : `按看板配置每 ${autoInterval} 秒刷新`}
                  >
                    <span className="toggle-dot" />
                    <span>{autoInterval <= 0 ? '仅手动刷新' : autoRefresh ? `每 ${autoInterval >= 60 ? `${autoInterval / 60} 分钟` : `${autoInterval} 秒`}自动刷新` : '自动刷新已暂停'}</span>
                  </button>
                  <button type="button" className="tool-btn" onClick={retryLoad} disabled={evalLoading} aria-label="立即刷新数据">
                    <Icon name="refresh" size={17} className={evalLoading ? 'spin' : ''} />
                    <span>刷新</span>
                  </button>
                  <button type="button" className="tool-btn" onClick={() => setExplainOpen(true)} disabled={!evaluation} aria-label="查看指标口径说明">
                    <Icon name="book" size={17} />
                    <span>口径说明</span>
                  </button>
                </section>
              )}

              {aiState && (
                <section className={`ai-panel ai-${aiState.phase}`} aria-live="polite">
                  <div className="ai-panel-icon"><Icon name={aiState.phase === 'loading' ? 'spinner' : aiState.phase === 'unavailable' ? 'lock' : aiState.phase === 'error' ? 'warning' : 'sparkles'} size={21} /></div>
                  {aiState.phase === 'loading' && (
                    <div className="ai-panel-body"><span className="eyebrow">AI BRIEFING</span><h3>正在把本页指标交给通用分析工作流…</h3><p>仅发送指标值、口径与观察区间，不发送任何客户或学生个人信息。</p><div className="ai-thinking"><span /><span /><span /></div></div>
                  )}
                  {aiState.phase === 'unavailable' && (
                    <div className="ai-panel-body">
                      <span className="eyebrow">AI BRIEFING · NOT CONFIGURED</span>
                      <h3>AI 解读暂未启用</h3>
                      <p>{aiState.message}。需要管理员为 M5-08 配置已发布的通用分析工作流地址与密钥；<strong>看板取数、图表与编辑功能不受影响</strong>。</p>
                      <div className="ai-unconfigured-tags"><span>DIFY_M5_08_API_URL</span><span>DIFY_M5_08_API_KEY</span></div>
                    </div>
                  )}
                  {aiState.phase === 'error' && (
                    <div className="ai-panel-body"><span className="eyebrow">AI BRIEFING · UNAVAILABLE</span><h3>这次解读没有生成成功</h3><p>{aiState.message}。页面展示的 SQL 指标仍然可用，可稍后重试。</p></div>
                  )}
                  {aiState.phase === 'success' && (
                    <div className="ai-panel-body ai-result-body">
                      <div className="ai-result-head"><div><span className="eyebrow">AI BRIEFING · {fullDateLabel(aiState.data.report_date)}</span><h3>本期智能解读</h3></div><span className="ai-model-meta">{aiState.data.workflow_run_id ? `Run ${aiState.data.workflow_run_id.slice(0, 8)}…` : '分析工作流'}{typeof aiState.data.total_tokens === 'number' ? ` · ${aiState.data.total_tokens} tokens` : ''}</span></div>
                      <pre className="ai-summary-text">{prettySummary(aiState.data.summary)}</pre>
                      <small className="ai-disclaimer">AI 仅基于本页 SQL 指标做归纳与解释，不重新计算数字；结论请结合指标口径判断。</small>
                    </div>
                  )}
                  {aiState.phase !== 'loading' && <button type="button" className="icon-btn ai-close" onClick={() => setAiState(null)} aria-label="关闭 AI 解读面板"><Icon name="close" size={17} /></button>}
                </section>
              )}

              {listError && dashboards.length > 0 && (
                <div className="stale-warning"><Icon name="warning" size={16} /><span>列表刷新失败：{listError}。当前仍显示上次读取的看板。</span><button type="button" onClick={handleRefreshList}>重试</button></div>
              )}

              {selectedId == null && !listLoading && !listError ? (
                <section className="empty-board">
                  <span className="empty-glyph"><Icon name="grid" size={30} /></span>
                  <h2>这里还没有看板</h2>
                  <p>{isAdmin ? '从导入的种子配置中选择，或新建一块属于你的指标看板。' : '当前身份没有可见的看板，请联系管理员确认看板列表与权限。'}</p>
                  {isAdmin && <button type="button" className="btn btn-primary" onClick={() => setEditor({ mode: 'create', row: null })}><Icon name="plus" size={17} />新建看板</button>}
                </section>
              ) : evalLoading ? (
                <SkeletonBoard />
              ) : evalError ? (
                <section className="empty-board error-board" role="alert">
                  <span className="empty-glyph"><Icon name="warning" size={30} /></span>
                  <h2>这期数据没有读出来</h2>
                  <p>{evalError}</p>
                  <button type="button" className="btn btn-primary" onClick={retryLoad}><Icon name="refresh" size={17} />重新取数</button>
                </section>
              ) : evaluation ? (
                <>
                  <div className="board-heading">
                    <div><span className="section-kicker">BOARD OVERVIEW</span><h2>本期指标全景</h2></div>
                    <p>按看板配置顺序呈现 <strong>{metrics.length}</strong> 个组件 · <span>{fullDateLabel(evaluation.report_date)}</span></p>
                  </div>
                  <section className="board-grid" aria-label="看板指标">
                    {metrics.map((metric, index) => {
                      const chartType = (metric.chart_type ?? 'number') as ChartType
                      const entry = metric.widget_id ? seriesMap[metric.widget_id] : undefined
                      return (
                        <MetricCard
                          key={metric.widget_id ?? metric.metric_key}
                          metric={metric}
                          index={index}
                          accent={activeMeta?.color ?? '#0f7b8f'}
                          chartType={chartType}
                          series={entry?.points ?? []}
                          seriesLoading={entry?.loading ?? false}
                          seriesError={entry?.error ?? null}
                          onRetrySeries={retryLoad}
                        />
                      )
                    })}
                  </section>
                  <footer className="board-footer">
                    <div><span className="footer-mark">§</span><p><strong>{evaluation.dashboard.title}</strong> · 每个周期由数据库按自然{evaluation.period.window_type === 'natural_month' ? '月' : '周'}重新聚合，页面不缓存业务数值。</p></div>
                    <div className="footer-tags"><span>M5-08</span><span>{boot.registry.total ?? boot.registry.metrics.length} 项注册指标</span><span>只读</span></div>
                  </footer>
                </>
              ) : null}

          </>
        </main>
      </div>

      {explainOpen && evaluation && selectedRow && (
        <ExplanationDrawer
          open={explainOpen}
          onClose={() => setExplainOpen(false)}
          metrics={metrics}
          period={evaluation.period}
          reportType={selectedRow.report_type}
          title={evaluation.dashboard.title}
        />
      )}
      {editor && sessionToken && (
        <EditorModal
          mode={editor.mode}
          sessionToken={sessionToken}
          dashboardId={editor.row?.id ?? null}
          initial={editor.mode === 'edit' ? editor.row?.dashboard_config ?? null : null}
          registry={boot.registry.metrics}
          onClose={() => setEditor(null)}
          onSaved={handleSaved}
        />
      )}
    </div>
  )
}
