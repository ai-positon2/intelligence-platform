"""Liine Call Log: the Excel download, laid out exactly like the brand's sheet.

One sheet per tab, named as in the brand's Google Sheet ("Liine Calls", "Liine Forms"), with the brand's own columns in its own
order and with its own headers (the brands' sheets differ after column AQ), the "Lead Status look" -> "Type of the Call" table in
the rows at the top as the sheet has it, and the header row frozen. Dates (Date, Date_1, WeekDay) are real dates, Duration is a
number, the TRUE/FALSE columns are true and false; every other cell is text, written as text so a spreadsheet never runs a cell
that starts with = + - @ as a formula. A cell longer than Excel allows (32,767 characters) is cut, and says so.
"""
from __future__ import annotations

import io
import re

from . import liine_calls as lc
from .paid_strategy import _CONTROL

XLSX_MAX = 32767
BOOL_COLS = {6, 32, 41}                                                 # Pending_Liine_Review, First_Time_Interaction, Helper_Cell
NUMBER_COLS = {lc.C_DURATION}
WIDE = {"transcript": 60, "summary": 70}


def file_name(brand, tab=None):
    base = re.sub(r"[^A-Za-z0-9]+", "-", brand.get("short") or brand["key"]).strip("-")
    return "%s-%s.xlsx" % (base, "Liine-Calls-and-Forms" if tab is None else lc.TABS[tab].replace(" ", "-"))


def _value(i, v, date_cols):
    v = "" if v is None else v
    if i in date_cols:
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
    """The .xlsx as bytes. `tabs` is [(tab, header, rows, lookup pairs)]: the tab's headers in the brand's order and its rows,
    each a list of cells in that order."""
    from openpyxl import Workbook
    from openpyxl.cell import WriteOnlyCell
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = Workbook(write_only=True)
    head_font = Font(bold=True)
    head_fill = PatternFill("solid", fgColor="D9E2F3")
    for tab, header, rows, table in tabs:
        width = len(header)
        names = [str(h).strip().lower() for h in header]
        team_at = lambda n: next((i for i, h in enumerate(names) if i >= lc.N_LIINE and h == n), None)  # noqa: E731
        date_cols = {lc.C_DATE: "mm/dd/yyyy"}
        for n in ("date_1", "weekday"):
            if team_at(n) is not None:
                date_cols[team_at(n)] = "m/d/yyyy"
        k_at, v_at = team_at("lead status look"), team_at("type of the call")
        ws = wb.create_sheet(lc.TABS[tab])
        ws.freeze_panes = "A2"
        for i in range(width):
            ws.column_dimensions[get_column_letter(i + 1)].width = WIDE.get(names[i], 18) if i >= lc.N_LIINE else 18
        head = []
        for h in header:
            c = WriteOnlyCell(ws, value=h if h else None)
            c.font, c.fill = head_font, head_fill
            c.data_type = "s"
            head.append(c)
        ws.append(head)
        n = max(len(rows), len(table) if k_at is not None else 0)
        for r in range(n):
            cells = list(rows[r]) if r < len(rows) else [""] * width
            cells = (cells + [""] * width)[:width]
            if k_at is not None and v_at is not None:
                cells[k_at], cells[v_at] = table[r] if r < len(table) else ("", "")
            out = []
            for i, v in enumerate(cells):
                val = _value(i, v, date_cols)
                c = WriteOnlyCell(ws, value=val if val != "" else None)
                if isinstance(val, str) and val:
                    c.data_type = "s"
                elif i in date_cols and hasattr(val, "year"):
                    c.number_format = date_cols[i]
                out.append(c)
            ws.append(out)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
