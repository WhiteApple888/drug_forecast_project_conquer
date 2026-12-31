"""Calculations for a request, using calendar months and decimal quantities."""
from datetime import datetime
from calendar import monthrange
from fractions import Fraction
from .projection_dates import parse_projection_date
from decimal import Decimal, InvalidOperation, ROUND_CEILING, ROUND_HALF_UP
from math import isfinite
import re


def number(value, *, positive=False):
    try:
        text = str(value).strip()
        if isinstance(value, bool) or (isinstance(value, str) and not re.fullmatch(r'(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d+)?', text)): return None
        n = Decimal(text.replace(',', ''))
        if not n.is_finite() or n < 0 or (positive and not n): return None
        return n
    except (InvalidOperation, ValueError):
        return None


def month(value):
    text = str(value or '').strip()
    for fmt in ('%Y-%m-%d', '%Y-%m', '%b %Y', '%B %Y', '%d %b %Y', '%d %B %Y', '%d/%m/%Y'):
        try:
            d = datetime.strptime(text, fmt)
            return d.year * 12 + d.month - 1
        except ValueError: pass
    return None


def valid_model(model):
    score = getattr(model, 'rmse', None)
    return isinstance(score, (int, float)) and not isinstance(score, bool) and isfinite(score) and score >= 0


def sourcing_reminder(sa_value):
    """Return the guidance and colour category for an unrounded SA value."""
    if sa_value is None:
        return 'Unavailable', 'normal'
    if sa_value < Decimal('5000.01'):
        return 'For sourcing with value ≤5K: Close ITQ', 'normal'
    if sa_value < Decimal('100000.01'):
        return 'For sourcing with value >5K and ≤100K: OPEN ITQ for UNREGISTERED drugs and CLOSE ITQ for REGISTERED drugs.', 'blue'
    return 'For sourcing with value >100K: OPEN RFP for UNREGISTERED drugs and CLOSE RFP for REGISTERED drugs.', 'red'


def choose_model(medication, selected=''):
    models = getattr(medication, 'models', ())
    if selected:
        return next((m for m in models if m.name == selected and valid_model(m)), None)
    return min((m for m in models if valid_model(m)), key=lambda m: m.rmse, default=None)


def calculate_ata(original, previous, new, price, pack):
    """Return display values for the ATA table, preserving missing inputs."""
    original, previous, new, price = map(number, (original, previous, new, price))
    pack = number(pack, positive=True)
    total_ext = previous + new if previous is not None and new is not None else None
    total = original + total_ext if original is not None and total_ext is not None else None

    def quantity(value):
        return format(value, 'f') if value is not None else 'Unavailable'

    def value(qty):
        if qty is None or price is None or pack is None: return 'Unavailable'
        return f'$ {(price * qty / pack).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP):,.2f}'

    def percent(qty):
        if original == 0: return '-'
        if original is None or qty is None: return 'Unavailable'
        return f'{(qty / original * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP)}%'

    result = {}
    for name, qty in (('original', original), ('previous', previous), ('new', new),
                      ('total_ext', total_ext), ('total', total)):
        result[f'ata_{name}_qty'] = quantity(qty)
        result[f'ata_{name}_value'] = value(qty)
        if name in ('previous', 'new', 'total_ext'):
            result[f'ata_{name}_uv'] = percent(qty)
    allowance = ((original / 4 / pack).to_integral_value(rounding=ROUND_HALF_UP) * pack
                 if original is not None and pack is not None else None)
    result['allowance'] = quantity(allowance)
    return result


def calculate_ata_letter(original, previous, new, price, pack):
    """Generate the workbook's ATA wording from unrounded input values."""
    original, previous, new, price = map(number, (original, previous, new, price))
    pack = number(pack, positive=True)
    if any(value is None for value in (original, previous, new, price, pack)):
        return None
    extension = previous + new
    uv = extension / original * 100 if original else None
    if original == 0:
        caption, quantity = 'ATA amount:', original + extension
    elif uv > Decimal('10.01'):
        caption, quantity = 'ATA amount for UV >10%:', original + extension
    else:
        caption, quantity = 'ATA amount for UV <10%:', extension
    amount = price * quantity / pack
    result = f'{caption} $ {amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP):,.2f}'
    if uv is not None and amount >= 100000 and uv >= 50:
        result += '\nPlease state the reason for the increase in usage of more than 50% in the ATA letter.'
    return result


