"""Consumption and contract options derived from a preparation workbook."""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

FREQUENCIES = ('daily', 'weekly', 'monthly')
REQUIRED = ('gpo_validated', 'drug_master', *(f'{f}_consumption' for f in FREQUENCIES))


def inspect_workbook(path):
    path = Path(path)
    with pd.ExcelFile(path) as book:
        missing = set(REQUIRED) - set(book.sheet_names)
        if missing:
            raise ValueError('Missing preparation sheets: ' + ', '.join(sorted(missing)))
        gpo = pd.read_excel(book, 'gpo_validated')
        if not {'Validation_Status', 'Final_Code', 'S/N', 'Description'}.issubset(gpo):
            raise ValueError('The gpo_validated sheet is missing required validation or identity columns.')
        statuses = gpo['Validation_Status'].fillna('').astype(str).str.strip()
        known = {'VALIDATED', 'UPDATE_MASTER_NEEDED', 'UPDATE_GPO_FORM_NEEDED'}
        if not set(statuses).issubset(known):
            raise ValueError('Unknown or missing validation status. Revalidate the source data.')
        return {'total': len(gpo), 'validated': int(statuses.eq('VALIDATED').sum()),
                'unresolved': int(statuses.ne('VALIDATED').sum()),
                'has_provenance': 'consumption_provenance' in book.sheet_names}


def _code(value):
    if pd.isna(value):
        return ''
    if isinstance(value, (float, int)) and float(value).is_integer():
        return str(int(value))
    return str(value).strip()


def _period(value):
    if pd.isna(value):
        raise ValueError('Missing contract period')
    parts = re.split(r'\s*[-–—]\s*', str(value).strip())
    if len(parts) != 2:
        raise ValueError('Contract period must have a start and end month (e.g. Apr 2024 - Mar 2025)')
    try:
        start, end = (pd.to_datetime(p, format='%b %Y', errors='raise') for p in parts)
    except ValueError as exc:
        raise ValueError('Invalid contract period; use e.g. Apr 2024 - Mar 2025') from exc
    if end < start:
        raise ValueError('Contract end precedes start')
    return start, end


def _dates(columns):
    dates = {}
    for c in columns:
        if isinstance(c, (pd.Timestamp, __import__('datetime').datetime, __import__('datetime').date)):
            d = pd.Timestamp(c)
        elif isinstance(c, str) and re.fullmatch(r'\d{4}-\d{2}(?:-\d{2}(?: 00:00:00)?)?', c):
            d = pd.to_datetime(c, errors='coerce')
        else:
            continue
        if pd.isna(d) or d in dates.values():
            raise ValueError('Invalid or duplicate consumption date columns')
        dates[c] = d
    return dates


def _classify(values):
    positive = values[values > 0]
    if len(positive) < 2:
        return None, None, None
    adi = round(len(values) / len(positive), 4)
    cv2 = round((positive.std(ddof=1) / positive.mean()) ** 2, 4)
    category = ('Smooth' if cv2 < .49 else 'Erratic') if adi < 1.32 else ('Intermittent' if cv2 < .49 else 'Lumpy')
    return category, adi, cv2


