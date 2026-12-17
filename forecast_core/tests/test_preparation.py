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
        provenance = tables['consumption_provenance'].iloc[0]
        self.assertEqual(provenance['matched_codes'], '123')
        self.assertEqual(provenance['missing_codes'], '')

    def test_linked_master_rows_use_first_history_end_to_end(self):
        from forecast_core.preparation.model_data import prepare_model_data
        from forecast_core.models.weighted_arima_es import load_series

        # Final_Code order is B; A, but master order selects A. B's list also
        # includes C: it must not contribute C or count B a second time.
        master = pd.DataFrame([
            {'ITEM_CODE': 'A', 'ITEM_NAME': 'PHENTERMINE', 'Old_Code': '', 'New_Code': 'B'},
            {'ITEM_CODE': 'B', 'ITEM_NAME': 'PHENTERMINE', 'Old_Code': 'A', 'New_Code': 'C'},
            {'ITEM_CODE': 'C', 'ITEM_NAME': 'Other', 'Old_Code': '', 'New_Code': ''},
        ])
        pd.DataFrame([['S/N', 'Description', 'GPO Code (Generic)', 'SDD Code (Generic)', 'Remarks'],
                      [1, 'PHENTERMINE', 'B', 'A', '']]).to_excel(self.gpo, index=False, header=False)
        self.gsm.write_text('|Plant|Sloc|Movement T|Material Code|Material D|Qty|Pstng Date|Mat. doc.|Reason|Remarks|Receipient|\n'
                            '|TTSH PHD Plant|A|201|A|Drug|2-|15.01.2025|1|||x|\n'
                            '|TTSH PHD Plant|A|201|B|Drug|3-|15.01.2025|2|||x|\n'
                            '|TTSH PHD Plant|A|201|C|Drug|100-|15.01.2025|3|||x|\n', encoding='latin1')
        with patch('forecast_core.preparation.process_drug_master', return_value=master):
            tables, _ = prepare_data([self.gsm], self.master, self.gpo)
        audit = tables['consumption_provenance'].iloc[0]
        self.assertEqual((audit['master_source_row'], audit['master_item_code'], audit['item_codes']), (2, 'A', 'A;B'))
        self.assertEqual(tables['monthly_consumption'].iloc[0][pd.Timestamp('2025-01-01')], 5)
        workbook = self.path / 'prepared.xlsx'
        with pd.ExcelWriter(workbook) as writer:
            for name, frame in tables.items():
                frame.to_excel(writer, sheet_name=name, index=False)
        result = prepare_model_data(workbook, self.path / 'model')
        self.assertEqual(result['included_rows'], 1)
        series, _ = load_series(result['paths']['monthly'], '1-PHENTERMINE', min_months=1)
        self.assertEqual(series.tolist(), [5])
        self.assertTrue(series.index.is_unique)

        # A selected code absent from the source must not become an invented zero.
        self.gsm.write_text(self.gsm.read_text().replace('|TTSH PHD Plant|A|201|B|Drug|3-|15.01.2025|2|||x|\n', ''))
        with patch('forecast_core.preparation.process_drug_master', return_value=master):
            tables, _ = prepare_data([self.gsm], self.master, self.gpo)
        with pd.ExcelWriter(workbook) as writer:
            for name, frame in tables.items():
                frame.to_excel(writer, sheet_name=name, index=False)
        result = prepare_model_data(workbook, self.path / 'missing')
        self.assertEqual(result['included_rows'], 0)
        self.assertIn('Consumption data not found for code', str(result['issues']))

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

    def test_worker_records_late_failure_and_log_collision(self):
        from desktop_app.ui.data_preparation import PreparationWorker
        from desktop_app.run_logs import load_report
        output = str(self.path / 'output.xlsx')
        files = ([str(self.gsm)], str(self.master), str(self.gpo))
        with patch('desktop_app.run_logs.logs_directory', return_value=self.path / 'logs'), \
             patch('forecast_core.preparation.extract_historical_consumption', side_effect=RuntimeError('consumption broke')):
            for _ in range(2):
                worker = PreparationWorker(files, output); progress = []; finished = []
                worker.progress.connect(progress.append); worker.finished.connect(lambda *args: finished.append(args))
                worker.run()
                self.assertIn('Extracting historical consumption', progress)
                self.assertIn('consumption broke', finished[0][1])
        paths = sorted((self.path / 'logs').glob('*.json'))
        self.assertEqual(len(paths), 2)
        self.assertTrue(any(path.stem.endswith('_2') for path in paths))
        report = load_report(paths[0])
        self.assertEqual(report['validation_counts']['validated_rows'], 1)
        self.assertEqual(report['stages']['GPO processing and code validation']['status'], 'passed')
        self.assertEqual(report['stages']['Historical consumption extraction'], {'status': 'failed', 'error': 'consumption broke'})
        self.assertEqual(report['stages']['Workbook export']['status'], 'not reached')
        self.assertEqual(report['inputs']['gpo'], str(self.gpo))
        self.assertEqual(report['output'], output)

    def test_worker_reports_log_write_failure_without_losing_export(self):
        from desktop_app.ui.data_preparation import PreparationWorker
        worker = PreparationWorker(([str(self.gsm)], str(self.master), str(self.gpo)), str(self.path / 'output.xlsx'))
        warnings = []; results = []
        worker.log_warning.connect(warnings.append); worker.finished.connect(lambda *args: results.append(args))
        with patch('desktop_app.run_logs.save_report', side_effect=OSError('disk full')):
            worker.run()
        self.assertIn('disk full', warnings[0])
        self.assertEqual(results[0][1], '')
        self.assertTrue((self.path / 'output.xlsx').exists())

    def test_qt_worker_export_and_failure(self):
        app = QApplication.instance() or QApplication([])
        log_patch = patch("desktop_app.run_logs.logs_directory", return_value=self.path / "logs")
        log_patch.start(); self.addCleanup(log_patch.stop)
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
        self.assertEqual(page.toast.title.text(), 'Preparation complete')
        logs = list((self.path / 'logs').glob('*.json'))
        self.assertEqual(len(logs), 1)
        from desktop_app.run_logs import load_report
        report = load_report(logs[0])
        self.assertTrue(logs[0].name.startswith('data_prep_part1_'))
        self.assertTrue(all(stage['status'] == 'passed' for stage in report['stages'].values()))
        self.assertEqual(report['validation_counts']['validated_rows'], 1)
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
        self.assertEqual(page.toast.title.text(), 'Preparation failed')
        logs = list((self.path / 'logs').glob('*.json'))
        self.assertEqual(len(logs), 2)
        failure = next(load_report(path) for path in logs if load_report(path)['status'] == 'failed')
        self.assertEqual(failure['stages']['GSM reading and processing']['status'], 'failed')
        self.assertTrue(failure['stages']['GSM reading and processing']['error'])
        self.assertEqual(failure['validation_counts']['total_rows'], 'unavailable')
        self.assertEqual(failure['stages']['Workbook export']['status'], 'not reached')
        self.assertEqual(pd.read_excel(output, sheet_name='monthly_consumption').iloc[0, -1], 7)
        page.close()
