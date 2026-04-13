"""
exporter.py — Generate color-coded Excel output files.

File 1: remote_jobs_YYYY-MM-DD.xlsx   (included jobs, scored + formatted)
File 2: excluded_jobs_YYYY-MM-DD.xlsx (filtered-out jobs, with reason)
"""
import logging
import os
from datetime import datetime, timezone

import openpyxl
from dateutil import parser as dateparser
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

logger = logging.getLogger(__name__)

OUTPUT_DIR = os.path.join(os.path.dirname(__file__), "output")

# ── Palette ────────────────────────────────────────────────────────────────────
C_HEADER_MAIN   = "1F3864"  # dark navy
C_HEADER_EXCL   = "C00000"  # dark red
C_SUMMARY       = "DEEAF1"  # light blue
C_HIGH          = "C6EFCE"  # light green
C_MEDIUM        = "FFEB9C"  # light yellow
C_LOW           = "FCE4D6"  # light orange
C_UNVERIFIED    = "F2F2F2"  # light grey
C_EXCL_ROW      = "FCE4D6"
C_ATS_BORDER    = "BF8F00"  # gold
C_WHITE         = "FFFFFF"
C_LINK          = "0563C1"


def _darken(hex_color: str, factor: float = 0.92) -> str:
    r = int(int(hex_color[0:2], 16) * factor)
    g = int(int(hex_color[2:4], 16) * factor)
    b = int(int(hex_color[4:6], 16) * factor)
    return f"{r:02X}{g:02X}{b:02X}"


def _row_color(score_label: str, alt: bool = False) -> str:
    base = {
        "High Confidence": C_HIGH,
        "Medium Confidence": C_MEDIUM,
        "Low Confidence": C_LOW,
    }.get(score_label, C_UNVERIFIED)
    return _darken(base) if alt else base


def _fill(hex_color: str) -> PatternFill:
    return PatternFill(start_color=hex_color, end_color=hex_color, fill_type="solid")


def _fmt_bool(val) -> str:
    if val is True:
        return "Yes"
    if val is False:
        return "No"
    return "Unchecked"


def _fmt_date(date_str: str) -> str:
    if not date_str:
        return ""
    try:
        dt = dateparser.parse(str(date_str))
        return dt.strftime("%Y-%m-%d") if dt else str(date_str)
    except Exception:
        return str(date_str)


def _auto_col_width(ws, min_w: int = 15, max_w: int = 50):
    for col in ws.columns:
        max_len = 0
        col_letter = get_column_letter(col[0].column)
        for cell in col:
            try:
                if cell.value:
                    max_len = max(max_len, len(str(cell.value)))
            except Exception:
                pass
        ws.column_dimensions[col_letter].width = max(min_w, min(max_len + 2, max_w))


# ── Included jobs Excel ────────────────────────────────────────────────────────

