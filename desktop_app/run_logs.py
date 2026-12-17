"""Versioned, atomic reports for local model runs.

Same-minute collisions use _2, _3, ...; existing files are never replaced.
"""
import json
import os
import sys
import tempfile
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QStandardPaths

VERSION = 1
MODEL_NAMES = {'willemain_bootstrap': 'willeamaine'}
MODELS = {'weighted_arima_es', 'tsb', 'willemain_bootstrap', 'random_forest', 'xgboost', 'lightgbm'}


def logs_directory():
    if '__compiled__' in globals() or getattr(sys.modules.get('__main__'), '__compiled__', None) is not None:
        location = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppLocalDataLocation)
        if not location:
            raise OSError('The operating system did not provide an application data directory.')
        return Path(location) / 'logs'
    return Path(__file__).resolve().parent / 'logs'


def make_report(operation, started, models, medications, result, finished=None, error=None, horizon=None, warehouse_root=None):
    finished = finished or datetime.now().astimezone()
    def reference(value):
        if not value or warehouse_root is None: return str(value) if value else ''
        from forecast_core.storage.warehouse_files import portable_reference
        try: return portable_reference(warehouse_root, value)
        except ValueError: return '[file outside warehouse]'
    outcomes = []
    for status, field in (('succeeded', 'successes'), ('failed', 'errors')):
        for pair, value in result.get(field, {}).items():
            model, medication = pair if isinstance(pair, tuple) else (models[0], pair)
            outcomes.append({'status': status, 'model': model, 'medication': medication,
                             'detail': str(value) if status == 'failed' else '',
                             'artifact': reference(value) if status == 'succeeded' else ''})
    for pair in result.get('unprocessed', []):
        model, medication = pair if isinstance(pair, tuple) else (models[0], pair)
        outcomes.append({'status': 'unprocessed', 'model': model, 'medication': medication, 'detail': '', 'artifact': ''})
    for row in outcomes:
        row['final_code'] = result.get('codes', {}).get((row['model'], row['medication']), result.get('codes', {}).get(row['medication'], ''))
    counts = {status: sum(row['status'] == status for row in outcomes) for status in ('succeeded', 'failed', 'unprocessed')}
    status = 'cancelled' if result.get('cancelled') else (('partial' if counts['succeeded'] else 'failed') if error or counts['failed'] else 'completed') if operation == 'forecasting' else 'failed' if error or counts['failed'] else 'completed'
    report = {'version': VERSION, 'operation': operation, 'started_at': started.isoformat(),
            'finished_at': finished.isoformat(), 'status': status, 'models': list(models),
            'medications': list(medications), 'counts': counts, 'outcomes': outcomes,
            'error': error or ''}
    if operation == 'forecasting':
        report['horizon'] = horizon
        report['saved_paths'] = {key: reference(value) for key, value in result.get('saved_paths', {}).items()}
    return report


def save_report(report, directory=None):
    directory = Path(directory) if directory is not None else logs_directory()
    directory.mkdir(parents=True, exist_ok=True)
    stamp = datetime.fromisoformat(report['started_at']).strftime('%Y%m%d_%H_%M')
    if report.get('operation') == 'data_preparation':
        base = f'data_prep_part1_{stamp}'
    else:
        models = report['models']
        scope = 'run_all' if len(models) != 1 else MODEL_NAMES.get(models[0], models[0])
        if scope != 'run_all' and models[0] not in MODELS:
            raise ValueError('Unsupported model identifier')
        base = f"{scope}_{report['operation']}_logs_{stamp}"
    temp = None
    try:
        with tempfile.NamedTemporaryFile('w', encoding='utf-8', dir=directory, delete=False) as stream:
            temp = Path(stream.name)
            json.dump(report, stream, ensure_ascii=False, indent=2)
            stream.flush(); os.fsync(stream.fileno())
        number = 1
        while True:
            suffix = '' if number == 1 else f'_{number}'
            path = directory / f'{base}{suffix}.json'
            try:
                os.link(temp, path)
                return path
            except FileExistsError:
                number += 1
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def load_report(path):
    try:
        with Path(path).open(encoding='utf-8') as stream:
            report = json.load(stream)
        if not isinstance(report, dict) or report.get('version') != VERSION:
            raise ValueError('Unsupported report version')
        if report.get('operation') == 'data_preparation':
            return report
        if report.get('operation') not in ('tuning', 'fitting', 'forecasting') or not isinstance(report.get('outcomes'), list):
            raise ValueError('Invalid report structure')
        if not all(isinstance(row, dict) and row.get('status') in ('succeeded', 'failed', 'unprocessed') and isinstance(row.get('model'), str) and isinstance(row.get('medication'), str) and isinstance(row.get('detail'), str) and isinstance(row.get('artifact'), str) for row in report['outcomes']):
            raise ValueError('Invalid result rows')
        if (not isinstance(report.get('counts'), dict) or not isinstance(report.get('models'), list)
                or not all(isinstance(model, str) for model in report['models'])
                or not isinstance(report.get('medications'), list)
                or not all(isinstance(key, str) for key in report['medications'])
                or not isinstance(report.get('started_at'), str)
                or not isinstance(report.get('finished_at'), str)
                or not isinstance(report.get('error'), str)
                or report.get('status') not in ('completed', 'partial', 'failed', 'cancelled')):
            raise ValueError('Invalid report metadata')
        datetime.fromisoformat(report['started_at']); datetime.fromisoformat(report['finished_at'])
        expected = {s: sum(row['status'] == s for row in report['outcomes']) for s in ('succeeded', 'failed', 'unprocessed')}
        if report['counts'] != expected:
            raise ValueError('Report counts do not match its results')
        return report
    except (OSError, UnicodeError, ValueError, TypeError) as exc:
        raise ValueError(f'Cannot read log {path}: {exc}') from exc
