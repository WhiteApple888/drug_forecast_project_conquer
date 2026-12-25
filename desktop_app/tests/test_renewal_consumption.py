import tempfile
import unittest
from pathlib import Path
from openpyxl import Workbook
from desktop_app.renewal_consumption import load_report, summarize


class ConsumptionReportTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.path = Path(self.temp.name) / 'report.xlsx'
        self.book = Workbook(); self.sheet = self.book.active
        self.headers = ['S/N', 'Plant', 'Material', 'Storage Loc.'] + [f'{m} {y}' for m, y in [('Oct', 25), ('Nov', 25), ('Dec', 25), ('Jan', 26), ('Feb', 26), ('Mar', 26), ('Apr', 26), ('May', 26), ('Jun', 26), ('Jul', 26), ('Aug', 26), ('Sept', 26)]] + ['AvgMthQty', 'CurrStkBal', 'O/S PO&SL']
        self.sheet.append(['Report title']); self.sheet.append(self.headers)

    def tearDown(self): self.book.close(); self.temp.cleanup()

    def read(self):
        self.book.save(self.path)
        return load_report(self.path)

    def test_codes_locations_zero_months_and_periods(self):
        self.sheet.append([1, 'A', '001', 'X'] + [0]*6 + [6]*6 + [999, 10, 2])
        self.sheet.append([2, 'A', '001', 'Y'] + [0]*12 + [999, 5, 3])
        self.sheet.append(self.headers)
        self.sheet.append([3, 'B', '02-A', 'Z'] + [12]*12 + [999, 7, 4])
        self.sheet.append([4, 'B', '0010', 'Z'] + [100]*12 + [999, 100, 100])
        result = summarize(self.read(), ' 001 ;02-A; 001;; ')
        self.assertEqual((result['stock'], result['po']), ('22', '9'))
        self.assertEqual(result['averages'][6], ('18', 'Apr 2026 – Sep 2026', ''))
        self.assertEqual(result['averages'][12], ('15', 'Oct 2025 – Sep 2026', ''))
        self.assertEqual(summarize(self.read(), 'missing')['stock'], None)
        self.assertIn('No matching', summarize(self.read(), 'missing')['reason'])
        self.assertIn('No consumption report', summarize(None, '001')['reason'])

    def test_missing_values_are_not_zero(self):
        self.sheet.append([1, 'A', '001', 'X'] + [None] + [0]*11 + [0, None, 0])
        result = summarize(self.read(), '001')
        self.assertIsNone(result['stock']); self.assertEqual(result['po'], '0')
        self.assertEqual(result['averages'][6][0], '0')
        self.assertIsNone(result['averages'][12][0]); self.assertIn('Missing', result['averages'][12][2])

    def test_missing_month_column(self):
        self.sheet.delete_cols(5)
        self.sheet.append([1, 'A', '001', 'X'] + [0]*11 + [0, 1, 2])
        result = summarize(self.read(), '001')
        self.assertIsNone(result['averages'][6][0]); self.assertIn('12 consecutive', result['averages'][12][2])

