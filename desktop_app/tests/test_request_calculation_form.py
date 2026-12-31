import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import json
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from PySide6.QtCore import QSettings, QThreadPool
from PySide6.QtWidgets import QApplication
from desktop_app.alerts import ForecastModel, Medication
from desktop_app.ui.request_form import RequestForm


def zero_stock_report():
    return {'revision': 'test', 'months': (), 'records': {
        '001': {'stock': Decimal(0), 'po': Decimal(0), 'months': {}, 'bad': set()}}}


class CalculationFormTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        import itertools
        self.document_directory = tempfile.TemporaryDirectory()
        counter = itertools.count()
        self.save_dialog = patch('desktop_app.ui.request_form.QFileDialog.getSaveFileName',
            side_effect=lambda *args, **kwargs: (str(Path(self.document_directory.name) / f'{next(counter)}.json'), ''))
        self.save_dialog.start()

    def tearDown(self):
        self.save_dialog.stop()
        self.document_directory.cleanup()

    def test_decimal_error_is_visible_and_calculations_recover_on_edit(self):
        with tempfile.TemporaryDirectory() as directory:
            settings = QSettings(str(Path(directory) / 'settings.ini'), QSettings.Format.IniFormat)
            medication = Medication('1-Drug', 'Drug', None, {}, ())
            page = SimpleNamespace(settings=settings, validated_path='source.xlsx', by_code={medication.code: medication}, selections={}, validated_rows=[(('A', 'Drug', '001'), '1')])
            with patch('desktop_app.ui.request_form.QThreadPool.globalInstance'):
                form = RequestForm(page, medication)
                form.load(form.code, {'pack_size': '1', 'price': '1', 'additional_qty': '1',
                                      'original_qty': '1', 'previous_qty': '0',
                                      '_calculation_overrides': ['additional_qty']})
                form.set_editing(True)
                self.assertEqual(form.edits['sa_value'].text(), '$1.00')
                form.edits['price'].setText('123456789012345678901234567')
                self.assertFalse(form.calculation_error.isHidden())
                self.assertEqual(form.calculation_error.text(), 'Check the price, pack size and quantities for unusually large or very small numbers.')
                self.assertEqual(form.edits['sa_value'].text(), '')
                self.assertEqual(form.edits['ata_original_value'].text(), 'Unavailable')
                self.assertFalse(form.loading)
                form.edits['price'].setText('2')
                self.assertTrue(form.calculation_error.isHidden())
                self.assertEqual(form.edits['sa_value'].text(), '$2.00')
                self.assertEqual(form.edits['ata_original_value'].text(), '$ 2.00')
                # The ATA percentage can overflow even when the SA value does not.
                form.edits['original_qty'].setText('0.0000000000000000000000000001')
                self.assertFalse(form.calculation_error.isHidden())
                form.edits['original_qty'].setText('1')
                self.assertTrue(form.calculation_error.isHidden())
                self.assertEqual(form.edits['ata_new_uv'].text(), '100%')
                form.close()

    def test_pricing_display_rounds_and_formats_without_changing_sa_calculation(self):
        with tempfile.TemporaryDirectory() as directory:
            settings = QSettings(str(Path(directory) / 'settings.ini'), QSettings.Format.IniFormat)
            medication = Medication('1-Drug', 'Drug', None, {}, ())
            page = SimpleNamespace(settings=settings, validated_path='source.xlsx', by_code={medication.code: medication}, selections={}, validated_rows=[(('A', 'Drug', '001'), '1')])
            with patch('desktop_app.ui.request_form.QThreadPool.globalInstance'):
                form = RequestForm(page, medication)
                form.load(form.code, {'pack_size': '56', 'price': '500', 'additional_qty': '50000', '_calculation_overrides': ['additional_qty']})
                self.assertEqual(form.edits['packs'].text(), '893')
                self.assertEqual(form.edits['sa_value'].text(), '$446,428.57')
                form.close()

    def test_numeric_grouping_typing_calculations_and_persistence(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        with tempfile.TemporaryDirectory() as directory:
            settings = QSettings(str(Path(directory) / 'settings.ini'), QSettings.Format.IniFormat)
            medication = Medication('1-Drug', 'Drug', None, {}, ())
            page = SimpleNamespace(settings=settings, validated_path='source.xlsx', by_code={medication.code: medication}, selections={}, validated_rows=[(('A', 'Drug', '001'), '1')])
            with patch('desktop_app.ui.request_form.QThreadPool.globalInstance'):
                form = RequestForm(page, medication); form.set_editing(True)
                for key, value in (('price', '1000.50'), ('pack_size', '1000'), ('additional_qty', '50000'), ('lots', '12345'), ('original_qty', '10000'), ('previous_qty', '2000')):
                    QTest.keyClicks(form.edits[key], value)
                self.assertEqual(form.edits['price'].text(), '1,000.50')
                price = form.edits['price']
                self.assertEqual(price.currency_prefix.text(), '$')
                self.assertGreater(price.textMargins().left(), price.currency_prefix.width())
                price.setCursorPosition(2); QTest.keyClick(price, Qt.Key.Key_Backspace)
                self.assertEqual(price.text(), '000.50')
                price.setText('1000.50')
                self.assertEqual(form.edits['additional_qty'].text(), '50,000')
                self.assertEqual(form.edits['lots'].text(), '12,345')
                self.assertEqual(form.edits['ata_total_qty'].text(), '62,000')
                self.assertEqual(form.edits['allowance'].text(), '3,000')
                self.assertEqual(form.edits['sa_value'].text(), '$50,025.00')
                self.assertEqual(form.values()['price'], '1000.50')
                self.assertTrue(form.save())
                saved = json.loads(Path(form.document_path).read_text())
                self.assertEqual(saved['additional_qty'], '50000')
                self.assertEqual(saved['price'], '1000.50')
                form.load(form.code, saved)
                self.assertEqual(form.edits['additional_qty'].text(), '50,000')
                self.assertFalse(form.dirty)
                form.close()

    def test_sourcing_reminder_thresholds_load_and_responsive_layout(self):
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QPalette
        from PySide6.QtTest import QTest
        with tempfile.TemporaryDirectory() as directory:
            settings = QSettings(str(Path(directory) / 'settings.ini'), QSettings.Format.IniFormat)
            medication = Medication('1-Drug', 'Drug', None, {}, ())
            page = SimpleNamespace(settings=settings, validated_path='source.xlsx', by_code={medication.code: medication}, selections={}, validated_rows=[(('A', 'Drug', '001'), '1')])
            with patch('desktop_app.ui.request_form.QThreadPool.globalInstance'):
                form = RequestForm(page, medication)
                data = {'pack_size': '1', 'price': '5000.01', 'additional_qty': '1', '_calculation_overrides': ['additional_qty']}
                form.load(form.code, data); form.set_editing(True)
                reminder = form.content.reminder
                messages = {
                    'normal': 'For sourcing with value ≤5K: Close ITQ',
                    'blue': 'For sourcing with value >5K and ≤100K: OPEN ITQ for UNREGISTERED drugs and CLOSE ITQ for REGISTERED drugs.',
                    'red': 'For sourcing with value >100K: OPEN RFP for UNREGISTERED drugs and CLOSE RFP for REGISTERED drugs.',
                }
                self.assertEqual(reminder.text(), messages['blue'])
                self.assertTrue(reminder.wordWrap())
                self.assertNotIn('reminder', form.values())
                for theme, colours in (('light', ('#253337', '#175cd3', '#b42318')), ('dark', ('#e0ebe9', '#84c5ff', '#ff8b81'))):
                    form.setStyleSheet((Path(__file__).parents[1] / 'styles' / f'{theme}.qss').read_text())
                    for value, category, expected_colour in (
                        ('5000.00', 'normal', colours[0]), ('5000.009', 'normal', colours[0]),
                        ('5000.01', 'blue', colours[1]), ('100000.00', 'blue', colours[1]),
                        ('100000.009', 'blue', colours[1]), ('100000.01', 'red', colours[2]),
                        ('5000.00', 'normal', colours[0]), ('', None, colours[0]),
                    ):
                        with self.subTest(theme=theme, value=value):
                            form.edits['price'].setText(value)
                            self.assertEqual(reminder.text(), messages[category] if category else 'Unavailable')
                            self.assertEqual(reminder.palette().color(QPalette.ColorRole.WindowText).name(), expected_colour)
                    form.edits['price'].setText('100000.01')
                    form.resize(480, 750); form.show(); self.app.processEvents()
                    self.assertGreaterEqual(reminder.height(), reminder.heightForWidth(reminder.width()))
                    price = form.edits['price']
                    self.assertEqual(reminder.width(), price.width())
                    self.assertEqual(reminder.x(), price.x())
                    self.assertEqual(reminder.y(), form.content.reminder_caption.y())
                    height = reminder.height()
                    reminder.handle.resize_field(height + 32)
                    self.assertEqual(reminder.height(), height + 32)
                    QTest.keyClick(reminder.handle, Qt.Key.Key_Up)
                    self.assertEqual(reminder.height(), height + 16)
                    reminder.handle.resize_field(1)
                    self.assertEqual(reminder.height(), reminder.content_height())
                    self.assertLess(reminder.height(), height + 32)
                self.assertTrue(form.save())
                saved = json.loads(Path(form.document_path).read_text())
                self.assertNotIn('reminder', saved)
                form.load(form.code, saved)
                self.assertEqual(reminder.text(), messages['red'])
                self.assertEqual(reminder.palette().color(QPalette.ColorRole.WindowText).name(), '#ff8b81')
                form.close()

    def test_ata_letter_read_only_warning_resize_and_legacy_round_trip(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        with tempfile.TemporaryDirectory() as directory:
            settings = QSettings(str(Path(directory) / 'settings.ini'), QSettings.Format.IniFormat)
            medication = Medication('1-Drug', 'Drug', None, {}, ())
            page = SimpleNamespace(settings=settings, validated_path='source.xlsx', by_code={medication.code: medication}, selections={}, validated_rows=[(('A', 'Drug', '001'), '1')])
            with patch('desktop_app.ui.request_form.QThreadPool.globalInstance'):
                form = RequestForm(page, medication)
                data = {'original_qty': '100', 'previous_qty': '50', 'price': '1000', 'pack_size': '1',
                        'additional_qty': '1', '_calculation_overrides': ['additional_qty'], 'ata_letter': 'Existing note'}
                form.load(form.code, data); form.set_editing(True)
                field = form.edits['ata_letter']
                from PySide6.QtGui import QPalette
                field.setStyleSheet((Path(__file__).parents[1] / 'styles' / 'light.qss').read_text())
                field.fit_content()
                self.assertTrue(field.isReadOnly())
                self.assertEqual(field.verticalScrollBarPolicy(), Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
                self.assertIn('ATA amount for UV >10%: $ 151,000.00', field.toPlainText())
                self.assertIn('Please state the reason', field.toPlainText())
                self.assertTrue(field.property('ataWarning'))
                self.assertEqual(field.palette().color(QPalette.ColorRole.Text).name(), '#b42318')
                self.assertGreaterEqual(field.height(), field.content_height())
                height = field.height(); field.handle.resize_field(height + 32)
                self.assertEqual(field.height(), height + 32)
                QTest.keyClicks(field, 'unwanted')
                self.assertNotIn('unwanted', field.toPlainText())
                form.edits['previous_qty'].setText('0')
                self.assertEqual(field.toPlainText(), 'ATA amount for UV <10%: $ 1,000.00')
                self.assertFalse(field.property('ataWarning'))
                self.assertEqual(field.palette().color(QPalette.ColorRole.Text).name(), '#253337')
                self.assertTrue(form.save())
                saved = json.loads(Path(form.document_path).read_text())
                self.assertEqual(saved['_ata_letter_previous_text'], 'Existing note')
                self.assertFalse(saved['_ata_letter_override'])
                form.load(form.code, saved)
                self.assertEqual(form.edits['ata_letter'].toPlainText(), 'ATA amount for UV <10%: $ 1,000.00')
                form.close()

    def test_ata_calculations_follow_sources_and_override(self):
        with tempfile.TemporaryDirectory() as directory:
            settings = QSettings(str(Path(directory) / 'settings.ini'), QSettings.Format.IniFormat)
            medication = Medication('1-Drug', 'Drug', None, {}, (ForecastModel('tsb', 1, {2028: (40,)}),))
            page = SimpleNamespace(settings=settings, validated_path='source.xlsx', by_code={medication.code: medication}, selections={}, validated_rows=[(('A', 'Drug', '001'), '1')])
            page.past_12_months_report = zero_stock_report()
            with patch('desktop_app.ui.request_form.QThreadPool.globalInstance'):
                form = RequestForm(page, medication)
                form.load(form.code, {'start_date': '2028-01-01', 'projection_until': '2028-01-31',
                    'original_qty': '100', 'previous_qty': '25', 'price': '12.50', 'pack_size': '10',
                    'ata_original_qty': '999'})
                form.set_editing(True)
                expected = {'ata_original_qty': '100', 'ata_original_value': '$ 125.00',
                    'ata_previous_qty': '25', 'ata_previous_value': '$ 31.25', 'ata_previous_uv': '25%',
                    'ata_new_qty': '40', 'ata_new_value': '$ 50.00', 'ata_new_uv': '40%',
                    'ata_total_ext_qty': '65', 'ata_total_ext_value': '$ 81.25', 'ata_total_ext_uv': '65%',
                    'ata_total_qty': '165', 'ata_total_value': '$ 206.25', 'allowance': '30'}
                for key, value in expected.items():
                    self.assertEqual(form.edits[key].text(), value, key)
                    self.assertTrue(form.edits[key].isReadOnly(), key)
                form.edits['additional_qty'].setText('135')
                self.assertEqual(form.edits['ata_new_uv'].text(), '135%')
                self.assertEqual(form.edits['ata_total_qty'].text(), '260')
                form.edits['price'].setText('1,327.10')
                self.assertEqual(form.edits['ata_original_value'].text(), '$ 13,271.00')
                form.edits['previous_qty'].setText('')
                self.assertEqual(form.edits['ata_previous_qty'].text(), 'Unavailable')
                self.assertEqual(form.edits['ata_total_ext_qty'].text(), 'Unavailable')
                self.assertEqual(form.edits['ata_new_qty'].text(), '135')
                form.edits['original_qty'].setText('0')
                self.assertEqual(form.edits['ata_previous_uv'].text(), '-')
                self.assertEqual(form.edits['ata_new_uv'].text(), '-')
                form.edits['pack_size'].setText('0')
                self.assertEqual(form.edits['ata_new_value'].text(), 'Unavailable')
                self.assertEqual(form.edits['allowance'].text(), 'Unavailable')
                self.assertEqual(form.edits['ata_new_qty'].text(), '135')
                form.edits['original_qty'].setText('')
                self.assertEqual(form.edits['ata_new_uv'].text(), 'Unavailable')
                form.close()

    def test_legacy_override_reset_save_and_reopen(self):
        with tempfile.TemporaryDirectory() as directory:
            settings = QSettings(str(Path(directory) / 'settings.ini'), QSettings.Format.IniFormat)
            model = ForecastModel('tsb', 1.0, {2028: (11, 14, 15)})
            medication = Medication('1-Drug', 'Drug', None, {}, (model,))
            page = SimpleNamespace(settings=settings, validated_path='source.xlsx', by_code={medication.code: medication}, selections={}, validated_rows=[(('A', 'Drug', '001'), '1')])
            page.past_12_months_report = zero_stock_report()
            with patch('desktop_app.ui.request_form.load_request_sources', return_value=({}, [])), patch('desktop_app.ui.request_form.load_plant_parameters', return_value=({'TPHD': [('001', {'mrp': 'PD', 'lot': '15'})]}, [])):
                form = RequestForm(page, medication)
                settings.setValue(form.storage_key(medication.code), json.dumps({'start_date':'2028-01-01', 'projection_until':'2028-03-31', 'pack_size':'10', 'price':'1.25', 'additional_qty':'25', 'other_legacy':'kept'}))
                form.load(medication.code); QThreadPool.globalInstance().waitForDone(); self.app.processEvents()
                self.assertEqual(form.edits['additional_qty'].text(), '25')
                self.assertEqual(form.edits['packs'].text(), '3')
                self.assertEqual(form.edits['sa_value'].text(), '$3.13')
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
                self.assertEqual(form.edits['sa_value'].text(), '$6.25')
                form.set_editing(True); form.reset_calculation('additional_qty'); self.assertTrue(form.save())
                self.assertNotIn('additional_qty', json.loads(settings.value(form.storage_key(form.code))))
                form.close()

    def test_one_reset_read_only_outputs_and_field_origins(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QHBoxLayout
        with tempfile.TemporaryDirectory() as directory:
            settings = QSettings(str(Path(directory) / 'settings.ini'), QSettings.Format.IniFormat)
            model = ForecastModel('tsb', 1.0, {2028: (11, 14, 15)})
            medication = Medication('1-Drug', 'Drug', None, {}, (model,))
            page = SimpleNamespace(settings=settings, validated_path='source.xlsx', by_code={medication.code: medication}, selections={}, validated_rows=[(('A', 'Drug', '001'), '1')])
            page.past_12_months_report = zero_stock_report()
            with patch('desktop_app.ui.request_form.load_request_sources', return_value=({'uom': 'tablet'}, [])), patch('desktop_app.ui.request_form.load_plant_parameters', return_value=({'TPHD': [('001', {'mrp': 'PD', 'lot': '15'})]}, [])):
                form = RequestForm(page, medication)
                settings.setValue(form.storage_key(form.code), json.dumps({'start_date': '2028-01-01', 'projection_until': '2028-03-31', 'pack_size': '10', 'price': '2', 'packs': '99', 'sa_value': '999', '_calculation_overrides': ['packs', 'sa_value']}))
                form.load(form.code); QThreadPool.globalInstance().waitForDone(); self.app.processEvents()
                self.assertEqual((form.edits['packs'].text(), form.edits['sa_value'].text()), ('4', '$8.00'))
                self.assertTrue(form.edits['uom'].property('autoPopulated'))
                self.assertTrue(form.edits['packs'].property('autoPopulated'))
                self.assertFalse(form.edits['price'].property('autoPopulated'))
                actions = form.edit_button.parentWidget().layout().itemAt(form.layout().count() - 1).layout()
                self.assertIsInstance(actions, QHBoxLayout)
                self.assertIs(actions.itemAt(3).widget(), form.reset_button)
                self.assertFalse(form.reset_button.isEnabled())
                form.edit_button.click()
                self.assertTrue(form.edits['packs'].isReadOnly()); self.assertTrue(form.edits['sa_value'].isReadOnly())
                self.assertFalse(form.edits['additional_qty'].isReadOnly())
                QTest.keyClicks(form.edits['packs'], '123')
                self.assertEqual(form.edits['packs'].text(), '4')
                form.edits['uom'].setText('bottle'); self.assertFalse(form.edits['uom'].property('autoPopulated'))
                form.edits['additional_qty'].setText('50'); form.edits['lots'].setText('7')
                self.assertFalse(form.edits['additional_qty'].property('autoPopulated'))
                self.assertEqual((form.edits['packs'].text(), form.edits['sa_value'].text()), ('5', '$10.00'))
                self.assertTrue(form.reset_button.isEnabled()); form.reset_button.click()
                self.assertEqual((form.edits['additional_qty'].text(), form.edits['lots'].text()), ('', ''))
                self.assertEqual((form.edits['packs'].text(), form.edits['sa_value'].text()), ('', ''))
                self.assertEqual((form.edits['pack_size'].text(), form.edits['price'].text()), ('', ''))
                self.assertEqual(form.edits['uom'].text(), 'bottle')
                self.assertTrue(form.edits['additional_qty'].property('autoPopulated'))
                self.assertTrue(form.reset_button.isEnabled()); self.assertTrue(form.save())
                saved = json.loads(settings.value(form.storage_key(form.code)))
                self.assertNotIn('packs', saved); self.assertNotIn('sa_value', saved)
                self.assertEqual(saved['_calculation_overrides'], [])
                form.close()

    def test_cancel_restores_model_selection(self):
        with tempfile.TemporaryDirectory() as directory:
            settings = QSettings(str(Path(directory) / 'settings.ini'), QSettings.Format.IniFormat)
            models = (ForecastModel('tsb', 1, {2028: (11, 14, 15)}), ForecastModel('random_forest', 2, {2028: (5, 5, 5)}))
            medication = Medication('1-Drug', 'Drug', None, {}, models)
            page = SimpleNamespace(settings=settings, validated_path='source.xlsx', by_code={medication.code: medication}, selections={}, validated_rows=[(('A', 'Drug', '001'), '1')])
            def set_model(code, name):
                if name: page.selections[code] = name
                else: page.selections.pop(code, None)
            page.set_model = set_model
            with patch('desktop_app.ui.request_form.QThreadPool.globalInstance'):
                form = RequestForm(page, medication); form.set_editing(True)
                form.model_picker.setCurrentIndex(form.model_picker.findData('random_forest'))
                self.assertEqual(page.selections[medication.code], 'random_forest')
                form.cancel_button.click()
                self.assertEqual(form.model_picker.currentData(), '')
                self.assertNotIn(medication.code, page.selections)
                self.assertFalse(form.dirty); form.close()

    def test_model_period_and_pack_changes_recalculate(self):
        with tempfile.TemporaryDirectory() as directory:
            settings = QSettings(str(Path(directory) / 'settings.ini'), QSettings.Format.IniFormat)
            models = (ForecastModel('tsb', 1, {2028: (11, 14, 15)}), ForecastModel('random_forest', 2, {2028: (5, 5, 5)}))
            medication = Medication('1-Drug', 'Drug', None, {}, models)
            page = SimpleNamespace(settings=settings, validated_path='source.xlsx', by_code={medication.code: medication}, selections={}, validated_rows=[(('A', 'Drug', '001'), '1')])
            page.past_12_months_report = zero_stock_report()
            def set_model(code, name):
                if name: page.selections[code] = name
                else: page.selections.pop(code, None)
            page.set_model = set_model
            with patch('desktop_app.ui.request_form.load_request_sources', return_value=({}, [])), patch('desktop_app.ui.request_form.load_plant_parameters', return_value=({'TPHD': [('001', {'mrp': 'ND'})]}, [])):
                form = RequestForm(page, medication)
                settings.setValue(form.storage_key(medication.code), json.dumps({'start_date':'2028-01-01', 'projection_until':'2028-03-31', 'pack_size':'10', 'price':'1'}))
                form.load(medication.code); QThreadPool.globalInstance().waitForDone(); self.app.processEvents()
                self.assertEqual(form.edits['additional_qty'].text(), '40')
                form.model_picker.setCurrentIndex(form.model_picker.findData('random_forest'))
                self.assertEqual(form.edits['additional_qty'].text(), '20')
                form.set_editing(True); form.edits['pack_size'].setText('6')
                self.assertEqual(form.edits['additional_qty'].text(), '18')
                form.projection_override = '2028-04-30'; form.recalculate()
                self.assertEqual(form.edits['additional_qty'].placeholderText(), 'Unavailable')
                self.assertIn('missing', form.calculation_status.text())
                form.close()

if __name__ == '__main__': unittest.main()
