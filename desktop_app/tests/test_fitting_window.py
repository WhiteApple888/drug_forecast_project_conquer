import tempfile
import unittest
from pathlib import Path

from PySide6.QtCore import QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget
from desktop_app.model_settings import ModelSettings
from desktop_app.ui.model_settings import ModelSettingsDialog


class FittingWindowDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.app = QApplication.instance() or QApplication([])

    def test_persistence_validation_isolation_and_restore(self):
        with tempfile.TemporaryDirectory() as directory:
            path = str(Path(directory) / 'settings.ini')
            store = ModelSettings(QSettings(path, QSettings.Format.IniFormat))
            parent = QWidget(); parent.resize(500, 400); parent.show()
            dialog = ModelSettingsDialog(parent, 'tsb', 'TSB', store, tuning=False)
            dialog.show(); self.app.processEvents()
            self.assertTrue(dialog.all_months.isChecked())
            dialog.custom.setChecked(True)
            month, year = dialog.month_fields['start']
            month.setFocus(); month.setCurrentIndex(0); QTest.keyClick(month, Qt.Key.Key_Down)
            self.assertEqual(month.currentIndex(), 1)
            year.setFocus(); old_year = year.value(); QTest.keyClick(year, Qt.Key.Key_Up)
            self.assertEqual(year.value(), old_year + 1)
            for key, year, month in [('start', 2020, 1), ('end', 2025, 12)]:
                control, y = dialog.month_fields[key]; control.setCurrentIndex(month - 1); y.setValue(year)
            dialog.reject()
            reopened = ModelSettings(QSettings(path, QSettings.Format.IniFormat))
            expected = {'mode': 'custom', 'start': '2020-01', 'end': '2025-12'}
            self.assertEqual(reopened.load_fitting('tsb'), expected)
            self.assertEqual(reopened.load_fitting('random_forest'), {'mode': 'all'})
            self.assertEqual(reopened.load('tsb'), store.load('tsb'))
            dialog = ModelSettingsDialog(parent, 'tsb', 'TSB', reopened, tuning=False)
            dialog.show(); self.app.processEvents()
            self.assertTrue(dialog.custom.isChecked()); self.assertEqual(dialog.month_fields['start'][1].value(), 2020)
            dialog.month_fields['end'][1].setValue(2019); dialog.reject(); self.app.processEvents()
            self.assertTrue(dialog.isVisible()); self.assertIn('End month', dialog.status.text())
            self.assertEqual(reopened.load_fitting('tsb'), expected)
            dialog.restore_defaults(); self.assertEqual(reopened.load_fitting('tsb'), {'mode': 'all'})
            dialog.reject(); parent.close()

class FittingWorkerWindowTests(unittest.TestCase):
    def test_individual_worker_passes_window_and_reports_failures(self):
        from threading import Event
        from unittest.mock import patch
        from desktop_app.fitting import LocalForecastWorker
        window = {'mode': 'custom', 'start': '2020-01', 'end': '2021-12'}
        inputs = {'dataset': 'data.csv', 'keys': ['a', 'b'], 'root': '.', 'output_dir': '.', 'model_id': 'tsb', 'fitting_window': window}
        worker = LocalForecastWorker('batch_fit', inputs, Event()); outcomes = []; results = []
        worker.finished.connect(lambda *args: outcomes.append(args)); worker.result.connect(results.append)
        with patch('forecast_core.storage.batch.run_batch', return_value={'successes': {'a': 'saved'}, 'errors': {'b': 'missing months'}}) as run:
            worker.run()
        self.assertEqual(run.call_args.kwargs['fitting_window'], window)
        self.assertEqual(outcomes[0][0], 'error'); self.assertIn('missing months', outcomes[0][1])
        self.assertEqual(results[0]['successes'], {'a': 'saved'})
