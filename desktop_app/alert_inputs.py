"""Validated latest consumption and adapters for stored forecast results."""
from pathlib import Path
import math

import pandas as pd

from .alerts import ForecastModel, Medication


class ConsumptionData(dict):
    def __init__(self):
        super().__init__()
        self.negative_count = 0
        self.final_codes = {}


def load_contract(path):
    """Validate the temporary contract template; quantities are not used."""
    path = Path(path).expanduser()
    try:
        if path.suffix.lower() == '.csv': frame = pd.read_csv(path, dtype=str)
        elif path.suffix.lower() in ('.xlsx', '.xls'): frame = pd.read_excel(path, dtype=str)
        else: raise ValueError('Select a CSV or Excel contract file.')
    except (OSError, ValueError) as exc:
        raise ValueError(f'Cannot read contract file: {exc}') from exc
    columns = [c for c in frame.columns if str(c).strip().casefold() == 'gpo_key']
    if len(columns) != 1: raise ValueError('Contract template needs a GPO_Key column.')
    keys = frame[columns[0]].fillna('').astype(str).str.strip()
    if keys.empty or keys.eq('').any(): raise ValueError('Contract file needs at least one nonempty GPO_Key.')
    if keys.duplicated().any(): raise ValueError('Contract file contains duplicate GPO_Key values; resolve them before loading.')
    return tuple(keys)


def load_consumption(path):
    """Read monthly observations without filling gaps or combining duplicates."""
    path = Path(path).expanduser()
    try:
        if path.suffix.lower() == '.csv':
            frame = pd.read_csv(path, dtype=str)
        elif path.suffix.lower() in ('.xlsx', '.xls'):
            frame = pd.read_excel(path, dtype=str)
        else:
            raise ValueError('Select a CSV or Excel consumption file.')
    except (OSError, ValueError) as exc:
        raise ValueError(f'Cannot read consumption file: {exc}') from exc
    aliases = {}
    for column in frame.columns:
        name = str(column).strip().casefold()
        if name in aliases:
            raise ValueError(f'Duplicate column: {column}.')
        aliases[name] = column
    required = ('gpo_key', 'date', 'consumption')
    missing = [name for name in required if name not in aliases]
    if missing:
        raise ValueError('Consumption file needs columns GPO_Key, Date, and Consumption; missing: ' + ', '.join(missing))
    if frame.empty:
        raise ValueError('Consumption file has no observations.')
    keys = frame[aliases['gpo_key']].fillna('').astype(str).str.strip()
    if keys.eq('').any():
        raise ValueError('Every consumption row needs a GPO_Key.')
    if 'pivot_type' in aliases and not frame[aliases['pivot_type']].fillna('').str.strip().str.casefold().eq('monthly').all():
        raise ValueError('Every Pivot_Type must be monthly.')
    try:
        dates = pd.to_datetime(frame[aliases['date']], dayfirst=True, errors='raise').dt.to_period('M')
        values = pd.to_numeric(frame[aliases['consumption']], errors='raise').astype(float)
    except (ValueError, TypeError) as exc:
        raise ValueError(f'Invalid date or consumption value: {exc}') from exc
    if dates.isna().any() or not all(math.isfinite(v) for v in values):
        raise ValueError('Dates and consumption must be present and consumption must be finite.')
    observations = ConsumptionData()
    codes = frame[aliases['final_code']].fillna('').astype(str).str.strip() if 'final_code' in aliases else [''] * len(frame)
    for key, month, value, code in zip(keys, dates, values, codes):
        series = observations.setdefault(key, {})
        if month in series:
            raise ValueError(f'Duplicate consumption for {key} in {month}; resolve the duplicate rows in the file.')
        series[month] = value
        if code:
            item_codes = observations.final_codes.setdefault(key, [])
            if code not in item_codes: item_codes.append(code)
        if value < 0: observations.negative_count += 1
    return observations


def _years(series):
    years = {}
    for month, value in series.items():
        years.setdefault(month.year, [None] * 12)[month.month - 1] = value
    return {year: tuple(values) for year, values in years.items()}


def build_medications(consumption, forecast_results):
    """Adapt active forecast payloads; match only exact GPO_Key and calendar month."""
    models = {}
    for model_id, results in forecast_results.items():
        for key, data in results.items():
            months = {}
            if len(data['dates']) != len(data['values']):
                raise ValueError(f'Mismatched forecast dates and values for {key} ({model_id}).')
            for date, value in zip(data['dates'], data['values']):
                month = pd.Timestamp(date).to_period('M')
                if month in months:
                    raise ValueError(f'Duplicate forecast month for {key} in {month} ({model_id}).')
                if not math.isfinite(value):
                    raise ValueError(f'Invalid forecast value for {key} in {month} ({model_id}).')
                # Some saved ARIMA forecasts are negative. They cannot represent
                # nonnegative demand, but must not prevent other series loading.
                months[month] = value if value >= 0 else None
            family = 'ensemble' if model_id == 'weighted_arima_es' else model_id
            rmse = data.get('metrics', {}).get('validation', {}).get(family, {}).get('rmse')
            if isinstance(rmse, bool) or not isinstance(rmse, (int, float)) or not math.isfinite(rmse) or rmse < 0: rmse = None
            split = data.get('split') or {}
            try:
                start = pd.Timestamp(split['validation_start'])
                end = pd.Timestamp(split['validation_end'])
                validation_period = (str(start.date()), str(end.date())) if not pd.isna(start) and not pd.isna(end) and start <= end else None
            except (KeyError, TypeError, ValueError):
                validation_period = None
            bounds = (min(m.year * 12 + m.month - 1 for m in months), max(m.year * 12 + m.month - 1 for m in months)) if months else None
            models.setdefault(key, []).append(ForecastModel(model_id, rmse, _years(months), validation_period, len(data['dates']) or None, bounds))
    return tuple(Medication(key, key, None, _years(consumption.get(key, {})), tuple(models.get(key, ())),
                            _years(consumption.get(key, {})), '; '.join(getattr(consumption, 'final_codes', {}).get(key, ())))
                 for key in sorted(set(consumption) | set(models)))
