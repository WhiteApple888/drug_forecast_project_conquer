"""Data preparation rules adapted from the existing application."""
import pandas as pd
import re

def parse_text_file(file_path: str) -> pd.DataFrame:
    """Parse a single text file with pipe-separated data."""
    with open(file_path, 'r', encoding='latin-1') as file:
        lines = file.readlines()
    data_rows = []
    columns = None
    plant_prefixes = ['|ICH PHD Plant', '|NCID PHD Plant', '|TTSH MMD Plant', '|TTSH PHD Plant']
    for i, line in enumerate(lines):
        line = line.strip()
        if not line:
            continue
        if line.startswith('|Plant') and 'Sloc' in line and ('Movement T' in line):
            clean_line = line.strip('|')
            columns = [col.strip() for col in clean_line.split('|')]
            continue
        if any((line.startswith(prefix) for prefix in plant_prefixes)):
            if columns is None:
                continue
            clean_line = line.strip('|')
            values = [val.strip() for val in clean_line.split('|')]
            if len(values) != len(columns):
                while len(values) < len(columns):
                    values.append('')
                values = values[:len(columns)]
            if any((val.strip() for val in values)):
                data_rows.append(values)
    if columns and data_rows:
        df = pd.DataFrame(data_rows, columns=columns)
        return df
    else:
        return pd.DataFrame()

def process_raw_data(raw_data, start_date, end_date):
    """Process raw data and create pivot tables."""
    start_date_pd = pd.to_datetime(start_date)
    end_date_pd = pd.to_datetime(end_date)
    if start_date_pd > end_date_pd:
        raise ValueError('Start date must not be after end date')
    selected_cols = ['Plant', 'Sloc', 'Movement T', 'Material Code', 'Material D', 'Qty', 'Pstng Date', 'Mat. doc.', 'Reason', 'Remarks', 'Receipient', 'Source_File']
    data = raw_data[selected_cols].copy()
    data = data[data['Plant'] != 'TTSH MMD Plant']
    selected_movement_types = ['903', '904', '201', '202', '251', '252', '261', '262']
    data = data[data['Movement T'].isin(selected_movement_types)]
    data['Pstng Date'] = pd.to_datetime(data['Pstng Date'], format='%d.%m.%Y', errors='coerce')
    data = data.dropna(subset=['Pstng Date'])
    qty_str = data['Qty'].astype(str)
    qty_clean = qty_str.str.replace(',', '').str.replace(' ', '')
    ends_with_minus = qty_clean.str.endswith('-')
    positive_values = pd.to_numeric(qty_clean[ends_with_minus].str[:-1], errors='coerce')
    negative_values = -pd.to_numeric(qty_clean[~ends_with_minus], errors='coerce')
    data['Qty'] = positive_values.reindex(data.index).fillna(negative_values.reindex(data.index))
    data = data.dropna(subset=['Qty'])
    df = data.groupby(['Material Code', 'Material D', 'Pstng Date'])['Qty'].sum().reset_index()
    df = df[(df['Pstng Date'] >= start_date_pd) & (df['Pstng Date'] <= end_date_pd)]
    if df.empty:
        return (pd.DataFrame(), pd.DataFrame(), pd.DataFrame())
    df['Week'] = df['Pstng Date'].dt.to_period('W').dt.start_time
    df['Month'] = df['Pstng Date'].dt.to_period('M').dt.start_time
    daily_range = pd.date_range(start=start_date_pd, end=end_date_pd, freq='D')
    daily_pivot = df.pivot_table(index=['Material Code', 'Material D'], columns='Pstng Date', values='Qty', aggfunc='sum', fill_value=0)
    daily_pivot_df = daily_pivot.reindex(columns=daily_range, fill_value=0)
    weekly_range = pd.date_range(start=start_date_pd, end=end_date_pd, freq='W-MON')
    if start_date_pd.weekday() != 0:
        first_monday = start_date_pd - pd.Timedelta(days=start_date_pd.weekday())
        weekly_range = pd.date_range(start=first_monday, end=end_date_pd, freq='W-MON')
    weekly_pivot = df.pivot_table(index=['Material Code', 'Material D'], columns='Week', values='Qty', aggfunc='sum', fill_value=0)
    weekly_pivot_df = weekly_pivot.reindex(columns=weekly_range, fill_value=0)
    monthly_range = pd.date_range(start=start_date_pd.to_period('M').start_time, end=end_date_pd, freq='MS')
    monthly_pivot = df.pivot_table(index=['Material Code', 'Material D'], columns='Month', values='Qty', aggfunc='sum', fill_value=0)
    monthly_pivot_df = monthly_pivot.reindex(columns=monthly_range, fill_value=0)
    return (daily_pivot_df, weekly_pivot_df, monthly_pivot_df)
