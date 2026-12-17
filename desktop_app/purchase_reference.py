"""Read medication codes and purchase reference records without guessing identities."""
from pathlib import Path
from zipfile import BadZipFile

import pandas as pd
from openpyxl import load_workbook


def medication_codes(path):
    path = Path(path)
    frame = pd.read_csv(path, dtype=str) if path.suffix.lower() == '.csv' else pd.read_excel(path, dtype=str)
    names = {str(c).strip().casefold(): c for c in frame.columns}
    if 'gpo_key' not in names or 'final_code' not in names:
        return {}
    result = {}
    for key, group in frame.groupby(names['gpo_key'], dropna=True, sort=False):
        values = {str(v).strip() for v in group[names['final_code']].dropna() if str(v).strip()}
        if len(values) == 1:
            result[str(key)] = values.pop()
    return result


def load_references(root):
    path = Path(root) / 'existing_contract' / 'Purchase & Award reference.xlsx'
    try:
        book = load_workbook(path, read_only=True, data_only=True)
        try:
            rows = book.active.iter_rows(values_only=True)
            headers = {str(v).strip().casefold(): i for i, v in enumerate(next(rows)) if v is not None}
            code_col = headers['item_code']
            mpp_col = headers['mpp & msp']
            notes_col = headers["buyer's note"]
            records = {}
            for row in rows:
                def value(index):
                    return str(row[index]).strip() if index < len(row) and row[index] is not None else ''
                code = value(code_col)
                if code:
                    records.setdefault(code.casefold(), []).append({'code': code, 'mpp_msp': value(mpp_col), 'notes': value(notes_col)})
            return records
        finally:
            book.close()
    except (OSError, ValueError, KeyError, StopIteration, BadZipFile):
        return {}


def matching_references(code, references):
    matches = []
    for part in str(code or '').split(';'):
        matches.extend(references.get(part.strip().casefold(), []))
    return matches
