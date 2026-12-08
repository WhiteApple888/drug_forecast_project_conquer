"""Activation of model artifacts through the same index used by batch runs."""
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from threading import Event
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtWidgets import QApplication

from desktop_app.ui.warehouse import WarehouseBrowser
from forecast_core.models import weighted_arima_es as model
from forecast_core.storage import batch


def artifact(key='drug', kind='tuning', tuning_ref=''):
    data = {
        'schema': 1, 'kind': kind, 'model_id': model.MODEL_ID,
        'dataset': {'gpo_key': key, 'sha256': 'a' * 64},
        'parameters': {'arima_order': [1, 0, 0], 'es': {'trend': None}, 'arima_weight': .4, 'es_weight': .6},
        'metrics': {'validation': {'ensemble': {'rmse': 1.0}}},
        'references': {'Model_parametrs': tuning_ref},
    }
    if kind == 'fitted':
        data.update(history=[1.0] * 48, last_month='2024-01-01')
    return data


class ArtifactTagTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.folder = self.root / 'model_parameters'
        self.folder.mkdir()
        self.tune_old = self.write('old-tuning.json', artifact())
        new_tuning = artifact(); new_tuning['parameters']['arima_order'] = [2, 0, 0]
        self.tune_new = self.write('new-tuning.json', new_tuning)
        self.fit_old = self.write('old-fitting.json', artifact(kind='fitted', tuning_ref=str(self.tune_old)))
        self.fit_new = self.write('new-fitting.json', artifact(kind='fitted', tuning_ref=str(self.tune_new)))
        self.other = self.write('other.json', artifact(key='other'))

    def tearDown(self):
        self.temp.cleanup()

    def write(self, name, value):
        path = self.folder / name
        path.write_text(json.dumps(value), encoding='utf-8')
        return path

    def wait(self, condition):
        end = time.monotonic() + 5
        while not condition() and time.monotonic() < end:
            self.app.processEvents()
            time.sleep(.005)
        self.app.processEvents()
        self.assertTrue(condition())

    def test_moved_model_artifact_remains_active_and_can_be_untagged(self):
        batch.toggle_active_artifact(self.root, self.tune_old)
        folder = self.folder / 'weighted_arima_es'
        folder.mkdir()
        moved = folder / self.tune_old.name
        self.tune_old.rename(moved)
        self.assertEqual(batch.latest(self.root, 'drug', 'tuning'), str(moved))
        self.assertEqual(batch.toggle_active_artifact(self.root, moved)['action'], 'untagged')
        self.assertEqual(batch.toggle_active_artifact(self.root, moved)['action'], 'tagged')

    def test_tag_older_file_updates_only_its_pointer_and_forecast_reads_it(self):
        for file in (self.tune_old, self.fit_old, self.other, self.tune_new, self.fit_new):
            batch.toggle_active_artifact(self.root, file)
        self.assertEqual(batch.latest(self.root, 'drug', 'tuning'), str(self.tune_new))
        self.assertEqual(batch.latest(self.root, 'drug', 'fitting'), str(self.fit_new))
        result = batch.toggle_active_artifact(self.root, self.tune_old)
        self.assertEqual(result['action'], 'tagged')
        self.assertIn('different tuning', result['warning'])
        self.assertEqual(batch.latest(self.root, 'drug', 'tuning'), str(self.tune_old))
        self.assertEqual(batch.latest(self.root, 'drug', 'fitting'), str(self.fit_new))
        self.assertEqual(batch.latest(self.root, 'other', 'tuning'), str(self.other))
        batch.toggle_active_artifact(self.root, self.fit_old)
        with patch.object(model, 'predict', side_effect=lambda item, horizon, **kw: item['references']['Model_parametrs']):
            result = batch.forecast_batch(self.root, 2)
        self.assertEqual(result['successes']['drug'], str(self.tune_old))
        batch.toggle_active_artifact(self.root, self.fit_old)
        self.assertEqual(batch.latest(self.root, 'drug', 'fitting'), '')
        self.assertEqual(batch.latest(self.root, 'drug', 'tuning'), str(self.tune_old))

    def test_fitting_uses_selected_tuning_and_records_exact_source(self):
        batch.toggle_active_artifact(self.root, self.tune_new)
        batch.toggle_active_artifact(self.root, self.tune_old)
        seen = []
        def fit(dataset, key, tuning, **kwargs):
            seen.append(tuning['parameters']['arima_order'])
            # An activation during a long fit must not rewrite its provenance.
            batch.toggle_active_artifact(self.root, self.tune_new)
            return artifact(kind='fitted')
        with patch.object(model, 'fit', side_effect=fit):
            result = batch.run_batch('fitting', self.root/'data.csv', ['drug'], self.folder, self.root)
        self.assertEqual(seen, [[1, 0, 0]])
        fitted = model.load_artifact(result['successes']['drug'], 'fitted')
        self.assertEqual(fitted['references']['Model_parametrs'], str(self.tune_old.relative_to(self.root)))
        self.assertEqual(batch.latest(self.root, 'drug', 'tuning'), str(self.tune_new))

    def test_corrupted_active_artifact_can_be_untagged(self):
        batch.toggle_active_artifact(self.root, self.tune_old)
        self.tune_old.write_text('{', encoding='utf-8')
        result = batch.toggle_active_artifact(self.root, self.tune_old)
        self.assertEqual(result['action'], 'untagged')
        self.assertEqual(batch.latest(self.root, 'drug', 'tuning'), '')

    def test_bad_artifacts_and_write_failure_do_not_change_index(self):
        batch.toggle_active_artifact(self.root, self.tune_old)
        original = (self.root / batch.INDEX).read_bytes()
        for name, bad in [('bad.json', {}), ('wrong.json', {**artifact(), 'model_id': 'unknown'}),
                          ('missing-key.json', {**artifact(), 'dataset': {'sha256': 'a'*64}}),
                          ('missing-params.json', {**artifact(), 'parameters': {}})]:
            path = self.write(name, bad)
            with self.assertRaises(model.ForecastError):
                batch.toggle_active_artifact(self.root, path)
            self.assertEqual((self.root / batch.INDEX).read_bytes(), original)
        corrupt = self.folder / 'corrupt.json'; corrupt.write_text('{', encoding='utf-8')
        with self.assertRaises(model.ForecastError): batch.toggle_active_artifact(self.root, corrupt)
        with patch.object(batch, '_write_index', side_effect=OSError('disk full')), self.assertRaises(OSError):
            batch.toggle_active_artifact(self.root, self.tune_new)
        self.assertEqual((self.root / batch.INDEX).read_bytes(), original)

    def test_warehouse_tag_badges_errors_and_restart(self):
        browser = WarehouseBrowser(self.root); browser.show()
        browser.open_category('Model Parameters')
        self.wait(lambda: browser.artifact_task is None)
        browser.toggle_tag(self.tune_new)
        self.assertFalse(browser.toggle_tag(self.fit_new))  # duplicate jobs are blocked
        self.wait(lambda: browser.artifact_task is None)
        self.assertTrue(browser.is_tagged(self.tune_new))
        self.assertIn('Activated tuning', browser.status.text())
        self.assertTrue(browser.rename_file(self.tune_new, 'changed.json'))
        self.tune_new = self.tune_new.with_name('changed.json')
        self.assertTrue(browser.is_tagged(self.tune_new))
        browser.toggle_tag(self.tune_old)
        self.wait(lambda: browser.artifact_task is None)
        self.assertTrue(browser.is_tagged(self.tune_old))
        self.assertFalse(browser.is_tagged(self.tune_new))
        browser.toggle_tag(self.fit_new); self.wait(lambda: browser.artifact_task is None)
        self.assertTrue(browser.is_tagged(self.fit_new))
        self.assertIn('different tuning', browser.status.text())
        browser.toggle_tag(self.fit_new); self.wait(lambda: browser.artifact_task is None)
        self.assertFalse(browser.is_tagged(self.fit_new))
        self.assertTrue(browser.is_tagged(self.tune_old))
        invalid = self.write('invalid.json', {'kind': 'invalid'})
        browser.toggle_tag(invalid); self.wait(lambda: browser.artifact_task is None)
        self.assertIn('Could not update model tag', browser.status.text())
        self.assertTrue(browser.is_tagged(self.tune_old))
        browser.close(); self.app.processEvents()
        reopened = WarehouseBrowser(self.root); reopened.open_category('Model Parameters')
        self.wait(lambda: reopened.artifact_task is None)
        self.assertTrue(reopened.is_tagged(self.tune_old))
        self.assertEqual(reopened.tagged_paths()['model_parameters'], [str(self.tune_old)])
        reopened.toggle_tag(self.tune_old); self.wait(lambda: reopened.artifact_task is None)
        self.assertFalse(reopened.is_tagged(self.tune_old))
        self.assertTrue(reopened.rename_file(self.tune_old, 'renamed.json'))
        reopened.close(); self.app.processEvents()


    def test_changing_active_fitting_clears_displayed_forecasts(self):
        from desktop_app.ui.main_window import MainWindow
        window = MainWindow(); window.show(); self.app.processEvents()
        browser = window.inputs.browser; browser.root = self.root
        window.forecast_results = {'drug': {'example': True}}
        window.forecast.local_result.show()
        browser.toggle_tag(self.fit_old)
        self.wait(lambda: browser.artifact_task is None)
        self.assertEqual(window.forecast_results, {})
        self.assertTrue(window.forecast.local_result.isHidden())
        window.close(); self.app.processEvents()

    def test_window_close_waits_for_running_tag_task(self):
        from desktop_app.ui.main_window import MainWindow
        started, release = Event(), Event()
        window = MainWindow(); window.show(); self.app.processEvents()
        browser = window.inputs.browser
        browser.root = self.root
        actual_toggle = batch.toggle_active_artifact
        def delayed(root, path):
            started.set()
            release.wait(5)
            return actual_toggle(root, path)
        with patch.object(batch, 'toggle_active_artifact', side_effect=delayed):
            browser.toggle_tag(self.tune_old)
            self.wait(started.is_set)
            window.close(); self.app.processEvents()
            self.assertTrue(window.isVisible())
            release.set()
            self.wait(lambda: not window.isVisible())
            self.assertIsNone(browser.artifact_task)
        self.assertEqual(batch.latest(self.root, 'drug', 'tuning'), str(self.tune_old))


if __name__ == '__main__':
    unittest.main()
