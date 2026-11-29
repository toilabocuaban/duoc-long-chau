"""Shared Excel building blocks for the module reports (same look as Long_Chau_Tong_Hop_Bao_Cao.xlsx)."""
import math
import re
import zipfile
from collections import defaultdict

from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

TITLE_COLOR = '000000'
FILL_HEAD = PatternFill('solid', fgColor='D9E1F2')
FILL_SECTION = PatternFill('solid', fgColor=TITLE_COLOR)
FILL_OK = PatternFill('solid', fgColor='C6EFCE')
FILL_BAD = PatternFill('solid', fgColor='FFC7CE')
FILL_INFO = PatternFill('solid', fgColor='FFF2CC')
THIN = Side(style='thin', color='A6A6A6')
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
WRAP = Alignment(wrap_text=True, vertical='top')
OK, BAD, INFO = 'ĐẠT', 'KHÔNG ĐẠT', 'THAM KHẢO'
HOUR = 3600.0


def save_workbook(wb, path):
    """wb.save that Excel can open: openpyxl 3.1.2 on Python 3.12 writes the file dates as
    '...+00:00Z' (invalid), and Excel then reports the whole workbook as damaged."""
    wb.save(path)
    with zipfile.ZipFile(path) as z:
        parts = [(i, z.read(i.filename)) for i in z.infolist()]
    with zipfile.ZipFile(path, 'w', zipfile.ZIP_DEFLATED) as z:
        for info, data in parts:
            if info.filename == 'docProps/core.xml':
                data = re.sub(rb'\+00:00Z', b'Z', data)
            z.writestr(info, data)


def hms(minutes):
    """Minutes -> 'h:mm:ss'."""
    if minutes is None:
        return '—'
    s = int(round(minutes * 60))
    return f'{s // 3600:d}:{s % 3600 // 60:02d}:{s % 60:02d}'


def percentile(values, p):
    if not values:
        return 0.0
    v = sorted(values)
    k = (len(v) - 1) * p
    lo, hi = math.floor(k), math.ceil(k)
    return v[lo] + (v[hi] - v[lo]) * (k - lo)


def stats(values):
    return {'tb': (sum(values) / len(values)) if values else 0.0, 'min': min(values) if values else 0.0,
            'max': max(values) if values else 0.0, 'p95': percentile(values, .95), 'n': len(values)}


