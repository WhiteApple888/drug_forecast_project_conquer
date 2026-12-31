"""Read the local active-artifact index without importing forecasting libraries."""
import json
from pathlib import Path

INDEX = '.forecast_latest.json'


def read_index(root):
    try:
        data = json.loads((Path(root) / INDEX).read_text(encoding='utf-8'))
    except FileNotFoundError:
        return {}
    if not isinstance(data, dict):
        raise TypeError('Invalid latest artifact index.')
    from forecast_core.storage.warehouse_files import resolve_reference
    for models in data.values():
        if not isinstance(models, dict): continue
        for model_id, runs in models.items():
            if not isinstance(runs, dict): continue
            for kind in ('tuning', 'fitting'):
                value = runs.get(kind)
                if not isinstance(value, str) or not value: continue
                candidate = Path(resolve_reference(root, value))
                if not candidate.exists() and model_id == 'weighted_arima_es' and candidate.parent.name == 'model_parameters':
                    moved = Path(root) / 'model_parameters' / model_id / candidate.name
                    if moved.is_file(): candidate = moved
                runs[kind] = str(candidate)
    return data


def active_artifact_paths(root):
    index = read_index(root)
    return {str(Path(path).resolve()) for models in index.values() if isinstance(models, dict)
            for runs in models.values() if isinstance(runs, dict)
            for kind, path in runs.items() if kind in ('tuning', 'fitting') and isinstance(path, str) and path}


def active_forecast_paths(root):
    """Read active forecast paths without importing the forecasting stack."""
    from forecast_core.storage.warehouse_files import resolve_reference
    try:
        data = json.loads((Path(root) / '.forecast_results_latest.json').read_text(encoding='utf-8'))
    except FileNotFoundError:
        return set()
    if not isinstance(data, dict) or any(not isinstance(k, str) or not isinstance(v, str) for k, v in data.items()):
        raise ValueError('Invalid forecast results index.')
    return {resolve_reference(root, value) for value in data.values() if value}
