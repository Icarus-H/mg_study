"""M5-06 报告渲染与导出：HTML 存档 / PDF / Excel。

导出的每一页/每个文件头部都来自 report_content["header"]，始终包含
sql_caliber（统计时间窗口、来源表、计算公式）。
"""

from __future__ import annotations

import html
import io
from pathlib import Path
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

METRIC_LABELS: dict[str, str] = {
    "due_count": "应交人数",
    "submitted_count": "已提交人数",
    "unsubmitted_count": "未提交人数",
    "supplement_count": "补交人数",
    "submission_rate": "提交率",
    "risk_count": "风险数",
    "unsubmitted_list": "未提交名单",
}

REPORT_TYPE_LABELS: dict[str, str] = {
    "customer_ops": "客户运营报告",
    "daily_summary": "员工日报汇总（日）",
    "weekly_summary": "员工日报汇总（周）",
    "psych_weekly": "学生心理关怀周报",
    "complaint_weekly": "售后与投诉处理周报",
}

_FONT_CACHE: dict[str, str] = {}


def metric_name(metric_key: str) -> str:
    return METRIC_LABELS.get(metric_key, metric_key)


def _format_scalar(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "是" if value else "否"
    if isinstance(value, float):
        if value.is_integer():
            return str(int(value))
        return f"{value:.2f}".rstrip("0").rstrip(".")
    return str(value)


def metric_display(metric: dict[str, Any]) -> tuple[str, str]:
    """返回 (值文本, 附加文本)；名单类指标值文本用人数，附加文本放名单。"""
    key = metric.get("metric_key")
    value = metric.get("value")
    unit = metric.get("unit") or ""
    if isinstance(value, list):
        names: list[str] = []
        for item in value:
            if isinstance(item, dict):
                label = item.get("real_name") or item.get("employee_name") or item.get("name")
                dept = item.get("department") or item.get("department_name")
                uid = item.get("id") or item.get("user_id")
                if label:
                    names.append(f"{label}（{dept}）" if dept else str(label))
                elif uid is not None:
                    names.append(f"#{uid}")
            else:
                names.append(str(item))
        count = len(value)
        return f"{count} {unit}".strip(), "、".join(names)
    return _format_scalar(value), unit


def _caliber_from_content(content: dict[str, Any]) -> dict[str, Any]:
    header = content.get("header") or {}
    caliber = header.get("sql_caliber")
    if not isinstance(caliber, dict):
        raise ValueError("报告内容缺少 header.sql_caliber")
    return caliber


def caliber_lines(caliber: dict[str, Any]) -> list[tuple[str, str]]:
    """把 sql_caliber 拆为适合导出的可读行。"""
    window = caliber.get("statistical_window") or {}
    if isinstance(window, dict):
        start = window.get("start") or window.get("report_date") or ""
        end = window.get("end") or start
        compare = ""
        if window.get("comparison_start") or window.get("comparison_end"):
            compare = (
                f"；环比基线：{window.get('comparison_start', '')} ~ "
                f"{window.get('comparison_end', '')}"
            )
        window_text = f"{start} ~ {end}{compare}"
    else:
        window_text = str(window)
    tables = caliber.get("source_tables") or []
    lines = [
        ("统计时间窗口", window_text or "未提供"),
        ("来源表", "、".join(str(item) for item in tables) if tables else "未提供"),
        ("数据范围", str(caliber.get("scope") or "全公司")),
    ]
    for formula in caliber.get("formulas") or []:
        if not isinstance(formula, dict):
            continue
        key = str(formula.get("metric_key") or "")
        name = str(formula.get("name") or metric_name(key))
        source = str(formula.get("source_table") or "")
        text = str(formula.get("formula") or "")
        lines.append((f"公式·{name}（{key}）", f"{text}；来源：{source}"))
    notes = caliber.get("notes") or []
    if notes:
        lines.append(("口径说明", " ".join(str(item) for item in notes)))
    return lines


def _validation_items(validation: dict[str, Any]) -> list[tuple[str, str]]:
    items: list[tuple[str, str]] = []
    for label, key in (
        ("校验警告", "warnings"),
        ("指标告警", "alerts"),
        ("校验错误", "errors"),
    ):
        for entry in validation.get(key) or []:
            if isinstance(entry, dict):
                code = entry.get("code") or entry.get("metric_key") or ""
                message = (
                    entry.get("message")
                    or entry.get("alert_message")
                    or entry.get("detail")
                    or str(entry)
                )
                items.append((f"{label} {code}".strip(), str(message)))
            else:
                items.append((label, str(entry)))
    return items


def build_report_html(content: dict[str, Any]) -> str:
    """生成报告 HTML 存档（所有动态文本转义）。"""
    header = content.get("header") or {}
    caliber = _caliber_from_content(content)
    summary = content.get("summary") or {}
    metrics = summary.get("metrics") or []
    validation = content.get("validation") or {}

    esc = html.escape
    parts = [
        "<!DOCTYPE html><html lang='zh-CN'><head><meta charset='utf-8'>",
        f"<title>{esc(str(header.get('title') or '报告'))}</title>",
        "<style>"
        "body{font-family:'Microsoft YaHei','PingFang SC',Arial,sans-serif;color:#1f2937;"
        "line-height:1.65;max-width:980px;margin:32px auto;padding:0 24px;}"
        "h1{color:#17365d;margin-bottom:4px;}h2{color:#1f4e79;border-bottom:1px solid #d6e2f0;"
        "padding-bottom:4px;margin-top:26px;}table{border-collapse:collapse;width:100%;font-size:13px;}"
        "th,td{border:1px solid #c9d4e2;padding:7px 9px;text-align:left;vertical-align:top;}"
        "th{background:#eef3f9;color:#17365d;}small,.muted{color:#667085;}"
        ".caliber{background:#f7f9fc;border:1px solid #d6e2f0;border-radius:6px;padding:12px 16px;}"
        ".warn{background:#fff7e8;border-left:4px solid #e29a26;padding:8px 12px;}"
        "</style></head><body>",
        f"<h1>{esc(str(header.get('title') or '报告'))}</h1>",
    ]
    if header.get("subtitle"):
        parts.append(f"<p class='muted'>{esc(str(header['subtitle']))}</p>")
    parts.append("<p>")
    parts.append(f"报告类型：{esc(str(header.get('report_type_label') or header.get('report_type') or ''))}<br>")
    parts.append(f"统计周期：{esc(str(header.get('period_start') or ''))} ~ {esc(str(header.get('period_end') or ''))}<br>")
    parts.append(f"数据范围：{esc(str(header.get('scope_label') or header.get('department_scope') or '全公司'))}<br>")
    parts.append(f"生成时间：{esc(str(header.get('generated_at') or ''))}；生成人：{esc(str(header.get('generated_by_name') or header.get('generated_by') or '系统'))}")
    parts.append("</p>")

    parts.append("<h2>报告头部 · 统计口径（SQL Caliber）</h2><div class='caliber'><table>")
    for label, text in caliber_lines(caliber):
        parts.append(f"<tr><th style='width:210px'>{esc(label)}</th><td>{esc(text)}</td></tr>")
    parts.append("</table></div>")

    parts.append("<h2>指标摘要</h2><table><tr><th>指标</th><th>数值</th><th>单位</th><th>来源表</th><th>计算公式</th></tr>")
    for metric in metrics:
        value_text, extra = metric_display(metric)
        if extra and not isinstance(metric.get("value"), list):
            value_display = f"{value_text} {extra}".strip()
        else:
            value_display = value_text
        if isinstance(metric.get("value"), list) and extra:
            value_display = f"{value_text}<br><small>{esc(extra)}</small>"
            parts.append(
                f"<tr><td>{esc(metric_name(str(metric.get('metric_key'))))}</td><td>{esc(value_text)}</td>"
                f"<td>{esc(str(metric.get('unit') or ''))}</td><td>{esc(str(metric.get('source_table') or ''))}</td>"
                f"<td>{esc(str(metric.get('formula') or ''))}</td></tr>"
            )
            parts.append(f"<tr><td colspan='5' class='muted'>未提交名单：{esc(extra)}</td></tr>")
            continue
        parts.append(
            f"<tr><td>{esc(metric_name(str(metric.get('metric_key'))))}</td><td>{esc(value_display)}</td>"
            f"<td>{esc(str(metric.get('unit') or ''))}</td><td>{esc(str(metric.get('source_table') or ''))}</td>"
            f"<td>{esc(str(metric.get('formula') or ''))}</td></tr>"
        )
    parts.append("</table>")

    highlights = summary.get("highlights") or []
    if highlights:
        parts.append("<h2>摘要提示</h2><ul>")
        for line in highlights:
            parts.append(f"<li>{esc(str(line))}</li>")
        parts.append("</ul>")

    val_items = _validation_items(validation)
    if val_items:
        parts.append("<h2>校验与告警</h2>")
        for label, text in val_items:
            parts.append(f"<p class='warn'><strong>{esc(label)}：</strong>{esc(text)}</p>")
    if header.get("footer"):
        parts.append(f"<hr><p class='muted'>{esc(str(header['footer']))}</p>")
    parts.append("</body></html>")
    return "".join(parts)


def _register_pdf_fonts() -> tuple[str, str]:
    """优先注册本机 Microsoft YaHei；失败时用 reportlab 内置中文 CID 字体。"""
    if "normal" in _FONT_CACHE:
        return _FONT_CACHE["normal"], _FONT_CACHE["bold"]
    candidates = [
        ("JunjieYaHei", "JunjieYaHei-Bold", "msyh.ttc", "msyhbd.ttc"),
        ("SimHei", "SimHei", "simhei.ttf", "simhei.ttf"),
        ("SimSun", "SimSun", "simsun.ttc", "simsun.ttc"),
    ]
    font_dir = Path("C:/Windows/Fonts")
    for normal_name, bold_name, normal_file, bold_file in candidates:
        normal_path = font_dir / normal_file
        bold_path = font_dir / bold_file
        if not normal_path.exists():
            continue
        try:
            pdfmetrics.registerFont(TTFont(normal_name, str(normal_path), subfontIndex=0))
            chosen_bold = normal_name
            if bold_path.exists() and bold_path != normal_path:
                try:
                    pdfmetrics.registerFont(TTFont(bold_name, str(bold_path), subfontIndex=0))
                    chosen_bold = bold_name
                except Exception:
                    chosen_bold = normal_name
            _FONT_CACHE["normal"] = normal_name
            _FONT_CACHE["bold"] = chosen_bold
            return normal_name, chosen_bold
        except Exception:
            continue
    pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))
    _FONT_CACHE["normal"] = "STSong-Light"
    _FONT_CACHE["bold"] = "STSong-Light"
    return "STSong-Light", "STSong-Light"