def generate_included_excel(jobs: list, output_dir: str = None) -> str:
    out = output_dir or OUTPUT_DIR
    os.makedirs(out, exist_ok=True)
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    filepath = os.path.join(out, f"remote_jobs_{today}.xlsx")

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = f"Product Jobs {today}"

    # Stats for summary row
    ats_n        = sum(1 for j in jobs if j.get("ats_direct"))
    high_n       = sum(1 for j in jobs if j.get("score_label") == "High Confidence")
    medium_n     = sum(1 for j in jobs if j.get("score_label") == "Medium Confidence")
    low_n        = sum(1 for j in jobs if j.get("score_label") == "Low Confidence")
    unverified_n = sum(1 for j in jobs if j.get("score_label") == "Unverified")

    # ── Row 1: column headers ──────────────────────────────────────────────────
    headers = [
        "Job Title", "Company", "Location", "Timezone",
        "Date Posted", "Source", "ATS Direct", "Score",
        "Confidence", "Domain Verified", "Google Jobs Match",
        "LinkedIn Match", "Job URL",
    ]
    ncols = len(headers)
    hdr_fill = _fill(C_HEADER_MAIN)
    hdr_font = Font(bold=True, color=C_WHITE)

    for ci, h in enumerate(headers, 1):
        cell = ws.cell(row=1, column=ci, value=h)
        cell.fill = hdr_fill
        cell.font = hdr_font
        cell.alignment = Alignment(horizontal="center", vertical="center")

    ws.freeze_panes = "A2"
    ws.auto_filter.ref = f"A1:{get_column_letter(ncols)}1"

    # ── Row 2: summary (merged) ────────────────────────────────────────────────
    now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M")
    summary = (
        f"Generated: {now_str} SGT  |  Total: {len(jobs)}  |  "
        f"ATS Direct: {ats_n}  |  High: {high_n}  |  "
        f"Medium: {medium_n}  |  Low: {low_n}  |  Unverified: {unverified_n}"
    )
    ws.merge_cells(f"A2:{get_column_letter(ncols)}2")
    sc = ws.cell(row=2, column=1, value=summary)
    sc.fill = _fill(C_SUMMARY)
    sc.font = Font(italic=True)
    sc.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
    ws.row_dimensions[2].height = 28

    # ── Rows 3+: data sorted by score descending ───────────────────────────────
    sorted_jobs = sorted(jobs, key=lambda j: j.get("quality_score", 0), reverse=True)
    band_counts: dict = {}
    gold_border_side = Side(style="medium", color=C_ATS_BORDER)

    for ri, job in enumerate(sorted_jobs, start=3):
        label = job.get("score_label", "Unverified")
        band_counts[label] = band_counts.get(label, 0) + 1
        alt = band_counts[label] % 2 == 0
        row_fill = _fill(_row_color(label, alt))
        ats = bool(job.get("ats_direct"))

        row_values = [
            job.get("job_title", ""),
            job.get("company", ""),
            job.get("location_requirement", ""),
            job.get("timezone_info", ""),
            _fmt_date(job.get("date_posted")),
            job.get("source", ""),
            "Yes" if ats else "No",
            job.get("quality_score", 0),
            label,
            _fmt_bool(job.get("domain_verified")),
            _fmt_bool(job.get("google_jobs_match")),
            _fmt_bool(job.get("linkedin_match")),
            job.get("job_url", ""),
        ]

        for ci, val in enumerate(row_values, 1):
            cell = ws.cell(row=ri, column=ci, value=val)
            cell.fill = row_fill
            cell.alignment = Alignment(vertical="center")
            if ats and ci == 1:
                cell.border = Border(left=gold_border_side)

        # Clickable hyperlink in column 13 (Job URL)
        url = job.get("job_url", "")
        if url:
            url_cell = ws.cell(row=ri, column=13)
            url_cell.hyperlink = url
            url_cell.value = url
            url_cell.font = Font(color=C_LINK, underline="single")
            url_cell.fill = row_fill

    _auto_col_width(ws)
    wb.save(filepath)
    logger.info(f"Included jobs Excel: {filepath} ({len(sorted_jobs)} rows)")
    return filepath


# ── Excluded jobs Excel ────────────────────────────────────────────────────────

def generate_excluded_excel(excluded_jobs: list, output_dir: str = None) -> str:
    out = output_dir or OUTPUT_DIR
    os.makedirs(out, exist_ok=True)
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    filepath = os.path.join(out, f"excluded_jobs_{today}.xlsx")

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = f"Excluded Jobs {today}"

    headers = ["Job Title", "Company", "Job URL", "Source", "Date Posted", "Exclusion Reason"]
    ncols = len(headers)
    hdr_fill = _fill(C_HEADER_EXCL)
    hdr_font = Font(bold=True, color=C_WHITE)

    for ci, h in enumerate(headers, 1):
        cell = ws.cell(row=1, column=ci, value=h)
        cell.fill = hdr_fill
        cell.font = hdr_font
        cell.alignment = Alignment(horizontal="center", vertical="center")

    ws.auto_filter.ref = f"A1:{get_column_letter(ncols)}1"
    ws.freeze_panes = "A2"

    row_fill = _fill(C_EXCL_ROW)
    for ri, job in enumerate(excluded_jobs, start=2):
        for ci, val in enumerate([
            job.get("job_title", ""),
            job.get("company", ""),
            job.get("job_url", ""),
            job.get("source", ""),
            _fmt_date(job.get("date_posted")),
            job.get("exclusion_reason", ""),
        ], 1):
            cell = ws.cell(row=ri, column=ci, value=val)
            cell.fill = row_fill
            cell.alignment = Alignment(vertical="center")

    _auto_col_width(ws)
    wb.save(filepath)
    logger.info(f"Excluded jobs Excel: {filepath} ({len(excluded_jobs)} rows)")
    return filepath
