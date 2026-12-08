import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import pandas as pd
from PySide6.QtWidgets import QApplication
from forecast_core.preparation import prepare_data
from forecast_core.preparation.gsm import process_raw_data
from forecast_core.preparation.gpo import validate_drug_codes
from forecast_core.preparation.consumption import extract_historical_consumption
from desktop_app.ui.data_preparation import DataPreparationPage


class PreparationTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name)
        self.gsm = self.path / 'gsm.txt'
        self.gsm.write_text('|Plant|Sloc|Movement T|Material Code|Material D|Qty|Pstng Date|Mat. doc.|Reason|Remarks|Receipient|\n|TTSH PHD Plant|A|201|123|Drug|10-|15.01.2025|1|||x|\n|TTSH PHD Plant|A|201|123|Drug|3|16.01.2025|2|||x|\n', encoding='latin1')
        self.master = self.path / 'master.xlsx'
        pd.DataFrame([{'ITEM_CODE':'123', 'ITEM_NAME':'Drug', 'REMARKS':''}]).to_excel(self.master, index=False)
        self.gpo = self.path / 'gpo.xlsx'
        pd.DataFrame([['S/N','Description','GPO Code (Generic)','SDD Code (Generic)','Remarks'], [1,'Drug','123',None,'']]).to_excel(self.gpo, index=False, header=False)

    def test_complete_workflow_and_month_start(self):
        tables, summary = prepare_data([self.gsm], self.master, self.gpo)
        self.assertEqual(summary['validated_rows'], 1)
        month = tables['monthly_consumption']
        self.assertEqual(month.iloc[0][pd.Timestamp('2025-01-01')], 7)
        self.assertEqual(tables['gpo_validated'].iloc[0]['Final_Code'], '123')

    def test_invalid_and_missing_input(self):
        with self.assertRaises(ValueError):
            prepare_data([], self.master, self.gpo)
        self.gsm.write_text('not GSM')
        with self.assertRaisesRegex(ValueError, 'No GSM records'):
            prepare_data([self.gsm], self.master, self.gpo)

    def test_validation_unresolved_codes(self):
        gpo = pd.DataFrame([{'S/N':1,'Description':'A','GPO Code':None,'SDD Code':None}, {'S/N':2,'Description':'B','GPO Code':'bad','SDD Code':None}])
        result = validate_drug_codes(gpo, pd.DataFrame({'ITEM_CODE':['123']}))
        self.assertEqual(result['summary']['update_gpo_form_needed'], 1)
        self.assertEqual(result['summary']['update_master_needed'], 1)

    def test_repeated_codes_are_not_double_counted(self):
        combined = pd.DataFrame([{'drug_master_key': 'k', 'Item_Code_Combined': '123;123'}])
        pivot = pd.DataFrame([{'Material Code': '123', 'Material D': 'Drug', '2025-01': 7}])
        result = extract_historical_consumption(combined, pivot, 'monthly')
        self.assertEqual(result.loc[0, '2025-01'], 7)

    def test_invalid_date_range(self):
        with self.assertRaisesRegex(ValueError, 'Start date'):
            prepare_data([self.gsm], self.master, self.gpo, start_date='2025-02-01', end_date='2025-01-01')

    def test_qt_worker_export_and_failure(self):
        app = QApplication.instance() or QApplication([])
        page = DataPreparationPage()
        page.files = [[str(self.gsm)], [str(self.master)], [str(self.gpo)]]
        output = str(self.path / 'output.xlsx')
        with patch('desktop_app.ui.data_preparation.QFileDialog.getSaveFileName', return_value=(output, '')):
            page.start_preparation()
        deadline = time.monotonic() + 15
        while page.thread is not None and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(.01)
        self.assertIsNone(page.thread)
        self.assertIn('Saved', page.status.text())
        self.assertEqual(pd.read_excel(output, sheet_name='monthly_consumption').iloc[0, -1], 7)
        page.files[0] = [str(self.path / 'missing.txt')]
        with patch('desktop_app.ui.data_preparation.QFileDialog.getSaveFileName', return_value=(output, '')):
            page.start_preparation()
        deadline = time.monotonic() + 15
        while page.thread is not None and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(.01)
        self.assertIsNone(page.thread)
        self.assertIn('failed', page.status.text())
        self.assertEqual(pd.read_excel(output, sheet_name='monthly_consumption').iloc[0, -1], 7)
        page.close()
