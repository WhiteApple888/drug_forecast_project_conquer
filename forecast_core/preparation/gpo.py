"""Data preparation rules adapted from the existing application."""
import pandas as pd
import re

def process_gpo_file(file_path, sheet_name=None):
    """
    Read spreadsheet starting from header row and ending at 'Remarks' column.
    Only include rows where S/N column has any valid numeric value.
    
    Args:
        file_path (str): Path to the Excel file
        sheet_name (str, optional): Name of the sheet to read. If None, reads first sheet.
    
    Returns:
        pandas.DataFrame: Filtered dataframe with the specified data
    """
    if sheet_name:
        df = pd.read_excel(file_path, sheet_name=sheet_name, header=None)
    else:
        df = pd.read_excel(file_path, header=None)
    header_keywords = ['SP Int No.', 'S/N', 'Description']
    header_row_idx = None
    for idx, row in df.iterrows():
        row_str = ' '.join((str(cell) for cell in row if pd.notna(cell)))
        if any((keyword in row_str for keyword in header_keywords)):
            header_row_idx = idx
            break
    if header_row_idx is None:
        raise ValueError('Could not find header row with expected columns')
    original_columns = df.iloc[header_row_idx].tolist()
    seen_columns = {}
    unique_columns = []
    for col in original_columns:
        col_str = str(col) if pd.notna(col) else f'Unnamed_{len(unique_columns)}'
        if col_str in seen_columns:
            seen_columns[col_str] += 1
            unique_col = f'{col_str}_{seen_columns[col_str]}'
        else:
            seen_columns[col_str] = 0
            unique_col = col_str
        unique_columns.append(unique_col)
    df.columns = unique_columns
    df = df.iloc[header_row_idx + 1:].reset_index(drop=True)
    remarks_col_idx = None
    for idx, col in enumerate(df.columns):
        if pd.notna(col) and 'Remarks' in str(col):
            remarks_col_idx = idx
            break
    if remarks_col_idx is None:
        remarks_col_idx = len(df.columns) - 1
    df = df.iloc[:, :remarks_col_idx + 1]
    column_mapping = {}
    for col in df.columns:
        if 'GPO Code (Generic)' in str(col):
            column_mapping[col] = 'GPO Code'
        elif 'SDD Code (Generic)' in str(col):
            column_mapping[col] = 'SDD Code'
    if column_mapping:
        df = df.rename(columns=column_mapping)
    sn_col = None
    for col in df.columns:
        if pd.notna(col) and 'S/N' in str(col):
            sn_col = col
            break
    if sn_col is None:
        raise ValueError('Could not find S/N column')
    df[sn_col] = pd.to_numeric(df[sn_col], errors='coerce')
    df_final = df[df[sn_col].notna() & (df[sn_col] > 0)].copy()
    df_final = df_final.sort_values(by=sn_col).reset_index(drop=True)
    if df_final.empty:
        return pd.DataFrame()
    sn_min = int(df_final[sn_col].min())
    sn_max = int(df_final[sn_col].max())
    return df_final

