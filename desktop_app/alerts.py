"""Alert calculations and explicitly illustrative data for the desktop prototype."""
from dataclasses import dataclass, field
from math import isfinite

from .mock_data import DRUGS, METRICS, MOCK_OUTPUTS, MODEL_NAMES


@dataclass(frozen=True)
class ForecastModel:
    name: str
    rmse: float | None
    # Year -> twelve monthly quantities; None means unavailable.
    years: dict
    validation_period: tuple | None = None
    horizon: int | None = None
    forecast_bounds: tuple[int, int] | None = None  # inclusive month indices


@dataclass(frozen=True)
class Medication:
    code: str
    name: str
    contract_qty: float | None
    actuals: dict
    models: tuple[ForecastModel, ...]
    history: dict = field(default_factory=dict)
    final_code: str = ''


def valid(value):
    return value is not None and isfinite(value) and value >= 0


def valid_consumption(value):
    return value is not None and isfinite(value)


def best_model(medication):
    candidates = [m for m in medication.models if isinstance(m.rmse, (int, float)) and not isinstance(m.rmse, bool) and valid(m.rmse)]
    if not candidates or any(not m.validation_period or not m.horizon for m in candidates):
        return None
    if len({(m.validation_period, m.horizon) for m in candidates}) != 1:
        return None
    return min(candidates, key=lambda m: m.rmse)


def months_for(mapping, year):
    values = tuple(mapping.get(year, ()))[:12]
    return values + (None,) * (12 - len(values))


def calculate(medication, model, year):
    forecast = months_for(model.years, year) if model else (None,) * 12
    actual = months_for(medication.actuals, year)
    available = [i for i, v in enumerate(actual) if valid_consumption(v)]
    matched = [i for i in available if valid(forecast[i])]
    annual = sum(forecast) if all(valid(v) for v in forecast) else None
    consumed = sum(actual[i] for i in available) if available else None
    balance = annual - consumed if annual is not None and consumed is not None else None
    difference = sum(actual[i] - forecast[i] for i in matched) if matched else None
    baseline = sum(forecast[i] for i in matched)
    percentage = difference / baseline * 100 if difference is not None and baseline > 0 else None
    monthly = tuple((actual[i] - forecast[i]) / forecast[i] * 100
                    if valid_consumption(actual[i]) and valid(forecast[i]) and forecast[i] > 0 else None
                    for i in range(12))
    return dict(forecast=forecast, actual=actual, available=available, matched=matched,
                annual=annual, consumed=consumed, balance=balance,
                difference=difference, percentage=percentage, monthly=monthly)


def is_alert(result, threshold):
    if result['difference'] is None:
        return False
    if result['percentage'] is None:
        # A nonzero actual against a zero matched forecast is an unbounded deviation.
        return result['difference'] != 0
    return abs(result['percentage']) >= threshold and result['difference'] != 0


def demand_state(result, threshold):
    if result['difference'] is None:
        return 'Unavailable'
    if not is_alert(result, threshold):
        return 'Normal'
    return 'High Demand' if result['difference'] > 0 else 'Low Demand'


def sample_medications():
    # The forecast application currently has no service for contracts, updated actuals,
    # per-drug validation scores or saved forecasts. These are demonstrative fixtures.
    factors = (1.28, .76, 1.6, .65)
    medications = []
    for index, drug in enumerate(DRUGS):
        models = tuple(ForecastModel(name, METRICS[i][1],
                         {2026: MOCK_OUTPUTS[(drug.code, name)][6:18]}, ("2025-01-01", "2025-12-01"), 12)
                       for i, name in enumerate(MODEL_NAMES) if drug.forecast)
        forecast = models[0].years[2026] if models else ()
        actual = tuple(round(v * factors[index]) for v in forecast[:6]) if forecast else ()
        medications.append(Medication(drug.code, drug.name,
                          round(sum(forecast) * 1.1) if forecast else None,
                          {2026: actual}, models, {2025: drug.history}))
    return tuple(medications)


def calculate_period(medication, model):
    """Calculate across the complete forecast span, retaining missing months."""
    dates = sorted((y, i) for y in (model.years if model else {})
                   for i, v in enumerate(months_for(model.years, y)) if valid(v))
    if dates:
        start, end = dates[0], dates[-1]
        months = [(n // 12, n % 12) for n in range(start[0] * 12 + start[1], end[0] * 12 + end[1] + 1)]
    else:
        months = []
    forecast = tuple(months_for(model.years, y)[i] for y, i in months) if model else ()
    actual = tuple(months_for(medication.actuals, y)[i] for y, i in months)
    available = [i for i, v in enumerate(actual) if valid_consumption(v)]
    matched = [i for i in available if valid(forecast[i])]
    annual = sum(forecast) if forecast and all(valid(v) for v in forecast) else None
    consumed = sum(actual[i] for i in available) if available else None
    difference = sum(actual[i] - forecast[i] for i in matched) if matched else None
    baseline = sum(forecast[i] for i in matched)
    monthly = tuple((a-f)/f*100 if valid_consumption(a) and valid(f) and f > 0 else None for a, f in zip(actual, forecast))
    return dict(months=months, forecast=forecast, actual=actual, available=available, matched=matched, annual=annual, consumed=consumed, balance=annual-consumed if annual is not None and consumed is not None else None, difference=difference, percentage=difference/baseline*100 if difference is not None and baseline > 0 else None, monthly=monthly)
