"""Local weighted ARIMA / Holt-Winters workflow.

All input is a prepared, long-format monthly CSV or Excel file. Tuning uses the
first 36 observations and next 12; fitting refits on all observations. Artifacts
are JSON and contain history and parameters, not executable serialized objects.
"""
from __future__ import annotations

import hashlib
import itertools
from io import BytesIO
import json
import math
import os
import platform
import tempfile
import warnings
from datetime import datetime, timezone
from importlib.metadata import version
from pathlib import Path

import numpy as np
import pandas as pd
from statsmodels.tsa.arima.model import ARIMA
from statsmodels.tsa.holtwinters import ExponentialSmoothing

MODEL_ID = "weighted_arima_es"
MODEL_LABEL = "Weighted ARIMA_ES"
SCHEMA = 1


class ForecastError(ValueError):
    """Input, fitting, or artifact error suitable for display to the user."""


class Cancelled(ForecastError):
    """A job stopped between model fits."""


def _check(cancel):
    if cancel and cancel():
        raise Cancelled("Cancelled between model fits")


def load_series(path, key, *, min_months=48, fitting_window=None):
    path = Path(path).expanduser().resolve()
    if not key or not key.strip():
        raise ForecastError("Enter a GPO_Key.")
    try:
        raw = path.read_bytes()
        if path.suffix.lower() == '.csv':
            frame = pd.read_csv(BytesIO(raw), dtype=str)
        elif path.suffix.lower() in ('.xlsx', '.xls'):
            frame = pd.read_excel(BytesIO(raw), dtype=str)
        else:
            raise ForecastError("Select a CSV or Excel file.")
    except (OSError, ValueError) as exc:
        raise ForecastError(f"Cannot read dataset: {exc}") from exc
    aliases = {str(c).strip().casefold(): c for c in frame.columns}
    if 'gpo_key' in aliases:
        frame = frame.rename(columns={aliases['gpo_key']: 'GPO_Key'})
    required = {'GPO_Key', 'Date', 'Consumption'}
    if not required.issubset(frame.columns):
        raise ForecastError("Dataset must contain GPO_Key, Date, and Consumption columns.")
    frame = frame.loc[frame['GPO_Key'].astype(str) == key.strip()].copy()
    if frame.empty:
        raise ForecastError(f"GPO_Key not found: {key}")
    if 'Pivot_Type' in frame and not frame['Pivot_Type'].astype(str).str.lower().eq('monthly').all():
        raise ForecastError("Only monthly data is supported.")
    try:
        dates = pd.to_datetime(frame['Date'], dayfirst=True, errors='raise').dt.to_period('M').dt.to_timestamp()
        values = pd.to_numeric(frame['Consumption'], errors='raise').astype(float)
    except (ValueError, TypeError) as exc:
        raise ForecastError(f"Invalid date or consumption: {exc}") from exc
    if dates.isna().any() or not np.isfinite(values).all():
        raise ForecastError("Dates and consumption must be finite and nonempty.")
    if 'contract_start' in frame:
        try:
            starts = pd.to_datetime(frame['contract_start'], dayfirst=True, errors='raise').dt.to_period('M').dt.to_timestamp()
        except (ValueError, TypeError) as exc:
            raise ForecastError(f"Invalid contract_start: {exc}") from exc
        if starts.isna().any() or starts.nunique() != 1:
            raise ForecastError('Each GPO_Key must have one unambiguous contract_start.')
        all_dates = ('history_scope' in frame and frame['history_scope'].eq('all_dates').all())
        if (dates >= starts).any() and not all_dates:
            raise ForecastError('Consumption must be strictly before the contract start month.')
    series = pd.Series(values.to_numpy(), index=pd.DatetimeIndex(dates)).sort_index()
    if series.index.has_duplicates:
        raise ForecastError("Duplicate months for this GPO_Key; select an unambiguous contract period in the input file.")
    if fitting_window is not None:
        from forecast_core.training.fitting import select
        try:
            series = select(series, fitting_window, min_months)
        except ValueError as exc:
            raise ForecastError(str(exc)) from exc
    else:
        if not series.index.equals(pd.date_range(series.index[0], periods=len(series), freq='MS')):
            raise ForecastError("Monthly observations must be consecutive; prepare missing months explicitly.")
        if len(series) < min_months:
            raise ForecastError(f"At least {min_months} consecutive monthly observations are required.")
        series.index.freq = 'MS'
    source = {'path': str(path), 'sha256': hashlib.sha256(raw).hexdigest(), 'gpo_key': key.strip()}
    code_column = aliases.get('final_code')
    if code_column is not None:
        codes = {str(value).strip() for value in frame[code_column].dropna() if str(value).strip()}
        if len(codes) == 1:
            source['final_code'] = codes.pop()
    if 'history_scope' in frame and frame['history_scope'].eq('all_dates').all():
        source['history_scope'] = 'all_dates'
    for column, name in (('contract_start', 'contract_start'), ('contract_end', 'contract_end'), ('SBA_Category', 'category')):
        if column not in frame:
            continue
        unique = frame[column].dropna().astype(str).str.strip().unique()
        if len(unique) != 1 or not unique[0]:
            continue
        if column == 'SBA_Category':
            source[name] = unique[0]
        else:
            date = pd.to_datetime(unique[0], dayfirst=True, errors='coerce')
            if pd.notna(date): source[name] = str(date.date())
    return series, source


