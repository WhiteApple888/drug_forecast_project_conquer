"""Data preparation rules adapted from the existing application."""
import pandas as pd
import re

def extract_codes_from_remarks(df):
    """Extract old and new codes from REMARKS column based on specific patterns."""
    df_copy = df.copy()
    df_copy['Old_Code'] = None
    df_copy['New_Code'] = None
    code_pattern = '(\\d{3,4}-\\d{2}-\\d{2,3}[A-Z]?-[A-Z\\d])'
    old_code_patterns = ['change\\s+(?:code\\s+)?from\\s+.*?(' + code_pattern + ')', 'switch\\s+(?:code\\s+)?from\\s+.*?(' + code_pattern + ')', 'switchover\\s+from\\s+.*?(' + code_pattern + ')', 'switched?\\s+(?:code\\s+)?from\\s+.*?(' + code_pattern + ')', 'change\\s+(?:code\\s+)?fr\\s+(' + code_pattern + ')', 'chng\\s+(?:code\\s+)?fr(?:om)?\\s+.*?(' + code_pattern + ')', 'switch\\s+fr(?:om)?\\s+.*?(' + code_pattern + ')', 'switchcode\\s+from\\s+.*?(' + code_pattern + ')', 'convert(?:ed|ing)?\\s+from\\s+.*?(' + code_pattern + ')', 'moved\\s+from\\s+.*?(' + code_pattern + ')', 'transferred\\s+from\\s+.*?(' + code_pattern + ')', 'migrated\\s+from\\s+.*?(' + code_pattern + ')', 'replaced\\s+.*?(' + code_pattern + ')', 'change\\s+from\\s+.*?\\((' + code_pattern + ')\\)', 'switch\\s+from\\s+.*?\\((' + code_pattern + ')\\)', 'from\\s+(' + code_pattern + ')', 'change\\s+from\\s+\\d+\\w+\\s+\\((' + code_pattern + ')\\)', 'temp\\s+change\\s+(?:code|item)\\s+\\((' + code_pattern + ')\\)', 'temp\\s+change\\s+item\\s+from\\s+.*?\\[(' + code_pattern + ')\\]', 'change\\s+from(' + code_pattern + ')', 'switch\\s+volume\\s+from\\s+.*?\\((' + code_pattern + ')\\)', 'for\\s+accounting\\s+all\\s+switches\\s+from\\s+.*?(' + code_pattern + ')?']
    new_code_patterns = ['change\\s+(?:code\\s+)?to\\s+(' + code_pattern + ')', 'switch\\s+(?:code\\s+)?to\\s+(' + code_pattern + ')', 'switchover\\s+to\\s+(' + code_pattern + ')', 'switched?\\s+(?:code\\s+)?to\\s+(' + code_pattern + ')', 'code\\s+change\\s+to\\s+(' + code_pattern + ')', 'change\\s+code\\s+(' + code_pattern + ')', 'chng\\s+(?:code\\s+)?to\\s+(' + code_pattern + ')', 'convert(?:ed|ing)?\\s+to\\s+(' + code_pattern + ')', 'moved\\s+to\\s+(' + code_pattern + ')', 'transferred\\s+to\\s+(' + code_pattern + ')', 'migrated\\s+to\\s+(' + code_pattern + ')', 'replaced\\s+(?:with|by)\\s+.*?(' + code_pattern + ')', 'use\\s+(' + code_pattern + ')', 'now\\s+use\\s+.*?(' + code_pattern + ')', 'new\\s+code\\s+(' + code_pattern + ')', 'updated\\s+to\\s+(' + code_pattern + ')', 'revised\\s+to\\s+(' + code_pattern + ')', 'switch\\s+to\\s+generic\\s+(?:code\\s+)?(' + code_pattern + ')', 'generic\\s+(?:code\\s+)?\\((' + code_pattern + ')\\)', 'change\\s+to\\s+generic\\s+code\\s+(' + code_pattern + ')', 'discontinued\\.\\s*change\\s+to\\s+generic\\s+code\\s+(' + code_pattern + ')', 'to\\s+(' + code_pattern + ')', 'switch\\s+to\\s+.*?\\[(' + code_pattern + ')\\]', 'switch\\s+to\\s+.*?\\((' + code_pattern + ')\\)', 'item\\s+code\\s+(' + code_pattern + ')', 'switch\\s+to\\s+\\d+\\w+\\s+(' + code_pattern + ')', 'change\\s+to\\s+.*?\\((' + code_pattern + ')\\)', 'switchover\\s+to\\s+.*?\\((' + code_pattern + ')\\)', 'switch\\s+code\\s+to\\s+(' + code_pattern + ')', 'switch\\s+code\\s+to\\s+(' + code_pattern + ')\\s+[A-Z]']
    for idx, row in df_copy.iterrows():
        if pd.isna(row['REMARKS']):
            continue
        remarks = str(row['REMARKS']).lower()
        for pattern in old_code_patterns:
            match = re.search(pattern, remarks, re.IGNORECASE)
            if match:
                for group in match.groups():
                    if group:
                        df_copy.at[idx, 'Old_Code'] = group
                        break
                break
        for pattern in new_code_patterns:
            match = re.search(pattern, remarks, re.IGNORECASE)
            if match:
                for group in match.groups():
                    if group:
                        df_copy.at[idx, 'New_Code'] = group
                        break
                break
    return df_copy

