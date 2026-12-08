"""Local per-medication artifacts and batch execution.

The warehouse's existing .warehouse_tags.json is a list of relative paths. The
separate index below records per-key latest artifacts without changing that file.
"""
import json
import logging
import math
import os
import re
import tempfile
import threading
from datetime import datetime
from pathlib import Path

import pandas as pd

from forecast_core.models import weighted_arima_es as model, tsb, willemain_bootstrap as willemain
from forecast_core.models.tree import random_forest, xgboost, lightgbm

MODELS = {adapter.MODEL_ID: adapter for adapter in (model, tsb, willemain, random_forest, xgboost, lightgbm)}

def _model(model_type):
    try: return MODELS[model_type]
    except (KeyError, TypeError) as exc: raise model.ForecastError(f"Unsupported model: {model_type}") from exc
from forecast_core.storage.index import INDEX, read_index
from forecast_core.storage.warehouse_files import portable_reference, resolve_reference

logger = logging.getLogger(__name__)
_index_lock = threading.RLock()


def medication_keys(path):
    path = Path(path)
    if path.suffix.lower() == '.csv':
        frame = pd.read_csv(path, dtype=str)
    elif path.suffix.lower() in ('.xlsx', '.xls'):
        frame = pd.read_excel(path, dtype=str)
    else:
        raise model.ForecastError('Select a CSV or Excel dataset.')
    columns = [c for c in frame.columns if str(c).strip().casefold() == 'gpo_key']
    if len(columns) != 1:
        raise model.ForecastError('Dataset must contain exactly one GPO_Key column.')
    return sorted({v.strip() for v in frame[columns[0]].dropna() if v.strip()})


def artifact_filename(key, run_type, timestamp, model_type=model.MODEL_ID):
    if run_type not in ('tuning', 'fitting') or not key or not model_type:
        raise ValueError('A key, model type and valid run type are required.')
    safe = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', key).rstrip(' .')
    if not safe or safe in ('.', '..'):
        raise ValueError('Medication key cannot form a filename.')
    if not re.fullmatch(r'[A-Za-z0-9_-]+', model_type):
        raise ValueError('Invalid model type.')
    return f'{safe}_{model_type}_{run_type}_{timestamp:%Y%m%d_%H_%M}.json'


def _read_index(root):
    return read_index(root)


def latest(root, key, run_type, model_type=model.MODEL_ID):
    return _read_index(root).get(key, {}).get(model_type, {}).get(run_type, '')


