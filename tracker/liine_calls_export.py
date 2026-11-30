"""Liine Call Log: the Excel download, laid out exactly like the brand's sheet.

One sheet per tab, named as in the brand's Google Sheet ("Liine Calls", "Liine Forms"), with the same 53 columns A..BA in
the same order and with the same headers, the AZ:BA lookup table in rows 2 onwards as the sheet has it, and the header row
frozen. Dates (Date, Date_1, WeekDay) are real dates, Duration is a number, the TRUE/FALSE columns are true and false; every
other cell is text, written as text so a spreadsheet never runs a cell that starts with = + - @ as a formula. A cell longer
than Excel allows (32,767 characters) is cut, and says so.
"""
from __future__ import annotations

import io
import re

from . import liine_calls as lc
from .paid_strategy import _CONTROL

XLSX_MAX = 32767
DATE_COLS = {lc.C_DATE: "mm/dd/yyyy", lc.C_AR: "m/d/yyyy", lc.C_AS: "m/d/yyyy"}
BOOL_COLS = {6, 32, 41}                                                 # Pending_Liine_Review, First_Time_Interaction, Helper_Cell
NUMBER_COLS = {lc.C_DURATION}
WIDTHS = {lc.C_AW: 60, lc.C_AX: 70}


def file_name(brand, tab=None):
    base = re.sub(r"[^A-Za-z0-9]+", "-", brand.get("short") or brand["key"]).strip("-")
    return "%s-%s.xlsx" % (base, "Liine-Calls-and-Forms" if tab is None else lc.TABS[tab].replace(" ", "-"))


def _value(i, v):
    v = "" if v is None else v
    if i in DATE_COLS:
        d = lc.parse_date(str(v)) if not hasattr(v, "year") else v
        return d if d else str(v)
    if i in BOOL_COLS and str(v).strip().upper() in ("TRUE", "FALSE"):
        return str(v).strip().upper() == "TRUE"
    if i in NUMBER_COLS and re.match(r"^-?\d+(\.\d+)?$", str(v).strip()):
        f = float(v)
        return int(f) if f.is_integer() else f
    s = _CONTROL.sub("", str(v))
    if len(s) > XLSX_MAX:
        s = s[:XLSX_MAX - 40] + " [cut: too long for one Excel cell]"
    return s


def workbook(brand, tabs):
    """The .xlsx as bytes. `tabs` is [(tab, rows, lookup pairs)], rows being lists of 53 cells."""
    from openpyxl import Workbook
    from openpyxl.cell import WriteOnlyCell
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = Workbook(write_only=True)
    head_font = Font(bold=True)
    head_fill = PatternFill("solid", fgColor="D9E2F3")
    for tab, rows, table in tabs:
        ws = wb.create_sheet(lc.TABS[tab])
        ws.freeze_panes = "A2"
        for i in range(lc.WIDTH):
            ws.column_dimensions[get_column_letter(i + 1)].width = WIDTHS.get(i, 18)
        head = []
        for h in lc.header(tab):
            c = WriteOnlyCell(ws, value=h)
            c.font, c.fill = head_font, head_fill
            c.data_type = "s"
            head.append(c)
        ws.append(head)
        n = max(len(rows), len(table))
        for r in range(n):
            cells = list(rows[r]) if r < len(rows) else [""] * lc.WIDTH
            cells = (cells + [""] * lc.WIDTH)[:lc.WIDTH]
            cells[lc.C_AY] = ""
            cells[lc.C_AZ], cells[lc.C_BA] = table[r] if r < len(table) else ("", "")
            out = []
            for i, v in enumerate(cells):
                val = _value(i, v)
                c = WriteOnlyCell(ws, value=val if val != "" else None)
                if isinstance(val, str) and val:
                    c.data_type = "s"
                elif i in DATE_COLS and hasattr(val, "year"):
                    c.number_format = DATE_COLS[i]
                out.append(c)
            ws.append(out)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
