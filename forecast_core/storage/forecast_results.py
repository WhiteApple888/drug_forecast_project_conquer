"""Read, write and select local forecast workbooks.

The two visible worksheets follow notebook 3.1. A hidden metadata sheet stores
lossless per-series results; notebook workbooks without it can also be loaded.
"""
import base64
import hashlib
import json
import math
import os
import tempfile
import threading
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path

from openpyxl import Workbook, load_workbook

from forecast_core.models.weighted_arima_es import MODEL_ID, Cancelled, ForecastError

INDEX = '.forecast_results_latest.json'
_LOCK = threading.RLock()
TREE_MODELS = ('random_forest', 'xgboost', 'lightgbm')
SUPPORTED_MODELS = (MODEL_ID, 'tsb', 'willemain_bootstrap', *TREE_MODELS)
METRICS = ('rmse', 'mae', 'mape', 'wmape', 'rmsse', 'msse')
SUMMARY_COLUMNS = (['Series', 'Contract_Start', 'Contract_End', 'Forecast_Horizon', 'SBA_Category',
                    'ES_Trend', 'ES_Seasonal', 'ES_Damped']
                   + [f'ES_Val_{m.upper()}' for m in METRICS] + [f'ES_Train_{m.upper()}' for m in METRICS]
                   + ['ARIMA_Order'] + [f'ARIMA_Val_{m.upper()}' for m in METRICS]
                   + [f'ARIMA_Train_{m.upper()}' for m in METRICS] + ['ARIMA_Weight', 'ES_Weight']
                   + [f'Ensemble_Val_{m.upper()}' for m in ('mae', 'rmse', 'mape', 'wmape', 'rmsse', 'msse')])
VALUE_COLUMNS = ('Series', 'Date', 'Actual', 'ES_Value', 'ARIMA_Value', 'Ensemble_Value', 'Split')


def _index(root):
    try:
        obj = json.loads((Path(root) / INDEX).read_text(encoding='utf-8'))
    except FileNotFoundError:
        return {}
    if not isinstance(obj, dict) or any(not isinstance(k, str) or not isinstance(v, str) for k, v in obj.items()):
        raise ForecastError('Invalid forecast results index.')
    from forecast_core.storage.warehouse_files import resolve_reference
    return {key: resolve_reference(root, value) if value else value for key, value in obj.items()}


def _write_index(root, obj):
    root = Path(root); root.mkdir(parents=True, exist_ok=True)
    name = None
    try:
        with tempfile.NamedTemporaryFile('w', encoding='utf-8', dir=root, delete=False) as f:
            from forecast_core.storage.warehouse_files import portable_reference
            name = f.name; json.dump({k: portable_reference(root, v) if v else v for k, v in obj.items()}, f, indent=2); f.flush(); os.fsync(f.fileno())
        os.replace(name, root / INDEX)
    finally:
        if name and os.path.exists(name): os.unlink(name)


def latest_forecast(root, model_id=MODEL_ID):
    with _LOCK:
        return _index(root).get(model_id, '')


def _set_active(root, path, model_id=MODEL_ID):
    with _LOCK:
        idx = _index(root); idx[model_id] = str(Path(path).resolve()); _write_index(root, idx)


def toggle_forecast(root, path):
    root = Path(root).resolve(); path = Path(path)
    if path.is_symlink() or path.parent.resolve() != root / 'forecast_results' or path.suffix.lower() != '.xlsx' or not path.is_file():
        raise ForecastError('Select an Excel workbook in Forecast Results.')
    selected = str(path.resolve())
    with _LOCK:
        idx = _index(root)
        matches = [key for key, value in idx.items() if value == selected]
        if matches:
            for key in matches: del idx[key]
            _write_index(root, idx)
            return {'paths': set(idx.values()), 'action': 'untagged', 'run_type': 'forecast', 'key': matches[0], 'warning': ''}
        results = load_forecast(path)
        model_id = next(iter(results.values())).get('model_id', MODEL_ID)
        idx[model_id] = selected; _write_index(root, idx)
        return {'paths': set(idx.values()), 'action': 'tagged', 'run_type': 'forecast', 'key': model_id, 'warning': ''}


def active_forecast_paths(root):
    with _LOCK: return set(_index(root).values())


def _safe(value):
    if isinstance(value, str) and value.startswith(('=', '+', '-', '@')): return "'" + value
    return value


def _date(value):
    if isinstance(value, datetime): return value.replace(tzinfo=None)
    return datetime.fromisoformat(str(value)).replace(tzinfo=None)


