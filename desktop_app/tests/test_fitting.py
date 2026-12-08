"""Headless tests for dialog selection and fitting thread lifecycles."""
import os
import time
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication, QEvent, QTimer, Qt
from PySide6.QtWidgets import QApplication

from desktop_app.ui.main_window import MainWindow
from desktop_app.ui.fitting import MODEL_NAMES, FittingDialog
from desktop_app.mock_data import DRUGS
from forecast_core.models.weighted_arima_es import Cancelled


class FittingTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.window = MainWindow(); self.window.show(); self.window.navigate(5)
        self.window.fitting_controller.delay = 0.04
        self.app.processEvents()
        self.wait_for(lambda: not self.window.catalog_controller.busy)
        self.temp = tempfile.TemporaryDirectory()
        self.window.inputs.browser.root = Path(self.temp.name)
        self.window.catalog_dataset = str(Path(self.temp.name) / 'data.csv')
        self.window.catalog_keys = [drug.name for drug in DRUGS]
        def batch(operation, dataset, keys, output_dir, root, *, cancel, progress, model_type, settings=None, fitting_window=None):
            for i, key in enumerate(keys):
                if cancel(): raise Cancelled('Cancelled')
                time.sleep(self.window.fitting_controller.delay)
                if cancel(): raise Cancelled('Cancelled')
                progress(i + 1, len(keys))
            return {'successes': {key: 'artifact.json' for key in keys}, 'errors': {}}
        self.batch_patch = patch('forecast_core.storage.batch.run_batch', side_effect=batch)
        self.batch_patch.start()

    def tearDown(self):
        self.window.close()
        self.wait_for(lambda: not self.window.local_controller.busy)
        self.app.processEvents()
        self.batch_patch.stop()
        self.temp.cleanup()

    def wait_for(self, condition, timeout=2):
        deadline = time.monotonic() + timeout
        while not condition() and time.monotonic() < deadline:
            self.app.processEvents()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            time.sleep(0.005)  # Let the Python worker acquire the GIL.
        self.app.processEvents()

    def test_selection_search_select_all_and_cancel(self):
        w = self.window
        self.assertEqual(len(w.fitting.cards), 6)
        w.fitting.cards[MODEL_NAMES[4]].click(); self.app.processEvents()
        w.fitting_dialog.accept(); d = w.fitting_dialog
        self.assertFalse(d.run.isEnabled())
        d.search.setText("amoxicillin")
        self.assertEqual(sum(not d.list.item(i).isHidden() for i in range(d.list.count())), 1)
        d.select_all.click()
        self.assertEqual(len(d.selected_medications()), d.list.count())
        self.assertTrue(d.run.isEnabled())
        d.select_all.click(); self.assertEqual(len(d.selected_medications()), 0)
        d.search.setText("no match"); self.assertFalse(d.empty.isHidden())
        d.reject(); self.app.processEvents()
        self.assertFalse(w.local_controller.busy)

    def test_progress_completion_and_event_loop(self):
        w = self.window; w.fitting.cards[MODEL_NAMES[4]].click()
        w.fitting_dialog.accept(); d = w.fitting_dialog; d.select_all.click(); d.run.click()
        self.assertIsNone(w.fitting_dialog)
        self.assertTrue(w.local_controller.busy)
        self.assertFalse(w.fitting.cards[MODEL_NAMES[0]].isEnabled())
        ticked = []; QTimer.singleShot(10, lambda: ticked.append(True))
        self.wait_for(lambda: not w.local_controller.busy)
        self.assertTrue(ticked)
        self.assertFalse(w.local_controller.busy)
        self.assertEqual(w.fitting_toast.title.text(), "Completed")
        self.assertEqual(w.fitting_toast.progress.value(), 5)
        self.assertIn("completed", w.fitting.cards[MODEL_NAMES[4]].status_label.text())
        self.assertTrue(w.fitting.cards[MODEL_NAMES[0]].isEnabled())

    def test_cancel_and_close_with_running_thread(self):
        w = self.window; w.fitting_controller.delay = 0.25
        w.open_fitting_dialog(MODEL_NAMES[3]); w.fitting_dialog.accept(); d = w.fitting_dialog
        d.select_all.click(); d.run.click()
        w.fitting_toast.stop.click(); self.wait_for(lambda: not w.local_controller.busy)
        self.assertFalse(w.local_controller.busy)
        self.assertEqual(w.fitting_toast.title.text(), "Cancelled by user")
        w.open_fitting_dialog(MODEL_NAMES[1]); w.fitting_dialog.accept(); d = w.fitting_dialog
        d.select_all.click(); d.run.click()
        w.close(); self.wait_for(lambda: not w.isVisible())
        self.assertFalse(w.local_controller.busy)
        self.assertFalse(w.isVisible())

    def test_dialog_empty_list_and_responsive_grid(self):
        d = FittingDialog(self.window, MODEL_NAMES[0], [])
        self.assertFalse(d.run.isEnabled()); self.assertFalse(d.select_all.isEnabled())
        d.close()
        self.window.resize(740, 700); self.app.processEvents()
        self.assertLessEqual(self.window.fitting._columns, 2)

    def test_overlay_tracks_window_size(self):
        w = self.window
        w.open_fitting_dialog(MODEL_NAMES[3]); self.app.processEvents()
        dialog = w.fitting_dialog
        self.assertFalse(dialog.isWindow())
        self.assertEqual(dialog.geometry(), w.rect())
        w.showMaximized(); self.app.processEvents()
        self.assertEqual(dialog.geometry(), w.rect())
        w.showNormal(); w.resize(850, 700); self.app.processEvents()
        self.assertEqual(dialog.geometry(), w.rect())
        dialog.reject()

    def test_error_and_toast_dismissal(self):
        w = self.window
        w.fitting_controller.delay = "invalid delay"
        w.open_fitting_dialog(MODEL_NAMES[3]); w.fitting_dialog.accept(); d = w.fitting_dialog
        d.select_all.click(); d.run.click()
        self.wait_for(lambda: not w.local_controller.busy)
        self.assertEqual(w.fitting_toast.title.text(), "Fitting failed")
        self.assertIn("failed", w.fitting.cards[MODEL_NAMES[3]].status_label.text())
        w.fitting_toast.timer.start(10)
        self.wait_for(lambda: w.fitting_toast is None)
        self.assertIsNone(w.fitting_toast)

    def test_tuning_uses_same_cards_overlay_and_selection(self):
        w = self.window; w.navigate(4)
        self.assertEqual(list(w.tuning.cards), list(w.fitting.cards))
        w.tuning.cards[MODEL_NAMES[4]].click(); self.app.processEvents()
        d = w.fitting_dialog
        self.assertEqual(d.windowTitle(), "XGBoost settings")
        self.assertEqual(d.geometry(), w.rect())
        d.accept(); d = w.fitting_dialog
        self.assertFalse(d.run.isEnabled())
        d.search.setText("amoxicillin")
        self.assertEqual(sum(not d.list.item(i).isHidden() for i in range(d.list.count())), 1)
        d.select_all.click()
        self.assertEqual(len(d.selected_medications()), d.list.count())
        d.search.setText("no match"); self.assertFalse(d.empty.isHidden())
        d.reject(); self.assertFalse(w.local_controller.busy)

    def test_tuning_progress_is_isolated_and_blocks_concurrent_runs(self):
        w = self.window; w.navigate(4)
        w.tuning.cards[MODEL_NAMES[1]].click()
        w.fitting_dialog.accept(); d = w.fitting_dialog; d.select_all.click(); d.run.click()
        self.assertTrue(w.local_controller.busy)
        self.assertFalse(w.tuning.cards[MODEL_NAMES[0]].isEnabled())
        self.assertFalse(w.fitting.cards[MODEL_NAMES[0]].isEnabled())
        self.assertEqual(w.fitting_toast.title.text(), "Fine-tuning in progress")
        self.assertIn("Fine-tuning", w.fitting_toast.message.text())
        w.open_fitting_dialog(MODEL_NAMES[0]); self.assertIsNone(w.fitting_dialog)
        ticked = []; QTimer.singleShot(10, lambda: ticked.append(True))
        self.wait_for(lambda: not w.local_controller.busy)
        self.assertTrue(ticked)
        self.assertEqual(w.fitting_toast.title.text(), "Completed")
        self.assertEqual(w.fitting_toast.progress.value(), 5)
        self.assertEqual(w.tuning.cards[MODEL_NAMES[1]].status_label.text(), "Last run: completed")
        self.assertEqual(w.fitting.cards[MODEL_NAMES[1]].status_label.text(), "Ready")
        self.assertTrue(w.fitting.cards[MODEL_NAMES[0]].isEnabled())

    def test_tuning_cancellation_and_failure(self):
        w = self.window; w.fitting_controller.delay = 0.25
        w.open_tuning_dialog(MODEL_NAMES[3]); w.fitting_dialog.accept(); d = w.fitting_dialog
        d.select_all.click(); d.run.click(); w.fitting_toast.stop.click()
        self.wait_for(lambda: not w.local_controller.busy)
        self.assertEqual(w.fitting_toast.title.text(), "Cancelled by user")
        self.assertEqual(w.tuning.cards[MODEL_NAMES[3]].status_label.text(), "Last run: cancelled")
        w.fitting_controller.delay = "invalid delay"
        w.open_tuning_dialog(MODEL_NAMES[1]); w.fitting_dialog.accept(); d = w.fitting_dialog
        d.select_all.click(); d.run.click()
        self.wait_for(lambda: not w.local_controller.busy)
        self.assertEqual(w.fitting_toast.title.text(), "Fine-tuning failed")
        self.assertEqual(w.tuning.cards[MODEL_NAMES[1]].status_label.text(), "Last run: failed")


if __name__ == "__main__":
    unittest.main()