def extract_patterns(text):
    """Extract strength patterns from text."""
    if pd.isna(text) or not isinstance(text, str):
        return None
    strengths = []
    percentage_pattern = '(\\d+(?:\\.\\d+)?)%\\s*\\((\\d+(?:,\\d+)*(?:\\.\\d+)?)\\s*(mg|g|mcg|unit)(?:/(\\d+(?:,\\d+)*(?:\\.\\d+)?)\\s*(ml|l))?\\)'
    percentage_matches = re.finditer(percentage_pattern, text, re.IGNORECASE)
    for match in percentage_matches:
        concentration = match.group(2).replace(',', '')
        unit = match.group(3)
        if match.group(4) and match.group(5):
            volume = match.group(4).replace(',', '')
            volume_unit = match.group(5)
            strengths.append(f'{concentration}{unit.upper()}, {volume}{volume_unit.upper()}')
        else:
            strengths.append(f'{concentration}{unit.upper()}')
    simple_percentage_pattern = '(\\d+(?:\\.\\d+)?)%'
    simple_percentage_matches = re.finditer(simple_percentage_pattern, text, re.IGNORECASE)
    for match in simple_percentage_matches:
        percentage = match.group(1)
        strengths.append(f'{percentage}%')
    multi_factor_pattern = '(\\w+\\s+(?:VIII|IX|X|V|VII|II|XI|XII|XIII))\\s+(\\d+(?:,\\d+)*(?:\\.\\d+)?)\\s*(unit|mg|mcg|g)(?:\\s*\\+\\s*(\\w+(?:\\s+\\w+)*)\\s+(?:minimum\\s+)?(\\d+(?:,\\d+)*(?:\\.\\d+)?)\\s*(unit|mg|mcg|g))?'
    multi_matches = re.finditer(multi_factor_pattern, text, re.IGNORECASE)
    for match in multi_matches:
        amount1 = match.group(2).replace(',', '')
        unit1 = match.group(3)
        strengths.append(f'{amount1}{unit1.upper()}')
        if match.group(5) and match.group(6):
            amount2 = match.group(5).replace(',', '')
            unit2 = match.group(6)
            strengths.append(f'{amount2}{unit2.upper()}')
    standard_pattern = '(?<!\\d)(\\d{1,3}(?:,\\d{3})*(?:\\.\\d+)?)\\s*(mg|g|mcg|microgram|unit|iu|mmol|mEq)(?:/(\\d{1,3}(?:,\\d{3})*(?:\\.\\d+)?)\\s*(ml|l|g|tablet|cap))?(?!\\d)'
    standard_matches = re.finditer(standard_pattern, text, re.IGNORECASE)
    for match in standard_matches:
        match_end = match.end()
        remaining_text = text[match_end:].strip()
        if not remaining_text or re.match('^\\s*(tube|bottle|vial|ampoule|ampule|sachet|packet|pack|box|jar|container)?\\s*$', remaining_text, re.IGNORECASE):
            continue
        amount = match.group(1).replace(',', '')
        unit = match.group(2)
        if match.group(3) and match.group(4):
            per_amount = match.group(3).replace(',', '')
            per_unit = match.group(4)
            strengths.append(f'{amount}{unit.upper()}, {per_amount}{per_unit.upper()}')
        else:
            strengths.append(f'{amount}{unit.upper()}')
    million_pattern = '(\\d+(?:,\\d+)*(?:\\.\\d+)?)\\s*million\\s+(unit|iu)'
    million_matches = re.finditer(million_pattern, text, re.IGNORECASE)
    for match in million_matches:
        amount = match.group(1).replace(',', '')
        unit = match.group(2)
        strengths.append(f'{amount}MILLION{unit.upper()}')
    ratio_pattern = '(\\d+(?:,\\d+)*(?:\\.\\d+)?)\\s*:\\s*(\\d+(?:,\\d+)*(?:\\.\\d+)?)'
    ratio_matches = re.finditer(ratio_pattern, text, re.IGNORECASE)
    for match in ratio_matches:
        ratio1 = match.group(1).replace(',', '')
        ratio2 = match.group(2).replace(',', '')
        strengths.append(f'{ratio1}:{ratio2}')
    unique_strengths = []
    for strength in strengths:
        if strength not in unique_strengths:
            unique_strengths.append(strength)
    return ', '.join(unique_strengths) if unique_strengths else None