def _numbers(values):
    return all(isinstance(v, (float, int)) and not isinstance(v, bool) and math.isfinite(v) for v in values)


def _validate(results):
    if not isinstance(results, dict) or not results: raise ForecastError('No forecast results to save or load.')
    for key, data in results.items():
        if not isinstance(key, str) or not key or not isinstance(data, dict) or data.get('gpo_key') != key:
            raise ForecastError('Invalid medication in forecast results.')
        dates = data.get('dates'); values = data.get('values'); history = data.get('history')
        if not isinstance(dates, list) or not isinstance(values, list) or not dates or len(dates) != len(values) or not _numbers(values):
            raise ForecastError(f'Invalid forecast values for {key}.')
        if not isinstance(history, list) or not history or not _numbers(history): raise ForecastError(f'Invalid history for {key}.')
        history_dates = data.get('history_dates')
        if not isinstance(history_dates, list) or len(history_dates) != len(history): raise ForecastError(f'Invalid history dates for {key}.')
        try:
            historic = [_date(d) for d in history_dates]
            future = [_date(d) for d in dates]
            if historic != sorted(set(historic)) or future != sorted(set(future)) or historic[-1] >= future[0]:
                raise ValueError('Dates must be unique and chronological')
            if _date(data.get('last_month')) != historic[-1]: raise ValueError('Cutoff does not match history')
        except (TypeError, ValueError) as exc: raise ForecastError(f'Invalid dates for {key}.') from exc
        model_id = data.get('model_id', MODEL_ID)
        if model_id not in SUPPORTED_MODELS: raise ForecastError(f'Unsupported forecast model for {key}.')
        metric_family = 'ensemble' if model_id == MODEL_ID else model_id
        metrics = data.get('metrics')
        if not isinstance(metrics, dict) or not isinstance(metrics.get('validation'), dict) or not isinstance(metrics['validation'].get(metric_family), dict):
            raise ForecastError(f'Invalid metrics for {key}.')
        if any(value is not None and (isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value)) for value in metrics['validation'][metric_family].values()):
            raise ForecastError(f'Invalid metrics for {key}.')
        if 'intervals' in data:
            intervals = data['intervals']
            names = ('lower_95', 'lower_80', 'upper_80', 'upper_95')
            if not isinstance(intervals, dict) or any(not isinstance(intervals.get(name), list) or len(intervals[name]) != len(values) or not _numbers(intervals[name]) for name in names):
                raise ForecastError(f'Invalid forecast intervals for {key}.')
            if any(not (0 <= lo95 <= lo80 <= value <= hi80 <= hi95) for lo95, lo80, value, hi80, hi95 in zip(*(intervals[name] for name in names[:2]), values, *(intervals[name] for name in names[2:]))):
                raise ForecastError(f'Invalid forecast interval bounds for {key}.')
        for name in ('es_values', 'arima_values'):
            if name in data and (not isinstance(data[name], list) or len(data[name]) != len(values) or not _numbers(data[name])):
                raise ForecastError(f'Invalid {name} for {key}.')