def metrics(actual, predicted, train):
    a, p, t = (np.asarray(x, dtype=float) for x in (actual, predicted, train))
    if not len(a) or a.shape != p.shape or len(t) < 2 or not all(np.isfinite(x).all() for x in (a, p, t)):
        raise ForecastError("Metrics require finite, aligned observations and training history.")
    err = np.abs(a-p); mse = np.mean((a-p)**2); diff = np.diff(t)
    naive_mae = np.mean(np.abs(diff)); naive_mse = np.mean(diff**2)
    return {'rmse': float(np.sqrt(mse)), 'mae': float(np.mean(err)),
            'mape': float(np.mean(err[a != 0] / np.abs(a[a != 0])) * 100) if np.any(a != 0) else None,
            'wmape': float(err.sum() / np.abs(a).sum() * 100) if np.abs(a).sum() else None,
            'rmsse': float(np.sqrt(mse) / naive_mae) if naive_mae else None,
            'msse': float(mse / naive_mse) if naive_mse else None}


def optimize_weights(actual, arima, es, increment=0.05):
    a, x, y = (np.asarray(v, dtype=float) for v in (actual, arima, es))
    if not len(a) or a.shape != x.shape or a.shape != y.shape or not all(np.isfinite(z).all() for z in (a,x,y)):
        raise ForecastError("Weight optimization requires aligned finite forecasts.")
    steps = round(1 / increment)
    grid = (i / steps for i in range(steps + 1)) if math.isclose(steps * increment, 1.0, rel_tol=1e-12) else (min(i * increment, 1.0) for i in range(math.ceil(1 / increment) + 1))
    w = min(grid, key=lambda v: np.mean(np.abs(a-(v*x+(1-v)*y))))
    return w, 1-w


def _fit_arima(train, order):
    return ARIMA(train, order=tuple(order)).fit()


def _fit_es(train, params):
    return ExponentialSmoothing(train, **params).fit(optimized=True)


