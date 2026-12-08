"""Seeded Willemain bootstrap (notebook 3.2); no global random state."""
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

MODEL_ID = 'willemain_bootstrap'
MODEL_LABEL = 'Willemain Bootstrap'
SCHEMA = 1
SEED = defaults(MODEL_ID)['seed']


def _check(cancel):
    if cancel and cancel():
        raise Cancelled('Cancelled during Willemain bootstrap')


def _values(values):
    try:
        values = np.asarray(values, dtype=float)
    except (TypeError, ValueError) as exc:
        raise ForecastError(f'Invalid demand: {exc}') from exc
    if values.ndim != 1 or not len(values) or not np.isfinite(values).all() or (values < 0).any():
        raise ForecastError('Demand must be a nonempty sequence of finite, nonnegative values.')
    return values


def transition_probabilities(values):
    states = _values(values) > 0
    previous, following = states[:-1], states[1:]
    return tuple(float(np.mean(following[previous == state])) if np.any(previous == state) else 0.5
                 for state in (False, True))


def _params(params):
    if not isinstance(params, dict) or type(params.get('n_boot')) is not int or params['n_boot'] <= 0:
        raise ForecastError('Invalid Willemain n_boot.')
    j = params.get('jitter_std')
    if isinstance(j, bool) or not isinstance(j, (float, int)) or not math.isfinite(j) or j < 0:
        raise ForecastError('Invalid Willemain jitter_std.')


def simulate(values, horizon, n_boot, jitter_std, seed=SEED, *, cancel=None):
    """Return point and interval summaries; draws follow notebook path order."""
    values = _values(values)
    _params({'n_boot': n_boot, 'jitter_std': jitter_std})
    if type(horizon) is not int or not 1 <= horizon <= 120:
        raise ForecastError('Forecast horizon must be an integer from 1 to 120 months.')
    if type(seed) is not int or not 0 <= seed < 2**64:
        raise ForecastError('Invalid random seed.')
    p01, p11 = transition_probabilities(values)
    positives = values[values > 0]
    paths = np.zeros((n_boot, horizon))
    rng = np.random.default_rng(seed)
    if len(positives):
        for b in range(n_boot):
            _check(cancel)
            state = values[-1] > 0
            for t in range(horizon):
                state = rng.random() < (p11 if state else p01)
                if state:
                    paths[b, t] = max(0.0, rng.choice(positives) * rng.normal(1.0, jitter_std))
    _check(cancel)
    return {'values': np.median(paths, axis=0).tolist(),
            'lower_80': np.percentile(paths, 10, axis=0).tolist(),
            'upper_80': np.percentile(paths, 90, axis=0).tolist(),
            'lower_95': np.percentile(paths, 2.5, axis=0).tolist(),
            'upper_95': np.percentile(paths, 97.5, axis=0).tolist()}


def _load(path, key, min_months=48, fitting_window=None):
    series, source = load_series(path, key, min_months=min_months, fitting_window=fitting_window)
    _values(series)
    return series, source


def tune(path, key, *, progress=None, cancel=None, seed=SEED, settings=None):
    from forecast_core.training.config import defaults, validate, split
    config = validate(MODEL_ID, settings if settings is not None else {**defaults(MODEL_ID), 'seed': seed})
    seed = config['seed']
    series, source = _load(path, key, config['training_months'] + config['validation_months'])
    train, val = split(series, config)
    best = None
    for i, (n, jitter) in enumerate((n, j) for n in config['bootstrap_counts'] for j in config['jitters']):
        _check(cancel)
        predictions = simulate(train, len(val), n, jitter, seed, cancel=cancel)['values']
        scores = metrics(val, predictions, train)
        if best is None or scores['rmse'] < best[0]:
            best = (scores['rmse'], {'n_boot': n, 'jitter_std': jitter}, scores)
        if progress: progress(i + 1, len(config['bootstrap_counts']) * len(config['jitters']))
    _, params, scores = best
    inner_train = config['inner_training_months']; inner_val = config['inner_validation_months']
    inner = simulate(train.iloc[:inner_train], inner_val, **params, seed=seed, cancel=cancel)['values']
    return {'schema': SCHEMA, 'kind': 'tuning', 'model_id': MODEL_ID, 'dataset': source,
            'parameters': params, 'random_seed': seed,
            'metrics': {'validation': {MODEL_ID: scores},
                        'inner_validation': {MODEL_ID: metrics(train.iloc[inner_train:inner_train + inner_val], inner, train.iloc[:inner_train])}},
            'metric_definitions': {'rmsse': 'notebook: RMSE divided by mean absolute one-step training differences',
                                   'msse': 'MSE divided by mean squared one-step training differences'},
            'split': {'train_start': str(train.index[0].date()), 'train_end': str(train.index[-1].date()),
                      'validation_start': str(val.index[0].date()), 'validation_end': str(val.index[-1].date()),
                      'inner_train_months': inner_train, 'inner_validation_months': inner_val, 'inner_train_start': str(train.index[0].date()), 'inner_train_end': str(train.index[inner_train - 1].date()), 'inner_validation_start': str(train.index[inner_train].date()), 'inner_validation_end': str(train.index[inner_train + inner_val - 1].date())},
            'effective_settings': config, 'versions': _versions(), 'created_utc': datetime.now(timezone.utc).isoformat()}