def _write_index(root, index):
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    name = None
    try:
        with tempfile.NamedTemporaryFile('w', dir=root, encoding='utf-8', delete=False) as f:
            name = f.name
            portable = {key: {model_id: {kind: portable_reference(root, value) if kind in ('tuning', 'fitting') and isinstance(value, str) and value else value for kind, value in runs.items()} if isinstance(runs, dict) else runs for model_id, runs in models.items()} if isinstance(models, dict) else models for key, models in index.items()}
            json.dump(portable, f, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(name, root / INDEX)
    finally:
        if name and os.path.exists(name):
            os.unlink(name)


def _update(root, key, run_type, artifact, model_type=model.MODEL_ID):
    with _index_lock:
        index = _read_index(root)
        index.setdefault(key, {}).setdefault(model_type, {})[run_type] = str(Path(artifact).resolve())
        _write_index(root, index)


def active_artifact_paths(root):
    """Return indexed paths for display; generic warehouse tags are separate."""
    with _index_lock:
        index = _read_index(root)
        return {str(Path(path).resolve()) for models in index.values() if isinstance(models, dict)
                for runs in models.values() if isinstance(runs, dict)
                for kind, path in runs.items() if kind in ('tuning', 'fitting') and isinstance(path, str) and path}


def toggle_active_artifact(root, path):
    """Validate and toggle a local model artifact's active pointer atomically.

    Returns active paths, the action, key, run type, and a provenance warning.
    The file must be a regular JSON file in the warehouse's model folder.
    """
    root = Path(root).resolve()
    path = Path(path)
    if path.is_symlink() or path.parent.is_symlink() or path.parent.resolve() not in (root / 'model_parameters', *(root / 'model_parameters' / name for name in MODELS), *(root / 'model_parameters' / name / kind for name in MODELS for kind in ('tuning', 'fitting'))) or path.suffix.lower() != '.json' or not path.is_file():
        raise model.ForecastError('Select a JSON file in the Model Parameters folder.')
    selected = str(path.resolve())
    # An active file may have been damaged since it was tagged. Allow its
    # pointer to be cleared without trusting or parsing its current contents.
    with _index_lock:
        current = _read_index(root)
        matches = [(key, model_type, run_type) for key, models in current.items() if isinstance(models, dict)
                   for model_type, runs in models.items() if isinstance(runs, dict)
                   for run_type, value in runs.items()
                   if run_type in ('tuning', 'fitting') and value == selected]
        if len(matches) > 1:
            raise model.ForecastError('The active index refers to this file more than once.')
        if matches:
            key, model_type, run_type = matches[0]
            del current[key][model_type][run_type]
            _write_index(root, current)
            paths = {str(Path(value).resolve()) for models in current.values() if isinstance(models, dict)
                     for entries in models.values() if isinstance(entries, dict)
                     for name, value in entries.items() if name in ('tuning', 'fitting') and isinstance(value, str) and value}
            return {'paths': paths, 'action': 'untagged', 'key': key, 'run_type': run_type, 'model_id': model_type, 'warning': ''}
    try:
        with path.open(encoding='utf-8') as stream:
            artifact = json.load(stream)
    except (OSError, ValueError) as exc:
        raise model.ForecastError(f'Cannot read model artifact: {exc}') from exc
    if not isinstance(artifact, dict) or artifact.get('kind') not in ('tuning', 'fitted'):
        raise model.ForecastError('Expected a tuning or fitted model artifact.')
    kind = artifact['kind']
    if path.parent.name in ('tuning', 'fitting') and path.parent.name != ('tuning' if kind == 'tuning' else 'fitting'):
        raise model.ForecastError('Artifact type does not match its folder.')
    model_type = artifact.get('model_id')
    adapter = _model(model_type)
    if (path.parent.name if path.parent.name in MODELS else path.parent.parent.name if path.parent.name in ('tuning', 'fitting') else model_type) != model_type:
        raise model.ForecastError('Artifact model does not match its folder.')
    adapter._validate_artifact(artifact, kind)
    dataset = artifact.get('dataset')
    key = dataset.get('gpo_key') if isinstance(dataset, dict) else None
    params = artifact.get('parameters')
    if not isinstance(key, str) or not key.strip() or key != key.strip():
        raise model.ForecastError('Artifact has no valid GPO_Key.')
    if model_type == model.MODEL_ID:
        if not isinstance(params, dict) or not {'arima_order', 'es', 'arima_weight', 'es_weight'}.issubset(params):
            raise model.ForecastError('Artifact is missing model parameters.')
        order = params['arima_order']
        if not isinstance(order, list) or len(order) != 3 or any(type(n) is not int or n < 0 for n in order) or not isinstance(params['es'], dict):
            raise model.ForecastError('Artifact contains invalid model parameters.')
        weights = (params['arima_weight'], params['es_weight'])
        if (any(isinstance(n, bool) or not isinstance(n, (int, float)) or not math.isfinite(n) or not 0 <= n <= 1 for n in weights)
                or not math.isclose(sum(weights), 1)):
            raise model.ForecastError('Artifact contains invalid ensemble weights.')
    else:
        adapter._params(params)
    if not isinstance(dataset.get('sha256'), str) or not re.fullmatch(r'[0-9a-fA-F]{64}', dataset['sha256']):
        raise model.ForecastError('Artifact is missing a valid dataset checksum.')
    metrics = artifact.get('metrics')
    if not isinstance(metrics, dict) or not isinstance(metrics.get('validation'), dict) or not isinstance(metrics['validation'].get('ensemble' if model_type == model.MODEL_ID else model_type), dict):
        raise model.ForecastError('Artifact is missing validation metrics.')
    if kind == 'fitted':
        history = artifact.get('history')
        minimum = (8 if model_type in ('random_forest', 'xgboost', 'lightgbm') else 2) if 'effective_settings' in artifact or 'selection' in artifact.get('fitting_window', {}) else 48
        if (not isinstance(history, list) or len(history) < minimum or not artifact.get('last_month')
                or any(isinstance(n, bool) or not isinstance(n, (int, float)) or not math.isfinite(n) for n in history)):
            raise model.ForecastError('Fitted artifact is missing a valid history or cutoff.')
        try:
            pd.Timestamp(artifact['last_month'])
        except (TypeError, ValueError) as exc:
            raise model.ForecastError('Fitted artifact has an invalid cutoff.') from exc
    if model_type != model.MODEL_ID:
        scores = metrics['validation'][model_type]
        if 'rmse' not in scores or isinstance(scores['rmse'], bool) or not isinstance(scores['rmse'], (float, int)) or not math.isfinite(scores['rmse']):
            raise model.ForecastError('Artifact is missing a valid validation RMSE.')
        if any(v is not None and (isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v)) for v in scores.values()):
            raise model.ForecastError('Artifact contains invalid validation metrics.')
    if kind == 'fitted' and model_type in (tsb.MODEL_ID, willemain.MODEL_ID):
        adapter.predict(artifact, 1)
    run_type = 'tuning' if kind == 'tuning' else 'fitting'
    selected = str(path.resolve())
    with _index_lock:
        index = _read_index(root)
        runs = index.setdefault(key, {}).setdefault(model_type, {})
        if runs.get(run_type) == selected:
            del runs[run_type]
            action = 'untagged'
        else:
            runs[run_type] = selected
            action = 'tagged'
        warning = ''
        tuning_path, fitting_path = runs.get('tuning'), runs.get('fitting')
        if tuning_path and fitting_path:
            try:
                fitted = adapter.load_artifact(fitting_path, 'fitted')
                refs = fitted.get('references', {})
                used = refs.get('Model_parametrs') if isinstance(refs, dict) else None
                if used and Path(resolve_reference(root, used)).resolve() != Path(tuning_path).resolve():
                    warning = 'The active fitting used different tuning settings; fit again to use the active tuning.'
            except (OSError, ValueError, TypeError):
                warning = 'Could not verify the active fitting artifact against the selected tuning.'
        _write_index(root, index)
        paths = {str(Path(value).resolve()) for models in index.values() if isinstance(models, dict)
                 for entries in models.values() if isinstance(entries, dict)
                 for name, value in entries.items() if name in ('tuning', 'fitting') and isinstance(value, str) and value}
    return {'paths': paths, 'action': action, 'key': key, 'run_type': run_type, 'model_id': model_type, 'warning': warning}


