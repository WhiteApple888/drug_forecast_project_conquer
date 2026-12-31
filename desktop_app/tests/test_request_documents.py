import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QMessageBox
from desktop_app.ui.request_form import RequestForm


class RequestDocumentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.directory = Path(self.temp.name)
        medication = SimpleNamespace(code='1-Drug', name='Drug')
        self.settings = QSettings(str(self.directory / 'settings.ini'), QSettings.Format.IniFormat)
        self.page = SimpleNamespace(settings=self.settings, validated_path='source.xlsx', by_code={medication.code: medication},
                                    validated_rows=[(('A', 'Drug', '001; 002'), '1')])
        self.pool = patch('desktop_app.ui.request_form.QThreadPool.globalInstance'); self.pool.start()
        self.form = RequestForm(self.page, medication)
        self.save_dialog = patch('desktop_app.ui.request_form.QFileDialog.getSaveFileName',
            side_effect=lambda parent, title, suggested, filters: (str(self.form.document_path or self.directory / Path(suggested).name), filters))
        self.save_dialog.start()

    def tearDown(self):
        self.form.close(); self.save_dialog.stop(); self.pool.stop(); self.temp.cleanup()

    def save_as(self, path):
        with patch('desktop_app.ui.request_form.QFileDialog.getSaveFileName', return_value=(str(path), '')):
            return self.form.save_as()

    def load(self, path):
        with patch('desktop_app.ui.request_form.QFileDialog.getOpenFileName', return_value=(str(path), '')):
            return self.form.load_request()

    def test_edit_and_save_are_mutually_exclusive_and_cancel_keeps_edits(self):
        form = self.form; form.show(); self.app.processEvents()
        self.assertFalse(form.edit_button.isHidden()); self.assertTrue(form.save_button.isHidden())
        self.assertEqual(form.edit_button.text(), 'Edit')
        self.assertEqual(form.save_button.text(), 'Save')
        self.assertEqual(form.save_button.objectName(), 'primaryButton')
        form.edit_button.click()
        self.assertTrue(form.edit_button.isHidden()); self.assertFalse(form.save_button.isHidden())
        form.edits['vendor'].setText('Changed')
        with patch('desktop_app.ui.request_form.QFileDialog.getSaveFileName', return_value=('', '')):
            form.save_button.click()
        self.assertTrue(form.dirty); self.assertTrue(form.editing)
        self.assertTrue(form.edit_button.isHidden()); self.assertFalse(form.save_button.isHidden())
        path = self.directory / 'chosen.json'
        with patch('desktop_app.ui.request_form.QFileDialog.getSaveFileName', return_value=(str(path), '')):
            form.save_button.click()
        self.assertEqual(json.loads(path.read_text())['vendor'], 'Changed')
        self.assertFalse(form.edit_button.isHidden()); self.assertTrue(form.save_button.isHidden())

    def test_cancel_restores_form_after_reset_and_keeps_current_action(self):
        path = self.directory / 'saved.json'
        path.write_text(json.dumps({'vendor': 'Original vendor', 'pack_size': '10', 'price': '2',
            'uom': 'TAB', 'buyer': 'Original note', 'ata_new_value': '321', 'additional_qty': '25',
            '_calculation_overrides': ['additional_qty'], '_source_overrides': [], '_contract_action': 'extension'}))
        self.assertTrue(self.load(path))
        form = self.form; form.sources_loaded(form.source_token, {'uom': 'TAB', 'buyer': 'Original note'}, [])
        form.resize(1000, 850); form.show(); self.app.processEvents()
        original_bytes = path.read_bytes()
        form.edit_button.click(); self.app.processEvents()
        self.assertTrue(form.edit_button.isHidden()); self.assertFalse(form.cancel_button.isHidden())
        self.assertEqual(form.reset_button.text(), 'Reset'); self.assertTrue(form.reset_button.isEnabled())
        form.edits['vendor'].setText('Changed')
        form.edits['buyer'].setPlainText('Changed source')
        form.edits['additional_qty'].setText('99')
        form.action_picker.setCurrentIndex(form.action_picker.findData('renewal'))
        form.reset_button.click()
        self.assertEqual(form.edits['vendor'].text(), '')
        self.assertEqual(form.edits['ata_new_value'].text(), 'Unavailable')
        self.assertEqual(form.edits['buyer'].toPlainText(), 'Changed source')
        self.assertEqual(form.edits['uom'].text(), 'TAB')
        self.assertEqual(form.overrides, {})
        form.cancel_button.click(); self.app.processEvents()
        self.assertEqual(form.edits['vendor'].text(), 'Original vendor')
        self.assertEqual(form.edits['buyer'].toPlainText(), 'Original note')
        self.assertTrue(form.edits['buyer'].property('autoPopulated'))
        self.assertEqual(form.edits['ata_new_value'].text(), '$ 5.00')
        self.assertEqual(form.edits['additional_qty'].text(), '25')
        self.assertEqual(form.overrides['additional_qty'], '25')
        self.assertEqual(form.action_picker.currentData(), 'renewal')
        self.assertFalse(form.editing)
        self.assertFalse(form.edit_button.isHidden()); self.assertTrue(form.cancel_button.isHidden())
        self.assertTrue(form.save_button.isHidden()); self.assertEqual(path.read_bytes(), original_bytes)

    def test_action_navigation_and_cancel_keep_selected_tab(self):
        form = self.form; form.show(); self.app.processEvents()
        for action in ('extension', 'renewal', 'extension'):
            form.action_picker.setCurrentIndex(form.action_picker.findData(action))
            self.assertFalse(form.editing)
            self.assertFalse(form.edit_button.isHidden())
            for button in (form.cancel_button, form.reset_button, form.save_button):
                self.assertTrue(button.isHidden())
            form.edit_button.click(); self.assertTrue(form.editing)
            form.edits['vendor'].setText('Temporary')
            for button in (form.cancel_button, form.reset_button, form.save_button):
                self.assertFalse(button.isHidden())
            form.cancel_button.click()
            self.assertEqual(form.action_picker.currentData(), action)
            self.assertFalse(form.editing)
            self.assertEqual(form.edits['vendor'].text(), '')
            self.assertFalse(form.edit_button.isHidden())
            for button in (form.cancel_button, form.reset_button, form.save_button):
                self.assertTrue(button.isHidden())
        self.assertEqual(form.edit_button.objectName(), 'stockEdit')
        self.assertEqual(form.cancel_button.objectName(), 'comparisonClose')

    def test_cancel_preserves_a_source_value_that_arrived_during_editing(self):
        form = self.form; form.set_editing(True)
        form.edits['uom'].setText('Manual')
        form.sources_loaded(form.source_token, {'uom': 'TAB'}, [])
        form.cancel_button.click()
        self.assertEqual(form.edits['uom'].text(), 'TAB')
        self.assertTrue(form.edits['uom'].property('autoPopulated'))
        self.assertFalse(form.dirty)

    def test_cancel_restores_legacy_override_resolved_while_editing(self):
        path = self.directory / 'old.json'; path.write_text(json.dumps({'uom': 'Custom'}))
        self.assertTrue(self.load(path))
        form = self.form; form.set_editing(True); form.edits['uom'].setText('Temporary')
        form.sources_loaded(form.source_token, {'uom': 'TAB'}, [])
        form.cancel_button.click()
        self.assertEqual(form.edits['uom'].text(), 'Custom')
        self.assertFalse(form.edits['uom'].property('autoPopulated'))
        self.assertFalse(form.dirty)

    def test_cancel_preserves_preexisting_stock_changes(self):
        form = self.form; form.stored_values['out_stock'] = 'Feb 2028'; form.changed()
        self.assertTrue(form.dirty)
        form.set_editing(True); form.edits['vendor'].setText('Changed'); form.cancel_button.click()
        self.assertEqual(form.edits['vendor'].text(), '')
        self.assertEqual(form.stored_values['out_stock'], 'Feb 2028')
        self.assertTrue(form.dirty)

    def test_reset_clears_unmapped_fields_even_without_calculation_overrides(self):
        form = self.form; form.sources_loaded(form.source_token, {'uom': 'TAB'}, [])
        form.set_editing(True); form.edits['vendor'].setText('Vendor')
        form.edits['general_remarks'].setPlainText('Notes')
        self.assertEqual(form.overrides, {})
        self.assertTrue(form.reset_button.isEnabled()); form.reset_button.click()
        self.assertEqual(form.edits['vendor'].text(), '')
        self.assertEqual(form.edits['general_remarks'].toPlainText(), '')
        self.assertEqual(form.edits['uom'].text(), 'TAB')
        self.assertTrue(form.reset_button.isEnabled())

    def test_saved_reset_logs_cleared_fields_and_keeps_mapped_values(self):
        path = self.directory / 'saved.json'
        path.write_text(json.dumps({'vendor': 'Vendor', 'uom': 'TAB', 'buyer': 'Mapped',
                                    '_source_overrides': [], '_contract_action': 'renewal'}))
        self.assertTrue(self.load(path)); form = self.form
        form.sources_loaded(form.source_token, {'uom': 'TAB', 'buyer': 'Mapped'}, [])
        form.set_editing(True); form.reset_button.click()
        self.assertTrue(form.dirty); self.assertTrue(form.save())
        data = json.loads(path.read_text())
        self.assertEqual(data['vendor'], '')
        self.assertEqual((data['uom'], data['buyer']), ('TAB', 'Mapped'))
        self.assertIn({'field': 'vendor', 'previous': 'Vendor', 'new': '', 'origin': 'user'},
                      data['_change_log'][-1]['changes'])

    def test_save_always_prompts_and_prefills_active_file(self):
        form = self.form; first = self.directory / 'first.json'; second = self.directory / 'second.json'
        form.set_editing(True)
        with patch('desktop_app.ui.request_form.QFileDialog.getSaveFileName', return_value=(str(first), '')):
            self.assertTrue(form.save())
        form.set_editing(True); form.edits['vendor'].setText('New value')
        with patch('desktop_app.ui.request_form.QFileDialog.getSaveFileName', return_value=(str(second), '')) as dialog:
            self.assertTrue(form.save())
        self.assertEqual(dialog.call_args.args[2], str(first))
        self.assertEqual(form.document_path, second)
        self.assertNotEqual(json.loads(first.read_text())['vendor'], json.loads(second.read_text())['vendor'])

    def test_cancelling_file_picker_during_leave_keeps_the_form_open(self):
        form = self.form; form.set_editing(True); form.edits['vendor'].setText('Unsaved')
        with patch('desktop_app.ui.request_form.QMessageBox.question', return_value=QMessageBox.StandardButton.Save), \
             patch('desktop_app.ui.request_form.QFileDialog.getSaveFileName', return_value=('', '')):
            self.assertFalse(form.confirm_leave())
        self.assertTrue(form.dirty); self.assertTrue(form.editing)
        self.assertEqual(form.edits['vendor'].text(), 'Unsaved')
        self.assertFalse(form.save_button.isHidden())

    def test_changing_action_requires_edit_before_save(self):
        form = self.form
        self.assertFalse(form.editing)
        form.action_picker.setCurrentIndex(form.action_picker.findData('extension'))
        self.assertTrue(form.dirty); self.assertFalse(form.editing)
        self.assertFalse(form.edit_button.isHidden()); self.assertTrue(form.save_button.isHidden())
        form.edit_button.click()
        self.assertFalse(form.save_button.isHidden())

    def test_save_suggests_medication_and_creation_date_but_allows_rename(self):
        from datetime import date
        self.form.code = '5-ANAKINRA 100mg INJ'
        chosen = self.directory / 'custom.json'
        with patch('desktop_app.ui.request_form.date') as clock, \
             patch('desktop_app.ui.request_form.QFileDialog.getSaveFileName', return_value=(str(chosen), '')) as dialog:
            clock.today.return_value = date(2026, 12, 24)
            self.assertTrue(self.form.save())
        self.assertEqual(Path(dialog.call_args.args[2]).name, '5-ANAKINRA_100mg_INJ_renewal_2026-12-24.json')
        self.assertTrue(chosen.is_file())
        self.assertEqual(self.form.document_path, chosen)

    def test_suggested_name_uses_a_single_safe_path_component(self):
        self.form.code = '5-DRUG 10MG/ML INJ'
        with patch('desktop_app.ui.request_form.QFileDialog.getSaveFileName', return_value=('', '')) as dialog:
            self.assertFalse(self.form.save())
        self.assertTrue(Path(dialog.call_args.args[2]).name.startswith('5-DRUG_10MG_ML_INJ_renewal_'))

    def test_suggested_name_includes_selected_contract_action(self):
        from datetime import date
        self.form.code = '86-DONEPEZIL HCL 5MG TAB (PLAIN)'
        for action in ('renewal', 'extension'):
            with self.subTest(action=action), patch('desktop_app.ui.request_form.date') as clock, \
                 patch('desktop_app.ui.request_form.QFileDialog.getSaveFileName', return_value=('', '')) as dialog:
                clock.today.return_value = date(2026, 12, 24)
                self.form.action_picker.setCurrentIndex(self.form.action_picker.findData(action))
                self.assertFalse(self.form.save())
                self.assertEqual(Path(dialog.call_args.args[2]).name,
                                 f'86-DONEPEZIL_HCL_5MG_TAB_(PLAIN)_{action}_2026-12-24.json')

    def test_missing_extension_is_added_and_directory_is_reused(self):
        self.assertTrue(self.save_as(self.directory / 'request'))
        saved = self.directory / 'request.json'
        self.assertTrue(saved.is_file())
        self.assertEqual(self.form.filename.text(), str(saved))
        self.form.document_path = None
        with patch('desktop_app.ui.request_form.QFileDialog.getOpenFileName', return_value=('', '')) as dialog:
            self.assertFalse(self.form.load_request())
        self.assertEqual(dialog.call_args.args[2], str(self.directory))
        self.assertIn('All files (*)', dialog.call_args.args[3])

    def test_appended_extension_does_not_silently_overwrite(self):
        target = self.directory / 'request.json'
        target.write_text('existing')
        with patch('desktop_app.ui.request_form.QMessageBox.question', return_value=QMessageBox.StandardButton.No):
            self.assertFalse(self.save_as(self.directory / 'request'))
        self.assertEqual(target.read_text(), 'existing')
        self.assertIsNone(self.form.document_path)

    def test_extensionless_legacy_document_can_be_loaded(self):
        legacy = self.directory / 'old-request'
        legacy.write_text('{"vendor": "Legacy"}')
        self.assertTrue(self.load(legacy))
        self.assertEqual(self.form.edits['vendor'].text(), 'Legacy')

    def test_round_trip_history_action_and_save_as(self):
        form = self.form; first = self.directory / 'first.json'; second = self.directory / 'second.json'
        self.assertTrue(form.action_picker.isEnabled()); self.assertFalse(form.editing)
        self.assertEqual(form.action_picker.currentData(), 'renewal')
        form.action_picker.setCurrentIndex(1); self.assertTrue(form.dirty)
        form.set_editing(True); form.edits['vendor'].setText('Vendor')
        self.assertTrue(self.save_as(first))
        text = first.read_text(); data = json.loads(text)
        self.assertIn('\n  "', text); self.assertEqual(data['final_code'], ['001', '002'])
        self.assertEqual(data['_contract_action'], 'extension'); self.assertEqual(data['ata_new_value'], 'Unavailable')
        self.assertIn('manager', data); self.assertEqual(data['_version'], 1)
        self.assertEqual(next(iter(data)), 'stock_projection')
        self.assertTrue(any(c['field'] == '_contract_action' for c in data['_change_log'][0]['changes']))
        form.action_picker.setCurrentIndex(0); self.assertTrue(form.dirty)
        self.assertEqual(form.edits['ata_new_value'].text(), 'Unavailable')
        self.assertTrue(form.save()); self.assertEqual(len(json.loads(first.read_text())['_change_log']), 2)
        self.assertTrue(self.save_as(second)); self.assertEqual(len(json.loads(second.read_text())['_change_log']), 3)
        self.assertTrue(self.load(first)); self.assertEqual(form.document_path, first)
        self.assertEqual(form.edits['ata_new_value'].text(), 'Unavailable'); self.assertEqual(form.action_picker.currentData(), 'renewal')
        self.assertEqual(len(form.document_history), 2)

    def test_legacy_unknown_fields_override_and_selection(self):
        legacy = self.directory / 'old.json'
        legacy.write_text(json.dumps({'vendor': 'Old', 'ata_new_value': '9', 'additional_qty': '42', 'other': {'kept': True}}))
        self.assertTrue(self.load(legacy)); self.assertEqual(self.form.overrides['additional_qty'], '42')
        self.assertEqual(self.form.edits['vendor'].text(), 'Old')
        self.form.set_editing(True); self.form.edits['price'].setText('5')
        self.assertTrue(self.form.save()); data = json.loads(legacy.read_text())
        self.assertEqual(data['other'], {'kept': True}); self.assertEqual(data['additional_qty'], '42')
        self.assertEqual(self.form.filename.text(), str(legacy))
        self.assertTrue(any(change['field'] == 'price' and change['origin'] == 'user' for change in data['_change_log'][-1]['changes']))

    def test_invalid_and_unsaved_keep_current_state(self):
        good = self.directory / 'good.json'; bad = self.directory / 'bad.json'
        good.write_text('{"vendor": "replacement"}'); bad.write_text('{broken')
        self.form.set_editing(True); self.form.edits['vendor'].setText('unsaved')
        with patch('desktop_app.ui.request_form.QMessageBox.warning') as warning:
            self.assertFalse(self.load(bad)); warning.assert_called_once()
        self.assertEqual(self.form.edits['vendor'].text(), 'unsaved')
        bad.write_text('{"_version": 999, "_document_type": "request_form", "vendor": "wrong"}')
        with patch('desktop_app.ui.request_form.QMessageBox.warning'):
            self.assertFalse(self.load(bad))
        with patch('desktop_app.ui.request_form.QMessageBox.question', return_value=QMessageBox.StandardButton.Cancel):
            self.assertFalse(self.load(good))
        self.assertEqual(self.form.edits['vendor'].text(), 'unsaved')
        with patch('desktop_app.ui.request_form.QMessageBox.question', return_value=QMessageBox.StandardButton.Discard):
            self.assertTrue(self.load(good))
        self.assertEqual(self.form.edits['vendor'].text(), 'replacement')

    def test_mapped_fields_keep_their_origin_through_save_and_load(self):
        from desktop_app.renewal_sources import SOURCE_KEYS
        form = self.form
        form.sources_loaded(form.source_token, {'uom': 'TAB', 'legal_status': 'POM', 'buyer': 'Source note'}, [])
        self.assertTrue(all(form.edits[key].property('autoPopulated') for key in SOURCE_KEYS))
        form.set_editing(True); form.edits['buyer'].setPlainText('Edited note')
        self.assertFalse(form.edits['buyer'].property('autoPopulated'))
        path = self.directory / 'mapped.json'
        self.assertTrue(self.save_as(path))
        self.assertEqual(json.loads(path.read_text())['_source_overrides'], ['buyer'])
        self.assertTrue(form.edits['uom'].property('autoPopulated'))
        self.assertFalse(form.edits['buyer'].property('autoPopulated'))
        self.assertTrue(self.load(path))
        form.sources_loaded(form.source_token, {'uom': 'CHANGED', 'legal_status': 'POM', 'buyer': 'Source note'}, [])
        self.assertEqual(form.edits['uom'].text(), 'TAB')
        self.assertTrue(form.edits['uom'].property('autoPopulated'))
        self.assertFalse(form.edits['buyer'].property('autoPopulated'))
        self.assertFalse(form.dirty)
        form.set_editing(True); form.edits['buyer'].setPlainText('Source note')
        self.assertTrue(form.edits['buyer'].property('autoPopulated'))
        self.assertTrue(form.dirty)
        self.assertTrue(form.save())
        self.assertEqual(json.loads(path.read_text())['_source_overrides'], [])

    def test_older_document_infers_origin_without_replacing_values(self):
        path = self.directory / 'old.json'
        path.write_text(json.dumps({'uom': 'TAB', 'buyer': 'Custom', 'vendor': 'Vendor'}))
        self.assertTrue(self.load(path))
        self.assertEqual(self.form.action_picker.currentData(), 'extension')
        self.form.sources_loaded(self.form.source_token, {'uom': 'TAB', 'buyer': 'Mapped'}, [])
        self.assertTrue(self.form.edits['uom'].property('autoPopulated'))
        self.assertFalse(self.form.edits['buyer'].property('autoPopulated'))
        self.assertEqual(self.form.edits['buyer'].toPlainText(), 'Custom')
        self.assertFalse(self.form.dirty)
        self.assertTrue(self.form.save())
        self.assertEqual(json.loads(path.read_text())['_source_overrides'], ['buyer'])

    def test_legacy_origin_is_resolved_after_saving_while_sources_load(self):
        path = self.directory / 'old.json'
        path.write_text(json.dumps({'uom': 'TAB', 'buyer': 'Custom'}))
        self.assertTrue(self.load(path)); self.assertTrue(self.form.save())
        self.assertTrue(self.load(path))
        self.form.sources_loaded(self.form.source_token, {'uom': 'TAB', 'buyer': 'Mapped'}, [])
        self.assertTrue(self.form.edits['uom'].property('autoPopulated'))
        self.assertFalse(self.form.edits['buyer'].property('autoPopulated'))
        self.assertFalse(self.form.dirty)

    def test_unavailable_legacy_source_remains_pending(self):
        path = self.directory / 'old.json'
        path.write_text(json.dumps({'uom': 'TAB'}))
        self.assertTrue(self.load(path))
        self.form.sources_loaded(self.form.source_token, {'uom': ''}, ['Workbook unavailable'])
        self.assertTrue(self.form.edits['uom'].property('autoPopulated'))
        self.assertTrue(self.form.save())
        self.assertIn('uom', json.loads(path.read_text())['_source_origin_pending'])
        self.assertEqual(self.form.edits['uom'].text(), 'TAB')

    def test_edit_before_source_load_stays_an_override(self):
        form = self.form; form.set_editing(True)
        form.edits['uom'].setText('local')
        form.sources_loaded(form.source_token, {'uom': 'TAB'}, [])
        self.assertEqual(form.edits['uom'].text(), 'local')
        self.assertFalse(form.edits['uom'].property('autoPopulated'))
        self.assertTrue(form.dirty)

    def test_completion_signal_only_fires_after_success(self):
        events = []
        self.form.document_completed.connect(lambda title, filename: events.append((title, filename)))
        path = self.directory / 'request.json'
        with patch('desktop_app.ui.request_form.QMessageBox.warning'):
            self.assertFalse(self.save_as(self.directory / 'missing' / 'request.json'))
        self.assertEqual(events, [])
        self.assertTrue(self.save_as(path))
        self.assertEqual(events, [('Request saved', 'request.json')])
        self.assertTrue(self.load(path))
        self.assertEqual(events[-1], ('Request loaded', 'request.json'))
        invalid = self.directory / 'invalid.json'; invalid.write_text('{broken')
        with patch('desktop_app.ui.request_form.QMessageBox.warning'):
            self.assertFalse(self.load(invalid))
        self.assertEqual(len(events), 2)

    def test_stock_snapshot_and_report_changes_are_recorded(self):
        from decimal import Decimal
        months = tuple(range(24309, 24321))
        report = {'revision': 'report-v1', 'months': months,
                  'records': {'001': {'stock': Decimal('86516.125'), 'po': Decimal('5'),
                                      'months': {month: Decimal('1') for month in months}, 'bad': set()}}}
        self.page.past_12_months_report = report
        self.page.past_12_months_path = 'report.xlsx'
        self.form.stored_values.update({'excluded_soh': '-100', 'outstanding_po_sa': '2.5',
                                        '_po_report_revision': 'report-v1', 'start_date': '2028-01-01',
                                        'out_stock': ''})
        self.form.projection_override = '2028-03-31'
        self.form.recalculate()
        self.form.changed()
        path = self.directory / 'stock.json'; self.assertTrue(self.save_as(path))
        data = json.loads(path.read_text())
        self.assertEqual(data['stock_projection'], {
            'stock_balance': '86516.125', 'excluded_soh': '-100', 'outstanding_po_sa': '2.5',
            'ad_hoc_qty_adjustment': '0', 'net_soh': '86418.625', 'start_date': '2028-01-01',
            'out_stock': '', 'projection_until': '2028-03-31'})
        self.assertEqual(data['outstanding_po_sa'], '2.5')
        self.assertEqual(data['_po_report_revision'], 'report-v1')
        self.assertTrue(self.load(path))
        self.assertEqual(self.form.stored_values['start_date'], '2028-01-01')
        report['records']['001']['stock'] = Decimal('86520')
        self.assertTrue(self.form.save())
        data = json.loads(path.read_text())
        self.assertEqual(data['stock_projection']['stock_balance'], '86520')
        self.assertEqual(data['stock_projection']['net_soh'], '86422.5')
        changes = data['_change_log'][-1]['changes']
        self.assertTrue(any(c['field'] == 'stock_projection.stock_balance' and c['origin'] == 'mapped' for c in changes))
        self.assertTrue(any(c['field'] == 'stock_projection.net_soh' and c['origin'] == 'calculated' for c in changes))
        self.assertTrue(self.form.save())
        self.assertEqual(json.loads(path.read_text())['_change_log'][-1]['changes'], [])

    def test_stock_edit_history_uses_the_previously_displayed_report_value(self):
        from decimal import Decimal
        months = tuple(range(24309, 24321))
        self.page.past_12_months_report = {'revision': 'v1', 'months': months,
            'records': {'001': {'stock': Decimal('100'), 'po': Decimal('5'),
                                 'months': {month: Decimal(0) for month in months}, 'bad': set()}}}
        path = self.directory / 'stock.json'; self.assertTrue(self.save_as(path))
        self.form.stored_values.update({'outstanding_po_sa': '12', '_po_report_revision': 'v1'})
        self.form.changed(); self.assertTrue(self.form.save())
        data = json.loads(path.read_text())
        self.assertEqual(data['stock_projection']['outstanding_po_sa'], '12')
        self.assertIn({'field': 'outstanding_po_sa', 'previous': '5', 'new': '12', 'origin': 'user'},
                      data['_change_log'][-1]['changes'])

    def test_stock_snapshot_unavailable_and_unknown_values_are_preserved(self):
        path = self.directory / 'old.json'
        path.write_text(json.dumps({'vendor': 'Saved', 'stock_projection': {'custom': 'keep'}}))
        self.assertTrue(self.load(path)); self.assertTrue(self.form.save())
        saved = json.loads(path.read_text())
        self.assertEqual(next(iter(saved)), 'stock_projection')
        stock = saved['stock_projection']
        self.assertEqual(stock['custom'], 'keep')
        self.assertEqual(stock['stock_balance'], '')
        self.assertEqual(stock['net_soh'], '')
        self.assertEqual(stock['ad_hoc_qty_adjustment'], '0')
        self.assertEqual(stock['projection_until'], '')

    def test_stock_changes_are_in_document_history(self):
        path = self.directory / 'request.json'
        self.assertTrue(self.save_as(path))
        self.form.stored_values['out_stock'] = 'Feb 2028'
        self.form.changed()
        self.assertTrue(self.form.dirty)
        self.assertTrue(self.form.save())
        changes = json.loads(path.read_text())['_change_log'][-1]['changes']
        self.assertTrue(any(c['field'] == 'out_stock' and c['new'] == 'Feb 2028' and c['origin'] == 'user' for c in changes))

    def test_failed_save_keeps_unsaved_changes(self):
        self.form.action_picker.setCurrentIndex(1)
        with patch('desktop_app.ui.request_form.QMessageBox.warning') as warning:
            self.assertFalse(self.save_as(self.directory / 'missing' / 'file.json'))
            warning.assert_called_once()
        self.assertTrue(self.form.dirty)
        self.assertIsNone(self.form.document_path)

    def test_external_change_is_not_overwritten(self):
        path = self.directory / 'one.json'; self.assertTrue(self.save_as(path))
        path.write_text('external edit')
        with patch('desktop_app.ui.request_form.QMessageBox.warning') as warning:
            self.assertFalse(self.form.save()); warning.assert_called_once()
        self.assertEqual(path.read_text(), 'external edit')


if __name__ == '__main__': unittest.main()
