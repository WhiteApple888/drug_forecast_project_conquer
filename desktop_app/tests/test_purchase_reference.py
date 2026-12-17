import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtWidgets import QApplication, QLabel
from openpyxl import Workbook, load_workbook

from desktop_app.purchase_reference import load_references, matching_references, medication_codes
from desktop_app.run_logs import make_report
from desktop_app.ui.pages import ForecastPage
from forecast_core.models.weighted_arima_es import load_series
from forecast_core.storage.forecast_results import save_forecast, load_forecast
from forecast_core.tests.test_forecast_results import result
from datetime import datetime


class PurchaseReferenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_code_propagates_and_workbook_survives_roundtrip(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            dataset = root / 'data.csv'
            dataset.write_text('GPO_Key,Date,Consumption,Final_Code\na,01/01/2024,2,0001-A\na,01/02/2024,3,0001-A\nb,01/01/2024,4,0002-B\nb,01/02/2024,5,0002-B\n')
            self.assertEqual(medication_codes(dataset), {'a': '0001-A', 'b': '0002-B'})
            _, source = load_series(dataset, 'a', min_months=2)
            self.assertEqual(source['final_code'], '0001-A')
            a, b = result('a'), result('b')
            a['dataset'] = {'final_code': '0001-A'}; b['dataset'] = {'final_code': '0002-B'}
            path = save_forecast(root, {'a': a, 'b': b})
            loaded = load_forecast(path)
            self.assertEqual(loaded['b']['dataset']['final_code'], '0002-B')
            book = load_workbook(path, read_only=True)
            for sheet in (book['Model_Summary'], book['Values']):
                rows = list(sheet.values); index = rows[0].index('Final_Code')
                self.assertTrue(all(row[index] == {'a': '0001-A', 'b': '0002-B'}[row[0]] for row in rows[1:]))
            book.close()
            report = make_report('tuning', datetime.now().astimezone(), ['tsb'], ['a', 'b'], {'successes': {'a': 'a.json'}, 'errors': {'b': 'error'}, 'codes': {'a': '0001-A', 'b': '0002-B'}})
            self.assertEqual([r['final_code'] for r in report['outcomes']], ['0001-A', '0002-B'])

    def test_matches_multiple_codes_and_updates_selected_card(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp) / 'existing_contract'; folder.mkdir()
            book = Workbook(); sheet = book.active
            sheet.append(['ITEM_CODE', 'MPP & MSP', "Buyer's note"])
            sheet.append(['001-A', 'MPP 10; MSP 20', 'First note'])
            sheet.append(['002-B', None, 'Second note'])
            book.save(folder / 'Purchase & Award reference.xlsx'); book.close()
            refs = load_references(temp)
            self.assertEqual([r['code'] for r in matching_references('001-A; 002-B', refs)], ['001-A', '002-B'])
            page = ForecastPage(); page.references = refs; page.show()
            a, b = result('a'), result('b')
            a['dataset'] = {'final_code': '001-A'}; b['dataset'] = {'final_code': '002-B'}
            a['split'] = {'validation_start': '2023-01-01', 'validation_end': '2023-12-01'}
            page.set_local_result(a); self.app.processEvents()
            self.assertEqual(page.local_validation_period.text(), '2023-01-01 to 2023-12-01')
            self.assertEqual(page.local_code.text(), 'Final_Code: 001-A')
            self.assertLess(page.layout.indexOf(page.local_result), page.layout.indexOf(page.reference_card))
            first_row = page.reference_rows.itemAt(0).widget()
            self.assertEqual([x.text() for x in first_row.findChildren(QLabel) if x.objectName() == 'referenceValue'], ['MPP 10; MSP 20', 'First note'])
            self.assertTrue(page.local_table.isHidden())
            page.local_grid_toggle.click(); self.assertFalse(page.local_table.isHidden())
            page.local_grid_toggle.click(); self.assertTrue(page.local_table.isHidden())
            page.set_local_result(b)
            self.assertEqual(page.local_validation_period.text(), 'Validation dates unavailable')
            self.assertEqual(page.local_code.text(), 'Final_Code: 002-B')
            second_row = page.reference_rows.itemAt(0).widget()
            self.assertEqual([x.text() for x in second_row.findChildren(QLabel) if x.objectName() == 'referenceValue'], ['—', 'Second note'])
            self.assertIn('002-B', second_row.findChild(QLabel, 'referenceCode').text())
            b['dataset']['final_code'] = '001-A; 002-B'; page.set_local_result(b)
            self.assertEqual(page.reference_rows.count(), 2)
            for index, expected in enumerate((('001-A', 'First note'), ('002-B', 'Second note'))):
                row = page.reference_rows.itemAt(index).widget()
                self.assertIn(expected[0], row.findChild(QLabel, 'referenceCode').text())
                self.assertEqual(row.findChildren(QLabel, 'referenceValue')[1].text(), expected[1])
            b['dataset']['final_code'] = 'missing'; page.set_local_result(b)
            self.assertIn('No matching', page.reference_rows.itemAt(0).widget().text())
            page.close()

    def test_real_workbook_match(self):
        root = Path(__file__).resolve().parents[1]
        matches = matching_references('0053-05-064-R', load_references(root))
        self.assertTrue(matches)
        self.assertIn('Change code from 0053-14-016-R', matches[0]['notes'])