def prepare_model_data(source, destination, *, acknowledge_unresolved=False, progress=None):
    report = progress or (lambda _: None)
    source, destination = Path(source), Path(destination)
    started = datetime.now().astimezone().isoformat()
    report('Inspecting preparation workbook')
    inspection = inspect_workbook(source)
    if inspection['unresolved'] and not acknowledge_unresolved:
        raise ValueError('Acknowledge that unresolved rows will be excluded before continuing.')
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    with pd.ExcelFile(source) as book:
        gpo = pd.read_excel(book, 'gpo_validated')
        master = pd.read_excel(book, 'drug_master', dtype={'ITEM_CODE': str})
        if 'ITEM_CODE' not in master:
            raise ValueError('The drug master sheet is missing ITEM_CODE.')
        audit = pd.read_excel(book, 'consumption_provenance').astype(object).fillna('') if inspection['has_provenance'] else None
        if audit is not None and (len(audit) != len(gpo) or not {'source_row', 'item_codes', 'matched_codes', 'missing_codes', 'invalid_source_codes', 'coverage_start', 'coverage_end'}.issubset(audit)):
            raise ValueError('Consumption provenance does not match the validation rows.')
        tables = {}
        for freq in FREQUENCIES:
            report(f'Reading {freq} consumption')
            table = pd.read_excel(book, f'{freq}_consumption')
            identity = ['S/N', 'Description', 'Final_Code', 'Validation_Status']
            if len(table) != len(gpo) or not set(identity).issubset(table) or not table[identity].astype(object).fillna('').astype(str).equals(gpo[identity].astype(object).fillna('').astype(str)):
                raise ValueError(f'{freq} consumption rows do not match the validation sheet; regenerate the workbook.')
            tables[freq] = table
    date_columns = {freq: _dates(table.columns) for freq, table in tables.items()}
    period_cols = [c for c in gpo if re.fullmatch(r'Approx\.\s*Contract Period(?:_\d+)?', str(c).replace('\n', ' ').strip(), re.I)]
    issues, records = [], {f: [] for f in FREQUENCIES}
    options, option_flags = [], {}
    keys = gpo['S/N'].fillna('').astype(str).str.strip() + '-' + gpo['Description'].fillna('').astype(str).str.strip()
    duplicates = set(keys[keys.duplicated(keep=False)])
    master_codes = master['ITEM_CODE'].fillna('').astype(str).str.strip()
    included = set()
    included_by_frequency = {freq: set() for freq in FREQUENCIES}
    for i, row in gpo.iterrows():
        rownum = i + 2
        def issue(reason, freq='all'):
            issues.append({'source_row': rownum, 'GPO_Key': keys.iloc[i], 'frequency': freq, 'issue': reason})
        if row['Validation_Status'] != 'VALIDATED':
            detail = _code(row.get('Validation_Action', ''))
            if row['Validation_Status'] == 'UPDATE_GPO_FORM_NEEDED':
                guidance = 'Check the GPO source file and provide the missing GPO or SDD code.'
            else:
                guidance = 'Check the GPO or SDD code in the GPO source file and its ITEM_CODE in the drug master.'
            issue('Unresolved validation: ' + (detail + '. ' if detail else '') + guidance +
                  ' Correct the source file, then rerun Validate source data and Prepare model data.')
            continue
        codes = {_code(c) for c in _code(row['Final_Code']).split(';') if c.strip()}
        matches = master[master_codes.isin(codes)]
        if not codes or matches.empty or master_codes[master_codes.isin(codes)].duplicated(keep=False).any():
            issue('No unique drug master match for Final_Code; resolve missing or duplicate master identities')
            continue
        if keys.iloc[i] in duplicates or not _code(row['S/N']) or not _code(row['Description']):
            issue('Duplicate or missing GPO key; resolve item identity')
            continue
        if audit is None:
            issue('Consumption provenance unavailable in this older workbook; rerun source validation')
            continue
        provenance = audit.iloc[i]
        if str(provenance['source_row']) not in (str(rownum), f'{rownum}.0'):
            raise ValueError('Consumption provenance row identity is invalid.')
        # Older multi-match workbooks may have summed several master histories.
        # Their totals cannot be repaired without the original consumption pivots.
        has_selection = {'master_source_row', 'master_item_code'}.issubset(audit.columns)
        if not has_selection and len(matches) > 1:
            issue('Consumption provenance lacks selected master row for multiple matches; rerun source validation')
            continue
        if has_selection:
            selected_index = master.index.get_loc(matches.index[0])
            selected = matches.iloc[0]
            source_row = _code(provenance['master_source_row'])
            used_codes = list(dict.fromkeys(_code(c) for c in _code(provenance['item_codes']).split(';') if _code(c)))
            master_combined = _code(selected.get('Item_Code_Combined', ''))
            expected_codes = list(dict.fromkeys(_code(c) for c in master_combined.split(';') if _code(c)))
            if (source_row != str(selected_index + 2) or
                    _code(provenance['master_item_code']) != _code(selected['ITEM_CODE']) or
                    not expected_codes or used_codes != expected_codes):
                issue('Consumption provenance does not match the selected master row and codes; rerun source validation')
                continue
        source_problem = False
        missing_codes = str(provenance['missing_codes']).strip()
        if missing_codes:
            label = 'codes' if ';' in missing_codes else 'code'
            issue(f'Consumption data not found for {label} {missing_codes}. '
                  'Check that the correct GSM files and date range were selected, and that the code matches the drug master. '
                  'This item was excluded from model data.')
            source_problem = True
        elif not str(provenance['matched_codes']).strip():
            issue('Consumption provenance has no matched source codes; rerun Validate source data and Prepare model data.')
            source_problem = True
        if str(provenance['invalid_source_codes']).strip():
            issue('Invalid source quantity or date for codes: ' + str(provenance['invalid_source_codes']))
            source_problem = True
        if source_problem:
            continue
        if has_selection and set(used_codes) != {_code(c) for c in _code(provenance['matched_codes']).split(';') if _code(c)}:
            issue('Consumption provenance has incomplete matched source codes; rerun source validation')
            continue
        coverage_start = pd.to_datetime(provenance['coverage_start'], errors='coerce')
        coverage_end = pd.to_datetime(provenance['coverage_end'], errors='coerce')
        if pd.isna(coverage_start) or pd.isna(coverage_end) or coverage_end < coverage_start:
            issue('Invalid source date coverage; rerun source validation'); continue
        populated = [(c, row[c]) for c in period_cols if pd.notna(row[c]) and str(row[c]).strip()]
        item_options, seen = [], {}
        flags = {'multiple': len(populated) > 1, 'missing': not populated, 'invalid': False, 'duplicate': False}
        if not populated:
            issue('Missing contract period; supply dates before a contract-specific forecast or report')
        if flags['multiple']:
            issue('Multiple contract periods preserved; select an option for a contract-specific forecast or report')
        for column, value in populated:
            option = {'GPO_Key': keys.iloc[i], 'source_row': rownum, 'source_column': str(column),
                      'source_value': str(value), 'contract_start': '', 'contract_end': '', 'status': 'valid'}
            try:
                start, end = _period(value)
                option['contract_start'], option['contract_end'] = start.date().isoformat(), end.date().isoformat()
                pair = (start, end)
                if pair in seen:
                    option['status'] = 'duplicate'; flags['duplicate'] = True
                    seen[pair]['status'] = 'duplicate'
                    issue(f'Duplicate contract option in {column}; resolve the duplicate before selection')
                else:
                    seen[pair] = option
            except ValueError as exc:
                option['status'] = 'invalid'; flags['invalid'] = True
                issue(f'Invalid contract option in {column}: {exc}')
            item_options.append(option)
        option_flags[i] = flags
        for freq, table in tables.items():
            datecols = date_columns[freq]
            def period_end(d):
                return d + pd.Timedelta(days=6) if freq == 'weekly' else d + pd.offsets.MonthEnd(0) if freq == 'monthly' else d
            chosen = sorted((d, c) for c, d in datecols.items())
            values = pd.to_numeric(table.loc[i, [c for _, c in chosen]].reset_index(drop=True), errors='coerce')
            if not chosen:
                issue('No consumption dates available', freq); continue
            valid = values.notna() & np.isfinite(values)
            if not valid.all():
                issue('Missing or nonnumeric observations were excluded; restore them before forecasting', freq)
                chosen = [entry for entry, keep in zip(chosen, valid) if keep]
                values = values[valid].reset_index(drop=True)
            if not chosen:
                continue
            if any(d < coverage_start or period_end(d) > coverage_end for d, _ in chosen):
                issue('Source coverage includes partial periods; review boundary observations before forecasting', freq)
            category, adi, cv2 = _classify(values)
            if category is None:
                issue('Fewer than two positive observations; SBA classification is unavailable', freq)
            dates = pd.DatetimeIndex([d for d, _ in chosen])
            cadence = {'daily': 'D', 'weekly': 'W-MON', 'monthly': 'MS'}[freq]
            if not dates.equals(pd.date_range(dates[0], periods=len(dates), freq=cadence)):
                issue('Consumption dates contain gaps; restore missing periods or select a consecutive fitting range', freq)
            if freq == 'monthly' and len(dates) < 48:
                issue(f'{len(dates)} monthly observations; default tuning requires 48 months; adjust tuning settings if appropriate', freq)
            included.add(i)
            included_by_frequency[freq].add(i)
            for (d, _), value in zip(chosen, values):
                records[freq].append({'GPO_Key': keys.iloc[i],
                    'source_row': rownum, 'Final_Code': row['Final_Code'], 'Date': d.strftime('%d/%m/%Y'), 'Consumption': value,
                    'Pivot_Type': freq, 'SBA_Category': category, 'ADI': adi, 'CV2': cv2})
        if i in included:
            options.extend(item_options)
    if hashlib.sha256(source.read_bytes()).hexdigest() != digest:
        raise ValueError('Workbook changed during processing; inspect it again.')
    destination.mkdir(parents=True, exist_ok=False)
    paths, coverage = {}, {}
    cols = ['GPO_Key', 'source_row', 'Final_Code', 'Date', 'Consumption', 'Pivot_Type', 'SBA_Category', 'ADI', 'CV2']
    for freq in FREQUENCIES:
        report(f'Writing {freq} results')
        frame = pd.DataFrame(records[freq], columns=cols)
        path = destination / f'model_data_{freq}.csv'
        if path.resolve() == source.resolve():
            raise ValueError('Output cannot overwrite the input workbook.')
        frame.to_csv(path, index=False)
        paths[freq] = str(path.resolve())
        coverage[freq] = [pd.to_datetime(frame.Date, format='%d/%m/%Y').min().date().isoformat(), pd.to_datetime(frame.Date, format='%d/%m/%Y').max().date().isoformat()] if len(frame) else None
    issue_path = destination / 'model_data_issues.csv'
    pd.DataFrame(issues, columns=['source_row', 'GPO_Key', 'frequency', 'issue']).to_csv(issue_path, index=False)
    paths['issues'] = str(issue_path.resolve())
    option_path = destination / 'contract_options.csv'
    pd.DataFrame(options, columns=['GPO_Key', 'source_row', 'source_column', 'source_value', 'contract_start', 'contract_end', 'status']).to_csv(option_path, index=False)
    paths['contract_options'] = str(option_path.resolve())
    summary = {'input': str(source.resolve()), 'sha256': digest, 'inspection': inspection,
               'started_at': started, 'finished_at': datetime.now().astimezone().isoformat(),
               'included_rows': len(included), 'excluded_rows': len(gpo) - len(included),
               'included_by_frequency': {freq: len(rows) for freq, rows in included_by_frequency.items()},
               'contract_option_counts': {flag: sum(option_flags[i][flag] for i in included) for flag in ('multiple', 'missing', 'invalid', 'duplicate')},
               'coverage': coverage, 'paths': paths, 'issue_count': len(issues), 'issues': issues}
    log = destination / 'model_data_run.json'
    summary['paths']['run_log'] = str(log.resolve())
    log.write_text(json.dumps(summary, indent=2), encoding='utf-8')
    return summary
