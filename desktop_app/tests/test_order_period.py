import json
import os
import tempfile
import unittest
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication
from desktop_app.alerts import Medication
from desktop_app.projection_dates import order_period
from desktop_app.ui.request_form import RequestForm


class OrderPeriodTests(unittest.TestCase):
    def test_dates_and_boundaries(self):
        cases = [
            (date(2027, 10, 20), '5', '40', date(2028, 3, 15), '01/09/2027', '31/03/2028'),
            (date(2024, 3, 1), '1', '0', date(2024, 2, 1), '01/02/2024', '29/02/2024'),
            (date(2024, 1, 1), '1', '0', date(2024, 1, 1), '01/12/2023', '31/01/2024'),
        ]
        for stock, gr, delivery, projection, start, end in cases:
            rows = [('001', {'gr': gr, 'delivery': delivery})]
            self.assertEqual(order_period('extension', stock, None, ['001'], rows)[0], start)
            self.assertEqual(order_period('renewal', stock, projection, ['001'], rows)[0], start + ' – ' + end)

    def test_invalid_and_ambiguous_inputs(self):
        row = [('001', {'gr': '5', 'delivery': '40'})]
        for codes, rows, stock, projection in [
            ([], row, date.today(), date.today()), (['001', '002'], row, date.today(), date.today()),
            (['001'], row * 2, date.today(), date.today()), (['001'], [], date.today(), date.today()),
            (['001'], row, None, date.today()), (['001'], row, date.today(), None),
            (['001'], row, date(2028, 1, 1), date(2027, 1, 1)),
        ]:
            result, reason = order_period('renewal', stock, projection, codes, rows)
            self.assertIsNone(result); self.assertTrue(reason)
        for invalid in ('', '-1', '1.5', 'NaN', 'abc', None, '999999999999999999999999'):
            self.assertIsNone(order_period('extension', date.today(), None, ['001'], [('001', {'gr': invalid, 'delivery': '0'})])[0])


class OrderPeriodFormTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.app = QApplication.instance() or QApplication([])

    def test_live_updates_and_legacy_save(self):
        with tempfile.TemporaryDirectory() as directory, patch('desktop_app.ui.request_form.QThreadPool.globalInstance'), patch('desktop_app.ui.request_form.project_stockout', return_value=(date(2027, 10, 20), '')) as stock:
            settings = QSettings(str(Path(directory) / 'settings.ini'), QSettings.Format.IniFormat)
            med = Medication('1-Drug', 'Drug', None, {}, ())
            page = SimpleNamespace(settings=settings, validated_path='source.xlsx', by_code={med.code: med}, selections={}, validated_rows=[(('A', 'Drug', '001'), '1')])
            form = RequestForm(page, med)
            form.load(med.code, {'start_order': 'Old handwritten date', 'projection_until': '2028-03-15', '_contract_action': 'renewal'})
            self.assertEqual(form.edits['start_order'].text(), 'Unavailable')
            form.plants_loaded(form.source_token, {'TPHD': [('001', {'gr': '5', 'delivery': '40'})]}, [])
            self.assertEqual(form.edits['start_order'].text(), '01/09/2027 – 31/03/2028')
            self.assertIn('Previous manual value: Old handwritten date', form.content.start_order_previous.text())
            form.set_editing(True)
            self.assertTrue(form.edits['start_order'].isReadOnly())
            form.action_picker.setCurrentIndex(form.action_picker.findData('extension'))
            self.assertEqual(form.edits['start_order'].text(), '01/09/2027')
            self.assertEqual(form.edits['start_order'].accessibleName(), 'Start order by · calculated')
            stock.return_value = (date(2028, 1, 10), '')
            form.select_model()
            self.assertEqual(form.edits['start_order'].text(), '01/11/2027')
            form.action_picker.setCurrentIndex(form.action_picker.findData('renewal'))
            form.projection_override = '2028-02-02'; form.recalculate()
            self.assertEqual(form.edits['start_order'].text(), '01/11/2027 – 29/02/2028')
            form.projection_override = 'invalid'; form.recalculate()
            self.assertEqual(form.edits['start_order'].text(), 'Unavailable')
            self.assertIn('Projection until', form.content.start_order_status.text())
            form.projection_override = '2028-02-02'; form.recalculate()
            target = Path(directory) / 'request.json'
            self.assertTrue(form._save_to(target, True))
            data = json.loads(target.read_text())
            self.assertEqual(data['_start_order_previous_text'], 'Old handwritten date')
            self.assertTrue(data['_start_order_calculated'])
            self.assertEqual(data['start_order'], '01/11/2027 – 29/02/2028')
            self.assertTrue(any(c['field'] == 'start_order' and c['origin'] == 'calculated' and c['previous'] == 'Old handwritten date' for c in data['_change_log'][-1]['changes']))
            form.load(med.code, data)
            self.assertEqual(form.stored_values['_start_order_previous_text'], 'Old handwritten date')
            form.close()