def apply_strength_extraction(df, strength_col, source_col, extract_function):
    """Apply strength extraction only if the strength column is blank."""

    def extract_if_blank(row):
        existing_strength = row.get(strength_col, '')
        if pd.notna(existing_strength) and str(existing_strength).strip() != '':
            return existing_strength
        source_text = row.get(source_col, '')
        if pd.notna(source_text) and str(source_text).strip() != '':
            return extract_function(str(source_text))
        return ''
    return df.apply(extract_if_blank, axis=1)

def format_strength_values(strength_text):
    """Remove comma separators and spaces between values and units."""
    if pd.isna(strength_text) or not isinstance(strength_text, str):
        return strength_text
    formatted = strength_text.replace(', ', ' ')
    formatted = re.sub('(\\d)\\s+([A-Z])', '\\1\\2', formatted)
    return formatted

def process_drug_master(uploaded_file):
    """Process the uploaded drug master file."""
    drug_master = pd.read_excel(uploaded_file)
    drug_master_processed = extract_codes_from_remarks(drug_master)
    drug_master_processed['Old_Code'] = drug_master_processed['Old_Code'].str.upper()
    drug_master_processed['New_Code'] = drug_master_processed['New_Code'].str.upper()
    lookup_dict = drug_master_processed.set_index('ITEM_CODE')['ITEM_NAME'].to_dict()
    if 'Old_Code_Desc' not in drug_master_processed.columns:
        drug_master_processed['Old_Code_Desc'] = ''
    if 'New_Code_Desc' not in drug_master_processed.columns:
        drug_master_processed['New_Code_Desc'] = ''
    drug_master_processed['Old_Code_Desc'] = drug_master_processed.apply(lambda row: row['Old_Code_Desc'] if pd.notna(row.get('Old_Code_Desc')) and row.get('Old_Code_Desc') != '' else lookup_dict.get(row['Old_Code'], '') if pd.notna(row['Old_Code']) and row['Old_Code'] != '' else '', axis=1)
    drug_master_processed['New_Code_Desc'] = drug_master_processed.apply(lambda row: row['New_Code_Desc'] if pd.notna(row.get('New_Code_Desc')) and row.get('New_Code_Desc') != '' else lookup_dict.get(row['New_Code'], '') if pd.notna(row['New_Code']) and row['New_Code'] != '' else '', axis=1)
    if 'item_code_strength' not in drug_master_processed.columns:
        drug_master_processed['item_code_strength'] = ''
    if 'old_code_strength' not in drug_master_processed.columns:
        drug_master_processed['old_code_strength'] = ''
    if 'new_code_strength' not in drug_master_processed.columns:
        drug_master_processed['new_code_strength'] = ''
    drug_master_processed['item_code_strength'] = apply_strength_extraction(drug_master_processed, 'item_code_strength', 'ITEM_NAME', extract_patterns)
    drug_master_processed['old_code_strength'] = apply_strength_extraction(drug_master_processed, 'old_code_strength', 'Old_Code_Desc', extract_patterns)
    drug_master_processed['new_code_strength'] = apply_strength_extraction(drug_master_processed, 'new_code_strength', 'New_Code_Desc', extract_patterns)
    drug_master_processed['item_code_strength'] = drug_master_processed['item_code_strength'].apply(lambda x: x.upper() if isinstance(x, str) else x)
    drug_master_processed['old_code_strength'] = drug_master_processed['old_code_strength'].apply(lambda x: x.upper() if isinstance(x, str) else x)
    drug_master_processed['new_code_strength'] = drug_master_processed['new_code_strength'].apply(lambda x: x.upper() if isinstance(x, str) else x)
    drug_master_processed['old_code_strength'] = drug_master_processed['old_code_strength'].apply(format_strength_values)
    drug_master_processed['new_code_strength'] = drug_master_processed['new_code_strength'].apply(format_strength_values)
    return drug_master_processed
