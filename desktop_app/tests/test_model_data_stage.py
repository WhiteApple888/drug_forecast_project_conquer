import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from desktop_app.ui.model_data import ModelDataStage


class ModelDataStageTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def wait(self, stage):
        for _ in range(500):
            self.app.processEvents()
            if stage.thread is None: return
            QTest.qWait(5)
        self.fail('Worker did not finish')

    def test_inspection_acknowledgement_and_explicit_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'preparation.xlsx'; path.write_text('test')
            stage = ModelDataStage(); stage.show()
            inspect = {'total': 3, 'validated': 2, 'unresolved': 1, 'has_provenance': True}
            result = {'included_rows': 1, 'excluded_rows': 2, 'issue_count': 1,
                      'coverage': {'monthly': ['2020-04-01', '2024-03-01']},
                      'paths': {'monthly': '/tmp/model.csv'},
                      'issues': [{'source_row': 3, 'frequency': 'all', 'issue': 'Fix source'}]}
            with patch('desktop_app.ui.model_data.QFileDialog.getOpenFileName', return_value=(str(path), '')), \
                 patch('forecast_core.preparation.model_data.inspect_workbook', return_value=inspect), \
                 patch('forecast_core.preparation.model_data.prepare_model_data', return_value=result) as prepare:
                stage.choose_workbook(); self.wait(stage)
                self.assertFalse(stage.run.isEnabled()); self.assertFalse(stage.ack.isHidden())
                self.assertIn('1 unresolved', stage.validation.text()); prepare.assert_not_called()
                stage.ack.setChecked(True); self.assertTrue(stage.run.isEnabled())
                with patch('desktop_app.ui.model_data.QFileDialog.getExistingDirectory', return_value=tmp):
                    stage.start(); self.wait(stage)
                self.assertEqual(prepare.call_count, 1)
                self.assertIn('frequency: 1 source rows', stage.summary.text())
                self.assertIn('Fix source', stage.summary.text())
            stage.close()

    def test_changed_workbook_requires_reinspection(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'prep.xlsx'; path.write_text('a')
            stage = ModelDataStage()
            with patch('desktop_app.ui.model_data.QFileDialog.getOpenFileName', return_value=(str(path), '')), \
                 patch('forecast_core.preparation.model_data.inspect_workbook', return_value={'total': 1, 'validated': 1, 'unresolved': 0, 'has_provenance': True}):
                stage.choose_workbook(); self.wait(stage)
            path.write_text('changed')
            stage.start()
            self.assertFalse(stage.run.isEnabled())
            self.assertIn('changed since inspection', stage.validation.text())
            stage.close()
