import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pandas as pd
from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import QApplication

from desktop_app.ui.contract_renewal import ContractRenewalPage, load_validated
from desktop_app.alert_inputs import load_consumption


class RenewalValidatedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_all_three_files_required_before_showing_medications(self):
        with tempfile.TemporaryDirectory() as directory:
            page = ContractRenewalPage(settings=QSettings(str(Path(directory) / 'settings.ini'), QSettings.Format.IniFormat))
            page.show(); self.app.processEvents()
            rows = [(('A', 'First', '', '', '', '', '', '', '', ''), '1')]
            page.file_loaded(None, 'validated', 'source.xlsx', rows, '')
            page.file_loaded(None, 'consumption', 'actual.csv', {}, '')
            self.assertTrue(page.files.isVisible())
            self.assertFalse(page.table_frame.isVisible())
            self.assertEqual(page.model.rowCount(), 0)
            page.file_loaded(None, 'past_12_months', 'bad.xlsx', None, 'Invalid report')
            self.assertTrue(page.files.isVisible())
            self.assertEqual(page.model.rowCount(), 0)
            page.file_loaded(None, 'past_12_months', 'report.xlsx', {'months': (), 'records': {}}, '')
            self.assertFalse(page.files.isVisible())
            self.assertTrue(page.table_frame.isVisible())
            self.assertEqual(page.model.rowCount(), 1)
            page.close()

    def test_report_can_be_selected_first(self):
        with tempfile.TemporaryDirectory() as directory:
            page = ContractRenewalPage(settings=QSettings(str(Path(directory) / 'settings.ini'), QSettings.Format.IniFormat))
            page.show(); self.app.processEvents()
            page.file_loaded(None, 'past_12_months', 'report.xlsx', {'months': (), 'records': {}}, '')
            page.file_loaded(None, 'consumption', 'actual.csv', {}, '')
            self.assertEqual(page.model.rowCount(), 0)
            page.file_loaded(None, 'validated', 'source.xlsx', [(('A', 'First', '', '', '', '', '', '', '', ''), '1')], '')
            self.assertEqual(page.model.rowCount(), 1)
            self.assertFalse(page.files.isVisible())
            page.close()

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
            self.assertEqual(page.table.horizontalHeader().logicalIndex(0), 2)
            self.assertEqual(page.model.headerData(2, Qt.Orientation.Horizontal), 'Final_Code')
            page.file_loaded(None, 'validated', str(path), rows, '')
            page.file_loaded(None, 'consumption', 'actual.csv', {}, '')
            page.file_loaded(None, 'past_12_months', 'report.xlsx', {'months': (), 'records': {}}, '')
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
            page.file_loaded(None, 'consumption', 'actual.csv', {}, '')
            page.file_loaded(None, 'past_12_months', 'report.xlsx', {'months': (), 'records': {}}, '')
            page.file_loaded(None, 'validated', 'bad.xlsx', None, 'Missing sheet')
            self.assertEqual(page.validated_path, 'good.xlsx')
            self.assertEqual(page.model.rowCount(), 1)
            page.close()

    def test_three_inputs_enable_details_and_reselection(self):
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
            page.file_loaded(None, 'consumption', str(actual), load_consumption(actual), '')
            self.assertTrue(page.files.isVisible())
            page.file_loaded(None, 'past_12_months', 'report.xlsx', {'months': (), 'records': {}}, '')
            self.assertFalse(page.files.isVisible())
            self.assertEqual(page.model.index(0, 6).data(), '100')
            self.assertEqual(page.model.rows[0][2]['percentage'], 20)
            page.open_files(); self.app.processEvents()
            self.assertEqual(set(page.files_overlay.labels), {'validated', 'consumption', 'past_12_months'})
            page.file_loaded(None, 'validated', 'bad.xlsx', None, 'Missing sheet')
            self.assertEqual(page.model.index(0, 6).data(), '100')
            self.assertEqual(page.model.rows[0][2]['percentage'], 20)
            page.files_overlay.reject(); page.close(); self.app.processEvents()

    def test_report_selection_and_reselection_do_not_change_renewal_data(self):
        with tempfile.TemporaryDirectory() as directory:
            page = ContractRenewalPage(settings=QSettings(str(Path(directory) / 'settings.ini'), QSettings.Format.IniFormat))
            report = str(Path(directory) / 'TTSH drugs 241226.xlsx')
            from openpyxl import Workbook
            book = Workbook(); book.active.append(['Plant', 'Material', 'Storage Loc.', 'CurrStkBal', 'O/S PO&SL']); book.save(report); book.close()
            with patch('desktop_app.ui.contract_renewal.QFileDialog.getOpenFileName', return_value=(report, '')):
                page.choose_file('past_12_months')
            from PySide6.QtTest import QTest
            for _ in range(200):
                self.app.processEvents()
                if not page.workers: break
                QTest.qWait(10)
            self.assertEqual(page.past_12_months_path, report)
            self.assertEqual(page.file_labels['past_12_months'].text(), Path(report).name)
            self.assertEqual(page.model.rowCount(), 0)
            self.assertFalse(page.workers)
            page.open_files(); self.app.processEvents()
            self.assertEqual(page.files_overlay.labels['past_12_months'].text(), Path(report).name)
            with patch('desktop_app.ui.contract_renewal.QFileDialog.getOpenFileName', return_value=('', '')):
                page.choose_file('past_12_months', page.files_overlay)
            self.assertEqual(page.past_12_months_path, report)
            page.files_overlay.reject(); page.close(); self.app.processEvents()


if __name__ == '__main__':
    unittest.main()
