# 俊杰 Dify 工作流导出

本目录是俊杰名下 9 个 Dify 应用的受控源稿，2026-12-19 由已登录的 Dify 工作室（`https://192.168.2.137`，工作区“不争's Workspace”，应用编辑者 Knight）逐应用执行“导出应用”，再从 `.ifpkg` 归档中取出原始 `app.yaml`，未改动节点、提示词或连线。导出反映当时编辑器中的版本，不等同于独立重跑验收；真实调用结果仍以对应运行记录为准。

| 仓库源稿 | Dify 应用 | DSL 版本 | 节点数 | 节点类型 |
| --- | --- | --- | --- | --- |
| `M0-04_audit_review.yml` | 操作审计与 AI 日志 | 0.7.0 | 5 | start 1、code 2、llm 1、end 1 |
| `M5-01_customer_operations.yml` | M5-01 全域客户经营分析（月） | 0.7.0 | 5 | start 1、code 2、llm 1、end 1 |
| `M5-02_career_daily_report.yml` | M5-02 员工日报汇总（日） | 0.7.0 | 5 | start 1、code 2、llm 1、end 1 |
| `M5-03_weekly_employee_report.yml` | M5-03 员工日报周汇总（周） | 0.7.0 | 5 | start 1、code 2、llm 1、end 1 |
| `M5-04_psych_weekly_report.yml` | M5-04 学生心理健康周报（周） | 0.7.0 | 5 | start 1、code 2、llm 1、end 1 |
| `M5-05_complaint_weekly_report.yml` | M5-05 投诉处理周报（周） | 0.7.0 | 5 | start 1、code 2、llm 1、end 1 |
| `M3-04_voice_daily_report.yml` | M3-04 口述日报 | 0.7.0 | 4 | start 1、llm 1、code 1、end 1 |
| `M3-05_management_daily_review.yml` | M3-05 管理日报查阅与汇总 | 0.7.0 | 4 | start 1、llm 1、end 1、code 1 |
| `M3-07_newcomer_onboarding.yml` | M3-07 新人入职指引 | 0.7.0 | 6 | start 1、knowledge-retrieval 1、template-transform 1、llm 1、end 1、code 1 |

## 导入与重绑定

1. 在 Dify 工作室逐个导入 `.yml`（或对应的工作流导入入口），核对版本为 0.7.0。`.ifpkg` 是平台导出包装，仓库只保存其中的 `app.yaml`，不需要提交归档或下载文件名。
2. 模型依赖及知识检索绑定的是原实例资源，导入其他实例后需重新选择工作区内的可用模型/知识库并复查节点引用；不要复用原实例的 API 密钥。
3. 导出中 `workflow.environment_variables` 均为空，未发现嵌入式应用密钥、Bearer 令牌或 `sk-`/`app-` 凭据。模型配置可能包含供应商/模型标识，不含访问凭据。
4. 源码与 Dify 线上版本、后端真实调用证据是三件事：本目录补上了可审查、可迁移的源稿，不替代发布记录的重新实测。

## 校验口径

以导出的原始 `app.yaml` 为准，文件 UTF-8、LF、无内容改写；SHA-256 与原始 Dify 包内 `manifest.yaml` 一致。九个文件均能由 YAML 解析器加载，具体见同次修复的验证记录。后续如再导出，请先比较 `version`、节点数量/类型和哈希，再决定是否覆盖，避免用旧草稿回退线上。
