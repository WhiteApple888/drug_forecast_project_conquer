"""Durable per-model tuning settings, validated before replacement."""
import json
from PySide6.QtCore import QSettings
from forecast_core.training.config import defaults, validate


class ModelSettings:
    def __init__(self, store=None):
        self.store = store if store is not None else QSettings('Project Conquer', 'Model Settings')

    def load(self, model_id):
        raw = self.store.value('tuning/' + model_id)
        if raw is None:
            return defaults(model_id)
        try:
            return validate(model_id, {**defaults(model_id), **json.loads(raw)})
        except (TypeError, ValueError) as exc:
            raise ValueError(f'Saved {model_id} settings are invalid: {exc}') from exc

    def save(self, model_id, value):
        value = validate(model_id, value)
        key = 'tuning/' + model_id
        previous = self.store.value(key)
        self.store.setValue(key, json.dumps(value, allow_nan=False))
        self.store.sync()
        if self.store.status() != QSettings.Status.NoError:
            if previous is None: self.store.remove(key)
            else: self.store.setValue(key, previous)
            raise OSError('Could not save settings. Check application settings storage permissions.')
        return value

    def load_fitting(self, model_id):
        from forecast_core.training.fitting import defaults, validate
        raw = self.store.value('fitting/' + model_id)
        if raw is None: return defaults()
        try: return validate(json.loads(raw))
        except (TypeError, ValueError) as exc:
            raise ValueError(f'Saved {model_id} fitting settings are invalid: {exc}') from exc

    def save_fitting(self, model_id, value):
        from forecast_core.training.fitting import validate
        value = validate(value)
        key = 'fitting/' + model_id
        previous = self.store.value(key)
        self.store.setValue(key, json.dumps(value))
        self.store.sync()
        if self.store.status() != QSettings.Status.NoError:
            if previous is None: self.store.remove(key)
            else: self.store.setValue(key, previous)
            raise OSError('Could not save fitting settings. Check application settings storage permissions.')
        return value