def resolve_references(root, dataset, key, model_type=model.MODEL_ID):
    """Resolve tagged inputs; absent tags produce empty references."""
    root = Path(root)
    try:
        tags = json.loads((root / '.warehouse_tags.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        tags = []
    dataset_path = Path(dataset).resolve()
    tagged = any((root / entry).resolve() == dataset_path for entry in tags
                 if isinstance(entry, str) and len(Path(entry).parts) == 2
                 and Path(entry).parts[0] == 'consumption_data') if isinstance(tags, list) else False
    tuning_ref = latest(root, key, 'tuning', model_type)
    return {'Monthly artifacts': str(dataset_path) if tagged and dataset_path.is_file() else '',
            'Model_parametrs': tuning_ref if tuning_ref and Path(tuning_ref).is_file() else ''}


def run_batch(operation, dataset, keys, output_dir, warehouse_root, *, timestamp=None, cancel=None, progress=None, model_type=model.MODEL_ID, settings=None, fitting_window=None):
    """Run tuning/fitting, returning separate successes and errors by key.

    ``keys=None`` selects all dataset keys. Existing filenames are never
    overwritten, including sanitized-name collisions and runs in the same minute.
    """
    adapter = _model(model_type)
    if operation not in ('tuning', 'fitting'):
        raise ValueError('Unknown batch operation.')
    keys = medication_keys(dataset) if keys is None else list(dict.fromkeys(keys))
    stamp = timestamp or datetime.now().astimezone()
    result = {'successes': {}, 'errors': {}}
    for i, key in enumerate(keys):
        if cancel and cancel():
            exc = model.Cancelled('Cancelled between medications')
            exc.partial_result = {**result, 'unprocessed': keys[i:], 'cancelled': True}
            raise exc
        try:
            folder = Path(output_dir)
            if folder.resolve() == (Path(warehouse_root) / 'model_parameters' / model_type).resolve(): folder = folder / operation
            output = folder / artifact_filename(key, operation, stamp, model_type)
            dataset_ref = portable_reference(warehouse_root, Path(dataset).resolve())
            portable_reference(warehouse_root, output.resolve())
            if output.exists():
                raise FileExistsError(f'Output already exists: {output}')
            if operation == 'tuning':
                artifact = adapter.tune(dataset, key, cancel=cancel, **({'settings': settings} if settings is not None else {}))
            else:
                ref = latest(warehouse_root, key, 'tuning', model_type)
                if not ref:
                    raise model.ForecastError('No latest tuning artifact for this medication.')
                artifact = adapter.fit(dataset, key, adapter.load_artifact(ref, 'tuning'), cancel=cancel, **({'fitting_window': fitting_window} if fitting_window is not None else {}))
            if isinstance(artifact.get('dataset'), dict) and artifact['dataset'].get('path'):
                artifact['dataset']['path'] = dataset_ref
            artifact['references'] = {name: portable_reference(warehouse_root, value) if value else '' for name, value in resolve_references(warehouse_root, dataset, key, model_type).items()}
            if operation == 'fitting':
                artifact['references']['Model_parametrs'] = portable_reference(warehouse_root, ref)
            if cancel and cancel():
                raise model.Cancelled('Cancelled before saving')
            adapter.save_artifact(artifact, output)
            _update(warehouse_root, key, operation, output, model_type)
            result['successes'][key] = str(output)
        except model.Cancelled as exc:
            exc.partial_result = {**result, 'unprocessed': keys[i:], 'cancelled': True}
            raise
        except Exception as exc:  # noqa: BLE001 - isolate each medication failure
            result['errors'][key] = str(exc) or type(exc).__name__
            logger.warning('%s failed for %s: %s', operation, key, exc)
        if progress: progress(i + 1, len(keys))
    return result


def run_all(operation, dataset, warehouse_root, model_ids, settings_by_model, *, cancel=None, progress=None):
    """Process model-major, alphabetical medication pairs; return partial results on cancellation."""
    keys = medication_keys(dataset)
    if not keys:
        raise model.ForecastError('The tagged dataset contains no medications.')
    pairs = [(model_id, key) for model_id in model_ids for key in keys]
    result = {'successes': {}, 'errors': {}, 'unprocessed': [], 'cancelled': False}
    for index, (model_id, key) in enumerate(pairs):
        if cancel and cancel():
            result['cancelled'] = True
            break
        if progress: progress(index, len(pairs), model_id, key)
        try:
            batch = run_batch(operation, dataset, [key], Path(warehouse_root) / 'model_parameters' / model_id,
                              warehouse_root, cancel=cancel, model_type=model_id,
                              settings=settings_by_model[model_id] if operation == 'tuning' else None,
                              fitting_window=settings_by_model.get(model_id) if operation == 'fitting' else None)
        except model.Cancelled:
            result['cancelled'] = True
            break
        pair = (model_id, key)
        if key in batch['successes']: result['successes'][pair] = batch['successes'][key]
        else: result['errors'][pair] = batch['errors'][key]
        if progress: progress(index + 1, len(pairs), model_id, key)
    else:
        index = len(pairs)
    if result['cancelled']: result['unprocessed'] = pairs[index:]
    return result


def forecast_batch(root, horizon, *, cancel=None, model_type=model.MODEL_ID):
    adapter = _model(model_type)
    result = {'successes': {}, 'errors': {}}
    entries = [(key, models.get(model_type, {}).get('fitting')) for key, models in _read_index(root).items()]
    entries = [(key, ref) for key, ref in entries if ref]
    for index, (key, ref) in enumerate(entries):
        if cancel and cancel():
            exc = model.Cancelled('Cancelled between medications')
            exc.partial_result = {**result, 'unprocessed': [key for key, _ in entries[index:]], 'cancelled': True}
            raise exc
        try:
            forecast = adapter.predict(adapter.load_artifact(ref, 'fitted'), horizon, cancel=cancel)
            if isinstance(forecast, dict):
                if forecast.get('gpo_key') != key or forecast.get('model_id') != model_type:
                    raise model.ForecastError('Fitted artifact does not match its active medication and model.')
                dataset_info = forecast.get('dataset')
                if isinstance(dataset_info, dict) and dataset_info.get('path'):
                    dataset_info['path'] = portable_reference(root, resolve_reference(root, dataset_info['path']))
                forecast['source_artifact'] = portable_reference(root, ref)
            result['successes'][key] = forecast
        except model.Cancelled as exc:
            exc.partial_result = {**result, 'unprocessed': [key for key, _ in entries[index:]], 'cancelled': True}
            raise
        except Exception as exc:  # noqa: BLE001 - isolate each medication failure
            result['errors'][key] = str(exc)
            logger.warning('Forecast failed for %s: %s', key, exc)
    return result