def tune(path, key, *, progress=None, cancel=None, arima_orders=None, es_configs=None, settings=None):
    from forecast_core.training.config import defaults, validate, split
    config = validate(MODEL_ID, settings if settings is not None else defaults(MODEL_ID))
    series, source = load_series(path, key, min_months=config['training_months'] + config['validation_months'])
    train, val = split(series, config)
    orders = list(arima_orders if arima_orders is not None else (o for o in itertools.product(*(range(config[n][0], config[n][1] + 1) for n in ('arima_p', 'arima_d', 'arima_q'))) if o != (0,0,0)))
    configs = list(es_configs if es_configs is not None else (
        dict(trend=t, seasonal=s, damped_trend=d, seasonal_periods=config['seasonal_period'] if s else None, initialization_method='estimated')
        for t,s,d in itertools.product(config['trends'], config['seasonalities'], config['damping']) if not (d and t is None)))
    if not orders or not configs:
        raise ForecastError("Both search spaces must contain at least one candidate.")
    if all(c.get('seasonal') and 2 * c['seasonal_periods'] > len(train) for c in configs):
        raise ForecastError('Seasonal models require at least two complete seasonal periods in training.')
    total = len(orders)+len(configs); done = 0; best = {}
    for family, candidates in (('arima', orders), ('es', configs)):
        for candidate in candidates:
            _check(cancel)
            try:
                if family == 'es' and (candidate.get('trend') == 'mul' or candidate.get('seasonal') == 'mul') and (train <= 0).any():
                    raise ValueError('multiplicative ES requires positive observations')
                with warnings.catch_warnings():
                    warnings.simplefilter('ignore')
                    fit = _fit_arima(train, candidate) if family == 'arima' else _fit_es(train, candidate)
                    preds = np.asarray(fit.forecast(len(val)), dtype=float)
                score = metrics(val, preds, train)['rmse']
                if family not in best or score < best[family][0]:
                    best[family] = (score, candidate, preds, np.asarray(fit.fittedvalues, dtype=float))
            except (ValueError, ArithmeticError, RuntimeError, np.linalg.LinAlgError):
                pass
            done += 1
            if progress: progress(done, total)
        if family not in best:
            raise ForecastError(f"All {family.upper()} candidates failed; check the series and search space.")
    _check(cancel)
    ar, es = best['arima'], best['es']
    weights = optimize_weights(val, ar[2], es[2], config['weight_increment']); combined = weights[0]*ar[2]+weights[1]*es[2]
    return {'schema': SCHEMA, 'kind': 'tuning', 'model_id': MODEL_ID, 'dataset': source,
            'parameters': {'arima_order': list(ar[1]), 'es': es[1], 'arima_weight': weights[0], 'es_weight': weights[1]},
            'metrics': {'validation': {'arima': metrics(val, ar[2], train), 'es': metrics(val, es[2], train), 'ensemble': metrics(val, combined, train)},
                        'training': {'arima': metrics(train, ar[3], train), 'es': metrics(train, es[3], train)}},
            'split': {'train_start': str(train.index[0].date()), 'train_end': str(train.index[-1].date()), 'validation_start': str(val.index[0].date()), 'validation_end': str(val.index[-1].date())},
            'effective_settings': config,
            'search_overrides': {'arima_orders': [list(order) for order in orders] if arima_orders is not None else None,
                                 'es_configs': configs if es_configs is not None else None},
            'versions': _versions(), 'created_utc': datetime.now(timezone.utc).isoformat()}


def _json_value(value):
    if isinstance(value, np.ndarray):
        return [_json_value(v) for v in value.tolist()]
    if isinstance(value, (list, tuple)):
        return [_json_value(v) for v in value]
    if isinstance(value, (float, np.floating)):
        return float(value) if np.isfinite(value) else None
    if isinstance(value, np.generic):
        return value.item()
    return value


def _versions():
    return {'python': platform.python_version(), **{x: version(x) for x in ('numpy','pandas','scipy','statsmodels')}}


def _validate_artifact(artifact, kind):
    if not isinstance(artifact, dict) or artifact.get('model_id') != MODEL_ID or artifact.get('schema') != SCHEMA or artifact.get('kind') != kind:
        raise ForecastError(f"Expected a supported {MODEL_LABEL} {kind} artifact.")