def validate_drug_codes(df, drug_master):
    """Validate drug codes according to specified rules"""
    valid_codes = set(drug_master['ITEM_CODE'].dropna().astype(str))
    results = {'validated_rows': [], 'update_master_needed': [], 'update_gpo_form_needed': [], 'summary': {}}
    update_master_count = 0
    update_gpo_form_count = 0
    validated_count = 0
    for idx, row in df.iterrows():
        gpo_code = row['GPO Code']
        if pd.isna(gpo_code) or str(gpo_code).strip() == '' or str(gpo_code).strip().lower() == 'no code':
            gpo_code = 'No Code'
        else:
            gpo_code = str(gpo_code).strip()
        sdd_code = row['SDD Code']
        if pd.isna(sdd_code) or str(sdd_code).strip() == '' or str(sdd_code).strip().lower() == 'no code':
            sdd_code = 'No Code'
        else:
            sdd_code = str(sdd_code).strip()
        row_result = {'index': idx, 'sn': row['S/N'], 'description': row['Description'], 'original_gpo': gpo_code, 'original_sdd': sdd_code, 'action': '', 'final_code': '', 'status': ''}
        if gpo_code == 'No Code' and sdd_code == 'No Code':
            row_result['action'] = 'UPDATE_GPO_FORM_NEEDED'
            row_result['status'] = 'Both GPO Code and SDD Code are missing - update GPO form'
            results['update_gpo_form_needed'].append(row_result)
            update_gpo_form_count += 1
        elif gpo_code == 'No Code' and sdd_code != 'No Code':
            if sdd_code in valid_codes:
                row_result['action'] = 'USE_SDD_CODE'
                row_result['final_code'] = sdd_code
                row_result['status'] = 'SDD Code found in drug_master'
                results['validated_rows'].append(row_result)
                validated_count += 1
            else:
                row_result['action'] = 'UPDATE_MASTER_NEEDED'
                row_result['status'] = f'SDD Code {sdd_code} not found in drug_master'
                results['update_master_needed'].append(row_result)
                update_master_count += 1
        elif sdd_code == 'No Code' and gpo_code != 'No Code':
            if gpo_code in valid_codes:
                row_result['action'] = 'USE_GPO_CODE'
                row_result['final_code'] = gpo_code
                row_result['status'] = 'GPO Code found in drug_master'
                results['validated_rows'].append(row_result)
                validated_count += 1
            else:
                row_result['action'] = 'UPDATE_MASTER_NEEDED'
                row_result['status'] = f'GPO Code {gpo_code} not found in drug_master'
                results['update_master_needed'].append(row_result)
                update_master_count += 1
        else:
            gpo_found = gpo_code in valid_codes
            sdd_found = sdd_code in valid_codes
            if gpo_found and sdd_found:
                row_result['action'] = 'USE_BOTH_CODES'
                row_result['final_code'] = f'{gpo_code}; {sdd_code}'
                row_result['status'] = 'Both codes found in drug_master'
                results['validated_rows'].append(row_result)
                validated_count += 1
            elif gpo_found and (not sdd_found):
                row_result['action'] = 'USE_GPO_CODE'
                row_result['final_code'] = gpo_code
                row_result['status'] = 'Only GPO Code found in drug_master'
                results['validated_rows'].append(row_result)
                validated_count += 1
            elif not gpo_found and sdd_found:
                row_result['action'] = 'USE_SDD_CODE'
                row_result['final_code'] = sdd_code
                row_result['status'] = 'Only SDD Code found in drug_master'
                results['validated_rows'].append(row_result)
                validated_count += 1
            else:
                row_result['action'] = 'UPDATE_MASTER_NEEDED'
                row_result['status'] = f'Neither GPO Code {gpo_code} nor SDD Code {sdd_code} found in drug_master'
                results['update_master_needed'].append(row_result)
                update_master_count += 1
    results['summary'] = {'total_rows': len(df), 'validated_rows': validated_count, 'update_master_needed': update_master_count, 'update_gpo_form_needed': update_gpo_form_count}
    return results

def create_output_dataframe(df, results):
    """Create output DataFrame with validation results"""
    df_output = df.copy()
    df_output['Final_Code'] = ''
    df_output['Validation_Status'] = ''
    df_output['Validation_Action'] = ''
    for row in results['validated_rows']:
        idx = row['index']
        df_output.loc[idx, 'Final_Code'] = row['final_code']
        df_output.loc[idx, 'Validation_Status'] = 'VALIDATED'
        df_output.loc[idx, 'Validation_Action'] = row['action']
    for row in results['update_master_needed']:
        idx = row['index']
        df_output.loc[idx, 'Final_Code'] = ''
        df_output.loc[idx, 'Validation_Status'] = 'UPDATE_MASTER_NEEDED'
        df_output.loc[idx, 'Validation_Action'] = row['status']
    for row in results['update_gpo_form_needed']:
        idx = row['index']
        df_output.loc[idx, 'Final_Code'] = ''
        df_output.loc[idx, 'Validation_Status'] = 'UPDATE_GPO_FORM_NEEDED'
        df_output.loc[idx, 'Validation_Action'] = row['status']
    return df_output

