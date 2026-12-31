"""Calendar-only projection dates shared by the graph and request form."""
import calendar
import re
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation


def order_period(action, stockout, projection, codes, rows):
    """Calculate the order date from an unambiguous TPHD material row."""
    codes = list(dict.fromkeys(str(code).strip() for code in codes if str(code).strip()))
    if len(codes) != 1:
        return None, 'Select one unambiguous material code to use TPHD lead times.'
    if len(rows) != 1 or rows[0][0] != codes[0]:
        return None, 'Exactly one matching TPHD MRP row is needed for the material.'
    if not isinstance(stockout, date) or isinstance(stockout, datetime):
        return None, 'A valid forecast-based Out of stock by date is needed.'
    days = []
    for key, name in (('gr', 'GR'), ('delivery', 'Plan delivery')):
        try:
            raw = rows[0][1].get(key, '')
            if isinstance(raw, bool) or not str(raw).strip(): raise ValueError
            value = Decimal(str(raw).strip())
            if not value.is_finite() or value < 0 or value != value.to_integral_value(): raise ValueError
            days.append(int(value))
        except (InvalidOperation, ValueError, TypeError, OverflowError):
            return None, f'TPHD {name} must be a non-negative whole number of calendar days.'
    try:
        adjusted = stockout - timedelta(days=sum(days))
        start = adjusted.replace(day=1)
        if action == 'renewal':
            if not isinstance(projection, date) or isinstance(projection, datetime):
                return None, 'A valid effective Projection until date is needed.'
            end = projection.replace(day=calendar.monthrange(projection.year, projection.month)[1])
            if end < start:
                return None, 'The end of the Projection until month is before the calculated start.'
            result = f'{start:%d/%m/%Y} – {end:%d/%m/%Y}'
        elif action == 'extension':
            result = f'{start:%d/%m/%Y}'
        else:
            return None, 'Select Extension or Renewal.'
    except (OverflowError, ValueError):
        return None, 'Lead times produce a date outside the supported calendar.'
    detail = (f'Forecast stock-out: {stockout:%d/%m/%Y}; TPHD GR: {days[0]} days; '
              f'Plan delivery: {days[1]} days. First day of the resulting month.')
    if action == 'renewal':
        detail += f' End: last day of the Projection until month ({projection:%d/%m/%Y}).'
    return result, detail


def parse_projection_date(value):
    text = str(value or '').strip()
    for pattern, fmt in ((r'\d{4}-\d{2}-\d{2}', '%Y-%m-%d'), (r'\d{2}-\d{2}-\d{4}', '%d-%m-%Y'), (r'\d{2}/\d{2}/\d{4}', '%d/%m/%Y')):
        if re.fullmatch(pattern, text):
            try: return datetime.strptime(text, fmt).date()
            except ValueError: return None
    return None


def display_projection_date(value):
    """Format valid stored dates for display, preserving invalid legacy text."""
    parsed = parse_projection_date(value)
    return parsed.strftime('%d-%m-%Y') if parsed else str(value or '')


def automatic_projection(award, legal):
    award = str(award or '').strip()
    legal = str(legal or '').strip()
    if not award: return None, 'Latest GPO Award is missing.'
    end = award[-10:]
    if not re.fullmatch(r'\d{2}/\d{2}/\d{4}', end):
        return None, 'Latest GPO Award must end with a date in DD/MM/YYYY format.'
    try: end = datetime.strptime(end, '%d/%m/%Y').date()
    except ValueError: return None, 'Latest GPO Award end date is invalid.'
    if not legal: return None, 'Legal status is missing.'
    if not re.search(r'[A-Za-z]', legal) or legal.casefold() in ('n/a', 'na', 'none', 'null', 'unavailable'):
        return None, 'Legal status is invalid.'
    try:
        if 'ex' in legal.casefold():
            n = end.year * 12 + end.month - 1 + 3
            year, month = divmod(n, 12)
            return date(year, month + 1, calendar.monthrange(year, month + 1)[1]), ''
        return end + timedelta(days=15), ''
    except (ValueError, OverflowError): return None, 'Projection date is outside the supported calendar.'


def effective_projection(award, legal, override):
    if override:
        result = parse_projection_date(override)
        return result, 'Manual override' if result else 'Manual override is invalid; enter DD-MM-YYYY.'
    result, reason = automatic_projection(award, legal)
    return result, 'Automatic' if result else reason
