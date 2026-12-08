import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from PySide6.QtCore import QSettings, QTimer
from PySide6.QtWidgets import QApplication, QPlainTextEdit
from desktop_app.model_settings import ModelSettings
from desktop_app.ui.main_window import MainWindow


class RunAllTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.app = QApplication.instance() or QApplication([])

    def test_tuning_and_fitting_run_off_thread_and_show_summary(self):
        with tempfile.TemporaryDirectory() as directory:
            w = MainWindow(); w.show()
            end = time.monotonic() + 5
            while w.catalog_controller.busy and time.monotonic() < end: self.app.processEvents(); time.sleep(.005)
            w.model_settings = ModelSettings(QSettings(str(Path(directory) / 'settings.ini'), QSettings.Format.IniFormat))
            config = w.model_settings.load('tsb'); config['alphas'] = [.2]; w.model_settings.save('tsb', config)
            w.inputs.browser.root = Path(directory); w.catalog_dataset = str(Path(directory) / 'data.csv'); w.catalog_keys = ['a', 'b']
            captured = []
            def run(operation, dataset, root, models, settings, *, cancel, progress):
                captured.append((operation, models, settings))
                progress(0, 2, 'tsb', 'a'); time.sleep(.03); progress(1, 2, 'tsb', 'a')
                return {'successes': {('tsb', 'a'): 'file'}, 'errors': {('tsb', 'b'): 'missing artifact'}, 'unprocessed': [], 'cancelled': False}
            with patch('forecast_core.storage.batch.run_all', side_effect=run):
                for page in (w.tuning, w.fitting):
                    page.run_all.click(); self.assertTrue(w.local_controller.busy)
                    self.assertFalse(w.fitting.run_all.isEnabled())
                    tick = []
                    QTimer.singleShot(1, lambda: tick.append(True))
                    end = time.monotonic() + 5
                    while w.local_controller.busy and time.monotonic() < end: self.app.processEvents(); time.sleep(.005)
                    self.app.processEvents(); self.assertTrue(tick); self.assertFalse(w.local_controller.busy)
                    self.assertIn('missing artifact', w.run_all_summary.findChild(QPlainTextEdit).toPlainText())
                    w.run_all_summary.accept(); self.app.processEvents()
            self.assertEqual([x[0] for x in captured], ['tuning', 'fitting'])
            self.assertEqual(captured[0][2]['tsb']['alphas'], [.2]); self.assertEqual(captured[1][2]['tsb'], {'mode': 'all'})
            w.close(); self.app.processEvents()

if __name__ == '__main__': unittest.main()
