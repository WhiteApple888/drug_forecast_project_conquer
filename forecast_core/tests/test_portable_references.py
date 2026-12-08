"""Exercise real model artifacts across warehouse relocation."""
import json
import shutil
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from forecast_core.storage import batch, forecast_results
from forecast_core.storage.warehouse_files import portable_reference
from forecast_core.tests.test_tsb import make_data


class PortableReferencesTest(unittest.TestCase):
    def test_relocated_warehouse_and_legacy_records(self):
        with tempfile.TemporaryDirectory() as directory:
            old = Path(directory) / 'old'; old.mkdir()
            data = old / 'consumption_data' / 'data.csv'; data.parent.mkdir()
            make_data(data)
            folder = old / 'model_parameters' / 'tsb'
            tuned = batch.run_batch('tuning', data, ['a'], folder, old, model_type='tsb')
            tune_path = Path(tuned['successes']['a'])
            tuning = json.loads(tune_path.read_text())
            self.assertEqual(tuning['dataset']['path'], 'consumption_data/data.csv')
            self.assertNotIn(str(old), (old / '.forecast_latest.json').read_text())

            # Simulate a legacy artifact and index saved on the old machine.
            tuning['dataset']['path'] = str(data); tune_path.write_text(json.dumps(tuning))
            index_path = old / '.forecast_latest.json'
            index = json.loads(index_path.read_text()); index['a']['tsb']['tuning'] = str(tune_path)
            index_path.write_text(json.dumps(index))
            relocated = Path(directory) / 'new'; shutil.copytree(old, relocated)
            new_data = relocated / 'consumption_data' / 'data.csv'
            new_folder = relocated / 'model_parameters' / 'tsb'
            fitted = batch.run_batch('fitting', new_data, ['a'], new_folder, relocated, model_type='tsb')
            fit_path = Path(fitted['successes']['a'])
            fit = json.loads(fit_path.read_text())
            self.assertEqual(fit['dataset']['path'], 'consumption_data/data.csv')
            self.assertTrue(fit['references']['Model_parametrs'].startswith('model_parameters/'))
            self.assertNotIn(str(old), (relocated / '.forecast_latest.json').read_text())
            self.assertNotIn(str(relocated), fit_path.read_text())

            # Legacy fitted index and dataset path remain usable after another move.
            fit['dataset']['path'] = str(data); fit_path.write_text(json.dumps(fit))
            index_path = relocated / '.forecast_latest.json'
            index = json.loads(index_path.read_text()); index['a']['tsb']['fitting'] = str(old / fit_path.relative_to(relocated))
            index_path.write_text(json.dumps(index))
            forecasts = batch.forecast_batch(relocated, 2, model_type='tsb')
            self.assertFalse(forecasts['errors'])
            saved = forecast_results.save_forecast(relocated, forecasts['successes'], timestamp=datetime(2026, 1, 1))
            record = forecast_results.load_forecast(saved)['a']
            self.assertEqual(record['dataset']['path'], 'consumption_data/data.csv')
            self.assertTrue(record['source_artifact'].startswith('model_parameters/'))
            self.assertNotIn(str(relocated), (relocated / '.forecast_results_latest.json').read_text())

            make_data(new_data, 53)
            mismatch = batch.run_batch('fitting', new_data, ['a'], new_folder, relocated, model_type='tsb', timestamp=datetime(2026, 1, 2))
            self.assertIn('differs', mismatch['errors']['a'])
            new_data.unlink()
            missing = batch.run_batch('fitting', new_data, ['a'], new_folder, relocated, model_type='tsb', timestamp=datetime(2026, 1, 3))
            self.assertIn('Cannot read dataset', missing['errors']['a'])
            (relocated / tune_path.relative_to(old)).unlink()
            missing_tune = batch.run_batch('fitting', new_data, ['a'], new_folder, relocated, model_type='tsb', timestamp=datetime(2026, 1, 4))
            self.assertIn('Cannot read', missing_tune['errors']['a'])
            self.assertTrue(data.is_file())

    def test_outside_paths_are_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / 'warehouse'; root.mkdir()
            for path in (Path(directory) / 'other.csv', '../other.csv', 'C:\\outside\\data.csv'):
                with self.subTest(path=path), self.assertRaisesRegex(ValueError, 'outside the warehouse'):
                    portable_reference(root, path)


if __name__ == '__main__': unittest.main()
