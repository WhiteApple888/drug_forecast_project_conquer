"""Validated, independent tuning configurations shared by the UI and models."""
from copy import deepcopy
import math
from datetime import date
import re
import pandas as pd

COMMON = {'training_months': 36, 'validation_months': 12, 'custom_start_enabled': False, 'custom_start_date': ''}
DEFAULTS = {
    'weighted_arima_es': {'arima_p': [0, 2], 'arima_d': [0, 2], 'arima_q': [0, 2],
        'trends': [None, 'add', 'mul'], 'seasonalities': [None, 'add', 'mul'],
        'damping': [False, True], 'seasonal_period': 12, 'weight_increment': 0.05},
    'tsb': {'alphas': [0.05, 0.1, 0.2, 0.3, 0.4, 0.5], 'betas': [0.05, 0.1, 0.2, 0.3, 0.4, 0.5]},
    'willemain_bootstrap': {'bootstrap_counts': [500, 1000], 'jitters': [0.0, 0.01, 0.05], 'seed': 42,
                            'inner_training_months': 24, 'inner_validation_months': 12},
    'random_forest': {'trials': 50, 'cv_splits': 3, 'seed': 42,
        'n_estimators': [100, 499], 'max_depth': [None, 5, 10, 20, 30], 'min_samples_split': [2, 19],
        'min_samples_leaf': [1, 9], 'max_features': ['sqrt', 'log2', None], 'bootstrap': [True, False]},
    'xgboost': {'trials': 50, 'cv_splits': 3, 'seed': 42, 'n_estimators': [100, 500], 'max_depth': [3, 10],
        'learning_rate': [0.01, 0.3], 'subsample': [0.6, 1.0], 'colsample_bytree': [0.6, 1.0], 'min_child_weight': [1, 10]},
    'lightgbm': {'trials': 50, 'cv_splits': 3, 'seed': 42, 'n_estimators': [100, 500], 'max_depth': [3, 10],
        'learning_rate': [0.01, 0.3], 'subsample': [0.6, 1.0], 'num_leaves': [20, 100]},
}


def defaults(model_id):
    return deepcopy({**COMMON, **DEFAULTS[model_id]})


def validate(model_id, value):
    """Return a detached valid configuration or raise a user-facing ValueError."""
    expected = defaults(model_id)
    if not isinstance(value, dict) or set(value) != set(expected):
        raise ValueError('Settings must contain all fields for this model.')
    def integer(name, minimum=1, maximum=2**32-1):
        v = value[name]
        if type(v) is not int or not minimum <= v <= maximum:
            raise ValueError(f'{name}: enter an integer from {minimum} to {maximum}.')
    def number(v):
        if type(v) not in (int, float): return False
        try: return math.isfinite(v)
        except OverflowError: return False
    def choices(name, predicate):
        v = value[name]
        if not isinstance(v, list) or not v or not all(predicate(x) for x in v):
            raise ValueError(f'{name}: enter a nonempty list of valid values.')
    def interval(name, low, high, integer_only=False):
        v = value[name]
        if (not isinstance(v, list) or len(v) != 2 or
            not all((type(x) is int if integer_only else number(x)) and low <= x <= high for x in v) or v[0] > v[1]):
            raise ValueError(f'{name}: enter an ordered [minimum, maximum] within {low}–{high}.')
    if type(value['custom_start_enabled']) is not bool or not isinstance(value['custom_start_date'], str):
        raise ValueError('Custom start date setting is invalid.')
    if value['custom_start_enabled']:
        try:
            if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', value['custom_start_date']): raise ValueError()
            parsed = date.fromisoformat(value['custom_start_date'])
            if not 1678 <= parsed.year <= 2261: raise ValueError()
        except ValueError as exc:
            raise ValueError('Custom start date: enter a valid date in YYYY-MM-DD format.') from exc
    integer('training_months', 2); integer('validation_months', 1, 120 if model_id == 'willemain_bootstrap' else 2**32-1)
    if model_id == 'weighted_arima_es':
        for n in ('arima_p', 'arima_d', 'arima_q'): interval(n, 0, 50, True)
        for n in ('trends', 'seasonalities'): choices(n, lambda x: x is None or x in ('add', 'mul'))
        choices('damping', lambda x: type(x) is bool)
        if value['trends'] == [None] and value['damping'] == [True]: raise ValueError('Damping requires a trend.')
        if all(value[n] == [0, 0] for n in ('arima_p', 'arima_d', 'arima_q')): raise ValueError('ARIMA ranges must include a nonzero order.')
        integer('seasonal_period', 2, 120)
        if any(x is not None for x in value['seasonalities']) and value['training_months'] < 2 * value['seasonal_period']:
            raise ValueError('Seasonal smoothing requires at least two seasonal periods in the training window.')
        if not number(value['weight_increment']) or not 0 < value['weight_increment'] <= 1 or not math.isfinite(1 / value['weight_increment']):
            raise ValueError('weight_increment must be greater than 0 and at most 1.')
    elif model_id == 'tsb':
        for n in ('alphas', 'betas'): choices(n, lambda x: number(x) and 0 < x <= 1)
    elif model_id == 'willemain_bootstrap':
        choices('bootstrap_counts', lambda x: type(x) is int and x > 0)
        choices('jitters', lambda x: number(x) and x >= 0)
        integer('seed', 0, 2**64-1); integer('inner_training_months', 2); integer('inner_validation_months', 1, 120)
        if value['inner_training_months'] + value['inner_validation_months'] > value['training_months']:
            raise ValueError('Inner training and validation must fit inside the training window.')
    else:
        integer('trials'); integer('cv_splits', 2); integer('seed', 0, 2**32-1)
        if value['training_months'] - 7 <= value['cv_splits']:
            raise ValueError('Training length must provide more lagged rows than cross-validation splits.')
        interval('n_estimators', 1, 100000, True)
        if model_id == 'random_forest':
            choices('max_depth', lambda x: x is None or (type(x) is int and x > 0))
            choices('max_features', lambda x: x is None or x in ('sqrt', 'log2'))
            choices('bootstrap', lambda x: type(x) is bool)
            interval('min_samples_split', 2, 100000, True); interval('min_samples_leaf', 1, 100000, True)
        else:
            interval('max_depth', 1, 1000, True); interval('learning_rate', 1e-10, 1)
            interval('subsample', 1e-10, 1)
            if model_id == 'xgboost':
                interval('colsample_bytree', 1e-10, 1); interval('min_child_weight', 1, 100000, True)
            else: interval('num_leaves', 2, 100000, True)
    return deepcopy(value)


def split(series, settings):
    train = settings['training_months']; validation = settings['validation_months']
    if settings.get('custom_start_enabled', False):
        month = pd.Timestamp(settings['custom_start_date']).to_period('M').to_timestamp()
        if month not in series.index:
            raise ValueError(f'Selected start month {month:%Y-%m} is unavailable for this medication.')
        series = series.loc[month:]
    if len(series) < train + validation:
        raise ValueError(f'Need at least {train + validation} consecutive months for the selected training and validation windows; found {len(series)}.')
    window = series.iloc[:train + validation]
    if not window.index.equals(pd.date_range(window.index[0], periods=len(window), freq='MS')):
        raise ValueError('The selected window must contain consecutive monthly observations.')
    return series.iloc[:train], series.iloc[train:train + validation]
