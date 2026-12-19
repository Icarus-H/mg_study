# junjie_web · M5-08 洞察看板

M5-08 的前端工作台。页面配置、指标元数据和业务数字均来自 `backend/junjie_service`；前端不直连数据库、不内置指标 SQL，也没有写死的报告数字。

## 启动

需要 Node.js 20+，以及已经连接 MySQL、监听 `127.0.0.1:8005` 的 junjie 服务。

```powershell
# 在仓库根目录，先启动后端（另开终端）
Set-Location backend\junjie_service
python -m uvicorn main:app --host 127.0.0.1 --port 8005

# 启动前端
Set-Location frontend\junjie_web
npm.cmd install
npm.cmd run dev
```

打开 <http://127.0.0.1:5178>。开发服务器只监听回环地址，将 `/api` 代理到 `127.0.0.1:8005`，因此无需为本地开发放开 CORS。

```powershell
npm.cmd run typecheck   # tsc --noEmit
npm.cmd test            # vitest run
npm.cmd run build       # 类型检查并构建静态资源到 dist/
npm.cmd run preview     # 预览生产构建，默认 127.0.0.1:4178；运行时需由网关/代理提供 /api
```

生产构建是纯静态资源，可直接交给同源网关托管并反向代理 `/api`。Vite 开发服务器不是生产部署件。

## 页面怎么工作

- **启动与身份**：拉 `GET /m5-08/workspace` 和工作区能力/指标注册表 `GET /m5-08/metrics`，再根据身份调用 `GET /m5-08/dashboards?page=1&page_size=100`。下拉中的身份来自后端只读清单（系统管理员及经理），当前 `X-User-Id` 仅是本内部工作台的演示切换，不是登录鉴权；正式部署需在公司统一登录/网关后接入可信身份。员工和经理越权仍由服务端拒绝。
- **配置即布局**：每个 `.metric-card` 严格按已保存 `widgets` 顺序渲染，接受 `number / line / bar / pie / table`。环形图只允许百分比类已注册指标；其它计数不会被前端换算成占比。
- **真实评估**：主数据来自 `GET /m5-08/dashboards/{id}/data?report_date=YYYY-MM-DD`。折线、柱状、周期明细的历史点来自同一 `report_type` 下该组件 `metric_key` 的 `GET /m5-08/metrics/evaluate`：自然月/周向前取 6 个统计周期（含当前期），逐点求值，再用返回的 `period` 标注。每个点都是服务端 SQL 聚合结果；无值显示空点/`—`，不补零。
- **日期与刷新**：日期控件筛选当前统计期；刷新按钮立即重取，自动刷新间隔取已保存的 `refresh_interval_seconds`，0 表示仅手动。日期/身份切换会中止过期请求并清空旧评估，避免串口径。页面显示取数时间；业务数字只在请求时生成，不保存为缓存事实。
- **口径透明**：“口径说明”列出服务端随评估返回的公式、描述、来源表、时间范围与参数化 SQL 模板。未注册指标不会出现在选项中；参数值由服务端绑定，浏览器不提交自由 SQL。
- **模板与自定义看板**：仓库 `sql/junjie_m5_08_seed.sql` 提供客户经营、员工日报、投诉、心理四套演示配置。仅管理员可新建/编辑：修改字段与顺序 → 调 `/dashboards/preview` 返回 `persisted=false` 的结构预览 → 用户确认后 `POST /dashboards` 或 `PUT /dashboards/{id}`。写操作只进入 `report_schedule` 的 dashboard 配置，不写业务表或 `report_generation`，不注册报告调度；没有 DELETE 接口。
- **按需 AI 解读**：点击按钮才调 `POST /m5-08/dashboards/{id}/summary`，不随自动刷新运行。它复用当前看板评估，仅向上游发送看板标题、类型、范围、注册指标当前值及口径定义。未配置 Dify 时后端返回 `4004`，页面展示未启用说明；上游异常返回脱敏 `5020`。本次交付没有配置或实际调用 M5-08 通用 Dify 模型，不能把 mock 测试当作真实摘要质量验收。

## 代码地图

| 文件 | 职责 |
| :--- | :--- |
| `src/main.tsx` | React 入口与样式加载 |
| `src/App.tsx` | 启动、身份/看板/日期/刷新状态、数据请求、抽屉与 AI 面板 |
| `src/api.ts` / `src/types.ts` | 统一 HTTP 封套、错误、取消、请求载荷归一化；后端契约类型 |
| `src/utils.ts` | 单位与原值格式、严格日期、周期/月年切换、历史周期与展示标签 |
| `src/components/Charts.tsx` | KPI、SVG 折线/柱图、占比环、周期明细与骨架屏 |
| `src/components/EditorModal.tsx` | 仅管理员的配置编辑、增删/重排/预览确认 |
| `src/components/ExplanationDrawer.tsx` | 公式、来源与只读 SQL 口径抽屉 |
| `src/components/Icons.tsx` | 内联 SVG 图标 |
| `src/styles.css` | 视觉体系与响应式；不使用外部字体/CDN |
| `src/utils.test.ts` / `src/api.test.ts` | 日期、数字、周期及提交载荷的纯函数单测 |

## 本地验收与已知边界

- `npm.cmd run typecheck`、`npm.cmd test`、`npm.cmd run build` 均由真实退出码验证。
- `scripts/e2e-acceptance.mjs` 通过本机 Edge（Playwright core）操作真实开发服务器与后端：四套母版、原始值/历史序列/顺序、身份权限、日期与刷新、口径说明、管理员预览确认新建、编辑重排/增删、整页刷新后的配置持久化、AI 未配置提示以及桌面/移动截图。它会在本地库临时建一条名称以 `E2E 验收看板` 开头的配置，并在 `finally` 调同目录 `cleanup-acceptance.py` 定向清理；清理脚本按后端 `.env` 连库、只处理该前缀的 dashboard，需要 Python 环境中已安装后端依赖。脚本仅用于本地测试，不是部署依赖，不要装进生产流水线。可用 `E2E_BROWSER_PATH`、`E2E_PYTHON`、`E2E_EVIDENCE_DIR`、`E2E_WEB_URL`、`E2E_API_URL` 覆盖默认本机路径；证据默认写入已被忽略的 `e2e-artifacts/`。本次交付的实际验收日志与截图在仓库外 `D:/DSH/`。
- 未实现正式登录、用户自助改密、生产网关或公网托管；未对真实 M5-08 Dify 工作流联调；未执行生产库迁移或推送。
