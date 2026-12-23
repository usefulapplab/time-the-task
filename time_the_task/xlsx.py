"""Minimal .xlsx writer using only the Python standard library (zipfile + XML)."""
import os
import re
import zipfile
from datetime import datetime
from xml.sax.saxutils import escape

from .core import APP_ID, fmt_dur, downloads_dir

_ILLEGAL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def _col(n):
    s = ""
    while n:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


def _cell(ref, value, style=0):
    st = f' s="{style}"' if style else ""
    if isinstance(value, bool):
        value = str(value)
    if isinstance(value, (int, float)):
        return f'<c r="{ref}"{st}><v>{value!r}</v></c>' if isinstance(value, float) else f'<c r="{ref}"{st}><v>{value}</v></c>'
    text = escape(_ILLEGAL.sub("", "" if value is None else str(value)))
    return f'<c r="{ref}" t="inlineStr"{st}><is><t xml:space="preserve">{text}</t></is></c>'


def _sheet_xml(rows, widths=None):
    cols = ""
    if widths:
        cols = "<cols>" + "".join(
            f'<col min="{i}" max="{i}" width="{w}" customWidth="1"/>' for i, w in enumerate(widths, 1)
        ) + "</cols>"
    body = []
    for ri, row in enumerate(rows, 1):
        cells = "".join(_cell(f"{_col(ci)}{ri}", v, 1 if ri == 1 else 0) for ci, v in enumerate(row, 1))
        body.append(f'<row r="{ri}">{cells}</row>')
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/></sheetView></sheetViews>'
        + cols + "<sheetData>" + "".join(body) + "</sheetData></worksheet>"
    )


def write_xlsx(path, sheets):
    """sheets: list of (name, rows, widths). First row of each sheet is the bold header."""
    n = len(sheets)
    ct = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
          '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">',
          '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>',
          '<Default Extension="xml" ContentType="application/xml"/>',
          '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>',
          '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>']
    for i in range(1, n + 1):
        ct.append(f'<Override PartName="/xl/worksheets/sheet{i}.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>')
    ct.append("</Types>")
    wb = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
          '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets>']
    rels = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">']
    for i, (name, _rows, _w) in enumerate(sheets, 1):
        safe = escape(re.sub(r"[\[\]:*?/\\]", "_", name)[:31])
        wb.append(f'<sheet name="{safe}" sheetId="{i}" r:id="rId{i}"/>')
        rels.append(f'<Relationship Id="rId{i}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet{i}.xml"/>')
    wb.append("</sheets></workbook>")
    rels.append(f'<Relationship Id="rId{n + 1}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>')
    rels.append("</Relationships>")
    styles = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
              '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
              '<fonts count="2"><font><sz val="11"/><name val="Calibri"/></font><font><b/><sz val="11"/><name val="Calibri"/></font></fonts>'
              '<fills count="2"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill></fills>'
              '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
              '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
              '<cellXfs count="2"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
              '<xf numFmtId="0" fontId="1" fillId="0" borderId="0" xfId="0" applyFont="1"/></cellXfs>'
              '</styleSheet>')
    root_rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                 '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                 '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
                 '</Relationships>')
    tmp = path + ".part"
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", "".join(ct))
        z.writestr("_rels/.rels", root_rels)
        z.writestr("xl/workbook.xml", "".join(wb))
        z.writestr("xl/_rels/workbook.xml.rels", "".join(rels))
        z.writestr("xl/styles.xml", styles)
        for i, (_name, rows, widths) in enumerate(sheets, 1):
            z.writestr(f"xl/worksheets/sheet{i}.xml", _sheet_xml(rows, widths))
    os.replace(tmp, path)
    return path


def build_sheets(summary, range_label):
    money = bool(summary.get("has_rates"))
    srows = [["Task", "Total Hours", "Total Minutes", "Formatted Time", "Sessions", "Share %"]]
    if money:
        srows[0].append("Amount ($)")
    for r in summary["rows"]:
        secs = r["seconds"]
        row = [r["task"], round(secs / 3600, 2), round(secs / 60, 1), fmt_dur(secs),
               int(r["sessions"]), round(r["share"], 1)]
        if money:
            row.append(round(r["amount"], 2) if r.get("rated") and r.get("amount") is not None else "")
        srows.append(row)
    tot = summary["total_seconds"]
    total_row = ["Total (" + range_label + ")", round(tot / 3600, 2), round(tot / 60, 1), fmt_dur(tot),
                 sum(int(r["sessions"]) for r in summary["rows"]), 100.0 if tot > 0 else 0.0]
    if money:
        total_row.append(round(summary.get("total_amount") or 0.0, 2))
    srows.append(total_row)
    lrows = [["Date", "Task", "Start", "End", "Duration Minutes", "Formatted Duration"]]
    if money:
        lrows[0] += ["Hourly Rate ($)", "Amount ($)"]
    for s in summary["sessions"]:
        secs = max(0.0, (s.end - s.start).total_seconds())
        row = [s.start.strftime("%Y-%m-%d"), s.task + (" (running)" if s.live else ""),
               s.start.strftime("%H:%M:%S"), "" if s.live else s.end.strftime("%H:%M:%S"),
               round(secs / 60, 1), fmt_dur(secs)]
        if money:
            rated = getattr(s, "rate", None) is not None
            row += [round(s.rate, 2), round(s.amount or 0.0, 2)] if rated else ["", ""]
        lrows.append(row)
    return [("Summary", srows, [32, 12, 14, 16, 10, 10] + ([12] if money else [])),
            ("Log", lrows, [12, 32, 10, 10, 17, 18] + ([15, 12] if money else []))]


def export_summary(summary, range_label, directory=None, when=None):
    directory = directory or downloads_dir()
    os.makedirs(directory, exist_ok=True)
    when = when or datetime.now()
    base = f"{APP_ID}-{when.strftime('%Y-%m-%d-%H%M%S')}"
    path = os.path.join(directory, base + ".xlsx")
    i = 2
    while os.path.exists(path):
        path = os.path.join(directory, f"{base}-{i}.xlsx")
        i += 1
    return write_xlsx(path, build_sheets(summary, range_label))
