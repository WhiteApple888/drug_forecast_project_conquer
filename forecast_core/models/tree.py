"""Monthly tree forecasts using notebook 3.4's search spaces and lag features.

The first seven observations supply lag history; model selection uses only the
remaining rows of the first 36 months. The next twelve months are scored by a
recursive forecast, matching the information available in a real forecast.
School vacation intervals are captured in each new artifact for reproducibility.
Fitted JSON artifacts retain history and parameters, and rebuild the estimator
on prediction, as the weighted model does; no executable pickle is loaded.
"""
from datetime import datetime, timezone
from importlib.metadata import version
import json
import math
import os
from pathlib import Path
import tempfile

import numpy as np
import pandas as pd

from forecast_core.models.weighted_arima_es import Cancelled, ForecastError, load_series, metrics, _versions
from forecast_core.training.config import defaults

SEED = defaults('random_forest')['seed']
LAGS = (1, 2, 3, 5, 6, 7)
FEATURE_VERSION = 2
CALENDAR_PATH = Path(__file__).resolve().parents[2] / 'desktop_app' / 'misc' / 'sg_school_holiday.csv'


def _check(cancel):
    if cancel and cancel():
        raise Cancelled('Cancelled during tree model processing')


def _calendar():
    try:
        frame = pd.read_csv(CALENDAR_PATH, dtype=str)
        if list(frame.columns) != ['Start', 'End'] or frame.empty:
            raise ValueError('Expected Start and End columns.')
        starts = pd.to_datetime(frame['Start'], format='%d/%m/%Y', errors='raise')
        ends = pd.to_datetime(frame['End'], format='%d/%m/%Y', errors='raise')
        if starts.isna().any() or ends.isna().any() or (starts > ends).any():
            raise ValueError('Invalid holiday intervals.')
        years = sorted(set(starts.dt.year))
        if years != list(range(years[0], years[-1] + 1)) or any(sum(starts.dt.year == year) < 4 for year in years):
            raise ValueError('Each consecutive year must contain at least four vacation periods.')
        return {'start_year': years[0], 'end_year': years[-1],
                'intervals': [[str(a.date()), str(b.date())] for a, b in zip(starts, ends)]}
    except (OSError, ValueError, TypeError, IndexError) as exc:
        raise ForecastError(f'Cannot read school holiday calendar {CALENDAR_PATH}: {exc}') from exc


def _features(date, history, calendar=None):
    import holidays
    date = pd.Timestamp(date)
    week = int(date.isocalendar().week)
    month = date.month
    def rbf(value, center, cycle):
        distance = abs(value - center)
        distance = min(distance, cycle - distance)
        return math.exp(-(distance ** 2) / 2)
    sg = holidays.Singapore(years=[date.year, (date + pd.Timedelta(days=6)).year])
    public_holiday = int(any((date + pd.Timedelta(days=i)).date() in sg for i in range(7)))
    school = []
    if calendar is not None:
        window_end = date + pd.Timedelta(days=6)
        if date.year < calendar['start_year'] or window_end.year > calendar['end_year']:
            raise ForecastError(f"School holiday calendar covers {calendar['start_year']}–{calendar['end_year']}; update the calendar and tune again.")
        school = [int(any(pd.Timestamp(start) <= window_end and pd.Timestamp(end) >= date for start, end in calendar['intervals']))]
    return [rbf(week, i, 52) for i in range(1, 53)] + [rbf(month, i, 12) for i in range(1, 13)] + [public_holiday] + school + [float(history[-lag]) for lag in LAGS]


def _matrix(series, calendar=None):
    values = series.to_numpy(dtype=float)
    return np.asarray([_features(series.index[i], values[:i], calendar) for i in range(max(LAGS), len(series))]), values[max(LAGS):]


def _recursive(estimator, history, dates, cancel, calendar=None):
    values = list(map(float, history))
    predictions = []
    for date in dates:
        _check(cancel)
        value = float(estimator.predict(np.asarray([_features(date, values, calendar)]))[0])
        if not math.isfinite(value): raise ForecastError('Tree model produced a non-finite prediction.')
        value = max(0.0, value)
        predictions.append(value)
        values.append(value)
    return predictions


