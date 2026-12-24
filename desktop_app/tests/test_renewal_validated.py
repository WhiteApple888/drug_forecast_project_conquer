import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import tempfile
import unittest
from pathlib import Path

import pandas as pd
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

from desktop_app.ui.contract_renewal import ContractRenewalPage, load_validated
from desktop_app.alert_inputs import load_consumption


class RenewalValidatedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_sheet_rows_missing_values_and_detail_tabs(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'source.xlsx'
            with pd.ExcelWriter(path) as writer:
                pd.DataFrame({'S/N': [1, 2], 'SP Int No.': ['A', 'B'],
                              'Description': ['First', 'Second'],
                              'Approx. Contract Duration\n(Month)': [12, None],
                              'Validation_Action': ['USE_SDD_CODE', None]}).to_excel(writer, sheet_name='gpo_validated', index=False)
                pd.DataFrame({'Description': ['Wrong sheet']}).to_excel(writer, sheet_name='other', index=False)
            rows = load_validated(path)
            page = ContractRenewalPage(settings=QSettings(str(Path(directory) / 'settings.ini'), QSettings.Format.IniFormat))
            page.resize(1000, 700); page.show(); self.app.processEvents()
            page.file_loaded(None, 'validated', str(path), rows, '')
            self.assertEqual(page.model.rowCount(), 2)
            self.assertEqual(page.model.columnCount(), 10)
            self.assertEqual(page.model.index(0, 4).data(), '12')
            self.assertEqual(page.model.index(1, 3).data(), '-')
            self.assertEqual(page.model.index(0, 1).data(), 'First')
            page.search.setText('second')
            self.assertEqual(page.proxy.rowCount(), 1)
            page.open_row(page.proxy.index(0, 0)); self.app.processEvents()
            overlay = page.overlay
            self.assertEqual(overlay.surface.size(), page.window().size())
            self.assertEqual([overlay.tabs.tabText(i) for i in range(overlay.tabs.count())], ['Graph', 'Request Form'])
            overlay.tabs.setCurrentIndex(1)
            self.assertEqual(overlay.tabs.currentIndex(), 1)
            overlay.reject(); page.close()
            self.app.processEvents()

    def test_final_code_preserves_text_and_zero_format(self):
        from openpyxl import Workbook
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'source.xlsx'
            book = Workbook(); sheet = book.active; sheet.title = 'gpo_validated'
            sheet.append(['Description', 'Final_Code'])
            sheet.append(['First', 12]); sheet['B2'].number_format = '0000'
            sheet.append(['Second', '0001; 0020'])
            book.save(path); book.close()
            rows = load_validated(path)
            self.assertEqual(rows[0][0][2], '0012')
            self.assertEqual(rows[1][0][2], '0001; 0020')

    def test_failed_replacement_preserves_rows(self):
        with tempfile.TemporaryDirectory() as directory:
            page = ContractRenewalPage(settings=QSettings(str(Path(directory) / 'settings.ini'), QSettings.Format.IniFormat))
            rows = [(('A', 'First', '', '', '', '', '', '', '', ''), '1')]
            page.file_loaded(None, 'validated', 'good.xlsx', rows, '')
            page.file_loaded(None, 'validated', 'bad.xlsx', None, 'Missing sheet')
            self.assertEqual(page.validated_path, 'good.xlsx')
            self.assertEqual(page.model.rowCount(), 1)
            page.close()

    def test_two_inputs_enable_details_and_reselection(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / 'preparation.xlsx'
            actual = Path(directory) / 'actual.csv'
            with pd.ExcelWriter(source) as writer:
                pd.DataFrame({'S/N': [1], 'SP Int No.': ['A'], 'Description': ['First'],
                              'Approx. Contract Period': ['2026'], 'Qty Required': [100]}).to_excel(writer, sheet_name='gpo_validated', index=False)
            actual.write_text('GPO_Key,Date,Consumption\n1-First,01/01/2026,12\n')
            page = ContractRenewalPage(settings=QSettings(str(Path(directory) / 'settings.ini'), QSettings.Format.IniFormat))
            page.show(); self.app.processEvents()
            page.set_forecasts({'tsb': {'1-First': {'dates': ['2026-01-01'], 'values': [10],
                'split': {'validation_start': '2025-01-01', 'validation_end': '2025-12-01'},
                'metrics': {'validation': {'tsb': {'rmse': 1}}}}}})
            page.file_loaded(None, 'validated', str(source), load_validated(source), '')
            self.assertTrue(page.files.isVisible())
            self.assertEqual(page.model.index(0, 6).data(), '100')
            page.file_loaded(None, 'consumption', str(actual), load_consumption(actual), '')
            self.assertFalse(page.files.isVisible())
            self.assertEqual(page.model.rows[0][2]['percentage'], 20)
            page.open_files(); self.app.processEvents()
            self.assertEqual(set(page.files_overlay.labels), {'validated', 'consumption'})
            page.file_loaded(None, 'validated', 'bad.xlsx', None, 'Missing sheet')
            self.assertEqual(page.model.index(0, 6).data(), '100')
            self.assertEqual(page.model.rows[0][2]['percentage'], 20)
            page.files_overlay.reject(); page.close(); self.app.processEvents()


if __name__ == '__main__':
    unittest.main()
