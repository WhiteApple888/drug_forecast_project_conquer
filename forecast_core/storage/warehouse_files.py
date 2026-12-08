"""Warehouse file actions and portable reference handling."""
import json
import os
import tempfile
from pathlib import Path

COLLECTIONS = ('model_parameters', 'consumption_data', 'existing_contract', 'forecast_results')


def resolve_reference(root, value):
    """Rebase a stored warehouse path, including absolute paths from another device."""
    root = Path(root).resolve()
    text = str(value).replace('\\', '/')
    parts = text.split('/')
    for collection in COLLECTIONS:
        if collection in parts:
            pos = len(parts) - 1 - parts[::-1].index(collection)
            tail = parts[pos:]
            if all(p not in ('', '.', '..') for p in tail):
                return str(root.joinpath(*tail))
    path = Path(value)
    return str(path if path.is_absolute() else root / path)


def portable_reference(root, value):
    """Encode a local warehouse path; reject paths outside the warehouse."""
    root = Path(root).resolve()
    text = str(value).replace('\\', '/')
    # Windows absolute paths must not be mistaken for relative paths on Unix.
    from pathlib import PureWindowsPath
    if PureWindowsPath(text).is_absolute() and not Path(text).is_absolute():
        raise ValueError(f'Path is outside the warehouse: {value}')
    path = Path(text).expanduser()
    path = (path if path.is_absolute() else root / path).resolve()
    try: return path.relative_to(root).as_posix()
    except ValueError as exc: raise ValueError(f'Path is outside the warehouse: {value}') from exc


def _atomic(path, data):
    name = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
            name = stream.name
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
    finally:
        if name and os.path.exists(name): os.unlink(name)


def change_file(root, path, target=None):
    """Rename/delete a file, updating managed references; roll back on failure."""
    root, path = Path(root).resolve(), Path(path)
    if path.is_symlink() or not path.is_file() or not path.parent.resolve().is_relative_to(root):
        raise ValueError('Select a regular file inside the warehouse.')
    path = path.resolve()
    target = Path(target) if target is not None else None
    if target is not None and (target.parent != path.parent or target.exists() or target.is_symlink()):
        raise FileExistsError('A file with that name already exists.')
    metadata = [root / '.warehouse_tags.json', root / '.forecast_latest.json', root / '.forecast_results_latest.json']
    model_dir = root / 'model_parameters'
    if model_dir.is_dir(): metadata.extend(model_dir.rglob('*.json'))
    changes = {}
    old = str(path)
    new = portable_reference(root, target) if target else ''
    def replace(value):
        if isinstance(value, str) and value and resolve_reference(root, value) == old:
            return new
        if isinstance(value, list): return [replace(v) for v in value if not (isinstance(v, str) and resolve_reference(root, v) == old and target is None)]
        if isinstance(value, dict): return {k: replace(v) for k, v in value.items()}
        return value
    for meta in metadata:
        if meta == path or not meta.is_file() or meta.is_symlink(): continue
        raw = meta.read_bytes()
        try: obj = json.loads(raw)
        except (ValueError, UnicodeError):
            if meta.parent == root or path.name.encode('utf-8') in raw:
                raise ValueError(f'Cannot update references in invalid JSON: {meta}')
            continue
        updated = replace(obj)
        if updated != obj: changes[meta] = (raw, (json.dumps(updated, indent=2, ensure_ascii=False) + '\n').encode('utf-8'))
    # Move aside before writing metadata, so failures can restore the file.
    if target is None:
        fd, temporary = tempfile.mkstemp(prefix='.warehouse-delete-', dir=path.parent)
        os.close(fd); os.unlink(temporary)
        destination = Path(temporary)
    else: destination = target
    if target is None:
        os.rename(path, destination)
    else:
        # Link creation fails if another file appeared after validation.
        os.link(path, destination)
        try: path.unlink()
        except Exception:
            destination.unlink()
            raise
    written = []
    try:
        for meta, (_, data) in changes.items():
            _atomic(meta, data); written.append(meta)
        if target is None: destination.unlink()
    except Exception as exc:
        errors = []
        for meta in reversed(written):
            try: _atomic(meta, changes[meta][0])
            except OSError as error: errors.append(f'{meta}: {error}')
        try: os.rename(destination, path)
        except OSError as error: errors.append(f'{destination}: {error}')
        if errors: raise OSError(f'{exc}; rollback incomplete: {"; ".join(errors)}') from exc
        raise
