"""Read the storage-location consumption report without losing item identifiers."""
from calendar import month_abbr
from datetime import date, datetime
from pathlib import Path
from decimal import Decimal, DecimalException, InvalidOperation, localcontext
import re

from openpyxl import load_workbook
from .renewal_sources import cell_text


def month(value):
    if isinstance(value, (datetime, date)):
        return value.year * 12 + value.month - 1
    match = re.fullmatch(r'\s*([A-Za-z]+)[\s\-/]+(\d{2}|\d{4})\s*', str(value or ''))
    if not match:
        return None
    names = ('jan', 'feb', 'mar', 'apr', 'may', 'jun', 'jul', 'aug', 'sep', 'oct', 'nov', 'dec')
    name = match[1].lower()[:3]
    if name not in names:
        return None
    year = int(match[2]); year = year + 2000 if year < 100 else year
    return year * 12 + names.index(name)


def month_label(value):
    year, index = divmod(value, 12)
    return f'{month_abbr[index + 1]} {year}'


def number(cell):
    value = cell.value
    if value is None or isinstance(value, bool): return None
    try:
        result = Decimal(str(value).strip().replace(',', ''))
        return result if result.is_finite() else None
    except (InvalidOperation, ValueError):
        return None


def display(value):
    text = format(value, 'f')
    return text.rstrip('0').rstrip('.') if '.' in text else text


def load_report(path):
    book = load_workbook(path, read_only=True, data_only=True)
    records = {}; all_months = None; found_header = False
    try:
        for sheet in book:
            layout = None
            for row in sheet.iter_rows():
                headers = {cell_text(c).casefold(): i for i, c in enumerate(row) if c.value is not None}
                if 'material' in headers:
                    found_header = True
                    months = [(m, i) for i, c in enumerate(row) if (m := month(c.value)) is not None]
                    month_map = dict(months)
                    if len(months) != len(month_map): month_map = {}
                    signature = tuple(sorted(month_map))
                    if all_months is None: all_months = signature
                    elif signature != all_months: raise ValueError('Repeated report headers contain inconsistent month columns.')
                    layout = (headers, month_map)
                    continue
                if layout is None: continue
                headers, month_map = layout
                idx = headers['material']
                code = cell_text(row[idx]) if idx < len(row) else ''
                # A data row has material, plant and storage location, unlike page titles and totals.
                def value(name):
                    i = headers.get(name)
                    return cell_text(row[i]) if i is not None and i < len(row) else ''
                if not code or not value('plant') or not value('storage loc.'): continue
                rec = records.setdefault(code, {'stock': Decimal(0), 'po': Decimal(0), 'months': {}, 'bad': set()})
                for key, col in [('stock', headers.get('currstkbal')), ('po', headers.get('o/s po&sl'))] + [(m, i) for m, i in month_map.items()]:
                    n = number(row[col]) if col is not None and col < len(row) else None
                    if n is None: rec['bad'].add(key)
                    elif isinstance(key, int): rec['months'][key] = rec['months'].get(key, Decimal(0)) + n
                    else: rec[key] += n
    finally:
        book.close()
    if not found_header: raise ValueError('No Material header found in the report.')
    stat = Path(path).stat()
    return {'records': records, 'months': all_months or (), 'revision': f'{path}:{stat.st_size}:{stat.st_mtime_ns}'}


def summarize(report, final_code):
    empty = {'stock': None, 'po': None, 'averages': {}, 'reason': 'No consumption report selected.'}
    if report is None: return empty
    codes = set(part.strip() for part in str(final_code or '').split(';') if part.strip())
    rows = [report['records'][code] for code in codes if code in report['records']]
    if not rows: return {**empty, 'reason': 'No matching item code in the consumption report.'}
    result = {'stock': None, 'po': None, 'averages': {}, 'reason': ''}
    for key in ('stock', 'po'):
        if not any(key in r['bad'] for r in rows): result[key] = display(sum((r[key] for r in rows), Decimal(0)))
    months = report['months']
    for count in (6, 12):
        selected = months[-count:]
        if len(months) != 12 or len(selected) != count or any(b != a + 1 for a, b in zip(months, months[1:])):
            result['averages'][count] = (None, '', 'The report must contain 12 consecutive month columns.')
        else:
            period = f'{month_label(selected[0])} – {month_label(selected[-1])}'
            if any(m in r['bad'] or m not in r['months'] for r in rows for m in selected):
                result['averages'][count] = (None, period, 'Missing or unreadable consumption values in this period.')
            else:
                total = sum((r['months'][m] for r in rows for m in selected), Decimal(0))
                result['averages'][count] = (display(total / count), period, '')
    return result


