import tempfile
import unittest
from pathlib import Path

from openpyxl import Workbook

from desktop_app.renewal_sources import load_request_sources


class RenewalSourcesTests(unittest.TestCase):
    def test_uom_exact_multiple_duplicate_and_empty_values(self):
        with tempfile.TemporaryDirectory() as directory:
            prep = Path(directory) / 'prep.xlsx'
            book = Workbook(); sheet = book.active; sheet.title = 'drug_master'
            sheet.append(['ITEM_CODE', 'LABEL_UOM'])
            sheet.append([1, 'inj']); sheet['A2'].number_format = '000'
            sheet.append(['001', 'inj']); sheet.append(['0010', 'wrong'])
            sheet.append(['002', 'inj']); sheet.append(['003', 'vial'])
            sheet.append(['004', None]); book.save(prep); book.close()
            def read(code): return load_request_sources(prep, code, None)
            self.assertEqual(read('001')[0]['uom'], 'inj')
            self.assertEqual(read('001 ; 002')[0]['uom'], 'inj')
            values, issues = read(' 001 ; 003 ; 004 ; 005 ')
            self.assertEqual(values['uom'], 'inj (001), vial (003)')
            self.assertTrue(any('LABEL_UOM is empty for 004' in issue for issue in issues))
            self.assertTrue(any('005' in issue and 'no ITEM_CODE match' in issue for issue in issues))
            self.assertEqual(read('004')[0]['uom'], '')
            self.assertTrue(any('Final_Code' in issue for issue in read('')[1]))

    def test_uom_missing_or_ambiguous_headers_and_workbook(self):
        with tempfile.TemporaryDirectory() as directory:
            prep = Path(directory) / 'prep.xlsx'
            for headers in (['ITEM_CODE'], ['LABEL_UOM'], ['ITEM_CODE', 'ITEM_CODE', 'LABEL_UOM'],
                            ['ITEM_CODE', 'LABEL_UOM', ' label_uom ']):
                book = Workbook(); sheet = book.active; sheet.title = 'drug_master'
                sheet.append(headers); sheet.append(['001'] * len(headers)); book.save(prep); book.close()
                values, issues = load_request_sources(prep, '001', None)
                self.assertEqual(values['uom'], '')
                self.assertTrue(any('column' in issue for issue in issues))
            values, issues = load_request_sources(None, '001', None)
            self.assertEqual(values['uom'], '')
            self.assertTrue(any('Preparation workbook: no file selected' in issue for issue in issues))

    def test_mapping_exact_codes_duplicates_and_missing_columns(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            purchase = root / 'purchase.xlsx'; prep = root / 'prep.xlsx'
            book = Workbook(); sheet = book.active; sheet.title = 'query (2)'
            sheet.append(['ITEM_CODE', 'MPP & MSP', "Buyer\'s note", 'Remarks for ATA for Adhoc purchase.', 'Active & Latest GPO award'])
            sheet.append(['001', 'm1', 'b1', 'j1', 'award']); sheet.append(['001', 'm2', '', 'j2', 'award2'])
            sheet.append(['0010', 'wrong', 'wrong', 'wrong', 'wrong']); sheet.append(['002', 'm3', 'b3', 'j3', 'award3'])
            book.save(purchase); book.close()
            book = Workbook(); sheet = book.active; sheet.title = 'drug_master'
            sheet.append(['ITEM_CODE', 'LEGAL_STATUS', 'Active & Latest GPO award', 'REMARKS'])
            sheet.append(['001', 'legal', 'wrong source', 'drug']); sheet.append(['002', 'legal2', 'wrong source', 'drug2'])
            book.save(prep); book.close()
            values, issues = load_request_sources(prep, ' 001 ; 002 ; 003 ', purchase)
            self.assertEqual(values['mpp_msp'], '001: m1 | 001: m2 | 002: m3')
            self.assertEqual(values['buyer'], '001: b1 | 001: - | 002: b3')
            self.assertEqual(values['jow'], '001: j1 | 001: j2 | 002: j3')
            self.assertEqual(values['legal_status'], '001: legal | 002: legal2')
            self.assertEqual(values['latest_award'], '001: award | 001: award2 | 002: award3')
            self.assertEqual(values['drug_master_remarks'], '001: drug | 002: drug2')
            self.assertTrue(any('003' in issue for issue in issues))
            book = Workbook(); book.active.title = 'drug_master'; book.active.append(['ITEM_CODE', 'LEGAL_STATUS']); book.active.append(['001', 'available']); book.save(prep); book.close()
            values, issues = load_request_sources(prep, '001', purchase)
            self.assertEqual(values['legal_status'], 'available')
            self.assertEqual(values['drug_master_remarks'], '')
            self.assertTrue(any('REMARKS' in issue for issue in issues))

    def test_missing_files_sheets_codes_and_numeric_format(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); prep = root / 'prep.xlsx'
            book = Workbook(); sheet = book.active; sheet.title = 'drug_master'
            sheet.append(['ITEM_CODE', 'LEGAL_STATUS', 'Active & Latest GPO award', 'REMARKS'])
            sheet.append([1, None, 'award', 'remark']); sheet['A2'].number_format = '000'
            book.save(prep); book.close()
            values, issues = load_request_sources(prep, '001', root / 'missing.xlsx')
            self.assertEqual(values['latest_award'], '')
            self.assertEqual(values['legal_status'], '')
            self.assertTrue(any('could not read' in issue for issue in issues))
            values, issues = load_request_sources(prep, '', prep)
            self.assertTrue(any('Final_Code' in issue for issue in issues))
            self.assertTrue(any('query (2)' in issue for issue in issues))

    def test_missing_award_column_is_reported_for_purchase_reference(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); purchase = root / 'purchase.xlsx'; prep = root / 'prep.xlsx'
            book = Workbook(); sheet = book.active; sheet.title = 'query (2)'
            sheet.append(['ITEM_CODE', 'MPP & MSP', "Buyer\'s note", 'Remarks for ATA for Adhoc purchase.'])
            sheet.append(['001', 'm', 'b', 'j']); book.save(purchase); book.close()
            book = Workbook(); sheet = book.active; sheet.title = 'drug_master'
            sheet.append(['ITEM_CODE', 'LEGAL_STATUS', 'REMARKS', 'LABEL_UOM'])
            sheet.append(['001', 'POM', 'remark', 'TAB']); book.save(prep); book.close()
            values, issues = load_request_sources(prep, '001', purchase)
            self.assertEqual(values['latest_award'], '')
            self.assertEqual(issues, ['Purchase reference, query (2): missing column(s): Active & Latest GPO award.'])


if __name__ == '__main__': unittest.main()
