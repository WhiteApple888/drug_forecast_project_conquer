"""Read current plant parameters from the application workbook."""
from decimal import Decimal, InvalidOperation

from openpyxl import load_workbook

from .renewal_sources import cell_text

PLANTS = ('ICH', 'NCID', 'TPHD')
FIELDS = {'rop': 'Reorder Pt', 'lot': 'Fix. lot size', 'mrp': 'MRP Type',
          'gr': 'GR ProcTme', 'delivery': 'Plnd Dely'}
PLANT_KEYS = frozenset(f'{plant.lower()}_{key}' for plant in PLANTS for key in FIELDS)


def displayable(value):
    if not value or not value.strip():
        return False
    try:
        return Decimal(value.strip()) != 0
    except InvalidOperation:
        return True


def load_plant_parameters(final_code, path=None):
    if path is None:
        from .workspace_paths import default_warehouse_root
        path = default_warehouse_root() / 'existing_contract' / 'MRP.xlsx'
    codes = list(dict.fromkeys(part.strip() for part in str(final_code or '').split(';') if part.strip()))
    results = {plant: [] for plant in PLANTS}
    issues = []
    if not codes:
        return results, ['Final_Code is missing for this record.']
    try:
        book = load_workbook(path, read_only=True, data_only=True)
        try:
            for plant in PLANTS:
                sheet = f'{plant} MRP'
                if sheet not in book.sheetnames:
                    issues.append(f'{plant}: missing sheet "{sheet}".'); continue
                rows = book[sheet].iter_rows()
                header = None
                for row in rows:
                    names = [cell_text(cell).casefold() for cell in row]
                    if 'material' in names:
                        header = names; break
                if header is None:
                    issues.append(f'{plant}: missing Material column.'); continue
                required = ['Material', *FIELDS.values()]
                missing = [name for name in required if header.count(name.casefold()) != 1]
                if missing:
                    issues.append(f'{plant}: missing or ambiguous column(s): {", ".join(missing)}.')
                if 'Material' in missing: continue
                indices = {key: header.index(name.casefold()) for key, name in FIELDS.items()
                           if name not in missing}
                item_index = header.index('material'); found = set()
                for row in rows:
                    item = cell_text(row[item_index]) if item_index < len(row) else ''
                    if item not in codes: continue
                    found.add(item)
                    results[plant].append((item, {key: cell_text(row[indices[key]]) if key in indices and indices[key] < len(row) else ''
                                                  for key in FIELDS}))
                missing_codes = [code for code in codes if code not in found]
                if missing_codes: issues.append(f'{plant}: no Material match for {len(missing_codes)} item code(s).')
        finally:
            book.close()
    except Exception as exc:
        issues.append(f'MRP workbook could not be read: {exc}')
    return results, issues
