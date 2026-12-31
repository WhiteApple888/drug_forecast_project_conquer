"""Portable, integrity-checked transfers of warehouse files.

The package contains only managed warehouse files and selection metadata. It is
not a backup of application settings or other files in the application root.
"""
import base64
import hashlib
import json
import os
import shutil
import stat
import tempfile
import zipfile
from pathlib import Path, PurePosixPath, PureWindowsPath

from .warehouse_files import COLLECTIONS, resolve_reference

VERSION = 2
METADATA = ('.warehouse_tags.json', '.forecast_latest.json', '.forecast_results_latest.json')
REFERENCE_FILES = ('existing_contract/MRP.xlsx',
                   'existing_contract/Purchase & Award reference.xlsx',
                   'misc/sg_school_holiday.csv')
CHUNK = 1024 * 1024


class TransferError(ValueError):
    pass


class TransferCancelled(TransferError):
    pass


def _check(cancel):
    if cancel and cancel():
        raise TransferCancelled('Transfer cancelled.')


def _metadata_hash(metadata):
    data = json.dumps(metadata, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    return hashlib.sha256(data).hexdigest()


def _relative(value):
    if not isinstance(value, str) or not value or '\\' in value or '\x00' in value:
        raise TransferError(f'Unsafe package path: {value!r}')
    p = PurePosixPath(value)
    if (p.is_absolute() or PureWindowsPath(value).is_absolute() or str(p) != value
            or any(part in ('', '.', '..') or ':' in part for part in p.parts)
            or len(p.parts) < 2 or (p.parts[0] not in COLLECTIONS and value != REFERENCE_FILES[2])
            or any(part.startswith('.') for part in p.parts)):
        raise TransferError(f'Unsafe package path: {value!r}')
    for part in p.parts:
        stem = part.split('.')[0].upper()
        if (part.endswith((' ', '.')) or any(ord(c) < 32 or c in '<>"|?*' for c in part)
                or stem in {'CON', 'PRN', 'AUX', 'NUL'}
                or stem in {f'{prefix}{i}' for prefix in ('COM', 'LPT') for i in range(1, 10)}):
            raise TransferError(f'Path is not portable between computers: {value!r}')
    # The browser only displays files at these depths.
    if p.parts[0] != 'model_parameters' and len(p.parts) != 2:
        raise TransferError(f'File is outside the displayed warehouse folders: {value}')
    if p.parts[0] == 'model_parameters':
        models = {'weighted_arima_es', 'willemain_bootstrap', 'tsb', 'random_forest', 'xgboost', 'lightgbm'}
        if len(p.parts) > 4 or (len(p.parts) >= 3 and p.parts[1] not in models) or (len(p.parts) == 4 and p.parts[2] not in ('tuning', 'fitting')):
            raise TransferError(f'File is outside the displayed warehouse folders: {value}')
    return value


def _local(root, relative, must_exist=False):
    relative = _relative(relative)
    path = Path(root)
    for part in PurePosixPath(relative).parts:
        path = path / part
        if path.is_symlink():
            raise TransferError(f'Symbolic links are not supported: {relative}')
    if must_exist and not path.is_file():
        raise TransferError(f'Missing warehouse file: {relative}')
    if path.exists() and not path.is_file():
        raise TransferError(f'Expected a file: {relative}')
    return path


def list_files(root, cancel=None):
    result = []
    for collection in COLLECTIONS:
        folder = Path(root) / collection
        if folder.is_symlink():
            continue
        if not folder.is_dir():
            continue
        for base, dirs, files in os.walk(folder, followlinks=False):
            _check(cancel)
            dirs[:] = [d for d in dirs if not (Path(base) / d).is_symlink() and not d.startswith('.')]
            for name in files:
                path = Path(base) / name
                if name.startswith('.') or path.is_symlink():
                    continue
                rel = path.relative_to(root).as_posix()
                try:
                    _relative(rel)
                except TransferError:
                    continue
                if path.is_file():
                    result.append(rel)
    _check(cancel)
    try:
        calendar = _local(root, REFERENCE_FILES[2], must_exist=True)
    except (OSError, TransferError):
        pass
    else:
        if calendar.is_file(): result.append(REFERENCE_FILES[2])
    return sorted(result, key=str.casefold)


def _reference(root, value):
    if not value or not isinstance(value, str):
        return None
    try:
        path = Path(resolve_reference(root, value))
        return _relative(path.relative_to(Path(root).resolve()).as_posix())
    except (ValueError, TransferError):
        raise TransferError(f'Reference outside the displayed warehouse: {value}')


def _model_refs(root, obj):
    result = []
    if not isinstance(obj, dict):
        return result
    dataset = obj.get('dataset')
    if isinstance(dataset, dict) and dataset.get('path'):
        result.append(_reference(root, dataset['path']))
    refs = obj.get('references')
    if isinstance(refs, dict):
        result.extend(_reference(root, x) for x in refs.values() if x)
    return result


def _forecast_refs(root, path):
    # Forecast metadata is optional for ordinary Excel files. Inspect only the
    # application's hidden sheet and leave the original workbook untouched.
    from openpyxl import load_workbook
    book = load_workbook(path, read_only=True, data_only=True)
    try:
        if '_conquer_data' not in book:
            return []
        groups = {}; schema = None
        for key, part, payload in book['_conquer_data'].iter_rows(min_row=2, values_only=True):
            if (key is None and part == -1) or key == '__run__':
                schema = json.loads(payload).get('schema'); continue
            if not isinstance(key, str) or not isinstance(part, int) or not isinstance(payload, str):
                raise TransferError(f'Invalid forecast metadata: {path.name}')
            groups.setdefault(key, []).append((part, payload))
        if schema not in (1, 2):
            raise TransferError(f'Unsupported forecast metadata: {path.name}')
        result = []
        for rows in groups.values():
            rows.sort()
            if [n for n, _ in rows] != list(range(len(rows))):
                raise TransferError(f'Invalid forecast metadata parts: {path.name}')
            raw = ''.join(value for _, value in rows)
            if schema == 2: raw = base64.b64decode(raw, validate=True).decode('utf-8')
            data = json.loads(raw)
            dataset = data.get('dataset') or {}
            for ref in (data.get('source_artifact'), dataset.get('path')):
                if ref: result.append(_reference(root, ref))
        return result
    finally:
        book.close()


def _read_metadata(root):
    out = {}
    for name in METADATA:
        path = Path(root) / name
        if path.is_symlink(): raise TransferError(f'Metadata is a symbolic link: {name}')
        try:
            out[name] = json.loads(path.read_text(encoding='utf-8'))
        except FileNotFoundError:
            out[name] = [] if name == METADATA[0] else {}
        except (OSError, ValueError) as exc:
            raise TransferError(f'Cannot read {name}: {exc}') from exc
    if not isinstance(out[METADATA[0]], list) or not all(isinstance(x, str) for x in out[METADATA[0]]):
        raise TransferError('Invalid warehouse tags.')
    if not isinstance(out[METADATA[1]], dict) or not isinstance(out[METADATA[2]], dict):
        raise TransferError('Invalid warehouse selection indexes.')
    return out


def plan_export(root, selected, cancel=None, progress=None):
    root = Path(root).resolve()
    pending = list(dict.fromkeys(_relative(x) for x in selected))
    if not pending: raise TransferError('Select at least one warehouse file.')
    chosen = set(pending); dependencies = set(); missing = set()
    reference_files = []; missing_references = []
    for reference in REFERENCE_FILES:
        _check(cancel)
        try:
            _local(root, reference, must_exist=True)
        except (OSError, TransferError):
            missing_references.append(reference)
            continue
        reference_files.append(reference)
        if reference not in chosen:
            chosen.add(reference); pending.append(reference)
    while pending:
        _check(cancel)
        relative = pending.pop(); path = _local(root, relative, must_exist=True)
        if progress: progress(f'Checking {relative}')
        try:
            refs = []
            if relative.startswith('model_parameters/') and path.suffix.lower() == '.json':
                refs = _model_refs(root, json.loads(path.read_text(encoding='utf-8')))
            elif relative.startswith('forecast_results/') and path.suffix.lower() == '.xlsx':
                refs = _forecast_refs(root, path)
        except TransferError: raise
        except Exception as exc: raise TransferError(f'Cannot inspect {relative}: {exc}') from exc
        for ref in refs:
            if ref in chosen: continue
            try: _local(root, ref, must_exist=True)
            except TransferError:
                missing.add(ref); continue
            chosen.add(ref); dependencies.add(ref); pending.append(ref)
    if missing: raise TransferError('Missing or inaccessible dependencies:\n' + '\n'.join(sorted(missing)))
    metadata = _read_metadata(root)
    tags = [x.replace('\\', '/') for x in metadata[METADATA[0]] if x.replace('\\', '/') in chosen]
    models = {}
    for key, entries in metadata[METADATA[1]].items():
        if not isinstance(entries, dict): raise TransferError('Invalid model selection index.')
        for model, runs in entries.items():
            if not isinstance(runs, dict): raise TransferError('Invalid model selection index.')
            for kind in ('tuning', 'fitting'):
                ref = runs.get(kind)
                if ref and _reference(root, ref) in chosen:
                    models.setdefault(key, {}).setdefault(model, {})[kind] = _reference(root, ref)
    forecasts = {}
    for model, ref in metadata[METADATA[2]].items():
        if ref and _reference(root, ref) in chosen: forecasts[model] = _reference(root, ref)
    return {'files': sorted(chosen), 'dependencies': sorted(dependencies),
            'reference_files': reference_files, 'missing_references': missing_references,
            'metadata': {METADATA[0]: tags, METADATA[1]: models, METADATA[2]: forecasts}}


def export_package(root, destination, plan, cancel=None, progress=None):
    root = Path(root).resolve(); destination = Path(destination)
    # Never allow an export to replace source data or a warehouse index.
    if destination.resolve().is_relative_to(root):
        raise TransferError('Choose a destination outside the warehouse folder.')
    current_plan = plan_export(root, plan['files'], cancel, progress)
    if (current_plan['files'] != plan['files'] or current_plan['metadata'] != plan['metadata']
            or current_plan['missing_references'] != plan['missing_references']):
        raise TransferError('The warehouse or its dependencies changed. Review the export again.')
    temp = None
    try:
        fd, temp = tempfile.mkstemp(prefix='.warehouse-export-', suffix='.tmp', dir=destination.parent)
        os.close(fd)
        entries = []
        with zipfile.ZipFile(temp, 'w', compression=zipfile.ZIP_DEFLATED, allowZip64=True) as archive:
            for rel in plan['files']:
                _check(cancel); path = _local(root, rel, must_exist=True)
                if progress: progress(f'Exporting {rel}')
                digest = hashlib.sha256(); size = 0
                with path.open('rb') as src, archive.open('files/' + rel, 'w', force_zip64=True) as dst:
                    before = os.fstat(src.fileno())
                    while chunk := src.read(CHUNK):
                        _check(cancel); digest.update(chunk); size += len(chunk); dst.write(chunk)
                    after = os.fstat(src.fileno())
                    if (before.st_size, before.st_mtime_ns, before.st_ino) != (after.st_size, after.st_mtime_ns, after.st_ino):
                        raise TransferError(f'File changed while exporting: {rel}')
                entries.append({'path': rel, 'size': size, 'sha256': digest.hexdigest()})
            manifest = {'format': 'purchaser-notes-warehouse', 'version': VERSION,
                        'files': entries, 'metadata': plan['metadata'],
                        'metadata_sha256': _metadata_hash(plan['metadata'])}
            archive.writestr('manifest.json', json.dumps(manifest, ensure_ascii=False, indent=2))
        # Recheck the bytes actually packaged, including dependency closure.
        inspect_package(root, temp, cancel, progress)
        _check(cancel)
        os.replace(temp, destination); temp = None
    finally:
        if temp and os.path.exists(temp): os.unlink(temp)


def _manifest(archive):
    infos = archive.infolist(); names = [i.filename for i in infos]
    if len(names) != len(set(names)) or names.count('manifest.json') != 1:
        raise TransferError('Package contains duplicate or missing inventory entries.')
    info = archive.getinfo('manifest.json')
    if info.file_size > 8 * 1024 * 1024: raise TransferError('Package inventory is too large.')
    for info in infos:
        mode = info.external_attr >> 16
        if stat.S_ISLNK(mode) or info.is_dir(): raise TransferError(f'Unsupported package entry: {info.filename}')
    try: obj = json.loads(archive.read('manifest.json'))
    except (ValueError, UnicodeError, KeyError, RuntimeError, zipfile.BadZipFile) as exc:
        raise TransferError(f'Cannot read package inventory: {exc}') from exc
    if not isinstance(obj, dict) or obj.get('format') != 'purchaser-notes-warehouse': raise TransferError('Not a warehouse package.')
    if obj.get('version') not in (1, VERSION): raise TransferError(f"Unsupported package version: {obj.get('version')}")
    entries = obj.get('files'); meta = obj.get('metadata')
    if not isinstance(entries, list) or not entries or not isinstance(meta, dict) or set(meta) != set(METADATA): raise TransferError('Invalid package inventory.')
    paths = []
    for e in entries:
        if not isinstance(e, dict): raise TransferError('Invalid file inventory entry.')
        rel = _relative(e.get('path')); paths.append(rel)
        if obj['version'] == 1 and rel == REFERENCE_FILES[2]:
            raise TransferError('Version 1 packages cannot contain the holiday calendar.')
        if not isinstance(e.get('size'), int) or isinstance(e['size'], bool) or e['size'] < 0 or not isinstance(e.get('sha256'), str) or len(e['sha256']) != 64 or any(c not in '0123456789abcdef' for c in e['sha256']):
            raise TransferError(f'Invalid inventory for {rel}.')
    if len({p.casefold() for p in paths}) != len(paths) or set(names) != {'manifest.json'} | {'files/' + p for p in paths}:
        raise TransferError('Package contains missing, duplicate, or unexpected files.')
    if obj.get('metadata_sha256') != _metadata_hash(meta):
        raise TransferError('Selection metadata failed its integrity check.')
    return obj


def _merge_metadata(root, incoming, paths):
    current = _read_metadata(root)
    tags, models, forecasts = (incoming.get(name) for name in METADATA)
    if not isinstance(tags, list) or not all(isinstance(x, str) and x in paths for x in tags) or not isinstance(models, dict) or not isinstance(forecasts, dict):
        raise TransferError('Invalid selection metadata in package.')
    current[METADATA[0]] = sorted(set(current[METADATA[0]]) | set(tags))
    conflicts = []
    for key, entries in models.items():
        if not isinstance(key, str) or not isinstance(entries, dict): raise TransferError('Invalid model selection metadata.')
        for model, runs in entries.items():
            if not isinstance(model, str) or not isinstance(runs, dict) or not set(runs) <= {'tuning', 'fitting'}: raise TransferError('Invalid model selection metadata.')
            for kind, ref in runs.items():
                if not isinstance(ref, str) or ref not in paths: raise TransferError('Selection refers to a missing package file.')
                target = current[METADATA[1]].setdefault(key, {}).setdefault(model, {})
                old = target.get(kind)
                if old and _reference(root, old) != ref: conflicts.append(f'Active {kind} for {key} / {model}: {old} → {ref}')
                target[kind] = ref
    for model, ref in forecasts.items():
        if not isinstance(model, str) or not isinstance(ref, str) or ref not in paths: raise TransferError('Invalid forecast selection metadata.')
        old = current[METADATA[2]].get(model)
        if old and _reference(root, old) != ref: conflicts.append(f'Active forecast for {model}: {old} → {ref}')
        current[METADATA[2]][model] = ref
    return current, conflicts


def inspect_package(root, package, cancel=None, progress=None, stage=None):
    root = Path(root).resolve()
    if stage is None:
        with tempfile.TemporaryDirectory(prefix='warehouse-preview-') as temporary:
            return inspect_package(root, package, cancel, progress, temporary)
    try:
        with zipfile.ZipFile(package, 'r') as archive:
            manifest = _manifest(archive); paths = {e['path'] for e in manifest['files']}
            required = sum(e['size'] for e in manifest['files'])
            if required > shutil.disk_usage(stage).free:
                raise TransferError('Not enough free space to validate and stage this package.')
            merged, selection_conflicts = _merge_metadata(root, manifest['metadata'], paths)
            conflicts = []
            for e in manifest['files']:
                _check(cancel); rel = e['path']; target = _local(root, rel)
                if target.exists(): conflicts.append(rel)
                if progress: progress(f'Validating {rel}')
                info = archive.getinfo('files/' + rel)
                if info.file_size != e['size']: raise TransferError(f'Incorrect size: {rel}')
                digest = hashlib.sha256(); count = 0
                out = None
                try:
                    if stage:
                        dest = Path(stage) / rel; dest.parent.mkdir(parents=True, exist_ok=True); out = dest.open('xb')
                    with archive.open(info) as src:
                        while chunk := src.read(CHUNK):
                            _check(cancel); count += len(chunk); digest.update(chunk)
                            if out: out.write(chunk)
                finally:
                    if out: out.close()
                if count != e['size'] or digest.hexdigest() != e['sha256']: raise TransferError(f'Integrity check failed: {rel}')
            # Independently inspect references in the verified staged content.
            plan_export(stage, sorted(paths), cancel, progress)
            snapshots = {}
            for rel in sorted(paths) + list(METADATA):
                target = _local(root, rel) if rel not in METADATA else root / rel
                if target.is_symlink(): raise TransferError(f'Symbolic link is not supported: {rel}')
                if target.exists():
                    st = target.stat(); snapshots[rel] = [st.st_size, st.st_mtime_ns, st.st_ino]
            token = hashlib.sha256(json.dumps({'manifest': manifest, 'snapshots': snapshots}, sort_keys=True).encode()).hexdigest()
            return {'files': sorted(paths), 'conflicts': conflicts, 'selection_conflicts': selection_conflicts,
                    'missing_references': [ref for ref in REFERENCE_FILES if ref not in paths],
                    'metadata': merged, 'token': token, 'snapshots': snapshots}
    except (OSError, zipfile.BadZipFile, RuntimeError, EOFError) as exc:
        raise TransferError(f'Cannot validate package: {exc}') from exc


def import_package(root, package, approved_conflicts, cancel=None, progress=None, preview_token=None):
    root = Path(root).resolve(); root.mkdir(parents=True, exist_ok=True)
    # Staging and backups are on the same volume as the warehouse for atomic moves.
    temp = Path(tempfile.mkdtemp(prefix='.warehouse-import-', dir=root))
    preserve = False
    try:
        stage = temp / 'stage'; stage.mkdir(); backup = temp / 'backup'; backup.mkdir()
        result = inspect_package(root, package, cancel, progress, stage)
        if preview_token is not None and preview_token != result['token']:
            raise TransferError('The package or warehouse changed since preview. Review it again.')
        now = set(result['conflicts']) | set(result['selection_conflicts'])
        if now != set(approved_conflicts): raise TransferError('Conflicts changed since preview. Review the package again.')
        for name, obj in result['metadata'].items():
            (stage / name).write_text(json.dumps(obj, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
        _check(cancel)
        installed = []; saved = []
        try:
            # Cancellation ends before commit so rollback is not interrupted.
            for rel in result['files'] + list(METADATA):
                if progress: progress(f'Installing {rel}')
                target = _local(root, rel) if rel not in METADATA else root / rel
                if target.is_symlink(): raise TransferError(f'Symbolic link appeared during import: {rel}')
                target.parent.mkdir(parents=True, exist_ok=True)
                expected = result['snapshots'].get(rel)
                if target.exists():
                    st = target.stat(); actual = [st.st_size, st.st_mtime_ns, st.st_ino]
                else: actual = None
                if actual != expected: raise TransferError(f'File changed during import: {rel}')
                if target.exists():
                    if rel not in METADATA and rel not in result['conflicts']: raise TransferError(f'New conflict appeared: {rel}')
                    dest = backup / rel; dest.parent.mkdir(parents=True, exist_ok=True)
                    os.replace(target, dest); saved.append((dest, target))
                    os.replace(stage / rel, target)
                else:
                    # Exclusive creation protects files that appear after the check.
                    os.link(stage / rel, target)
                installed.append(target)
        except Exception as exc:
            errors = []
            for target in reversed(installed):
                try: target.unlink(missing_ok=True)
                except OSError as error: errors.append(f'{target}: {error}')
            for source, target in reversed(saved):
                try: os.replace(source, target)
                except OSError as error: errors.append(f'{target}: {error}')
            if errors:
                preserve = True
                raise TransferError(f'Import failed: {exc}. Rollback incomplete; recovery files remain in {temp}. ' + '; '.join(errors)) from exc
            raise TransferError(f'Import failed; existing files restored: {exc}') from exc
        return result
    finally:
        if not preserve: shutil.rmtree(temp, ignore_errors=True)