def build_report_pdf(content: dict[str, Any]) -> bytes:
    """使用 reportlab 生成带中文字体的 PDF 字节。"""
    normal, bold = _register_pdf_fonts()
    header = content.get("header") or {}
    caliber = _caliber_from_content(content)
    summary = content.get("summary") or {}
    metrics = summary.get("metrics") or []
    validation = content.get("validation") or {}

    title_style = ParagraphStyle(
        "JunjieTitle", fontName=bold, fontSize=20, leading=28, textColor=colors.HexColor("#17365D"), spaceAfter=2
    )
    subtitle_style = ParagraphStyle(
        "JunjieSubtitle", fontName=normal, fontSize=10.5, leading=16, textColor=colors.HexColor("#2F5597"), spaceAfter=8
    )
    meta_style = ParagraphStyle(
        "JunjieMeta", fontName=normal, fontSize=9, leading=14, textColor=colors.HexColor("#475467"), spaceAfter=2
    )
    h2_style = ParagraphStyle(
        "JunjieH2", fontName=bold, fontSize=12.5, leading=18, textColor=colors.HexColor("#1F4E79"), spaceBefore=10, spaceAfter=5
    )
    body_style = ParagraphStyle(
        "JunjieBody", fontName=normal, fontSize=8.6, leading=13, textColor=colors.HexColor("#1F2937"), alignment=TA_LEFT
    )
    cell_style = ParagraphStyle(
        "JunjieCell", fontName=normal, fontSize=7.6, leading=11, textColor=colors.HexColor("#1F2937")
    )
    cell_head_style = ParagraphStyle(
        "JunjieCellHead", fontName=bold, fontSize=8, leading=11.5, textColor=colors.HexColor("#17365D")
    )
    warn_style = ParagraphStyle(
        "JunjieWarn", fontName=normal, fontSize=8.4, leading=13, textColor=colors.HexColor("#7A4D00"),
        backColor=colors.HexColor("#FFF7E8"), borderPadding=5, spaceAfter=4
    )

    def P(text: Any, style: ParagraphStyle = body_style) -> Paragraph:
        return Paragraph(html.escape(str(text or "")).replace("\n", "<br/>"), style)

    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=16 * mm,
        rightMargin=16 * mm,
        topMargin=15 * mm,
        bottomMargin=15 * mm,
        title=str(header.get("title") or "报告"),
        author="junjie_service",
    )
    story: list[Any] = []
    story.append(P(header.get("title") or "报告", title_style))
    if header.get("subtitle"):
        story.append(P(header["subtitle"], subtitle_style))
    else:
        story.append(Spacer(1, 3))
    meta_lines = [
        f"报告类型：{header.get('report_type_label') or header.get('report_type') or ''}",
        f"统计周期：{header.get('period_start') or ''} ~ {header.get('period_end') or ''}",
        f"数据范围：{header.get('scope_label') or header.get('department_scope') or '全公司'}",
        f"生成时间：{header.get('generated_at') or ''}；生成人：{header.get('generated_by_name') or header.get('generated_by') or '系统'}",
    ]
    for line in meta_lines:
        story.append(P(line, meta_style))

    story.append(P("一、报告头部 · 统计口径（SQL Caliber）", h2_style))
    caliber_rows = [[P("口径项", cell_head_style), P("内容", cell_head_style)]]
    for label, text in caliber_lines(caliber):
        caliber_rows.append([P(label, cell_style), P(text, cell_style)])
    caliber_table = Table(caliber_rows, colWidths=[37 * mm, 141 * mm], repeatRows=1)
    caliber_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#EEF3F9")),
                ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#C9D4E2")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 5),
                ("RIGHTPADDING", (0, 0), (-1, -1), 5),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ]
        )
    )
    story.append(caliber_table)

    story.append(P("二、指标摘要", h2_style))
    metric_rows = [
        [
            P("指标", cell_head_style),
            P("数值", cell_head_style),
            P("单位", cell_head_style),
            P("来源表", cell_head_style),
            P("计算公式", cell_head_style),
        ]
    ]
    for metric in metrics:
        value_text, _extra = metric_display(metric)
        metric_rows.append(
            [
                P(metric_name(str(metric.get("metric_key"))), cell_style),
                P(value_text, cell_style),
                P(metric.get("unit") or "", cell_style),
                P(metric.get("source_table") or "", cell_style),
                P(metric.get("formula") or "", cell_style),
            ]
        )
    metric_table = Table(metric_rows, colWidths=[25 * mm, 18 * mm, 12 * mm, 51 * mm, 72 * mm], repeatRows=1)
    metric_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#EEF3F9")),
                ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#C9D4E2")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 4),
                ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                ("TOPPADDING", (0, 0), (-1, -1), 3.5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3.5),
            ]
        )
    )
    story.append(metric_table)

    # 名单类指标补充一段，避免长名单挤在表格单元格里。
    for metric in metrics:
        value = metric.get("value")
        if isinstance(value, list):
            _text, names = metric_display(metric)
            story.append(Spacer(1, 4))
            story.append(P(f"未提交名单（{len(value)} 人）：{names or '无'}", meta_style))

    highlights = [str(item) for item in (summary.get("highlights") or [])]
    if highlights:
        story.append(P("三、摘要提示", h2_style))
        for line in highlights:
            story.append(P("• " + line, body_style))
    val_items = _validation_items(validation)
    if val_items:
        story.append(P("四、校验与告警", h2_style))
        for label, text in val_items:
            story.append(P(f"{label}：{text}", warn_style))
    if header.get("footer"):
        story.append(Spacer(1, 8))
        story.append(P(header["footer"], meta_style))

    def _footer(canvas: Any, doc_obj: Any) -> None:
        canvas.saveState()
        canvas.setFont(normal, 8)
        canvas.setFillColor(colors.HexColor("#667085"))
        page_text = f"第 {doc_obj.page} 页"
        canvas.drawCentredString(A4[0] / 2, 8 * mm, page_text)
        canvas.setFont(normal, 7)
        short_title = str(header.get("title") or "报告")[:38]
        canvas.drawString(16 * mm, 8 * mm, short_title)
        canvas.restoreState()

    doc.build(story, onFirstPage=_footer, onLaterPages=_footer)
    return buffer.getvalue()