class ConsumptionPanelTests(unittest.TestCase):
    def test_request_completion_toast_is_visible_in_forecast_detail(self):
        import os
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        from unittest.mock import patch
        from PySide6.QtCore import QSettings
        from PySide6.QtWidgets import QApplication
        from desktop_app.ui.contract_renewal import ContractRenewalPage
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp, patch('desktop_app.ui.request_form.QThreadPool.globalInstance'):
            page = ContractRenewalPage(settings=QSettings(str(Path(tmp) / 'settings.ini'), QSettings.Format.IniFormat))
            page.resize(1200, 800); page.show()
            rows = [(('A', 'First', '001', '', '', '', '', '', '', ''), '1')]
            page.file_loaded(None, 'validated', 'source.xlsx', rows, '')
            page.file_loaded(None, 'consumption', 'actual.csv', {}, '')
            page.file_loaded(None, 'past_12_months', 'report.xlsx', {'months': (), 'records': {}}, '')
            page.open_row(page.proxy.index(0, 0)); app.processEvents()
            overlay = page.overlay; form = overlay.request_form
            overlay.tabs.setCurrentWidget(form)
            path = Path(tmp) / 'request.json'
            with patch('desktop_app.ui.request_form.QFileDialog.getSaveFileName', return_value=(str(path), '')):
                self.assertTrue(form.save())
            app.processEvents()
            toast = overlay.request_toast
            self.assertTrue(toast.isVisible()); self.assertIs(toast.parentWidget(), overlay.surface)
            self.assertEqual(toast.objectName(), 'fittingToast')
            self.assertEqual((toast.title.text(), toast.message.text()), ('Request saved', 'request.json'))
            self.assertTrue(toast.timer.isActive())
            from PySide6.QtTest import QTest
            QTest.qWait(220)
            self.assertAlmostEqual(toast.graphicsEffect().opacity(), 1.0, places=2)
            self.assertTrue(overlay.surface.rect().contains(toast.geometry()))
            with patch('desktop_app.ui.request_form.QFileDialog.getOpenFileName', return_value=(str(path), '')):
                overlay.load_request()
            app.processEvents()
            self.assertEqual(overlay.request_toast.title.text(), 'Request loaded')
            self.assertIsNot(overlay.request_toast, toast)
            self.assertTrue(overlay.request_toast.isVisible())
            self.assertIs(overlay.tabs.currentWidget(), form)
            overlay.request_toast.timer.start(1)
            QTest.qWait(20)
            self.assertIsNone(overlay.request_toast)
            overlay.reject(); page.close(); app.processEvents()

    def test_averages_next_to_stock_follow_each_medication_and_report(self):
        import os
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        from decimal import Decimal
        from unittest.mock import patch
        from PySide6.QtCore import QSettings
        from PySide6.QtWidgets import QApplication
        from desktop_app.ui.contract_renewal import ContractRenewalPage
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp, patch('desktop_app.ui.request_form.QThreadPool.globalInstance'):
            page = ContractRenewalPage(settings=QSettings(str(Path(tmp) / 'settings.ini'), QSettings.Format.IniFormat))
            page.resize(1500, 900); page.show(); app.processEvents()
            rows = [(('A', 'First', '001', '', '', '', '', '', '', ''), '1'),
                    (('B', 'Second', '002', '', '', '', '', '', '', '', ''), '2')]
            page.file_loaded(None, 'validated', 'source.xlsx', rows, '')
            page.file_loaded(None, 'consumption', 'actual.csv', {}, '')
            page.file_loaded(None, 'past_12_months', 'empty.xlsx', {'months': (), 'records': {}}, '')
            page.open_row(page.proxy.index(0, 0)); app.processEvents()
            self.assertEqual(page.overlay.load_request_button.objectName(), 'historyButton')
            panel = page.overlay.panels[0]
            table = panel.average_table
            self.assertEqual(table.item(0, 0).text(), 'Latest 6 months')
            self.assertEqual(table.item(1, 0).text(), 'Latest 12 months')
            self.assertEqual(table.item(0, 1).text(), '-')
            self.assertEqual([panel.stock_table.item(0, col).text() for col in range(8)], ['-', '0', '-', '0', '-', '-', '-', '-'])
            self.assertIn('No matching', panel.average_status.text())
            self.assertIs(panel.stock_table.parentWidget(), table.parentWidget())
            self.assertLess(panel.stock_table.x(), table.x())
            months = tuple(range(24309, 24321))
            def record(n): return {'stock': Decimal(n), 'po': Decimal(0), 'months': {m: Decimal(n) for m in months}, 'bad': set()}
            report = {'months': months, 'records': {'001': record(5), '002': record(9)}}
            page.file_loaded(None, 'past_12_months', 'report.xlsx', report, '')
            self.assertEqual([table.item(row, 1).text() for row in (0, 1)], ['5.00', '5.00'])
            self.assertFalse(panel.average_status.text())
            report['records']['001']['months'][months[-1]] = Decimal('6')
            page.file_loaded(None, 'past_12_months', 'report.xlsx', report, '')
            self.assertEqual(table.item(0, 1).text(), '5.17')
            self.assertEqual(report['records']['001']['months'][months[-1]], Decimal('6'))
            report['records']['001'] = record('44271.67')
            page.file_loaded(None, 'past_12_months', 'report.xlsx', report, '')
            self.assertEqual([table.item(row, 1).text() for row in (0, 1)], ['44,271.67', '44,271.67'])
            page.overlay.add_panel(page.by_code['2-Second'])
            other = page.overlay.panels[-1]
            self.assertEqual([other.average_table.item(row, 1).text() for row in (0, 1)], ['9.00', '9.00'])
            report = {'months': months, 'records': {'002': record(12)}}
            page.file_loaded(None, 'past_12_months', 'replacement.xlsx', report, '')
            self.assertEqual(table.item(0, 1).text(), '-')
            self.assertIn('No matching', panel.average_status.text())
            self.assertEqual(other.average_table.item(0, 1).text(), '12.00')
            page.overlay.reject(); page.close(); app.processEvents()
