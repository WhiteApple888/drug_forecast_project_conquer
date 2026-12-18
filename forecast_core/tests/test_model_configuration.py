"""Configuration, changed windows and batch orchestration regression tests."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pandas as pd
from forecast_core.training.config import defaults, validate, split
from forecast_core.models import tsb, willemain_bootstrap, weighted_arima_es, tree
from forecast_core.storage.batch import run_all, run_batch


class ConfigurationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name); self.path = self.root / 'data.csv'
        pd.DataFrame({'GPO_Key': ['a'] * 40, 'Date': pd.date_range('2020-01-01', periods=40, freq='MS').strftime('%d/%m/%Y'), 'Consumption': [5 + i % 5 for i in range(40)]}).to_csv(self.path, index=False)

    def test_defaults_independent_and_validation(self):
        a, b = defaults('tsb'), defaults('tsb'); a['alphas'].append(.9)
        self.assertNotIn(.9, b['alphas'])
        self.assertEqual((b['training_months'], b['validation_months']), (36, 12))
        b['alphas'] = [2]
        with self.assertRaisesRegex(ValueError, 'alphas'): validate('tsb', b)
        c = defaults('random_forest'); c.update(training_months=10, cv_splits=3)
        with self.assertRaisesRegex(ValueError, 'lagged'): validate('random_forest', c)
        c = defaults('weighted_arima_es'); c['training_months'] = 20
        with self.assertRaisesRegex(ValueError, 'Seasonal'): validate('weighted_arima_es', c)

    def test_custom_and_default_month_windows(self):
        series = pd.Series(range(60), index=pd.date_range('2018-01-01', periods=60, freq='MS'))
        config = defaults('tsb')
        train, val = split(series, config)
        self.assertEqual((str(train.index[0].date()), str(train.index[-1].date()), str(val.index[-1].date())), ('2018-01-01', '2020-12-01', '2021-12-01'))
        config.update(custom_start_enabled=True, custom_start_date='2019-01-25')
        train, val = split(series, validate('tsb', config))
        self.assertEqual(str(train.index[0].date()), '2019-01-01')
        self.assertEqual(str(val.index[-1].date()), '2022-12-01')
        config['custom_start_date'] = '2017-12-01'
        with self.assertRaisesRegex(ValueError, 'unavailable'): split(series, config)
        config['custom_start_date'] = '2020-01-01'
        with self.assertRaisesRegex(ValueError, 'consecutive months'): split(series, config)
        config['custom_start_date'] = '2020-02-30'
        with self.assertRaisesRegex(ValueError, 'valid date'): validate('tsb', config)

    def test_tsb_windows_and_artifact_provenance(self):
        c = defaults('tsb'); c.update(training_months=24, validation_months=6, alphas=[.1], betas=[.2])
        artifact = tsb.tune(self.path, 'a', settings=c)
        self.assertEqual(artifact['split']['train_end'], '2021-12-01')
        self.assertEqual(artifact['split']['validation_end'], '2022-06-01')
        self.assertEqual(artifact['parameters'], {'alpha': .1, 'beta': .2})
        fitted = tsb.fit(self.path, 'a', artifact)
        self.assertEqual(fitted['fitting_window']['end'], '2023-04-01')
        self.assertEqual(tsb.predict(fitted, 1)['split'], artifact['split'])
        self.path.write_text(self.path.read_text().replace(',5\n', ',9\n', 1))
        with self.assertRaisesRegex(tsb.ForecastError, 'differs'): tsb.fit(self.path, 'a', artifact)

    def test_willemain_grid_and_inner_window(self):
        c = defaults('willemain_bootstrap'); c.update(training_months=24, validation_months=4, bootstrap_counts=[3], jitters=[.2], seed=7, inner_training_months=16, inner_validation_months=4)
        a = willemain_bootstrap.tune(self.path, 'a', settings=c)
        self.assertEqual(a['parameters'], {'n_boot': 3, 'jitter_std': .2})
        self.assertEqual(a['random_seed'], 7)
        self.assertEqual(a['split']['inner_validation_end'], '2021-08-01')
        self.assertEqual(len(willemain_bootstrap.predict(willemain_bootstrap.fit(self.path, 'a', a), 1)['values']), 1)

    def test_weighted_config_and_tree_config_reach_search(self):
        c = defaults('weighted_arima_es'); c.update(training_months=24, validation_months=4, arima_p=[1,1], arima_d=[0,0], arima_q=[0,0], trends=[None], seasonalities=[None], damping=[False], weight_increment=.25)
        a = weighted_arima_es.tune(self.path, 'a', settings=c)
        self.assertEqual(a['split']['validation_end'], '2022-04-01')
        self.assertIn(a['parameters']['arima_weight'], [0, .25, .5, .75, 1])
        fitted = weighted_arima_es.fit(self.path, 'a', a)
        self.assertEqual(len(weighted_arima_es.predict(fitted, 1)['values']), 1)
        c = defaults('random_forest'); c.update(training_months=24, validation_months=4, trials=2, cv_splits=2, seed=9)
        params = {'n_estimators': 10, 'max_depth': 5, 'min_samples_split': 2, 'min_samples_leaf': 1, 'max_features': 'sqrt', 'bootstrap': True}
        with patch.object(tree.random_forest, '_search', return_value=(params, 1)) as search:
            a = tree.random_forest.tune(self.path, 'a', settings=c)
        self.assertEqual(search.call_args.args[-1], c)
        self.assertEqual(a['selection']['trials'], 2); self.assertEqual(a['random_seed'], 9)
        f = tree.random_forest.fit(self.path, 'a', a)
        self.assertEqual(tree.random_forest.predict(f, 1)['random_seed'], 9)

    def test_run_all_failures_and_cancellation(self):
        data = self.root / 'catalog.csv'; data.write_text('GPO_Key\nb\na\n')
        seen = []
        def fake(operation, dataset, keys, out, root, **kwargs):
            key = keys[0]; model = kwargs['model_type']; seen.append((model, key, kwargs.get('settings')))
            return {'successes': {} if key == 'b' else {key: 'ok'}, 'errors': {key: 'broken'} if key == 'b' else {}}
        configs = {'tsb': defaults('tsb'), 'willemain_bootstrap': defaults('willemain_bootstrap')}
        with patch('forecast_core.storage.batch.run_batch', side_effect=fake):
            result = run_all('tuning', data, self.root, list(configs), configs)
        self.assertEqual([(x[0], x[1]) for x in seen], [('tsb','a'), ('tsb','b'), ('willemain_bootstrap','a'), ('willemain_bootstrap','b')])
        self.assertEqual(len(result['successes']), 2); self.assertEqual(len(result['errors']), 2)
        self.assertEqual(seen[0][2], configs['tsb'])
        seen.clear()
        with patch('forecast_core.storage.batch.run_batch', side_effect=fake):
            result = run_all('fitting', data, self.root, list(configs), {}, cancel=lambda: len(seen) == 1)
        self.assertTrue(result['cancelled']); self.assertEqual(len(result['successes']), 1); self.assertEqual(len(result['unprocessed']), 3)
        self.assertIsNone(seen[0][2])

    def test_run_all_custom_start_per_medication(self):
        rows = []
        for key, start in [('a', '2018-01-01'), ('b', '2019-01-01')]:
            rows.extend({'GPO_Key': key, 'Date': d.strftime('%d/%m/%Y'), 'Consumption': 5} for d in pd.date_range(start, periods=60, freq='MS'))
        pd.DataFrame(rows).to_csv(self.path, index=False)
        tsb_config = defaults('tsb'); tsb_config.update(training_months=24, validation_months=4, alphas=[.2], betas=[.3], custom_start_enabled=True, custom_start_date='2020-01-15')
        will_config = defaults('willemain_bootstrap'); will_config.update(training_months=24, validation_months=4, inner_training_months=16, inner_validation_months=4, bootstrap_counts=[3], jitters=[0], custom_start_enabled=True, custom_start_date='2020-01-15')
        result = run_all('tuning', self.path, self.root, ['tsb', 'willemain_bootstrap'], {'tsb': tsb_config, 'willemain_bootstrap': will_config})
        self.assertFalse(result['errors'])
        self.assertEqual(len(result['successes']), 4)
        for (model, key), path in result['successes'].items():
            artifact = (tsb if model == 'tsb' else willemain_bootstrap).load_artifact(path, 'tuning')
            self.assertEqual(artifact['split']['train_start'], '2020-01-01')
            self.assertEqual(artifact['split']['validation_end'], '2022-04-01')

    def test_batch_passes_settings(self):
        config = defaults('tsb'); config.update(training_months=24, validation_months=4, alphas=[.2], betas=[.3])
        result = run_batch('tuning', self.path, ['a'], self.root / 'models', self.root, model_type='tsb', settings=config)
        self.assertFalse(result['errors'])
        artifact = tsb.load_artifact(result['successes']['a'], 'tuning')
        self.assertEqual(artifact['effective_settings'], config)
        self.assertEqual(artifact['parameters'], {'alpha': .2, 'beta': .3})

    def test_run_all_fitting_rejects_missing_or_stale_tuning(self):
        config = defaults('tsb'); config.update(training_months=24, validation_months=4, alphas=[.2], betas=[.3])
        tuned = run_all('tuning', self.path, self.root, ['tsb'], {'tsb': config})
        self.assertEqual(len(tuned['successes']), 1)
        self.path.write_text(self.path.read_text().replace(',5\n', ',9\n', 1))
        fitted = run_all('fitting', self.path, self.root, ['tsb', 'willemain_bootstrap'], {})
        self.assertFalse(fitted['successes'])
        self.assertIn('differs', fitted['errors'][('tsb', 'a')])
        self.assertIn('No latest tuning', fitted['errors'][('willemain_bootstrap', 'a')])

    def test_cancel_during_pair_keeps_it_unprocessed(self):
        data = self.root / 'catalog.csv'; data.write_text('GPO_Key\na\nb\n')
        calls = []
        def fake(operation, dataset, keys, out, root, **kwargs):
            calls.append(keys[0])
            if keys[0] == 'b': raise weighted_arima_es.Cancelled('stopped')
            return {'successes': {'a': 'saved'}, 'errors': {}}
        for operation in ('tuning', 'fitting'):
            with self.subTest(operation=operation), patch('forecast_core.storage.batch.run_batch', side_effect=fake):
                result = run_all(operation, data, self.root, ['tsb'], {'tsb': defaults('tsb')})
            self.assertEqual(result['successes'], {('tsb', 'a'): 'saved'})
            self.assertEqual(result['unprocessed'], [('tsb', 'b')])
            self.assertTrue(result['cancelled'])
        data.write_text('GPO_Key\n')
        with self.assertRaisesRegex(ValueError, 'no medications'):
            run_all('fitting', data, self.root, ['tsb'], {})


if __name__ == '__main__': unittest.main()