def _validate_artifact(artifact, kind):
    if not isinstance(artifact, dict) or kind not in ('tuning', 'fitted') or artifact.get('model_id') != MODEL_ID or artifact.get('schema') != SCHEMA or artifact.get('kind') != kind:
        raise ForecastError(f'Expected a supported {MODEL_LABEL} {kind} artifact.')
    _params(artifact.get('parameters'))
    seed = artifact.get('random_seed')
    if type(seed) is not int or not 0 <= seed < 2**64:
        raise ForecastError('Invalid Willemain random seed.')


def fit(path, key, tuning, *, cancel=None, fitting_window=None):
    _validate_artifact(tuning, 'tuning')
    series, source = _load(path, key, 2 if 'effective_settings' in tuning or fitting_window is not None else 48, fitting_window)
    if not isinstance(tuning.get('dataset'), dict) or any(source[k] != tuning['dataset'].get(k) for k in ('sha256', 'gpo_key')):
        raise ForecastError('Dataset or GPO_Key differs from the tuned input; tune it again.')
    _check(cancel)
    p01, p11 = transition_probabilities(series)
    from forecast_core.training.fitting import metadata
    return {**tuning, 'kind': 'fitted', 'dataset': source, 'history': series.tolist(),
            'last_month': str(series.index[-1].date()), 'fitting_window': metadata(series, fitting_window), 'state': {'p01': p01, 'p11': p11},
            'created_utc': datetime.now(timezone.utc).isoformat()}


def predict(artifact, horizon, *, cancel=None):
    _validate_artifact(artifact, 'fitted')
    try:
        history = artifact['history']
        values = _values(history)
        last = pd.Timestamp(artifact['last_month'])
        if not isinstance(history, list) or len(history) < (2 if 'effective_settings' in artifact or 'selection' in artifact.get('fitting_window', {}) else 48) or pd.isna(last) or last.day != 1:
            raise ForecastError('Invalid Willemain history or cutoff.')
        p01, p11 = transition_probabilities(values)
        state = artifact['state']
        if not math.isclose(p01, float(state['p01']), abs_tol=1e-12) or not math.isclose(p11, float(state['p11']), abs_tol=1e-12):
            raise ForecastError('Willemain state does not match its history.')
        simulated = simulate(values, horizon, **artifact['parameters'], seed=artifact['random_seed'], cancel=cancel)
        dates = pd.date_range(last + pd.offsets.MonthBegin(), periods=horizon, freq='MS')
        history_dates = pd.date_range(end=last, periods=len(history), freq='MS')
        return {'model_id': MODEL_ID, 'gpo_key': artifact['dataset']['gpo_key'],
                'dates': [str(d.date()) for d in dates], 'values': simulated.pop('values'),
                'intervals': simulated, 'parameters': artifact['parameters'], 'random_seed': artifact['random_seed'],
                'dataset': artifact['dataset'], 'versions': artifact.get('versions', {}),
                'fitted_at_utc': artifact.get('created_utc'), 'metrics': artifact['metrics'],
                'history': history, 'history_dates': [str(d.date()) for d in history_dates], 'last_month': artifact['last_month'], 'split': artifact.get('split', {})}
    except (Cancelled, ForecastError): raise
    except (KeyError, TypeError, ValueError, OverflowError) as exc:
        raise ForecastError(f'Invalid Willemain fitted artifact: {exc}') from exc


def save_artifact(artifact, path):
    _validate_artifact(artifact, artifact.get('kind'))
    path = Path(path).expanduser(); path.parent.mkdir(parents=True, exist_ok=True)
    temp = None
    try:
        with tempfile.NamedTemporaryFile('w', encoding='utf-8', dir=path.parent, delete=False) as f:
            temp = f.name; json.dump(artifact, f, allow_nan=False, indent=2); f.flush(); os.fsync(f.fileno())
        try: os.link(temp, path)
        except FileExistsError as exc: raise ForecastError(f'Output already exists: {path}') from exc
    finally:
        if temp and os.path.exists(temp): os.unlink(temp)
    return str(path)


def load_artifact(path, kind):
    try:
        with open(path, encoding='utf-8') as f: artifact = json.load(f)
        _validate_artifact(artifact, kind)
        return artifact
    except ForecastError: raise
    except (OSError, ValueError, TypeError) as exc: raise ForecastError(f'Cannot read artifact: {exc}') from exc