def calculate(model, start, end, pack, price, tpparams, overrides, ambiguous_items=False):
    results = {}; reasons = {}
    start_date, end_date = parse_projection_date(start), parse_projection_date(end)
    first = start_date.year * 12 + start_date.month - 1 if start_date else None
    last = end_date.year * 12 + end_date.month - 1 if end_date else None
    months = last - first + 1 if first is not None and last is not None and end_date >= start_date else None
    pack_num = number(pack, positive=True); price_num = number(price)
    def store(key, calculated, reason):
        if key in overrides:
            n = number(overrides[key]); results[key] = n
            reasons[key] = 'Purchaser override' if n is not None else 'Override must be a nonnegative number.'
        else:
            results[key] = calculated; reasons[key] = reason
    total = None; issue = ''
    if ambiguous_items: issue = 'Multiple item codes match; a single pack size cannot be assumed.'
    elif not model or not valid_model(model): issue = 'Select an available model with a valid RMSE.'
    elif months is None: issue = 'Enter a valid stock-out date and projection end date in order.'
    elif pack_num is None: issue = 'Enter a positive pack size in the same units as the forecast.'
    else:
        values = []
        for n in range(first, last + 1):
            year, index = divmod(n, 12)
            series = model.years.get(year, ())
            val = number(series[index]) if index < len(series) and series[index] is not None else None
            if val is None: break
            days = monthrange(year, index + 1)[1]
            lo = start_date.day if n == first else 1
            hi = end_date.day if n == last else days
            values.append(Fraction(val) * (hi - lo + 1) / days)
        if len(values) != months: issue = 'Forecast is missing or invalid for one or more required months.'
        else:
            packs = sum(values, Fraction(0)) / Fraction(pack_num)
            total = Decimal(-(-packs.numerator // packs.denominator)) * pack_num
    store('additional_qty', total, issue or 'Calculated: daily prorated forecasts for the inclusive period, rounded up to a pack multiple.')
    additional = results['additional_qty']
    lot = None
    if len(tpparams) != 1: issue = 'Exactly one matching TPHD plant record is required.'
    elif not str(tpparams[0].get('mrp', '')).strip(): issue = 'TPHD MRP type is missing.'
    elif total is None:
        issue = 'Prorated quantity is unavailable: ' + issue
    elif str(tpparams[0]['mrp']).strip().upper() == 'ND':
        if months is None: issue = 'Enter valid stock-out and projection end dates for projection months.'
        else:
            period_months = sum((Fraction((end_date.day if n == last else monthrange(n // 12, n % 12 + 1)[1]) - (start_date.day if n == first else 1) + 1, monthrange(n // 12, n % 12 + 1)[1]) for n in range(first, last + 1)), Fraction(0))
            lots_fraction = period_months * 2
            lot = Decimal(-(-lots_fraction.numerator // lots_fraction.denominator)); issue = 'Calculated from prorated months × 2, rounded up to a whole lot.'
    elif additional is None: issue = 'New Additional Qty is unavailable or invalid.'
    elif (lot_size := number(tpparams[0].get('lot'), positive=True)) is None: issue = 'TPHD lot size must be positive.'
    else: lot = (additional / lot_size).to_integral_value(rounding=ROUND_CEILING); issue = 'Calculated from quantity and TPHD lot size.'
    store('lots', lot, issue)
    packs = additional / pack_num if additional is not None and pack_num is not None else None
    store('packs', packs, 'Calculated from quantity and pack size.' if packs is not None else 'A valid quantity and positive pack size are required.')
    sa = results['packs'] * price_num if results['packs'] is not None and price_num is not None else None
    store('sa_value', sa, 'Calculated from packs and price.' if sa is not None else 'A valid pack quantity and nonnegative price are required.')
    return results, reasons
