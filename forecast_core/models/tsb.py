"""TSB intermittent-demand model, following notebook 3.3.

Initialization uses all of the input series to estimate occurrence frequency and
its first five positive values for size. Consequently fitted values are not
strictly out-of-sample, even though each is recorded before its period update.
"""
from datetime import datetime, timezone
from pathlib import Path
import json
import math
import os
import tempfile

import numpy as np
import pandas as pd

from forecast_core.models.weighted_arima_es import Cancelled, ForecastError, load_series, metrics, _versions
from forecast_core.training.config import defaults

MODEL_ID = 'tsb'
MODEL_LABEL = 'TSB (Teunter-Syntetos-Babai)'
SCHEMA = 1
GRID = tuple(defaults(MODEL_ID)['alphas'])


def _check(cancel):
    if cancel and cancel():
        raise Cancelled('Cancelled during TSB processing')


def _params(params):
    if not isinstance(params, dict):
        raise ForecastError('TSB parameters are missing.')
    for name in ('alpha', 'beta'):
        v = params.get(name)
        if isinstance(v, bool) or not isinstance(v, (float, int)) or not math.isfinite(v) or not 0 < v <= 1:
            raise ForecastError(f'Invalid TSB {name}.')


def filter_series(values, alpha, beta, *, cancel=None):
    _params({'alpha': alpha, 'beta': beta})
    try:
        a = np.asarray(values, dtype=float)
    except (TypeError, ValueError) as exc:
        raise ForecastError(f'Invalid demand: {exc}') from exc
    if a.ndim != 1 or not len(a) or not np.isfinite(a).all() or (a < 0).any():
        raise ForecastError('Demand must be a nonempty sequence of finite, nonnegative values.')
    positive = a[a > 0]
    if not len(positive):
        return np.zeros(len(a)), 0.0, 0.0
    p, z = len(positive) / len(a), float(np.mean(positive[:5]))
    fitted = np.empty(len(a))
    for i, value in enumerate(a):
        _check(cancel)
        fitted[i] = p * z
        p = (1 - beta) * p + beta * (value > 0)
        if value > 0:
            z = (1 - alpha) * z + alpha * value
    return fitted, float(p), float(z)


def _load(path, key, min_months=48, fitting_window=None):
    series, source = load_series(path, key, min_months=min_months, fitting_window=fitting_window)
    if (series < 0).any():
        raise ForecastError('Demand must be nonnegative; negative consumption found.')
    return series, source


def tune(path, key, *, progress=None, cancel=None, settings=None):
    from forecast_core.training.config import defaults, validate, split
    config = validate(MODEL_ID, settings if settings is not None else defaults(MODEL_ID))
    series, source = _load(path, key, config['training_months'] + config['validation_months'])
    train, val = split(series, config)
    best = None
    for i, (alpha, beta) in enumerate((a, b) for a in config['alphas'] for b in config['betas']):
        _check(cancel)
        fitted, p, z = filter_series(train, alpha, beta, cancel=cancel)
        predictions = np.full(len(val), p*z)
        rmse = float(np.sqrt(np.mean((val.to_numpy() - predictions)**2)))
        if best is None or rmse < best[0]:
            best = (rmse, alpha, beta, fitted, predictions)
        if progress: progress(i + 1, len(config['alphas']) * len(config['betas']))
    _, alpha, beta, fitted, predictions = best
    train_scores = metrics(train, fitted, train)
    # Notebook evaluates scaled training scores from the second fitted point.
    scaled = metrics(train.iloc[1:], fitted[1:], train)
    for name in ('rmsse', 'msse'): train_scores[name] = scaled[name]
    return {'schema': SCHEMA, 'kind': 'tuning', 'model_id': MODEL_ID, 'dataset': source,
            'parameters': {'alpha': alpha, 'beta': beta},
            'metrics': {'training': {'tsb': train_scores}, 'validation': {'tsb': metrics(val, predictions, train)}},
            'split': {'train_start': str(train.index[0].date()), 'train_end': str(train.index[-1].date()),
                      'validation_start': str(val.index[0].date()), 'validation_end': str(val.index[-1].date())},
            'effective_settings': config, 'versions': _versions(), 'created_utc': datetime.now(timezone.utc).isoformat()}


