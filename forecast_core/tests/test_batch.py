import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

import pandas as pd

from forecast_core.storage.batch import (
    artifact_filename,
    forecast_batch,
    latest,
    medication_keys,
    resolve_references,
    run_batch,
)


class BatchTest(unittest.TestCase):
    def test_filename(self):
        stamp = datetime(2026, 12, 6, 23, 24)
        self.assertEqual(artifact_filename('130.0-BISACODYL 10MG SUPP', 'tuning', stamp), '130.0-BISACODYL 10MG SUPP_weighted_arima_es_tuning_20261206_23_24.json')
        self.assertEqual(artifact_filename('a/b', 'fitting', stamp), 'a_b_weighted_arima_es_fitting_20261206_23_24.json')

    def test_reference_resolution(self):
        import json
        with tempfile.TemporaryDirectory() as d:
            root = Path(d); folder = root/'consumption_data'; folder.mkdir(); data = folder/'data.csv'; data.write_text('GPO_Key\na\n')
            self.assertEqual(resolve_references(root, data, 'a'), {'Monthly artifacts': '', 'Model_parametrs': ''})
            (root/'.warehouse_tags.json').write_text(json.dumps(['consumption_data/data.csv']))
            self.assertEqual(resolve_references(root, data, 'a')['Monthly artifacts'], str(data.resolve()))

    def test_multi_and_fitting_forecast(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d); data = root/'data.csv'
            pd.DataFrame({'GPO_key': ['a', 'b', 'c']}).to_csv(data, index=False)
            self.assertEqual(medication_keys(data), ['a', 'b', 'c'])
            def fake_tune(path, key, **kwargs):
                return {'schema': 1, 'kind': 'tuning', 'model_id': 'weighted_arima_es', 'dataset': {'gpo_key': key}}
            def fake_fit(path, key, tuning, **kwargs):
                return {**tuning, 'kind': 'fitted'}
            with patch('forecast_core.models.weighted_arima_es.tune', side_effect=fake_tune):
                tuned = run_batch('tuning', data, ['a', 'c'], root/'models', root)
            self.assertEqual(set(tuned['successes']), {'a', 'c'})
            with patch('forecast_core.models.weighted_arima_es.fit', side_effect=fake_fit):
                fitted = run_batch('fitting', data, None, root/'models', root)
            self.assertEqual(set(fitted['successes']), {'a', 'c'})
            self.assertIn('b', fitted['errors'])
            self.assertEqual(resolve_references(root, data, 'a')['Model_parametrs'], latest(root, 'a', 'tuning'))
            with patch('forecast_core.models.weighted_arima_es.predict', side_effect=lambda artifact, horizon, **kw: artifact['dataset']['gpo_key']):
                forecast = forecast_batch(root, 3)
            self.assertEqual(forecast['successes'], {'a': 'a', 'c': 'c'})

    def test_selection_and_isolated_failure(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d); data = root/'data.csv'
            pd.DataFrame({'GPO_Key':['a','b','a']}).to_csv(data,index=False)
            self.assertEqual(medication_keys(data), ['a','b'])
            artifact = {'schema':1, 'kind':'tuning', 'model_id':'weighted_arima_es'}
            def tune(path, key, **kwargs):
                if key == 'b': raise ValueError('invalid series')
                return artifact
            with patch('forecast_core.models.weighted_arima_es.tune', side_effect=tune):
                out = run_batch('tuning', data, None, root/'output', root, timestamp=datetime(2026,12,6,23,24))
            self.assertIn('a', out['successes']); self.assertIn('b', out['errors'])
            self.assertEqual(latest(root,'a','tuning'), str(Path(out['successes']['a']).resolve()))
            self.assertEqual(latest(root,'b','tuning'), '')
            self.assertEqual(forecast_batch(root, 3)['successes'], {})

if __name__ == '__main__': unittest.main()