def fit(path, key, tuning, *, cancel=None, fitting_window=None):
    _validate_artifact(tuning, 'tuning'); _check(cancel)
    series, source = load_series(path, key, min_months=2 if 'effective_settings' in tuning or fitting_window is not None else 48, fitting_window=fitting_window)
    if source['sha256'] != tuning['dataset']['sha256'] or source['gpo_key'] != tuning['dataset']['gpo_key']:
        raise ForecastError("Dataset or GPO_Key differs from the tuned input; tune it again.")
    from forecast_core.training.fitting import metadata
    params = tuning['parameters']
    try:
        with warnings.catch_warnings():
            warnings.simplefilter('ignore'); arima_fit = _fit_arima(series, params['arima_order']); _check(cancel); es_fit = _fit_es(series, params['es'])
    except Cancelled: raise
    except Exception as exc: raise ForecastError(f"Final fit failed: {exc}") from exc
    _check(cancel)
    return {**tuning, 'kind': 'fitted', 'dataset': source, 'history': [float(x) for x in series],
            'last_month': str(series.index[-1].date()), 'fitting_window': metadata(series, fitting_window),
            'fitted_parameters': {'arima': {str(k): _json_value(v) for k, v in zip(arima_fit.param_names, arima_fit.params)},
                                  'es': {str(k): _json_value(v) for k, v in es_fit.params.items()}},
            'versions': _versions(), 'created_utc': datetime.now(timezone.utc).isoformat()}


def predict(artifact, horizon, *, cancel=None):
    _validate_artifact(artifact, 'fitted')
    if isinstance(horizon, bool) or not isinstance(horizon, int) or not 1 <= horizon <= 120:
        raise ForecastError("Forecast horizon must be an integer from 1 to 120 months.")
    try:
        history = pd.Series(artifact['history'], index=pd.date_range(end=pd.Timestamp(artifact['last_month']), periods=len(artifact['history']), freq='MS'), dtype=float)
        params = artifact['parameters']; w = float(params['arima_weight']); v = float(params['es_weight'])
        if len(history) < (2 if 'effective_settings' in artifact or 'selection' in artifact.get('fitting_window', {}) else 48) or not np.isfinite(history).all() or not (0 <= w <= 1 and 0 <= v <= 1 and math.isclose(w+v, 1)):
            raise ForecastError('Invalid history or ensemble weights in artifact.')
        _check(cancel)
        with warnings.catch_warnings():
            warnings.simplefilter('ignore'); a = _fit_arima(history, params['arima_order']).forecast(horizon); _check(cancel); e = _fit_es(history, params['es']).forecast(horizon)
        values = w*np.asarray(a)+v*np.asarray(e)
        if not np.isfinite(values).all(): raise ForecastError('Model produced non-finite predictions.')
        return {'model_id': MODEL_ID, 'gpo_key': artifact['dataset']['gpo_key'], 'dates': [str(x.date()) for x in pd.date_range(history.index[-1]+pd.offsets.MonthBegin(), periods=horizon, freq='MS')], 'values': values.tolist(), 'arima_values': np.asarray(a).tolist(), 'es_values': np.asarray(e).tolist(), 'parameters': params, 'dataset': artifact['dataset'], 'versions': artifact.get('versions', {}), 'fitted_at_utc': artifact.get('created_utc'), 'metrics': artifact['metrics'], 'history': history.tolist(), 'history_dates': [str(x.date()) for x in history.index], 'last_month': artifact['last_month'], 'split': artifact.get('split', {})}
    except Cancelled: raise
    except ForecastError: raise
    except Exception as exc: raise ForecastError(f"Prediction failed: {exc}") from exc


def save_artifact(artifact, path):
    _validate_artifact(artifact, artifact.get('kind'))
    if artifact['kind'] not in ('tuning', 'fitted'): raise ForecastError('Unsupported artifact kind.')
    path = Path(path).expanduser(); path.parent.mkdir(parents=True, exist_ok=True)
    temp = None
    try:
        with tempfile.NamedTemporaryFile('w', encoding='utf-8', dir=path.parent, delete=False) as f:
            temp = f.name; json.dump(artifact, f, allow_nan=False, indent=2); f.flush(); os.fsync(f.fileno())
        os.replace(temp, path)
    finally:
        if temp and os.path.exists(temp): os.unlink(temp)
    return str(path)


def load_artifact(path, kind):
    try:
        with open(path, encoding='utf-8') as f: artifact = json.load(f)
        _validate_artifact(artifact, kind)
        return artifact
    except (OSError, ValueError, TypeError) as exc:
        if isinstance(exc, ForecastError): raise
        raise ForecastError(f"Cannot read artifact: {exc}") from exc