def _validate_artifact(artifact, kind):
    if not isinstance(artifact, dict) or artifact.get('model_id') != MODEL_ID or artifact.get('schema') != SCHEMA or artifact.get('kind') != kind or kind not in ('tuning', 'fitted'):
        raise ForecastError(f'Expected a supported {MODEL_LABEL} {kind} artifact.')
    _params(artifact.get('parameters'))


def fit(path, key, tuning, *, cancel=None, fitting_window=None):
    _validate_artifact(tuning, 'tuning')
    series, source = _load(path, key, 2 if 'effective_settings' in tuning or fitting_window is not None else 48, fitting_window)
    if not isinstance(tuning.get('dataset'), dict) or any(source[k] != tuning['dataset'].get(k) for k in ('sha256', 'gpo_key')):
        raise ForecastError('Dataset or GPO_Key differs from the tuned input; tune it again.')
    fitted, p, z = filter_series(series, **tuning['parameters'], cancel=cancel)
    from forecast_core.training.fitting import metadata
    return {**tuning, 'kind': 'fitted', 'dataset': source, 'history': series.tolist(),
            'last_month': str(series.index[-1].date()), 'fitting_window': metadata(series, fitting_window), 'state': {'p': p, 'z': z},
            'fitted_values': fitted.tolist(), 'created_utc': datetime.now(timezone.utc).isoformat()}


def predict(artifact, horizon, *, cancel=None):
    _validate_artifact(artifact, 'fitted')
    if isinstance(horizon, bool) or not isinstance(horizon, int) or not 1 <= horizon <= 120:
        raise ForecastError('Forecast horizon must be an integer from 1 to 120 months.')
    try:
        history = artifact['history']; state = artifact['state']; last = pd.Timestamp(artifact['last_month'])
        if not isinstance(history, list) or len(history) < (2 if 'effective_settings' in artifact or 'selection' in artifact.get('fitting_window', {}) else 48) or pd.isna(last) or last.day != 1:
            raise ForecastError('Invalid TSB history or cutoff.')
        _, p, z = filter_series(history, **artifact['parameters'], cancel=cancel)
        if not math.isclose(p, float(state['p']), rel_tol=1e-10, abs_tol=1e-12) or not math.isclose(z, float(state['z']), rel_tol=1e-10, abs_tol=1e-12):
            raise ForecastError('TSB state does not match its history and parameters.')
        dates = pd.date_range(last + pd.offsets.MonthBegin(), periods=horizon, freq='MS')
        history_dates = pd.date_range(end=last, periods=len(history), freq='MS')
        return {'model_id': MODEL_ID, 'gpo_key': artifact['dataset']['gpo_key'], 'dates': [str(d.date()) for d in dates],
                'values': [p*z]*horizon, 'parameters': artifact['parameters'], 'dataset': artifact['dataset'],
                'versions': artifact.get('versions', {}), 'fitted_at_utc': artifact.get('created_utc'),
                'metrics': artifact['metrics'], 'history': history, 'history_dates': [str(d.date()) for d in history_dates],
                'last_month': artifact['last_month'], 'split': artifact.get('split', {})}
    except (Cancelled, ForecastError): raise
    except (KeyError, TypeError, ValueError, OverflowError) as exc:
        raise ForecastError(f'Invalid TSB fitted artifact: {exc}') from exc


def save_artifact(artifact, path):
    _validate_artifact(artifact, artifact.get('kind'))
    path = Path(path).expanduser(); path.parent.mkdir(parents=True, exist_ok=True)
    temp = None
    try:
        with tempfile.NamedTemporaryFile('w', encoding='utf-8', dir=path.parent, delete=False) as f:
            temp = f.name; json.dump(artifact, f, allow_nan=False, indent=2); f.flush(); os.fsync(f.fileno())
        try:
            os.link(temp, path)  # publish without overwriting another run
        except FileExistsError as exc:
            raise ForecastError(f'Output already exists: {path}') from exc
    finally:
        if temp and os.path.exists(temp): os.unlink(temp)
    return str(path)


def load_artifact(path, kind):
    try:
        with open(path, encoding='utf-8') as f: artifact = json.load(f)
        _validate_artifact(artifact, kind)
        return artifact
    except ForecastError: raise
    except (OSError, ValueError, TypeError) as exc:
        raise ForecastError(f'Cannot read artifact: {exc}') from exc
