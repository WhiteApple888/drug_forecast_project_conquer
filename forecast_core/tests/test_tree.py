"""Tree model selection, isolation, persistence, and forecast integration."""
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pandas as pd
from sklearn.model_selection import TimeSeriesSplit
import optuna

from forecast_core.models import tree
from forecast_core.training.config import defaults
from forecast_core.storage.batch import run_batch, forecast_batch, toggle_active_artifact
from forecast_core.storage.forecast_results import save_forecast, load_forecast, toggle_forecast

PARAMS = {
    'random_forest': {'n_estimators': 100, 'max_depth': 5, 'min_samples_split': 2, 'min_samples_leaf': 1, 'max_features': 'sqrt', 'bootstrap': True},
    'xgboost': {'n_estimators': 100, 'max_depth': 3, 'learning_rate': .1, 'subsample': .8, 'colsample_bytree': .8, 'min_child_weight': 1},
    'lightgbm': {'n_estimators': 100, 'max_depth': 3, 'learning_rate': .1, 'subsample': .8, 'num_leaves': 20},
}

class TreeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name); self.data = self.root / 'input.csv'
        self.dates = pd.date_range('2020-01-01', periods=52, freq='MS')
        pd.DataFrame({'GPO_Key': ['drug'] * 52, 'Date': self.dates.strftime('%d/%m/%Y'), 'Consumption': [10 + (i % 12) for i in range(52)]}).to_csv(self.data, index=False)

    def test_split_search_isolation_and_round_trip_for_all_models(self):
        for adapter in (tree.random_forest, tree.xgboost, tree.lightgbm):
            with self.subTest(model=adapter.MODEL_ID):
                captured = []
                def search(x, y, cancel, progress):
                    captured.append((x.copy(), y.copy()))
                    return PARAMS[adapter.MODEL_ID], 3.0
                with patch.object(adapter, '_search', side_effect=search):
                    tuned = run_batch('tuning', self.data, ['drug'], self.root / 'model_parameters' / adapter.MODEL_ID, self.root, model_type=adapter.MODEL_ID, timestamp=datetime(2025,1,1))
                self.assertFalse(tuned['errors']); x, y = captured[0]
                self.assertEqual(x.shape, (29, 72)); self.assertEqual(len(y), 29)
                self.assertEqual(y[-1], 21); self.assertTrue(all(max(a) < min(b) for a,b in TimeSeriesSplit(n_splits=3).split(x)))
                artifact = adapter.load_artifact(tuned['successes']['drug'], 'tuning')
                self.assertEqual(artifact['split']['validation_start'], '2023-01-01')
                self.assertEqual(artifact['split']['validation_end'], '2023-12-01')
                self.assertEqual(artifact['random_seed'], 42)
                fitted = run_batch('fitting', self.data, ['drug'], self.root / 'model_parameters' / adapter.MODEL_ID, self.root, model_type=adapter.MODEL_ID, timestamp=datetime(2025,1,1))
                self.assertFalse(fitted['errors']); path = fitted['successes']['drug']
                self.assertEqual(toggle_active_artifact(self.root, path)['action'], 'untagged')
                self.assertEqual(toggle_active_artifact(self.root, path)['action'], 'tagged')
                result = forecast_batch(self.root, 3, model_type=adapter.MODEL_ID)
                self.assertFalse(result['errors']); forecast = result['successes']['drug']
                self.assertEqual(forecast['dates'], ['2024-05-01','2024-06-01','2024-07-01'])
                workbook = save_forecast(self.root, result['successes'], timestamp=datetime(2025,1,1))
                self.assertEqual(load_forecast(workbook)['drug']['values'], forecast['values'])
                self.assertEqual(toggle_forecast(self.root, workbook)['action'], 'untagged')
                self.assertEqual(toggle_forecast(self.root, workbook)['action'], 'tagged')

    def test_school_holiday_feature_and_coverage(self):
        calendar = tree._calendar()
        history = [1] * 7
        # The notebook checks the seven days starting on the observation date.
        self.assertEqual(tree._features('2020-05-01', history, calendar)[-7], 1)
        self.assertEqual(tree._features('2020-06-01', history, calendar)[-7], 1)
        self.assertEqual(tree._features('2020-06-02', history, calendar)[-7], 0)
        self.assertEqual(tree._features('2024-07-01', history, calendar)[-7], 1)
        self.assertEqual(tree._features('2024-10-01', history, calendar)[-7], 1)
        self.assertEqual(tree._features('2024-08-25', history, calendar)[-7], 1)
        self.assertEqual(tree._features('2024-08-23', history, calendar)[-7], 0)
        with self.assertRaisesRegex(tree.ForecastError, 'calendar covers'):
            tree._features('2028-01-01', history, calendar)

    def test_legacy_artifacts_and_calendar_snapshot(self):
        adapter = tree.random_forest
        with patch.object(adapter, '_search', return_value=(PARAMS['random_forest'], 0.0)):
            tuned = adapter.tune(self.data, 'drug')
        fitted = adapter.fit(self.data, 'drug', tuned)
        before = adapter.predict(fitted, 2)['values']
        with patch.object(tree, '_calendar', side_effect=AssertionError('must use snapshot')):
            self.assertEqual(before, adapter.predict(fitted, 2)['values'])
        legacy = dict(tuned, feature_version=1)
        legacy.pop('school_calendar')
        old_fit = adapter.fit(self.data, 'drug', legacy)
        self.assertEqual(len(adapter.predict(old_fit, 2)['values']), 2)

    def test_random_forest_optuna_search(self):
        config = defaults('random_forest')
        config.update(trials=6, cv_splits=2, seed=17, n_estimators=[1, 3],
                      min_samples_split=[2, 4], min_samples_leaf=[1, 2],
                      max_depth=[None, 3], max_features=['sqrt', None], bootstrap=[True, False])
        x = np.arange(12).reshape(-1, 1)
        y = np.arange(12, dtype=float)
        fits = []
        class Estimator:
            def __init__(self, params, seed):
                self.params, self.seed = params.copy(), seed
            def fit(self, features, targets):
                fits.append((self.params, self.seed, features[:, 0].copy()))
            def predict(self, features):
                return np.full(len(features), self.params['n_estimators'])
        progress = []
        studies = []
        create_study = optuna.create_study
        def capture_study(**kwargs):
            study = create_study(**kwargs)
            studies.append(study)
            return study
        with patch.object(tree.random_forest, '_estimator', side_effect=Estimator), patch.object(optuna, 'create_study', side_effect=capture_study):
            params, score = tree.random_forest._search(x, y, None, lambda done, total: progress.append((done, total)), config)
            repeat, repeat_score = tree.random_forest._search(x, y, None, None, config)
        self.assertEqual((params, score), (repeat, repeat_score))
        self.assertEqual(progress, [(i, 6) for i in range(1, 7)])
        self.assertIsInstance(studies[0].sampler, optuna.samplers.TPESampler)
        self.assertEqual(len(fits), 2 * config['trials'] * config['cv_splits'])
        folds = list(TimeSeriesSplit(n_splits=2).split(x))
        for i, (trial_params, seed, train) in enumerate(fits[:12]):
            np.testing.assert_array_equal(train, folds[i % 2][0])
            self.assertEqual(seed, 17)
            for name in ('n_estimators', 'min_samples_split', 'min_samples_leaf'):
                self.assertLessEqual(config[name][0], trial_params[name])
                self.assertLessEqual(trial_params[name], config[name][1])
            for name in ('max_depth', 'max_features', 'bootstrap'):
                self.assertIn(trial_params[name], config[name])
        for trial in studies[0].trials:
            expected = np.mean([np.mean(abs(y[test] - trial.params['n_estimators'])) for _, test in folds])
            self.assertAlmostEqual(trial.value, expected)
        self.assertEqual(params, studies[0].best_params)
        self.assertEqual(score, studies[0].best_value)

    def test_cancel_stops_between_random_forest_folds_and_trials(self):
        config = defaults('random_forest')
        config.update(trials=3, cv_splits=2, n_estimators=[1, 1])
        x = np.arange(12).reshape(-1, 1)
        y = np.arange(12, dtype=float)
        for stop_after in (1, 2):
            with self.subTest(stop_after=stop_after):
                fits = []
                progress = []
                class Estimator:
                    def fit(self, features, targets): fits.append(1)
                    def predict(self, features): return np.zeros(len(features))
                with patch.object(tree.random_forest, '_estimator', return_value=Estimator()):
                    with self.assertRaises(tree.Cancelled):
                        tree.random_forest._search(x, y, lambda: len(fits) >= stop_after,
                                                   lambda done, total: progress.append(done), config)
                self.assertEqual(len(fits), stop_after)
                self.assertEqual(progress, [] if stop_after == 1 else [1])

    def test_random_forest_optuna_artifact_fit_and_forecast(self):
        adapter = tree.random_forest
        config = defaults('random_forest')
        config.update(trials=2, cv_splits=2, n_estimators=[2, 3])
        tuned = adapter.tune(self.data, 'drug', settings=config)
        path = self.root / 'tuned.json'
        adapter.save_artifact(tuned, path)
        loaded = adapter.load_artifact(path, 'tuning')
        fitted = adapter.fit(self.data, 'drug', loaded)
        self.assertEqual(len(adapter.predict(fitted, 2)['values']), 2)
        self.assertEqual(loaded['selection']['validation_prediction'], 'recursive')
        self.assertEqual(loaded['parameters'], fitted['parameters'])

    def test_recursive_forecast_feeds_predictions_into_lags(self):
        class Echo:
            def predict(self, features): return [features[0, -6] + 1]
        dates = pd.date_range('2024-01-01', periods=3, freq='MS')
        self.assertEqual(tree._recursive(Echo(), [1] * 7, dates, None), [2, 3, 4])

    def test_search_does_not_receive_holdout_values(self):
        seen = []
        def search(x, y, cancel, progress):
            seen.append((x.copy(), y.copy()))
            return PARAMS['random_forest'], 0.0
        with patch.object(tree.random_forest, '_search', side_effect=search):
            tree.random_forest.tune(self.data, 'drug')
            frame = pd.read_csv(self.data); frame.loc[36:, 'Consumption'] = 99999; frame.to_csv(self.data, index=False)
            tree.random_forest.tune(self.data, 'drug')
        np.testing.assert_array_equal(seen[0][0], seen[1][0]); np.testing.assert_array_equal(seen[0][1], seen[1][1])

if __name__ == '__main__': unittest.main()
