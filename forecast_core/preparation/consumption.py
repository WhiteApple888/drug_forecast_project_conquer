"""Data preparation rules adapted from the existing application."""
import pandas as pd
import re

def extract_historical_consumption(df_combined, pivot_df, pivot_type='daily'):
    """Extract historical consumption data by combining consumptions from all codes for each Key"""
    consumption_results = []
    date_columns = [col for col in pivot_df.columns if col not in ['Material Code', 'Material D']]
    for idx, row in df_combined.iterrows():
        key = row['drug_master_key']
        item_codes_combined = row['Item_Code_Combined']
        key_consumption = {'drug_master_key': key, 'Item_Code_Combined': item_codes_combined, 'Pivot_Type': pivot_type}
        for date_col in date_columns:
            key_consumption[date_col] = 0
        if pd.isna(item_codes_combined) or not str(item_codes_combined).strip():
            codes_list = []
        elif ';' in str(item_codes_combined):
            codes_list = [code.strip() for code in str(item_codes_combined).split(';')]
        else:
            codes_list = [str(item_codes_combined).strip()]
        for code in dict.fromkeys(codes_list):
            if code and code != 'nan':
                matching_rows = pivot_df[pivot_df['Material Code'] == code]
                if not matching_rows.empty:
                    for date_col in date_columns:
                        if date_col in matching_rows.columns:
                            consumption_values = pd.to_numeric(matching_rows[date_col], errors='coerce').fillna(0)
                            key_consumption[date_col] += consumption_values.sum()
        consumption_results.append(key_consumption)
    return pd.DataFrame(consumption_results)