STOCK_KEYS = ('stock_balance', 'excluded_soh', 'outstanding_po_sa', 'ad_hoc_qty_adjustment',
              'net_soh', 'start_date', 'out_stock', 'projection_until')


def net_soh(values):
    """Sum the four signed quantities without rounding; blank values count as zero."""
    if len(values) != 4: return None
    numbers = []
    for value in values:
        value = value.strip()
        if not value:
            numbers.append(Decimal(0)); continue
        if not re.fullmatch(r'[+-]?(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d+)?', value): return None
        try:
            numbers.append(Decimal(value.replace(',', '')))
        except DecimalException:
            return None
    try:
        with localcontext() as context:
            context.prec = max(28, sum(len(n.as_tuple().digits) for n in numbers) + 2)
            result = format(sum(numbers, Decimal(0)), 'f')
        return result.rstrip('0').rstrip('.') if '.' in result else result
    except DecimalException:
        return None


def stock_projection_values(data, report, report_path, final_code):
    """Return the same unrounded stock values shown in the forecast panel."""
    summary = summarize(report, final_code)
    values = {key: data.get(key, '0' if key == 'ad_hoc_qty_adjustment' else '') for key in STOCK_KEYS}
    values = {key: value if isinstance(value, str) else '' for key, value in values.items()}
    if not values['excluded_soh'].strip(): values['excluded_soh'] = '0'
    if not values['start_date'].strip(): values['start_date'] = date.today().isoformat()
    values['stock_balance'] = summary['stock'] or ''
    values['outstanding_po_sa'] = summary['po'] or ''
    revision = (report or {}).get('revision', report_path)
    if values['outstanding_po_sa'] and data.get('_po_report_revision') == revision:
        override = data.get('outstanding_po_sa', values['outstanding_po_sa'])
        values['outstanding_po_sa'] = override if isinstance(override, str) else ''
    values['net_soh'] = (net_soh([values[key] for key in STOCK_KEYS[:4]]) or '') if values['stock_balance'] else ''
    return values


def forecast_period(model):
    """Return the represented forecast span, including invalid populated values."""
    if model is None: return None
    populated = sorted(y * 12 + i for y, values in model.years.items()
                       for i, value in enumerate(values[:12]) if value is not None)
    bounds = getattr(model, 'forecast_bounds', None)
    if bounds: first, last = bounds
    elif populated:
        first, last = populated[0], populated[-1]
        if getattr(model, 'horizon', None): last = max(last, first + model.horizon - 1)
    else: return None
    from calendar import monthrange
    y, m = divmod(first, 12); first_date = date(y, m + 1, 1)
    y, m = divmod(last, 12); last_date = date(y, m + 1, monthrange(y, m + 1)[1])
    return first_date, last_date


def project_stockout(model, start_text, stock):
    """Return (date, message). Zero at day's end is attributed to that day."""
    from calendar import monthrange
    from fractions import Fraction
    from datetime import timedelta
    period = forecast_period(model)
    if not period: return None, 'Projection unavailable: forecast period is unavailable.'
    if not str(start_text or '').strip(): return None, 'Enter a Start Date to calculate the projection.'
    from .projection_dates import parse_projection_date
    start = parse_projection_date(start_text)
    if start is None: return None, 'Enter a valid Start Date (DD-MM-YYYY).'
    if not period[0] <= start <= period[1]:
        return None, f'Start Date must be between {period[0]:%d-%m-%Y} and {period[1]:%d-%m-%Y}.'
    try:
        amount = Decimal(str(stock).replace(',', ''))
        if not amount.is_finite(): raise ValueError
    except (InvalidOperation, ValueError): return None, 'Projection unavailable: Net SOH is invalid or unavailable.'
    if amount <= 0: return start, ''
    remaining = Fraction(amount)
    first = start.year * 12 + start.month - 1
    last = period[1].year * 12 + period[1].month - 1
    for n in range(first, last + 1):
        year, index = divmod(n, 12); values = model.years.get(year, ())
        raw = values[index] if index < len(values) else None
        try:
            if raw is None or isinstance(raw, bool): raise ValueError
            value = Decimal(str(raw))
            if not value.is_finite() or value < 0: raise ValueError
        except (InvalidOperation, ValueError):
            return None, f'Projection unavailable: forecast missing or invalid for {month_abbr[index + 1]} {year}.'
        days = monthrange(year, index + 1)[1]
        current = start if n == first else date(year, index + 1, 1)
        daily = Fraction(value) / days
        available = days - current.day + 1
        if daily and remaining <= daily * available:
            ratio = remaining / daily
            elapsed = (ratio.numerator + ratio.denominator - 1) // ratio.denominator
            return current + timedelta(days=elapsed - 1), ''
        remaining -= daily * available
    return None, 'No stockout within forecast period.'
