"""Prepare source files for forecasting without a UI dependency.

prepare_data returns dataframes in memory; caller chooses whether to save them.
The date range defaults to the earliest and latest valid GSM posting dates.
"""
from pathlib import Path

import numpy as np
import pandas as pd

from .gsm import parse_text_file, process_raw_data
from .drug_master import process_drug_master
from .gpo import (process_gpo_file, validate_drug_codes, create_output_dataframe,
                  create_drug_master_columns, create_combined_dataframe)
from .consumption import extract_historical_consumption


def prepare_data(gsm_files, drug_master_file, gpo_file, *, start_date=None,
                 end_date=None, progress=None, validation_complete=None):
    """Return processed inputs, validation and consumption tables.

    Input files must be readable and contain the columns expected by the legacy
    preparation rules. Errors propagate to the caller. Progress is an optional
    callback receiving a stage description.
    """
    report = progress or (lambda _message: None)
    if not gsm_files or not drug_master_file or not gpo_file:
        raise ValueError('Select GSM files, a drug master file and a GPO file.')
    report('Reading GSM files')
    frames = []
    for path in gsm_files:
        frame = parse_text_file(path)
        if frame.empty:
            raise ValueError(f'No GSM records found in {Path(path).name}')
        frame['Source_File'] = Path(path).name
        frames.append(frame)
    raw = pd.concat(frames, ignore_index=True)
    dates = pd.to_datetime(raw['Pstng Date'], format='%d.%m.%Y', errors='coerce').dropna()
    if dates.empty:
        raise ValueError('No valid GSM posting dates found.')
    report('Processing consumption pivots')
    pivots = process_raw_data(raw, start_date or dates.min(), end_date or dates.max())
    if pivots[0].empty:
        raise ValueError('No eligible GSM consumption records found for this date range.')
    report('Processing drug master')
    master = process_drug_master(drug_master_file)
    report('Processing and validating GPO')
    gpo = process_gpo_file(gpo_file)
    if gpo.empty:
        raise ValueError('No valid GPO rows found.')
    validation = validate_drug_codes(gpo, master)
    if validation_complete:
        validation_complete(validation['summary'])
    validated = create_output_dataframe(gpo, validation)
    master = master.copy()
    create_drug_master_columns(master)
    combined = create_combined_dataframe(validated, master, validation)
    report('Extracting historical consumption')
    output = {'drug_master': master, 'gpo_validated': validated}
    available_codes = set(pivots[0].index.get_level_values('Material Code').astype(str))
    eligible = raw[(raw['Plant'] != 'TTSH MMD Plant') & raw['Movement T'].isin(
        ['903', '904', '201', '202', '251', '252', '261', '262'])]
    quantities = eligible['Qty'].astype(str).str.replace(',', '', regex=False).str.replace(' ', '', regex=False).str.removesuffix('-')
    invalid = ~np.isfinite(pd.to_numeric(quantities, errors='coerce')) | pd.to_datetime(
        eligible['Pstng Date'], format='%d.%m.%Y', errors='coerce').isna()
    invalid_codes = set(eligible.loc[invalid, 'Material Code'].astype(str))
    audit = []
    for index, row in combined.reset_index(drop=True).iterrows():
        codes = list(dict.fromkeys(c.strip() for c in str(row.get('Item_Code_Combined', '')).split(';') if c.strip() and c.strip().lower() != 'nan'))
        audit.append({'source_row': index + 2, 'master_source_row': row.get('master_source_row', ''),
                      'master_item_code': row.get('Item_Code_Key', ''), 'item_codes': ';'.join(codes),
                      'matched_codes': ';'.join(c for c in codes if c in available_codes),
                      'missing_codes': ';'.join(c for c in codes if c not in available_codes),
                      'invalid_source_codes': ';'.join(c for c in codes if c in invalid_codes),
                      'coverage_start': pivots[0].columns.min(),
                      'coverage_end': pivots[0].columns.max()})
    output['consumption_provenance'] = pd.DataFrame(audit)
    for name, pivot in zip(('daily', 'weekly', 'monthly'), pivots):
        consumption = extract_historical_consumption(combined, pivot.reset_index(), name)
        # Both tables have one row per GPO row, including unresolved codes.
        date_cols = [c for c in consumption.columns if c not in
                     ('drug_master_key', 'Item_Code_Combined', 'Pivot_Type')]
        values = consumption[date_cols].reset_index(drop=True)
        values.loc[validated['Validation_Status'].reset_index(drop=True) != 'VALIDATED', :] = float('nan')
        table = pd.concat([validated.reset_index(drop=True), values], axis=1)
        output[f'{name}_consumption'] = table
    return output, validation['summary']
