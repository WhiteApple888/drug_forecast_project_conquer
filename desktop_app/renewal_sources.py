"""Read request-form workbook values and report incomplete inputs independently."""
import re

from openpyxl import load_workbook

SOURCES = {
    'purchase': ('query (2)', {'mpp_msp': 'MPP & MSP', 'buyer': "Buyer\'s note", 'jow': 'Remarks for ATA for Adhoc purchase.', 'latest_award': 'Active & Latest GPO award'}),
    'preparation': ('drug_master', {'legal_status': 'LEGAL_STATUS', 'drug_master_remarks': 'REMARKS', 'uom': 'LABEL_UOM'}),
}
SOURCE_KEYS = frozenset(key for _, columns in SOURCES.values() for key in columns)


def cell_text(cell):
    value = cell.value
    if value is None:
        return ''
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if isinstance(value, float) and value.is_integer():
            value = int(value)
        fmt = cell.number_format
        if isinstance(value, int) and re.fullmatch(r'0+', fmt or ''):
            return str(value).zfill(len(fmt))
    return str(value).strip()


_DEFAULT_PURCHASE = object()


def load_request_sources(preparation_path, final_code, purchase_path=_DEFAULT_PURCHASE):
    if purchase_path is _DEFAULT_PURCHASE:
        from .workspace_paths import default_warehouse_root
        purchase_path = default_warehouse_root() / 'existing_contract' / 'Purchase & Award reference.xlsx'
    codes = list(dict.fromkeys(part.strip() for part in str(final_code or '').split(';') if part.strip()))
    result = {key: [] for key in SOURCE_KEYS}
    issues = []
    if not codes:
        issues.append('Final_Code is missing for this record.')
    for source, path in (('purchase', purchase_path), ('preparation', preparation_path)):
        sheet_name, columns = SOURCES[source]
        display = 'Purchase reference' if source == 'purchase' else 'Preparation workbook'
        if not path:
            issues.append(f'{display}: no file selected.'); continue
        try:
            book = load_workbook(path, read_only=True, data_only=True)
            try:
                if sheet_name not in book.sheetnames:
                    issues.append(f'{display}: missing sheet "{sheet_name}".'); continue
                rows = book[sheet_name].iter_rows()
                try: header_row = next(rows)
                except StopIteration:
                    issues.append(f'{display}: sheet "{sheet_name}" is empty.'); continue
                headers = {}
                ambiguous = set()
                for i, cell in enumerate(header_row):
                    name = cell_text(cell).casefold()
                    if not name: continue
                    if name in headers: ambiguous.add(name)
                    else: headers[name] = i
                for name in ('item_code', 'label_uom'):
                    if name in ambiguous and (name == 'item_code' or source == 'preparation'):
                        issues.append(f'{display}, {sheet_name}: ambiguous column {name.upper()} (duplicate headers).')
                        headers.pop(name, None)
                missing = [name for name in ['ITEM_CODE', *columns.values()] if name.casefold() not in headers]
                if missing: issues.append(f'{display}, {sheet_name}: missing column(s): {", ".join(missing)}.')
                if 'item_code' not in headers or not codes: continue
                found = set()
                for row in rows:
                    index = headers['item_code']
                    item = cell_text(row[index]) if index < len(row) else ''
                    if item not in codes: continue
                    found.add(item)
                    for key, name in columns.items():
                        idx = headers.get(name.casefold())
                        if idx is not None:
                            value = cell_text(row[idx]) if idx < len(row) else ''
                            result[key].append((item, value))
                missing_codes = [code for code in codes if code not in found]
                if missing_codes: issues.append(f'{display}: no ITEM_CODE match for {", ".join(missing_codes)}.')
                if source == 'preparation' and 'label_uom' in headers and found:
                    empty_codes = sorted({code for code, value in result['uom'] if not value})
                    if empty_codes: issues.append(f'{display}: LABEL_UOM is empty for {", ".join(empty_codes)}.')
            finally:
                book.close()
        except Exception as exc:
            issues.append(f'{display}: could not read {path}: {exc}')
    values = {}
    for key, matches in result.items():
        if key == 'uom':
            nonempty = list(dict.fromkeys((code, value) for code, value in matches if value))
            distinct = list(dict.fromkeys(value for _, value in nonempty))
            values[key] = distinct[0] if len(distinct) == 1 else ', '.join(f'{value} ({code})' for code, value in nonempty)
        elif len(matches) == 1:
            values[key] = matches[0][1]
        elif matches:
            values[key] = ' | '.join(f'{code}: {value or "-"}' for code, value in matches)
        else:
            values[key] = ''
    return values, issues