class TreeModel:
    """Model-specific adapter to the local artifact and batch interface."""
    def __init__(self, model_id, label):
        self.MODEL_ID, self.MODEL_LABEL = model_id, label

    def _params(self, params):
        from forecast_core.training.config import defaults, validate
        config = defaults(self.MODEL_ID)
        expected = set(config) - {'training_months', 'validation_months', 'trials', 'cv_splits', 'seed'}
        if not isinstance(params, dict) or set(params) != expected:
            raise ForecastError(f'Invalid {self.MODEL_LABEL} parameters.')
        for name, val in params.items():
            config[name] = [val] if name in ('bootstrap', 'max_features') or (name == 'max_depth' and self.MODEL_ID == 'random_forest') else [val, val]
        try:
            validate(self.MODEL_ID, config)
        except ValueError as exc:
            raise ForecastError(str(exc)) from exc

    def _estimator(self, params, seed=SEED):
        if self.MODEL_ID == 'random_forest':
            from sklearn.ensemble import RandomForestRegressor
            return RandomForestRegressor(**params, random_state=seed, n_jobs=1)
        if self.MODEL_ID == 'xgboost':
            from xgboost import XGBRegressor
            return XGBRegressor(**params, random_state=seed, tree_method='hist', device='cpu', verbosity=0, n_jobs=1)
        from lightgbm import LGBMRegressor
        return LGBMRegressor(**params, random_state=seed, device_type='cpu', verbosity=-1, n_jobs=1, subsample_freq=1)

    def _search(self, x, y, cancel, progress, settings=None):
        from sklearn.metrics import mean_absolute_error
        from sklearn.model_selection import RandomizedSearchCV, TimeSeriesSplit
        from scipy.stats import randint
        from forecast_core.training.config import defaults
        config = settings if settings is not None else defaults(self.MODEL_ID)
        seed = config['seed']
        cv = TimeSeriesSplit(n_splits=config['cv_splits'])
        if self.MODEL_ID == 'random_forest':
            distributions = {name: randint(config[name][0], config[name][1] + 1) if name in ('n_estimators', 'min_samples_split', 'min_samples_leaf') else config[name] for name in ('n_estimators', 'max_depth', 'min_samples_split', 'min_samples_leaf', 'max_features', 'bootstrap')}
            _check(cancel)
            def score(estimator, features, targets):
                _check(cancel)
                return -mean_absolute_error(targets, estimator.predict(features))
            search = RandomizedSearchCV(self._estimator({}, seed), distributions, n_iter=config['trials'], scoring=score, cv=cv, random_state=seed, n_jobs=1, error_score='raise')
            search.fit(x, y)
            _check(cancel)
            return search.best_params_, float(-search.best_score_)
        import optuna
        def objective(trial):
            _check(cancel)
            p = {'n_estimators': trial.suggest_int('n_estimators', *config['n_estimators']), 'max_depth': trial.suggest_int('max_depth', *config['max_depth']), 'learning_rate': trial.suggest_float('learning_rate', *config['learning_rate'], log=True), 'subsample': trial.suggest_float('subsample', *config['subsample'])}
            if self.MODEL_ID == 'xgboost':
                p['colsample_bytree'] = trial.suggest_float('colsample_bytree', *config['colsample_bytree'])
                p['min_child_weight'] = trial.suggest_int('min_child_weight', *config['min_child_weight'])
            else:
                p['num_leaves'] = trial.suggest_int('num_leaves', *config['num_leaves'])
            scores = []
            for train, test in cv.split(x):
                _check(cancel)
                estimator = self._estimator(p, seed); estimator.fit(x[train], y[train])
                scores.append(mean_absolute_error(y[test], estimator.predict(x[test])))
            if progress: progress(trial.number + 1, config['trials'])
            return float(np.mean(scores))
        study = optuna.create_study(direction='minimize', sampler=optuna.samplers.TPESampler(seed=seed))
        study.optimize(objective, n_trials=config['trials'], n_jobs=1, show_progress_bar=False)
        return study.best_params, float(study.best_value)

    def tune(self, path, key, *, progress=None, cancel=None, settings=None):
        from forecast_core.training.config import defaults, validate, split
        config = validate(self.MODEL_ID, settings if settings is not None else defaults(self.MODEL_ID))
        series, source = load_series(path, key, min_months=config['training_months'] + config['validation_months'])
        if (series < 0).any(): raise ForecastError('Demand must be nonnegative; negative consumption found.')
        train, val = split(series, config)
        calendar = _calendar()
        x, y = _matrix(train, calendar)
        params, score = self._search(x, y, cancel, progress) if settings is None else self._search(x, y, cancel, progress, config)
        self._params(params); _check(cancel)
        estimator = self._estimator(params, config['seed']); estimator.fit(x, y)
        train_predictions = estimator.predict(x)
        validation_predictions = _recursive(estimator, train, val.index, cancel, calendar)
        versions = _versions()
        for package in ('scikit-learn', 'holidays', 'xgboost' if self.MODEL_ID == 'xgboost' else 'lightgbm' if self.MODEL_ID == 'lightgbm' else 'scikit-learn'):
            versions[package] = version(package)
        return {'schema': 1, 'kind': 'tuning', 'model_id': self.MODEL_ID, 'dataset': source, 'parameters': params,
                'random_seed': config['seed'], 'effective_settings': config, 'feature_version': FEATURE_VERSION, 'school_calendar': calendar, 'selection': {'objective': 'mae', 'cv_splits': config['cv_splits'], 'trials': config['trials'], 'cv_mae': score, 'cv_prediction': 'one_step_observed_lags', 'validation_prediction': 'recursive'},
                'metrics': {'training': {self.MODEL_ID: metrics(y, train_predictions, train)}, 'validation': {self.MODEL_ID: metrics(val, validation_predictions, train)}},
                'split': {'train_start': str(train.index[0].date()), 'train_end': str(train.index[-1].date()), 'feature_train_start': str(train.index[max(LAGS)].date()), 'validation_start': str(val.index[0].date()), 'validation_end': str(val.index[-1].date())},
                'versions': versions, 'created_utc': datetime.now(timezone.utc).isoformat()}

    def _validate_artifact(self, artifact, kind):
        if not isinstance(artifact, dict) or artifact.get('model_id') != self.MODEL_ID or artifact.get('kind') != kind or kind not in ('tuning', 'fitted') or artifact.get('schema') != 1 or artifact.get('feature_version') not in (1, FEATURE_VERSION) or type(artifact.get('random_seed')) is not int or not 0 <= artifact['random_seed'] < 2**32:
            raise ForecastError(f'Expected a supported {self.MODEL_LABEL} {kind} artifact.')
        self._params(artifact.get('parameters'))
        if artifact['feature_version'] == FEATURE_VERSION:
            calendar = artifact.get('school_calendar')
            try:
                if not isinstance(calendar, dict) or type(calendar.get('start_year')) is not int or type(calendar.get('end_year')) is not int or calendar['start_year'] > calendar['end_year'] or not isinstance(calendar.get('intervals'), list) or not calendar['intervals']:
                    raise ValueError('Invalid calendar')
                for start, end in calendar['intervals']:
                    a, b = pd.Timestamp(start), pd.Timestamp(end)
                    if pd.isna(a) or pd.isna(b) or a > b or a.year < calendar['start_year'] or b.year > calendar['end_year']:
                        raise ValueError('Invalid holiday interval')
            except (ValueError, TypeError, KeyError) as exc:
                raise ForecastError('Invalid school holiday calendar in artifact.') from exc

    def fit(self, path, key, tuning, *, cancel=None, fitting_window=None):
        self._validate_artifact(tuning, 'tuning'); _check(cancel)
        series, source = load_series(path, key, min_months=8 if 'effective_settings' in tuning or fitting_window is not None else 48, fitting_window=fitting_window)
        if (series < 0).any(): raise ForecastError('Demand must be nonnegative; negative consumption found.')
        if not isinstance(tuning.get('dataset'), dict) or any(source[k] != tuning['dataset'].get(k) for k in ('sha256', 'gpo_key')):
            raise ForecastError('Dataset or GPO_Key differs from the tuned input; tune it again.')
        x, y = _matrix(series, tuning.get('school_calendar') if tuning['feature_version'] == FEATURE_VERSION else None); estimator = self._estimator(tuning['parameters'], tuning['random_seed']); estimator.fit(x, y); _check(cancel)
        from forecast_core.training.fitting import metadata
        return {**tuning, 'kind': 'fitted', 'dataset': source, 'history': series.tolist(), 'fitting_window': metadata(series, fitting_window), 'last_month': str(series.index[-1].date()), 'created_utc': datetime.now(timezone.utc).isoformat()}

    def predict(self, artifact, horizon, *, cancel=None):
        self._validate_artifact(artifact, 'fitted')
        if isinstance(horizon, bool) or not isinstance(horizon, int) or not 1 <= horizon <= 120: raise ForecastError('Forecast horizon must be an integer from 1 to 120 months.')
        try:
            values = artifact['history']; last = pd.Timestamp(artifact['last_month'])
            if not isinstance(values, list) or len(values) < (8 if 'effective_settings' in artifact or 'selection' in artifact.get('fitting_window', {}) else 48) or pd.isna(last) or last.day != 1 or any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v < 0 for v in values): raise ForecastError('Invalid tree model history or cutoff.')
            history = pd.Series(values, index=pd.date_range(end=last, periods=len(values), freq='MS'), dtype=float)
            calendar = artifact.get('school_calendar') if artifact['feature_version'] == FEATURE_VERSION else None
            x, y = _matrix(history, calendar); _check(cancel)
            estimator = self._estimator(artifact['parameters'], artifact['random_seed']); estimator.fit(x, y)
            dates = pd.date_range(last + pd.offsets.MonthBegin(), periods=horizon, freq='MS')
            predicted = _recursive(estimator, history, dates, cancel, calendar)
            return {'model_id': self.MODEL_ID, 'gpo_key': artifact['dataset']['gpo_key'], 'dates': [str(d.date()) for d in dates], 'values': predicted, 'parameters': artifact['parameters'], 'dataset': artifact['dataset'], 'random_seed': artifact['random_seed'], 'split': artifact.get('split', {}), 'versions': artifact.get('versions', {}), 'fitted_at_utc': artifact.get('created_utc'), 'metrics': artifact['metrics'], 'history': values, 'history_dates': [str(d.date()) for d in history.index], 'last_month': artifact['last_month']}
        except (Cancelled, ForecastError): raise
        except Exception as exc: raise ForecastError(f'Invalid tree model fitted artifact: {exc}') from exc

    def save_artifact(self, artifact, path):
        self._validate_artifact(artifact, artifact.get('kind'))
        path = Path(path).expanduser(); path.parent.mkdir(parents=True, exist_ok=True); temp = None
        try:
            with tempfile.NamedTemporaryFile('w', encoding='utf-8', dir=path.parent, delete=False) as f:
                temp = f.name; json.dump(artifact, f, allow_nan=False, indent=2); f.flush(); os.fsync(f.fileno())
            try: os.link(temp, path)
            except FileExistsError as exc: raise ForecastError(f'Output already exists: {path}') from exc
        finally:
            if temp and os.path.exists(temp): os.unlink(temp)
        return str(path)

    def load_artifact(self, path, kind):
        try:
            with open(path, encoding='utf-8') as f: artifact = json.load(f)
            self._validate_artifact(artifact, kind)
            return artifact
        except ForecastError: raise
        except (OSError, ValueError, TypeError) as exc: raise ForecastError(f'Cannot read artifact: {exc}') from exc


random_forest = TreeModel('random_forest', 'Random Forest')
xgboost = TreeModel('xgboost', 'XGBoost')
lightgbm = TreeModel('lightgbm', 'LightGBM')