def add_interval(by_hour, t0, t1, weight=1.0):
    """Add weight * seconds of [t0, t1] to the hour buckets it overlaps."""
    t = t0
    while t < t1 - 1e-9:
        h = int(t // HOUR)
        end = min(t1, (h + 1) * HOUR)
        by_hour[h] += weight * (end - t)
        t = end


LINE_PT = 15.0          # height of one text line at 11 pt (points)


def text_lines(value, width, bold=False, size=11):
    """Estimated number of lines a value needs in a wrapped cell `width` characters wide (Excel column units)."""
    if value is None or value == '':
        return 1
    if isinstance(value, float):
        value = f'{value:,.2f}'
    # Conservative: word wrapping leaves the end of each line partly empty, Vietnamese diacritics widen glyphs.
    chars = max(1.0, width * (0.98 if bold else 1.08) * 11.0 / size - 2)
    return sum(max(1, math.ceil(len(seg) / chars)) for seg in str(value).split('\n'))


class Sheet:
    """Small writer that keeps a cursor row and applies the common styles.

    Layout rules (Excel does not size rows of files written by openpyxl by itself):
      - text is left aligned, numbers right aligned, verdicts centred; everything vertically centred and wrapped;
      - each row gets the height its longest wrapped cell needs;
      - a table narrower than the sheet stretches its last column to the sheet width (merged), so notes are not
        squeezed into a narrow column; notes / paragraphs are merged across the sheet width and wrapped."""
    def __init__(self, ws, widths):
        self.ws = ws
        self.row = 1
        self.widths = list(widths)
        self.ncol = len(self.widths)
        self.cols = None          # width (columns) of the current table
        self.blank = set()        # columns of the current table without a header title
        for i, w in enumerate(widths, 1):
            ws.column_dimensions[get_column_letter(i)].width = w

    # ---------------------------------------------------------------- helpers
    def _span_width(self, c0, c1):
        return sum(self.widths[c0 - 1:c1]) if c1 <= self.ncol else sum(self.widths[c0 - 1:]) + 10 * (c1 - self.ncol)

    def _merge(self, c0, c1, border=False):
        if c1 > c0:
            self.ws.merge_cells(start_row=self.row, start_column=c0, end_row=self.row, end_column=c1)
            if border:
                for col in range(c0 + 1, c1 + 1):
                    self.ws.cell(self.row, col).border = BORDER

    def _height(self, lines, size=11, pad=4):
        self.ws.row_dimensions[self.row].height = max(LINE_PT * size / 11, lines * LINE_PT * size / 11 + pad)

    def _paragraph(self, text, font, span=None):
        """One merged, wrapped text row across the sheet (or `span` columns)."""
        end = max(1, min(span or self.ncol, self.ncol))
        c = self.ws.cell(self.row, 1, text)
        c.font = font
        c.alignment = Alignment(wrap_text=True, vertical='center', horizontal='left')
        self._merge(1, end)
        self._height(text_lines(text, self._span_width(1, end), font.bold, font.size or 11), font.size or 11)
        self.row += 1

    # ---------------------------------------------------------------- blocks
    def title(self, text, sub=None):
        c = self.ws.cell(self.row, 1, text)
        c.font = Font(bold=True, size=15, color=TITLE_COLOR)
        c.alignment = Alignment(vertical='center')
        self.ws.row_dimensions[self.row].height = 26
        self.row += 1
        if sub:
            self._paragraph(sub, Font(italic=True, color='595959'))
        self.row += 1
        self.cols = None

    def section(self, text, ncol):
        for col in range(1, ncol + 1):
            self.ws.cell(self.row, col).fill = FILL_SECTION
        c = self.ws.cell(self.row, 1, text)
        c.font = Font(bold=True, color='FFFFFF', size=12)
        c.alignment = Alignment(vertical='center')
        self.ws.row_dimensions[self.row].height = 22
        self.row += 1
        self.cols = None

    def _groups(self, n, blank):
        """Column spans of a row: a column without a header title joins the column on its left; the last column of a
        table narrower than the sheet stretches to the sheet width."""
        spans, start = [], 1
        for i in range(2, n + 1):
            if i not in blank:
                spans.append((start, i - 1))
                start = i
        spans.append((start, self.ncol if n < self.ncol else n))
        return spans

    def header(self, cols):
        n = len(cols)
        self.cols = n
        self.blank = {i for i, h in enumerate(cols, 1) if i > 1 and (h is None or h == '')}
        for col in range(1, max(n, self.ncol) + 1):
            c = self.ws.cell(self.row, col)
            c.fill = FILL_HEAD
            c.border = BORDER
        lines = 1
        for c0, c1 in self._groups(n, self.blank):
            c = self.ws.cell(self.row, c0, cols[c0 - 1])
            c.font = Font(bold=True)
            c.alignment = Alignment(wrap_text=True, vertical='center', horizontal='center')
            lines = max(lines, text_lines(cols[c0 - 1], self._span_width(c0, c1), bold=True))
            self._merge(c0, c1, border=True)
        self._height(lines)
        self.row += 1
        return self.row

    def line(self, values, fmt=None, verdict_col=None):
        n = len(values)
        same = self.cols is not None and n == self.cols
        # merge a header-less column into its left neighbour only when this row leaves it empty
        blank = {i for i in getattr(self, 'blank', set()) if values[i - 1] in ('', None)} if same else set()
        spans = self._groups(n, blank) if same else [(i, i) for i in range(1, n + 1)]
        lines = 1
        for c0, c1 in spans:
            v = values[c0 - 1]
            c = self.ws.cell(self.row, c0, v)
            c.border = BORDER
            numeric = isinstance(v, (int, float)) and not isinstance(v, bool)
            c.alignment = Alignment(wrap_text=True, vertical='center', horizontal='right' if numeric else 'left')
            if fmt and c0 in fmt and numeric:
                c.number_format = fmt[c0]
            if not numeric:
                lines = max(lines, text_lines(v, self._span_width(c0, c1)))
            self._merge(c0, c1, border=True)
        if verdict_col:
            c = self.ws.cell(self.row, verdict_col)
            c.fill = FILL_OK if c.value == OK else FILL_BAD if c.value == BAD else FILL_INFO
            c.font = Font(bold=True)
            c.alignment = Alignment(wrap_text=True, vertical='center', horizontal='center')
        self._height(lines)
        self.row += 1

    def note(self, text):
        self._paragraph(text, Font(italic=True, color='595959'))

    def text(self, text, bold=False, color='000000'):
        self._paragraph(text, Font(bold=bold, color=color))

    def para(self, text):
        """Plain paragraph (assumption lists); an empty string leaves a blank row."""
        if text:
            self._paragraph(text, Font())
        else:
            self.row += 1

    def gap(self, n=1):
        self.row += n


def by_hour_counts(times, n_hours):
    out = defaultdict(int)
    for t in times:
        h = int(t // HOUR)
        if 0 <= h < n_hours:
            out[h] += 1
    return out