def build_report_xlsx(content: dict[str, Any]) -> bytes:
    """使用 openpyxl 生成工作簿；首个工作表头部包含完整 sql_caliber。"""
    header = content.get("header") or {}
    caliber = _caliber_from_content(content)
    summary = content.get("summary") or {}
    metrics = summary.get("metrics") or []
    validation = content.get("validation") or {}

    wb = Workbook()
    ws = wb.active
    ws.title = "报告概览"
    dark = "17365D"
    blue = "1F4E79"
    light = "EEF3F9"
    thin = Side(style="thin", color="C9D4E2")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    title_font = Font(name="Microsoft YaHei", size=16, bold=True, color=dark)
    sub_font = Font(name="Microsoft YaHei", size=10, bold=True, color="2F5597")
    section_font = Font(name="Microsoft YaHei", size=11, bold=True, color=blue)
    head_font = Font(name="Microsoft YaHei", size=9.5, bold=True, color=dark)
    body_font = Font(name="Microsoft YaHei", size=9.5, color="1F2937")
    wrap = Alignment(wrap_text=True, vertical="top")
    fill_head = PatternFill("solid", fgColor=light)

    ws.merge_cells("A1:E1")
    ws["A1"] = str(header.get("title") or "报告")
    ws["A1"].font = title_font
    ws["A1"].alignment = Alignment(vertical="center")
    ws.row_dimensions[1].height = 28
    row = 2
    if header.get("subtitle"):
        ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=5)
        ws.cell(row=row, column=1, value=str(header["subtitle"])).font = sub_font
        row += 1
    meta = [
        ("报告类型", header.get("report_type_label") or header.get("report_type") or ""),
        ("统计周期", f"{header.get('period_start') or ''} ~ {header.get('period_end') or ''}"),
        ("数据范围", header.get("scope_label") or header.get("department_scope") or "全公司"),
        ("生成时间", header.get("generated_at") or ""),
        ("生成人", header.get("generated_by_name") or header.get("generated_by") or "系统"),
    ]
    for label, value in meta:
        ws.cell(row=row, column=1, value=label).font = head_font
        ws.merge_cells(start_row=row, start_column=2, end_row=row, end_column=5)
        ws.cell(row=row, column=2, value=str(value)).font = body_font
        row += 1
    row += 1

    ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=5)
    ws.cell(row=row, column=1, value="报告头部 · 统计口径（SQL Caliber）").font = section_font
    row += 1
    for col, text in enumerate(["口径项", "内容"], start=1):
        cell = ws.cell(row=row, column=col, value=text)
        cell.font = head_font
        cell.fill = fill_head
        cell.border = border
        cell.alignment = wrap
    ws.merge_cells(start_row=row, start_column=2, end_row=row, end_column=5)
    row += 1
    for label, text in caliber_lines(caliber):
        ws.cell(row=row, column=1, value=label).font = body_font
        ws.cell(row=row, column=1).border = border
        ws.cell(row=row, column=1).alignment = wrap
        ws.merge_cells(start_row=row, start_column=2, end_row=row, end_column=5)
        cell = ws.cell(row=row, column=2, value=text)
        cell.font = body_font
        cell.alignment = wrap
        for col in range(1, 6):
            ws.cell(row=row, column=col).border = border
        row += 1
    row += 1

    ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=5)
    ws.cell(row=row, column=1, value="指标摘要").font = section_font
    row += 1
    metric_headers = ["指标", "数值", "单位", "来源表", "计算公式"]
    for col, text in enumerate(metric_headers, start=1):
        cell = ws.cell(row=row, column=col, value=text)
        cell.font = head_font
        cell.fill = fill_head
        cell.border = border
        cell.alignment = wrap
    row += 1
    for metric in metrics:
        value_text, extra = metric_display(metric)
        value_display = value_text
        if isinstance(metric.get("value"), list) and extra:
            value_display = f"{value_text}（{extra}）"
        elif extra:
            value_display = f"{value_text} {extra}".strip()
        values = [
            metric_name(str(metric.get("metric_key"))),
            value_display,
            metric.get("unit") or "",
            metric.get("source_table") or "",
            metric.get("formula") or "",
        ]
        for col, val in enumerate(values, start=1):
            cell = ws.cell(row=row, column=col, value=str(val))
            cell.font = body_font
            cell.border = border
            cell.alignment = wrap
        row += 1
    row += 1

    highlights = [str(item) for item in (summary.get("highlights") or [])]
    val_items = _validation_items(validation)
    if highlights or val_items:
        ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=5)
        ws.cell(row=row, column=1, value="摘要提示 / 校验与告警").font = section_font
        row += 1
        for line in highlights:
            ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=5)
            cell = ws.cell(row=row, column=1, value="• " + line)
            cell.font = body_font
            cell.alignment = wrap
            row += 1
        for label, text in val_items:
            ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=5)
            cell = ws.cell(row=row, column=1, value=f"{label}：{text}")
            cell.font = Font(name="Microsoft YaHei", size=9.5, color="7A4D00")
            cell.alignment = wrap
            cell.fill = PatternFill("solid", fgColor="FFF7E8")
            row += 1
    row += 1
    if header.get("footer"):
        ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=5)
        cell = ws.cell(row=row, column=1, value=str(header["footer"]))
        cell.font = Font(name="Microsoft YaHei", size=8.5, italic=True, color="667085")
        cell.alignment = wrap
        row += 1

    widths = [25, 28, 10, 36, 62]
    for idx, width in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(idx)].width = width

    # 指标明细（含未提交名单明细）。
    ws2 = wb.create_sheet("指标明细")
    headers2 = ["metric_key", "指标名称", "数值", "单位", "来源表", "计算公式"]
    for col, text in enumerate(headers2, start=1):
        cell = ws2.cell(row=1, column=col, value=text)
        cell.font = head_font
        cell.fill = fill_head
        cell.border = border
    for idx, metric in enumerate(metrics, start=2):
        value_text, _extra = metric_display(metric)
        vals = [
            metric.get("metric_key") or "",
            metric_name(str(metric.get("metric_key"))),
            value_text if isinstance(metric.get("value"), list) else metric.get("value"),
            metric.get("unit") or "",
            metric.get("source_table") or "",
            metric.get("formula") or "",
        ]
        for col, val in enumerate(vals, start=1):
            cell = ws2.cell(row=idx, column=col, value=val)
            cell.font = body_font
            cell.border = border
            cell.alignment = wrap
    for idx, width in enumerate([20, 18, 30, 10, 42, 70], start=1):
        ws2.column_dimensions[get_column_letter(idx)].width = width

    # 名单明细单独一页，便于业务使用。
    roster_metrics = [
        metric for metric in metrics if isinstance(metric.get("value"), list) and metric.get("value")
    ]
    if roster_metrics:
        ws3 = wb.create_sheet("未提交名单")
        for m_idx, metric in enumerate(roster_metrics):
            start_row = 1 if m_idx == 0 else ws3.max_row + 2
            ws3.cell(row=start_row, column=1, value=f"{metric_name(str(metric.get('metric_key')))}（{len(metric['value'])} 人）").font = section_font
            rows = metric["value"]
            keys: list[str] = []
            for item in rows:
                if isinstance(item, dict):
                    for key in item:
                        if key not in keys:
                            keys.append(key)
            if not keys:
                keys = ["value"]
            for col, key in enumerate(keys, start=1):
                cell = ws3.cell(row=start_row + 1, column=col, value=key)
                cell.font = head_font
                cell.fill = fill_head
                cell.border = border
            for r_idx, item in enumerate(rows, start=start_row + 2):
                for col, key in enumerate(keys, start=1):
                    val = item.get(key) if isinstance(item, dict) else item
                    if isinstance(val, (dict, list)):
                        val = str(val)
                    cell = ws3.cell(row=r_idx, column=col, value=val)
                    cell.font = body_font
                    cell.border = border
            for idx in range(1, len(keys) + 1):
                ws3.column_dimensions[get_column_letter(idx)].width = 20

    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()
