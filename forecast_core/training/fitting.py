"""Validation and selection of inclusive monthly fitting windows."""
import re
import pandas as pd


def defaults():
    return {'mode': 'all'}


def validate(value):
    if value == {'mode': 'all'}:
        return defaults()
    if not isinstance(value, dict) or set(value) != {'mode', 'start', 'end'} or value.get('mode') != 'custom':
        raise ValueError('Choose all available months or a start and end month.')
    for name in ('start', 'end'):
        v = value[name]
        if not isinstance(v, str) or not re.fullmatch(r'\d{4}-(0[1-9]|1[0-2])', v) or not 1678 <= int(v[:4]) <= 2261:
            raise ValueError(f'{name.capitalize()} must be a valid month and year (1678–2261).')
    if value['end'] < value['start']:
        raise ValueError('End month must be the same as or later than the start month.')
    return dict(value)


def select(series, selection, minimum):
    selection = validate(selection if selection is not None else defaults())
    if selection['mode'] == 'custom':
        start, end = (pd.Timestamp(selection[k] + '-01') for k in ('start', 'end'))
        expected = pd.date_range(start, end, freq='MS')
        selected = series.loc[(series.index >= start) & (series.index <= end)]
        if not len(selected) or selected.index[0] != start or selected.index[-1] != end:
            raise ValueError(f"Requested fitting range {selection['start']} to {selection['end']} is unavailable; choose months available for this medication.")
        if not selected.index.equals(expected):
            raise ValueError('Requested fitting range contains missing months; prepare the missing months or choose a consecutive range.')
        series = selected
    elif not series.index.equals(pd.date_range(series.index[0], periods=len(series), freq='MS')):
        raise ValueError('Monthly observations contain gaps; prepare missing months or choose a consecutive range.')
    if len(series) < minimum:
        raise ValueError(f'Fitting requires at least {minimum} consecutive months for this model; selected {len(series)}.')
    series = series.copy()
    series.index.freq = 'MS'
    return series


def metadata(series, selection):
    selection = validate(selection if selection is not None else defaults())
    return {'mode': 'full_history' if selection['mode'] == 'all' else 'custom',
            'selection': selection, 'start': str(series.index[0].date()), 'end': str(series.index[-1].date())}