def save_forecast(root, results, *, timestamp=None, cancel=None):
    _validate(results)
    from forecast_core.storage.warehouse_files import portable_reference
    results = deepcopy(results)
    for result in results.values():
        for record, field in ((result, 'source_artifact'), (result.get('dataset'), 'path')):
            if isinstance(record, dict) and record.get(field):
                record[field] = portable_reference(root, record[field])
    model_ids = {data.get('model_id', MODEL_ID) for data in results.values()}
    if len(model_ids) != 1: raise ForecastError('A workbook must contain exactly one forecast model.')
    model_id = model_ids.pop()
    root = Path(root); folder = root / 'forecast_results'; folder.mkdir(parents=True, exist_ok=True)
    stamp = timestamp or datetime.now().astimezone()
    target = folder / f'{model_id}_results_{stamp:%Y%m%d_%H%M}.xlsx'
    if target.exists(): raise ForecastError(f'Forecast file already exists: {target.name}. Try again in the next minute.')
    book = Workbook(); summary = book.active; summary.title = 'Model_Summary'
    if model_id == MODEL_ID: columns = SUMMARY_COLUMNS
    elif model_id == 'tsb': columns = ['Series', 'Alpha', 'Beta'] + [f'TSB_Val_{m.upper()}' for m in METRICS] + [f'TSB_Train_{m.upper()}' for m in METRICS]
    elif model_id in TREE_MODELS: columns = ['Series', 'Parameters', 'Random_Seed'] + [f'{model_id.upper()}_Val_{m.upper()}' for m in METRICS] + [f'{model_id.upper()}_Train_{m.upper()}' for m in METRICS]
    else: columns = ['Series', 'WB_N_Boot', 'WB_Jitter_Std', 'Random_Seed'] + [f'WB_Val_{m.upper()}' for m in METRICS] + [f'WB_Inner_Val_{m.upper()}' for m in METRICS]
    summary.append(columns)
    values_sheet = book.create_sheet('Values'); values_sheet.append(VALUE_COLUMNS if model_id == MODEL_ID else ['Series', 'Date', 'Actual', 'TSB_Value' if model_id == 'tsb' else 'WB_Value' if model_id == 'willemain_bootstrap' else f'{model_id.upper()}_Value', 'Split'])
    meta = book.create_sheet('_conquer_data'); meta.sheet_state = 'hidden'; meta.append(['Series', 'Part', 'Payload'])
    for key, result in sorted(results.items()):
        if cancel and cancel(): raise Cancelled('Cancelled while preparing the forecast workbook')
        params = result.get('parameters', {}); es = params.get('es', {}); m = result.get('metrics', {})
        dataset = result.get('dataset', {})
        val = m.get('validation', {}); train = m.get('training', {})
        def mvals(group, family, keys=METRICS): return [group.get(family, {}).get(k) for k in keys]
        if model_id == MODEL_ID:
            summary.append([_safe(key), _date(dataset['contract_start']) if dataset.get('contract_start') else None,
                            _date(dataset['contract_end']) if dataset.get('contract_end') else None, len(result['values']),
                            _safe(result.get('category') or dataset.get('category')), _safe(es.get('trend')), _safe(es.get('seasonal')), es.get('damped_trend')]
                           + mvals(val, 'es') + mvals(train, 'es') + [str(params.get('arima_order', ''))]
                           + mvals(val, 'arima') + mvals(train, 'arima') + [params.get('arima_weight'), params.get('es_weight')]
                           + mvals(val, 'ensemble', ('mae', 'rmse', 'mape', 'wmape', 'rmsse', 'msse')))
            for date, actual in zip(result['history_dates'], result['history']):
                values_sheet.append([_safe(key), _date(date), actual, None, None, None, 'History'])
            es_values = result.get('es_values', [None] * len(result['values']))
            arima_values = result.get('arima_values', [None] * len(result['values']))
            for i, (date, prediction) in enumerate(zip(result['dates'], result['values'])):
                values_sheet.append([_safe(key), _date(date), None, es_values[i], arima_values[i], prediction, 'Forecast'])
        else:
            if model_id == 'tsb':
                summary.append([_safe(key), params.get('alpha'), params.get('beta')] + mvals(val, 'tsb') + mvals(train, 'tsb'))
            elif model_id in TREE_MODELS:
                summary.append([_safe(key), json.dumps(params, sort_keys=True), result.get('random_seed')] + mvals(val, model_id) + mvals(train, model_id))
            else:
                summary.append([_safe(key), params.get('n_boot'), params.get('jitter_std'), result.get('random_seed')] + mvals(val, model_id) + mvals(m.get('inner_validation', {}), model_id))
            for date, actual in zip(result['history_dates'], result['history']):
                values_sheet.append([_safe(key), _date(date), actual, None, 'History'])
            for date, prediction in zip(result['dates'], result['values']):
                values_sheet.append([_safe(key), _date(date), None, prediction, 'Forecast'])
        raw = json.dumps(result, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode('utf-8')
        payload = base64.b64encode(raw).decode('ascii')
        identifier = hashlib.sha256(key.encode('utf-8')).hexdigest()
        for part, start in enumerate(range(0, len(payload), 30000)):
            meta.append([identifier, part, payload[start:start + 30000]])
    for sheet in (summary, values_sheet):
        column = sheet.max_column + 1
        sheet.cell(1, column, 'Final_Code')
        for row in range(2, sheet.max_row + 1):
            key = sheet.cell(row, 1).value
            record = results.get(key, {})
            sheet.cell(row, column, _safe((record.get('dataset') or {}).get('final_code') or record.get('final_code')))
    created_utc = datetime.now(timezone.utc).isoformat()  # noqa: UP017
    meta.append([None, -1, json.dumps({'model_id': model_id, 'schema': 2, 'created_utc': created_utc})])
    summary.freeze_panes = 'B2'; values_sheet.freeze_panes = 'C2'
    summary.column_dimensions['A'].width = 42; values_sheet.column_dimensions['A'].width = 42
    values_sheet.column_dimensions['B'].width = 18
    for row in values_sheet.iter_rows(min_row=2, min_col=2, max_col=2):
        row[0].number_format = 'yyyy-mm-dd'
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(suffix='.xlsx', dir=folder, delete=False) as f: tmp = f.name
        book.save(tmp); book.close()
        if cancel and cancel(): raise Cancelled('Cancelled before saving the forecast workbook')
        os.link(tmp, target)  # atomic exclusive creation: never replace a previous run
        try:
            _set_active(root, target, model_id)
        except (OSError, ValueError, TypeError) as exc:
            raise ForecastError(f'Workbook saved to {target}, but could not set it active: {exc}') from exc
    except FileExistsError as exc:
        raise ForecastError(f'Forecast file already exists: {target.name}. Try again in the next minute.') from exc
    finally:
        book.close()
        if tmp and os.path.exists(tmp): os.unlink(tmp)
    return str(target)


def load_forecast(path):
    try:
        book = load_workbook(path, read_only=True, data_only=True)
        try:
            if '_conquer_data' in book:
                chunks = {}; run = None
                for key, part, payload in book['_conquer_data'].iter_rows(min_row=2, values_only=True):
                    if (key is None and part == -1) or key == '__run__': run = json.loads(payload); continue
                    if not isinstance(key, str) or not isinstance(part, int) or not isinstance(payload, str): raise ForecastError('Invalid forecast metadata.')
                    chunks.setdefault(key, []).append((part, payload))
                if not isinstance(run, dict) or run.get('model_id') not in SUPPORTED_MODELS or run.get('schema') not in (1, 2): raise ForecastError('Unsupported forecast workbook.')
                results = {}
                for rows in chunks.values():
                    rows.sort()
                    if [part for part, _ in rows] != list(range(len(rows))): raise ForecastError('Invalid forecast metadata parts.')
                    payload = ''.join(v for _, v in rows)
                    raw = base64.b64decode(payload, validate=True).decode('utf-8') if run['schema'] == 2 else payload
                    data = json.loads(raw)
                    if data['gpo_key'] in results: raise ForecastError('Duplicate medication in forecast metadata.')
                    if data.get('model_id', MODEL_ID) != run['model_id']: raise ForecastError('Forecast model does not match workbook metadata.')
                    results[data['gpo_key']] = data
            else:
                results = _load_notebook(book)
            _validate(results)
            return results
        finally: book.close()
    except ForecastError: raise
    except Exception as exc: raise ForecastError(f'Cannot load forecast workbook: {exc}') from exc


def _load_notebook(book):
    if 'Values' not in book or 'Model_Summary' not in book: raise ForecastError('Expected Model_Summary and Values sheets.')
    summary_rows = book['Model_Summary'].iter_rows(values_only=True); headers = next(summary_rows)
    summaries = {str(row[0]): dict(zip(headers, row)) for row in summary_rows if row[0] is not None}
    rows = book['Values'].iter_rows(values_only=True); columns = next(rows)
    if not {'Series', 'Date', 'Actual', 'Ensemble_Value', 'Split'}.issubset(columns): raise ForecastError('Invalid Values sheet.')
    grouped = {}
    for row in rows:
        item = dict(zip(columns, row)); key = item.get('Series'); date = item.get('Date')
        if not key or not date: continue
        out = grouped.setdefault(str(key), {'history': [], 'history_dates': [], 'dates': [], 'values': []})
        split = str(item.get('Split', '')).casefold(); date = _date(date).date().isoformat()
        if split == 'forecast' and item.get('Ensemble_Value') is not None:
            out['dates'].append(date); out['values'].append(float(item['Ensemble_Value']))
        elif split != 'forecast' and item.get('Actual') is not None:
            out['history_dates'].append(date); out['history'].append(float(item['Actual']))
    result = {}
    for key, data in grouped.items():
        if not data['dates'] or not data['history_dates']: continue
        row = summaries.get(key, {})
        metrics = {m: row.get('Ensemble_Val_' + m.upper()) for m in METRICS}
        data.update(gpo_key=key, model_id=MODEL_ID, last_month=data['history_dates'][-1], metrics={'validation': {'ensemble': metrics}}, category=row.get('SBA_Category'))
        result[key] = data
    return result
