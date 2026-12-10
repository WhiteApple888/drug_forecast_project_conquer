import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QMessageBox

from desktop_app.alert_config import make_config, read_config, validate_config
from desktop_app.alerts import ForecastModel, Medication, best_model
from desktop_app.ui.alerts import AlertsPage, ThresholdDialog


class ConfigurationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name)
        self.settings = QSettings(str(self.path / 'settings.ini'), QSettings.Format.IniFormat)
        period = ('2025-01-01', '2025-12-01')
        self.models = (ForecastModel('a', 3, {2026: (4,)}, period, 12), ForecastModel('b', 1, {2026: (6,)}, period, 12))
        self.medication = Medication('X', 'X', None, {2026: (8,)}, self.models)
        self.page = AlertsPage(settings=self.settings, medications=(self.medication,))
        self.addCleanup(self.page.deleteLater)

    def test_recommendation_requires_comparable_metadata(self):
        self.assertEqual(best_model(self.medication).name, 'b')
        self.assertIn('Default: b', self.page.model_description(self.medication))
        for model in (ForecastModel('c', 0, {}, None, 12), ForecastModel('c', 0, {}, ('2024-01-01', '2024-12-01'), 12), ForecastModel('c', 0, {}, self.models[0].validation_period, 3)):
            self.assertIsNone(best_model(Medication('X', 'X', None, {}, self.models + (model,))))

    def test_round_trip_replaces_and_preserves_unavailable(self):
        self.page.set_model('X', 'a')
        self.assertEqual(AlertsPage(settings=self.settings, medications=(self.medication,)).selected_model(self.medication).name, 'a')
        config = make_config(42, {'unknown': 30}, {'X': 'missing', 'unknown': 'a'})
        filename = self.path / 'shared.json'; filename.write_text(json.dumps(config))
        self.assertEqual(read_config(filename), config)
        self.assertTrue(self.page.apply_configuration(read_config(filename), str(filename)))
        restored = AlertsPage(settings=self.settings, medications=(self.medication,))
        self.assertEqual(restored.thresholds, {'unknown': 30})
        self.assertEqual(restored.selections, {'X': 'missing', 'unknown': 'a'})
        self.assertEqual(restored.selected_model(self.medication).name, 'b')
        self.assertIn('unavailable', restored.model_description(self.medication))
        self.assertIn('Default fallback: b', restored.model_description(self.medication))
        self.assertIn('shared.json', restored.baseline_text())
        restored.set_model('X', '')
        self.assertNotIn('X', restored.selections)

    def test_invalid_and_duplicate_data_rejected(self):
        config = make_config(20, {}, {})
        for key, value in [('version', 2), ('default_threshold', float('nan')), ('threshold_overrides', {'X': -1}), ('model_overrides', {'X': ''}), ('exported_at', 'bad')]:
            with self.subTest(key=key), self.assertRaises(ValueError): validate_config({**config, key: value})
        path = self.path / 'bad.json'; path.write_text('{"version": 1, "version": 1}')
        with self.assertRaisesRegex(ValueError, 'Duplicate'): read_config(path)

    def test_failed_save_does_not_change_session(self):
        with patch.object(self.page.settings, 'status', return_value=QSettings.Status.AccessError):
            self.assertFalse(self.page.apply_configuration(make_config(40, {'X': 1}, {}), 'shared.json'))
        self.assertEqual(self.page.default_threshold, 20)
        self.assertEqual(self.page.thresholds, {})

    def test_import_preview_cancel_and_confirm(self):
        config = make_config(44, {'unknown': 12}, {'X': 'missing'})
        path = self.path / 'import.json'; path.write_text(json.dumps(config))
        dialog = ThresholdDialog(self.page)
        with patch('desktop_app.ui.alerts.QFileDialog.getOpenFileName', return_value=(str(path), '')), patch('desktop_app.ui.alerts.QMessageBox.question', return_value=QMessageBox.StandardButton.No) as confirm:
            dialog.import_config()
            preview = confirm.call_args.args[2]
            self.assertIn('unknown medication', preview)
            self.assertIn('model unavailable', preview)
            self.assertEqual(self.page.default_threshold, 20)
        with patch('desktop_app.ui.alerts.QFileDialog.getOpenFileName', return_value=(str(path), '')), patch('desktop_app.ui.alerts.QMessageBox.question', return_value=QMessageBox.StandardButton.Yes):
            dialog.import_config()
            self.assertEqual(self.page.default_threshold, 44)
            self.assertEqual(self.page.selections, {'X': 'missing'})

    def test_invalid_import_does_not_prompt_or_modify(self):
        path = self.path / 'invalid.json'; path.write_text('{')
        dialog = ThresholdDialog(self.page)
        with patch('desktop_app.ui.alerts.QFileDialog.getOpenFileName', return_value=(str(path), '')), patch('desktop_app.ui.alerts.QMessageBox.warning') as warning, patch('desktop_app.ui.alerts.QMessageBox.question') as confirm:
            dialog.import_config()
            warning.assert_called_once()
            confirm.assert_not_called()
            self.assertEqual(self.page.default_threshold, 20)

    def test_reset_models_button_preserves_thresholds_and_persists(self):
        self.assertTrue(self.page.save_configuration(30, {'X': 15}, {'X': 'a', 'unknown': 'missing'}, None))
        self.page.reset_models.click()
        self.assertEqual(self.page.selections, {})
        self.assertEqual(self.page.selected_model(self.medication).name, 'b')
        restored = AlertsPage(settings=self.settings, medications=(self.medication,))
        self.assertEqual(restored.selections, {})
        self.assertEqual(restored.thresholds, {'X': 15})
        self.assertEqual(restored.default_threshold, 30)
        restored.deleteLater()
