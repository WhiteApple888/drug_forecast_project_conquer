import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from PySide6.QtCore import QSettings, QThreadPool
from PySide6.QtWidgets import QApplication
from desktop_app.alerts import ForecastModel, Medication
from desktop_app.ui.request_form import RequestForm


class CalculationFormTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.app = QApplication.instance() or QApplication([])

    def test_legacy_override_reset_save_and_reopen(self):
        with tempfile.TemporaryDirectory() as directory:
            settings = QSettings(str(Path(directory) / 'settings.ini'), QSettings.Format.IniFormat)
            model = ForecastModel('tsb', 1.0, {2028: (11, 14, 15)})
            medication = Medication('1-Drug', 'Drug', None, {}, (model,))
            page = SimpleNamespace(settings=settings, validated_path='source.xlsx', by_code={medication.code: medication}, selections={}, validated_rows=[(('A', 'Drug', '001'), '1')])
            with patch('desktop_app.ui.request_form.load_request_sources', return_value=({}, [])), patch('desktop_app.ui.request_form.load_plant_parameters', return_value=({'TPHD': [('001', {'mrp': 'PD', 'lot': '15'})]}, [])):
                form = RequestForm(page, medication)
                settings.setValue(form.storage_key(medication.code), json.dumps({'out_stock':'Jan 2028', 'projection_until':'Mar 2028', 'pack_size':'10', 'price':'1.25', 'additional_qty':'25', 'other_legacy':'kept'}))
                form.load(medication.code); QThreadPool.globalInstance().waitForDone(); self.app.processEvents()
                self.assertEqual(form.edits['additional_qty'].text(), '25')
                self.assertEqual(form.edits['packs'].text(), '2.5')
                self.assertEqual(form.edits['sa_value'].text(), '3.125')
                self.assertIn('Override', form.calculation_status.text())
                form.set_editing(True); form.reset_calculation('additional_qty')
                self.assertEqual(form.edits['additional_qty'].text(), '40')
                self.assertEqual(form.edits['lots'].text(), '3')
                form.edits['additional_qty'].setText('50')
                self.assertEqual(form.edits['packs'].text(), '5')
                self.assertTrue(form.save())
                data = json.loads(settings.value(form.storage_key(form.code)))
                self.assertEqual(data['additional_qty'], '50'); self.assertEqual(data['other_legacy'], 'kept')
                self.assertNotIn('packs', data)
                form.load(medication.code); QThreadPool.globalInstance().waitForDone(); self.app.processEvents()
                self.assertEqual(form.edits['additional_qty'].text(), '50')
                self.assertEqual(form.edits['sa_value'].text(), '6.25')
                form.set_editing(True); form.reset_calculation('additional_qty'); self.assertTrue(form.save())
                self.assertNotIn('additional_qty', json.loads(settings.value(form.storage_key(form.code))))
                form.close()

    def test_model_period_and_pack_changes_recalculate(self):
        with tempfile.TemporaryDirectory() as directory:
            settings = QSettings(str(Path(directory) / 'settings.ini'), QSettings.Format.IniFormat)
            models = (ForecastModel('tsb', 1, {2028: (11, 14, 15)}), ForecastModel('random_forest', 2, {2028: (5, 5, 5)}))
            medication = Medication('1-Drug', 'Drug', None, {}, models)
            page = SimpleNamespace(settings=settings, validated_path='source.xlsx', by_code={medication.code: medication}, selections={}, validated_rows=[(('A', 'Drug', '001'), '1')])
            def set_model(code, name):
                if name: page.selections[code] = name
                else: page.selections.pop(code, None)
            page.set_model = set_model
            with patch('desktop_app.ui.request_form.load_request_sources', return_value=({}, [])), patch('desktop_app.ui.request_form.load_plant_parameters', return_value=({'TPHD': [('001', {'mrp': 'ND'})]}, [])):
                form = RequestForm(page, medication)
                settings.setValue(form.storage_key(medication.code), json.dumps({'out_stock':'Jan 2028', 'projection_until':'Mar 2028', 'pack_size':'10', 'price':'1'}))
                form.load(medication.code); QThreadPool.globalInstance().waitForDone(); self.app.processEvents()
                self.assertEqual(form.edits['additional_qty'].text(), '40')
                form.model_picker.setCurrentIndex(form.model_picker.findData('random_forest'))
                self.assertEqual(form.edits['additional_qty'].text(), '20')
                form.set_editing(True); form.edits['pack_size'].setText('6')
                self.assertEqual(form.edits['additional_qty'].text(), '18')
                form.stored_values['projection_until'] = 'Apr 2028'; form.recalculate()
                self.assertEqual(form.edits['additional_qty'].placeholderText(), 'Unavailable')
                self.assertIn('missing', form.calculation_status.text())
                form.close()

if __name__ == '__main__': unittest.main()
