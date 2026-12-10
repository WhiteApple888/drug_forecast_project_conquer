"""Versioned, portable alert configuration validation."""
from datetime import datetime, timezone
import json
import math


def validate_config(data):
    if not isinstance(data, dict) or type(data.get('version')) is not int or data['version'] != 1:
        raise ValueError('Unsupported or missing configuration version (expected 1).')
    try:
        date = datetime.fromisoformat(data['exported_at'].replace('Z', '+00:00'))
        if date.tzinfo is None: raise ValueError()
    except (KeyError, TypeError, ValueError, AttributeError):
        raise ValueError('exported_at must be an ISO 8601 date and time with timezone.')
    def threshold(value, name):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not 0 <= value <= 10000:
            raise ValueError(f'{name} must be a finite number between 0 and 10000.')
        return float(value)
    def mapping(name, validate):
        value = data.get(name)
        if not isinstance(value, dict): raise ValueError(f'{name} must be an object.')
        out = {}
        for key, item in value.items():
            if not isinstance(key, str) or not key.strip() or key != key.strip(): raise ValueError(f'{name} contains an invalid medication identifier.')
            out[key] = validate(item, f'{name}[{key}]')
        return out
    def model(value, name):
        if not isinstance(value, str) or not value.strip() or value != value.strip(): raise ValueError(f'{name} must be a nonempty model identifier.')
        return value
    return {'version': 1, 'exported_at': data['exported_at'],
            'default_threshold': threshold(data.get('default_threshold'), 'default_threshold'),
            'threshold_overrides': mapping('threshold_overrides', threshold),
            'model_overrides': mapping('model_overrides', model)}


def make_config(default, thresholds, models):
    return validate_config({'version': 1, 'exported_at': datetime.now(timezone.utc).isoformat(),
                            'default_threshold': default, 'threshold_overrides': thresholds, 'model_overrides': models})


def read_config(path):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result: raise ValueError(f'Duplicate key: {key}')
            result[key] = value
        return result
    with open(path, encoding='utf-8') as stream:
        return validate_config(json.load(stream, object_pairs_hook=unique))
