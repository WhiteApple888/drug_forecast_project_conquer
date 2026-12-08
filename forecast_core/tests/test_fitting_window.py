import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch
import pandas as pd
from forecast_core.models import tsb
from forecast_core.storage import batch
from forecast_core.tests.test_tsb import make_data
from forecast_core.training.fitting import select, validate


class FittingWindowTests(unittest.TestCase):
    def test_validation_and_selection(self):
        series = pd.Series(range(6), index=pd.date_range('2020-01-01', periods=6, freq='MS'))
        with self.assertRaisesRegex(ValueError, 'End month'): validate({'mode': 'custom', 'start': '2020-06', 'end': '2020-01'})
        with self.assertRaisesRegex(ValueError, 'unavailable'): select(series, {'mode': 'custom', 'start': '2019-12', 'end': '2020-02'}, 2)
        with self.assertRaisesRegex(ValueError, 'missing'): select(series.drop(series.index[2]), {'mode': 'custom', 'start': '2020-01', 'end': '2020-05'}, 2)
        with self.assertRaisesRegex(ValueError, 'at least'): select(series, {'mode': 'custom', 'start': '2020-01', 'end': '2020-01'}, 2)
        self.assertEqual(len(select(series.drop(series.index[0]), {'mode': 'custom', 'start': '2020-02', 'end': '2020-06'}, 2)), 5)

    def test_real_fit_metadata_provenance_and_forecast(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); data = root/'data.csv'; make_data(data)
            tune = tsb.tune(data, 'a')
            window = {'mode': 'custom', 'start': '2021-02', 'end': '2022-04'}
            artifact = tsb.fit(data, 'a', tune, fitting_window=window)
            self.assertEqual(len(artifact['history']), 15)
            self.assertEqual(artifact['fitting_window'], {'mode':'custom', 'selection': window, 'start':'2021-02-01', 'end':'2022-04-01'})
            self.assertEqual(tsb.predict(artifact, 2)['dates'], ['2022-05-01', '2022-06-01'])
            legacy = tsb.fit(data, 'a', tune); legacy.pop('fitting_window')
            self.assertEqual(len(tsb.predict(legacy, 1)['values']), 1)
            data.write_text(data.read_text() + '\n')
            with self.assertRaisesRegex(ValueError, 'differs'): tsb.fit(data, 'a', tune, fitting_window=window)

    def test_individual_batch_fits_selected_months_and_continues_after_error(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); data = root/'data.csv'; make_data(data)
            folder = root/'model_parameters'/'tsb'
            tuned = batch.run_batch('tuning', data, ['a'], folder, root, model_type='tsb')
            self.assertIn('a', tuned['successes'])
            window = {'mode': 'custom', 'start': '2021-01', 'end': '2021-12'}
            result = batch.run_batch('fitting', data, ['b', 'a'], folder, root, model_type='tsb', fitting_window=window)
            self.assertIn('No latest tuning', result['errors']['b'])
            fitted = tsb.load_artifact(result['successes']['a'], 'fitted')
            self.assertEqual(fitted['fitting_window']['selection'], window)
            self.assertEqual(str(root / fitted['references']['Model_parametrs']), tuned['successes']['a'])
            self.assertEqual(batch.forecast_batch(root, 1, model_type='tsb')['successes']['a']['dates'], ['2022-01-01'])

    def test_batch_errors_and_run_all_windows_and_cancellation(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); data = root/'data.csv'; make_data(data)
            windows = {'tsb': {'mode':'custom','start':'2020-01','end':'2020-02'}, 'willemain_bootstrap': {'mode':'all'}}
            seen = []
            def fake_fit(path, key, tuning, *, cancel, fitting_window):
                seen.append((tuning['model_id'], key, fitting_window)); return {**tuning, 'kind':'fitted'}
            from contextlib import ExitStack
            with ExitStack() as stack:
                stack.enter_context(patch.object(batch, 'latest', side_effect=lambda root, key, kind, model: model if key == 'a' else ''))
                stack.enter_context(patch.object(batch, '_update'))
                for model_id in windows:
                    adapter = batch.MODELS[model_id]
                    stack.enter_context(patch.object(adapter, 'load_artifact', return_value={'model_id': model_id}))
                    stack.enter_context(patch.object(adapter, 'save_artifact'))
                    stack.enter_context(patch.object(adapter, 'fit', side_effect=fake_fit))
                result = batch.run_all('fitting', data, root, list(windows), windows)
            self.assertEqual(len(result['successes']), 2); self.assertEqual(len(result['errors']), 2)
            self.assertEqual([x[2] for x in seen], list(windows.values()))
            calls = []
            def progress(count, total, model_id, key): calls.append(count)
            result = batch.run_all('fitting', data, root, list(windows), windows, cancel=lambda: bool(calls), progress=progress)
            self.assertTrue(result['cancelled']); self.assertEqual(len(result['unprocessed']), 4)