def create_drug_master_columns(df):
    """Create new columns for drug master dataframe"""
    df['drug_master_key'] = df['ITEM_CODE'].astype(str) + df['ITEM_NAME'].astype(str)

    def combine_item_codes(row):
        codes = []
        if pd.notna(row['ITEM_CODE']) and str(row['ITEM_CODE']).strip():
            codes.append(str(row['ITEM_CODE']).strip())
        if pd.notna(row.get('Old_Code')) and str(row['Old_Code']).strip():
            old_code = str(row['Old_Code']).strip()
            if old_code not in codes:
                codes.append(old_code)
        if pd.notna(row.get('New_Code')) and str(row['New_Code']).strip():
            new_code = str(row['New_Code']).strip()
            if new_code not in codes:
                codes.append(new_code)
        return ';'.join(codes)
    df['Item_Code_Combined'] = df.apply(combine_item_codes, axis=1)

def create_combined_dataframe(df_gpo, df_drug_master, results):
    """Create combined dataframe with GPO and drug master data"""
    combined_data = []
    for idx, row in df_gpo.iterrows():
        gpo_data = {'S/N': row.get('S/N', ''), 'GPO_Code': row.get('GPO Code', ''), 'SDD_Code': row.get('SDD Code', ''), 'Final_Code': row.get('Final_Code', '')}
        final_code = ''
        validation_status = ''
        for val_row in results['validated_rows']:
            if val_row['index'] == idx:
                final_code = val_row['final_code']
                validation_status = 'VALIDATED'
                break
        if not final_code:
            for update_row in results['update_master_needed'] + results['update_gpo_form_needed']:
                if update_row['index'] == idx:
                    validation_status = 'UPDATE_NEEDED'
                    break
        drug_master_data = {'Item_Code_Key': '', 'Old_Code': '', 'New_Code': '', 'drug_master_key': '', 'Item_Code_Combined': ''}
        if final_code and validation_status == 'VALIDATED':
            codes_to_check = [c.strip() for c in final_code.split('; ')] if '; ' in final_code else [final_code.strip()]
            matching_rows = []
            for code in codes_to_check:
                matching = df_drug_master[df_drug_master['ITEM_CODE'].astype(str) == code]
                if not matching.empty:
                    matching_rows.extend(matching.to_dict('records'))
            if matching_rows:
                if len(matching_rows) == 1:
                    m = matching_rows[0]
                    drug_master_data = {'Item_Code_Key': str(m.get('ITEM_CODE', '')), 'Old_Code': str(m.get('Old_Code', '')), 'New_Code': str(m.get('New_Code', '')), 'drug_master_key': str(m.get('drug_master_key', '')), 'Item_Code_Combined': str(m.get('Item_Code_Combined', ''))}
                else:
                    item_codes = [str(r.get('ITEM_CODE', '')) for r in matching_rows]
                    old_codes = [str(r.get('Old_Code', '')) for r in matching_rows if r.get('Old_Code')]
                    new_codes = [str(r.get('New_Code', '')) for r in matching_rows if r.get('New_Code')]
                    dm_keys = [str(r.get('drug_master_key', '')) for r in matching_rows if r.get('drug_master_key')]
                    ic_combined = [str(r.get('Item_Code_Combined', '')) for r in matching_rows if r.get('Item_Code_Combined')]
                    drug_master_data = {'Item_Code_Key': ';'.join(item_codes), 'Old_Code': ';'.join(old_codes) if old_codes else '', 'New_Code': ';'.join(new_codes) if new_codes else '', 'drug_master_key': ';'.join(dm_keys) if dm_keys else '', 'Item_Code_Combined': ';'.join(ic_combined) if ic_combined else ''}
        combined_row = {**gpo_data, **drug_master_data, 'Validation_Status': validation_status}
        combined_data.append(combined_row)
    return pd.DataFrame(combined_data)
