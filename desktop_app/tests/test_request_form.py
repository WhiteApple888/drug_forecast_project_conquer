import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import json
import tempfile
from datetime import date
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QAbstractAnimation, QEvent, QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLineEdit, QMessageBox

from desktop_app.ui.contract_renewal import ContractRenewalPage, StockDateEdit
from desktop_app.ui.request_form import SECTIONS


class RequestFormTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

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

    def test_request_tab_requires_all_stock_edits_to_end(self):
        with tempfile.TemporaryDirectory() as directory:
            settings = QSettings(str(Path(directory) / 'settings.ini'), QSettings.Format.IniFormat)
            page = ContractRenewalPage(settings=settings)
            rows = [(('A', 'First', '001', '', '', '', '', '', '', ''), '1'),
                    (('B', 'Second', '002', '', '', '', '', '', '', ''), '2')]
            page.file_loaded(None, 'validated', 'source.xlsx', rows, '')
            page.file_loaded(None, 'consumption', 'actual.csv', {}, '')
            page.file_loaded(None, 'past_12_months', 'report.xlsx', {'months': (), 'records': {}}, '')
            with patch('desktop_app.ui.request_form.QThreadPool.globalInstance'):
                page.open_row(page.proxy.index(0, 0))
                overlay = page.overlay
                first = overlay.panels[0]
                request_index = overlay.tabs.indexOf(overlay.request_form)
                self.assertTrue(overlay.tabs.isTabEnabled(request_index))
                first.begin_stock_edit()
                self.assertFalse(overlay.tabs.isTabEnabled(request_index))
                self.assertFalse(overlay.load_request_button.isEnabled())
                self.assertIn('Save or cancel', overlay.tabs.tabToolTip(request_index))
                overlay.tabs.setCurrentIndex(request_index)
                self.assertEqual(overlay.tabs.currentIndex(), 0)
                with patch.object(overlay.request_form, 'load_request') as load:
                    overlay.load_request()
                    load.assert_not_called()
                first.cancel_stock_edit()
                self.assertTrue(overlay.tabs.isTabEnabled(request_index))
                overlay.tabs.setCurrentIndex(request_index)
                self.assertEqual(overlay.tabs.currentIndex(), request_index)
                overlay.tabs.setCurrentIndex(0)
                overlay.add_panel(first.medication)
                second = overlay.panels[1]
                first.begin_stock_edit(); second.begin_stock_edit()
                first.cancel_stock_edit()
                self.assertFalse(overlay.tabs.isTabEnabled(request_index))
                second.cancel_stock_edit()
                self.assertTrue(overlay.tabs.isTabEnabled(request_index))
                self.assertTrue(overlay.load_request_button.isEnabled())
                first.begin_stock_edit()
                first.stock_table.item(0, 3).setText('invalid')
                self.assertFalse(first.save_stock())
                self.assertFalse(overlay.tabs.isTabEnabled(request_index))
                first.stock_table.item(0, 3).setText('0')
                with patch('desktop_app.ui.contract_renewal.net_soh', return_value=0), patch('desktop_app.ui.contract_renewal.project_stockout', return_value=(None, '')):
                    self.assertTrue(first.save_stock())
                self.assertTrue(overlay.tabs.isTabEnabled(request_index))
                with patch.object(overlay.request_form, 'confirm_leave', return_value=True):
                    overlay.reject()
            page.close()

    def test_calendar_animation_respects_input_and_system_preference(self):
        editor = StockDateEdit()
        show = QEvent(QEvent.Type.Show)
        with patch.object(QApplication, 'isEffectEnabled', return_value=True):
            editor._pointer_open = True
            editor.eventFilter(editor.calendarWidget(), show)
            self.assertEqual(editor._calendar_animation.state(), QAbstractAnimation.State.Running)
            editor._pointer_open = False
            editor.eventFilter(editor.calendarWidget(), show)
            self.assertEqual(editor._calendar_animation.state(), QAbstractAnimation.State.Stopped)
            self.assertEqual(editor._calendar_opacity.opacity(), 1.0)
        with patch.object(QApplication, 'isEffectEnabled', return_value=False):
            editor._pointer_open = True
            editor.eventFilter(editor.calendarWidget(), show)
            self.assertEqual(editor._calendar_animation.state(), QAbstractAnimation.State.Stopped)
            self.assertEqual(editor._calendar_opacity.opacity(), 1.0)
        editor.deleteLater()

    def test_uom_override_reopening_and_stale_source_result(self):
        from types import SimpleNamespace
        from desktop_app.ui.request_form import RequestForm
        with tempfile.TemporaryDirectory() as directory:
            settings = QSettings(str(Path(directory) / 'settings.ini'), QSettings.Format.IniFormat)
            first = SimpleNamespace(code='1-First', name='First')
            second = SimpleNamespace(code='2-Second', name='Second')
            page = SimpleNamespace(settings=settings, validated_path='source.xlsx',
                medications=[first, second], by_code={first.code: first, second.code: second},
                validated_rows=[(('A', 'First', '001', '', '', '', '', '', '', ''), '1'),
                                (('B', 'Second', '002', '', '', '', '', '', '', ''), '2')])
            with patch('desktop_app.ui.request_form.QThreadPool.globalInstance') as pool:
                form = RequestForm(page, first, comparison=True)
                first_token = form.source_token
                form.sources_loaded(first_token, {'uom': 'tablet'}, [])
                self.assertEqual(form.edits['uom'].text(), 'tablet')
                form.edit_button.click(); form.save()
                self.assertNotIn('uom', json.loads(settings.value(form.storage_key(first.code))))
                form.edit_button.click(); form.edits['uom'].setText('local'); form.save()
                form.load(first.code); stale_token = form.source_token
                form.sources_loaded(stale_token, {'uom': 'vial'}, [])
                self.assertEqual(form.edits['uom'].text(), 'local')
                self.assertIn('Workbook UOM: vial', form.content.uom_status.text())
                form.picker.setCurrentIndex(form.picker.findData(second.code))
                second_token = form.source_token
                form.sources_loaded(stale_token, {'uom': 'stale'}, [])
                self.assertEqual(form.edits['uom'].text(), '')
                self.assertIn('Loading', form.content.uom_status.text())
                form.sources_loaded(second_token, {'uom': ''}, ['Preparation workbook: no ITEM_CODE match for 002.'])
                self.assertEqual(form.edits['uom'].placeholderText(), '-')
                self.assertIn('no ITEM_CODE match', form.content.uom_status.text())
                form.edit_button.click(); form.save()
                self.assertNotIn('uom', json.loads(settings.value(form.storage_key(second.code))))
                form.picker.setCurrentIndex(form.picker.findData(first.code))
                self.assertEqual(form.edits['uom'].text(), 'local')
                form.sources_loaded(form.source_token, {'uom': 'capsule'}, [])
                self.assertEqual(form.edits['uom'].text(), 'local')
                self.assertIn('capsule', form.content.uom_status.text())
                form.picker.setCurrentIndex(form.picker.findData(second.code))
                form.edit_button.click(); form.edits['uom'].setText('typed while loading')
                form.sources_loaded(form.source_token, {'uom': 'tablet'}, [])
                self.assertEqual(form.edits['uom'].text(), 'typed while loading')
                self.assertTrue(form.dirty)
                form.close()

    def test_net_soh_uses_signed_decimal_values_and_treats_blanks_as_zero(self):
        from desktop_app.ui.contract_renewal import net_soh
        self.assertEqual(net_soh(['1,000.25', '-100', '12.5', '-3']), '909.75')
        self.assertEqual(net_soh(['1', '', '2', ' ']), '3')
        self.assertEqual(net_soh(['', '', '', '']), '0')
        for values in (['1', 'invalid', '2', '0'], ['1', '2', '3', 'NaN']):
            self.assertIsNone(net_soh(values))

    def test_stock_grouping_and_live_edit_preserve_raw_values(self):
        from decimal import Decimal
        with tempfile.TemporaryDirectory() as directory:
            settings = QSettings(str(Path(directory) / 'settings.ini'), QSettings.Format.IniFormat)
            page = ContractRenewalPage(settings=settings)
            page.resize(1000, 700); page.show()
            rows = [(('A', 'First', '001', '', '', '', '', '', '', ''), '1')]
            months = tuple(range(24309, 24321))
            report = {'months': months, 'records': {'001': {'stock': Decimal(96592), 'po': Decimal(19980), 'months': {m: Decimal(0) for m in months}, 'bad': set()}}}
            page.file_loaded(None, 'validated', 'source.xlsx', rows, '')
            page.file_loaded(None, 'consumption', 'actual.csv', {}, '')
            page.file_loaded(None, 'past_12_months', 'report.xlsx', report, '')
            page.open_row(page.proxy.index(0, 0)); self.app.processEvents()
            panel = page.overlay.panels[0]; table = panel.stock_table
            self.assertEqual([table.item(0, col).text() for col in (0, 2, 4)], ['96,592', '19,980', '116,572'])
            panel.begin_stock_edit(); table.editItem(table.item(0, 3)); self.app.processEvents()
            editor = table.findChild(QLineEdit)
            QTest.keyClick(editor, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
            QTest.keyClicks(editor, '-12345.5')
            self.assertEqual(editor.text(), '-12,345.5')
            self.assertEqual(table.item(0, 4).text(), '104,226.5')
            table.itemDelegate().commitData.emit(editor); table.itemDelegate().closeEditor.emit(editor)
            self.assertTrue(panel.save_stock())
            data = json.loads(settings.value(panel.request_form.storage_key(panel.medication.code)))
            self.assertEqual(data['ad_hoc_qty_adjustment'], '-12345.5')
            self.assertEqual(table.item(0, 3).text(), '-12,345.5')
            self.assertEqual([table.item(0, col).text() for col in (5, 6, 7)], [date.today().isoformat(), '-', '-'])
            with patch.object(QMessageBox, 'question', return_value=QMessageBox.StandardButton.Discard):
                page.overlay.reject()
            page.close()

    def test_projection_updates_table_and_request_form(self):
        from dataclasses import replace
        from decimal import Decimal
        from desktop_app.alerts import ForecastModel
        with tempfile.TemporaryDirectory() as directory, patch('desktop_app.ui.request_form.QThreadPool.globalInstance'):
            settings = QSettings(str(Path(directory) / 'settings.ini'), QSettings.Format.IniFormat)
            page = ContractRenewalPage(settings=settings)
            rows = [(('A', 'First', '001', '', '', '', '', '', '', ''), '1')]
            months = tuple(range(24309, 24321))
            report = {'months': months, 'records': {'001': {'stock': Decimal(10), 'po': Decimal(5), 'months': {m: Decimal(0) for m in months}, 'bad': set()}}}
            page.file_loaded(None, 'validated', 'source.xlsx', rows, '')
            page.file_loaded(None, 'consumption', 'actual.csv', {}, '')
            page.file_loaded(None, 'past_12_months', 'report.xlsx', report, '')
            page.open_row(page.proxy.index(0, 0)); self.app.processEvents()
            panel = page.overlay.panels[0]; form = page.overlay.request_form
            model = ForecastModel('test', 1, {2024: [31, 29]}, ('a', 'b'), 2)
            other = ForecastModel('other', 2, {2024: [62, 58]}, ('a', 'b'), 2)
            medication = replace(panel.medication, models=(model, other))
            page.by_code[medication.code] = medication; panel.medication = medication
            panel.refresh(); panel.refresh_stock_table()
            self.assertEqual(panel.stock_table.item(0, 5).text(), date.today().strftime('%d-%m-%Y'))
            self.assertIn('Start Date must be between', panel.projection_message.text())
            panel.begin_stock_edit()
            panel.stock_table.editItem(panel.stock_table.item(0, 5)); self.app.processEvents()
            editor = panel.stock_table.findChildren(StockDateEdit)[-1]
            self.assertIsNotNone(editor)
            self.assertEqual(editor.date().toString('yyyy-MM-dd'), date.today().isoformat())
            self.assertEqual(editor.calendarWidget().objectName(), 'customStartCalendar')
            self.assertEqual(editor.displayFormat(), 'dd-MM-yyyy')
            self.assertIn('01-01-2024', editor.accessibleDescription())
            panel.stock_table.itemDelegate().closeEditor.emit(editor)
            panel.stock_table.item(0, 5).setText('20-01-2024')
            self.assertEqual(panel.stock_table.item(0, 6).text(), '03-02-2024')
            panel.stock_table.item(0, 7).setText('2024-02-03')
            panel.stock_table.editItem(panel.stock_table.item(0, 7)); self.app.processEvents()
            projection_editor = panel.stock_table.findChildren(StockDateEdit)[-1]
            self.assertIn('#b42318', projection_editor.styleSheet())
            from PySide6.QtCore import QDate
            projection_editor.setDate(QDate(2024, 2, 2))
            self.assertIn('#b42318', projection_editor.styleSheet())
            projection_editor.setDate(QDate(2024, 2, 4))
            self.assertEqual(projection_editor.styleSheet(), '')
            panel.stock_table.itemDelegate().closeEditor.emit(projection_editor)
            panel.stock_table.item(0, 3).setText('-5')
            self.assertEqual(panel.stock_table.item(0, 6).text(), '29-01-2024')
            self.assertTrue(panel.save_stock())
            self.assertEqual(json.loads(settings.value(form.storage_key(form.code)))['start_date'], '2024-01-20')
            self.assertIn('2024-01-29', form.calculation_detail.text())
            page.overlay.model_changed(medication.code, 'other')
            self.assertEqual(panel.stock_table.item(0, 6).text(), '24-01-2024')
            self.assertIn('2024-01-24', form.calculation_detail.text())
            page.overlay.model_changed(medication.code, 'test')
            panel.begin_stock_edit(); panel.stock_table.item(0, 5).setText('2025-01-01')
            self.assertFalse(panel.save_stock())
            self.assertEqual(panel.stock_table.item(0, 6).text(), '-')
            panel.cancel_stock_edit()
            self.assertEqual(panel.stock_table.item(0, 6).text(), '29-01-2024')
            with patch.object(QMessageBox, 'question', return_value=QMessageBox.StandardButton.Discard):
                page.overlay.reject()
            page.close()

    def test_projection_override_drafts_and_saved_document(self):
        with tempfile.TemporaryDirectory() as directory, patch('desktop_app.ui.request_form.QThreadPool.globalInstance'):
            settings = QSettings(str(Path(directory) / 'settings.ini'), QSettings.Format.IniFormat)
            page = ContractRenewalPage(settings=settings)
            page.resize(1000, 700); page.show()
            rows = [(('A', 'First', '001', '', '', '', '', '', '', ''), '1')]
            page.file_loaded(None, 'validated', 'source.xlsx', rows, '')
            page.file_loaded(None, 'consumption', 'actual.csv', {}, '')
            page.file_loaded(None, 'past_12_months', 'report.xlsx', {'months': (), 'records': {}}, '')
            page.open_row(page.proxy.index(0, 0)); self.app.processEvents()
            form = page.overlay.request_form; panel = page.overlay.panels[0]
            document = {'latest_award': 'Award 30/11/2023', 'legal_status': 'EX', 'projection_until': '2024-06-01'}
            form.load(form.code, document=document); page.overlay.refresh_stock_tables()
            self.assertEqual(form.edits['projection_until'].text(), '01-06-2024')
            self.assertEqual(panel.stock_table.item(0, 7).text(), '01-06-2024')
            form.set_editing(True)
            self.assertTrue(form.edits['projection_until'].isReadOnly())
            form.cancel_editing()
            panel.begin_stock_edit()
            self.assertNotIn('projection_until', panel.stock_changes())
            panel.stock_table.editItem(panel.stock_table.item(0, 7)); self.app.processEvents()
            editor = panel.stock_table.findChild(StockDateEdit)
            self.assertIsNotNone(editor)
            self.assertTrue(editor.calendarPopup())
            self.assertEqual(editor.accessibleName(), 'Projection Until')
            panel.stock_table.clearFocus(); self.app.processEvents()
            panel.stock_table.item(0, 1).setText('42')
            panel.stock_table.item(0, 3).setText('7')
            panel.reset_stock_edits()
            self.assertEqual([panel.stock_table.item(0, col).text() for col in (1, 3, 5, 7)], ['0', '0', date.today().strftime('%d-%m-%Y'), '29-02-2024'])
            panel.cancel_stock_edit()
            form.set_editing(True); form.reset_projection()
            self.assertEqual(form.edits['projection_until'].text(), '29-02-2024')
            self.assertEqual(panel.stock_table.item(0, 7).text(), '01-06-2024')
            form.cancel_editing()
            self.assertEqual(form.edits['projection_until'].text(), '01-06-2024')
            panel.begin_stock_edit(); panel.reset_projection_date()
            self.assertEqual(panel.stock_table.item(0, 7).text(), '29-02-2024')
            panel.cancel_stock_edit()
            self.assertEqual(panel.stock_table.item(0, 7).text(), '01-06-2024')
            form.set_editing(True); form.reset_projection()
            path = Path(directory) / 'request.json'
            self.assertTrue(form._save_to(path, True))
            self.assertEqual(json.loads(path.read_text())['projection_until'], '')
            self.assertEqual(panel.stock_table.item(0, 7).text(), '29-02-2024')
            form.load(form.code, document=json.loads(path.read_text()))
            self.assertEqual(form.edits['projection_until'].text(), '29-02-2024')
            with patch.object(QMessageBox, 'question', return_value=QMessageBox.StandardButton.Discard):
                page.overlay.reject()
            page.close()

    def test_edit_save_reopen_and_record_isolation(self):
        with tempfile.TemporaryDirectory() as directory:
            settings = QSettings(str(Path(directory) / 'settings.ini'), QSettings.Format.IniFormat)
            page = ContractRenewalPage(settings=settings)
            page.resize(1000, 700); page.show()
            rows = [(('A', 'First', '001', '', '', '', '', '', '', ''), '1'),
                    (('B', 'Second', '002', '', '', '', '', '', '', '', ''), '2')]
            from decimal import Decimal
            months = tuple(range(24309, 24321))
            page.past_12_months_path = 'report.xlsx'
            page.past_12_months_report = {'months': months, 'records': {'001': {'stock': Decimal(100), 'po': Decimal(14), 'months': {m: Decimal(0) for m in months}, 'bad': set()}}}
            page.file_loaded(None, 'validated', 'source.xlsx', rows, '')
            page.file_loaded(None, 'consumption', 'actual.csv', {}, '')
            page.file_loaded(None, 'past_12_months', 'report.xlsx', page.past_12_months_report, '')
            page.open_row(page.proxy.index(0, 0)); self.app.processEvents()
            overlay = page.overlay; form = overlay.request_form
            table = overlay.panels[0].stock_table
            self.assertEqual(table.columnCount(), 8)
            self.assertEqual([table.horizontalHeaderItem(i).text() for i in range(8)], ['Current Stock on Hand (SOH)', 'Qty (minus from SOH)', 'Outstanding PO&SA', 'Ad-hoc Qty Adjustment (+/-)', 'Net SOH', 'Start Date', 'Out of Stock By', 'Projection Until'])
            self.assertEqual(table.item(0, 0).text(), '100')
            self.assertEqual(table.item(0, 1).text(), '0')
            self.assertEqual([table.item(0, col).text() for col in (5, 6, 7)], [date.today().strftime('%d-%m-%Y'), '-', '-'])
            self.assertEqual(table.item(0, 3).text(), '0')
            self.assertEqual(table.item(0, 4).text(), '114')
            self.assertEqual(table.editTriggers(), table.EditTrigger.NoEditTriggers)
            settings.setValue(form.storage_key(form.code), json.dumps({'pp2027': 'existing', 'sourcing': 'saved guidance', 'manager': 'saved approval', 'mpp_msp': 'old', 'excluded_soh': '42', 'out_stock': 'Dec 2027', 'projection_until': 'Jan 2028', 'sa_value': '500', 'latest_award': 'Award', 'legal_status': 'Active', 'term_contract_qty_to_raise': '12', 'contract_balance_qty': '33', 'contract_number': 'C-123', 'original_qty': '1000', 'previous_qty': '250', 'ich_mrp': 'legacy', 'ata_amount': 'legacy amount'}))
            form.load(form.code); overlay.refresh_stock_tables()
            self.assertEqual([table.item(0, col).text() for col in (1, 6, 7)], ['42', '-', 'Jan 2028'])
            panel = overlay.panels[0]; panel.begin_stock_edit()
            self.assertFalse(table.item(0, 4).flags() & Qt.ItemFlag.ItemIsEditable)
            self.assertFalse(table.item(0, 0).flags() & Qt.ItemFlag.ItemIsEditable)
            self.assertFalse(table.item(0, 2).flags() & Qt.ItemFlag.ItemIsEditable)
            self.assertTrue(table.item(0, 3).flags() & Qt.ItemFlag.ItemIsEditable)
            self.assertFalse(table.item(0, 6).flags() & Qt.ItemFlag.ItemIsEditable)
            table.item(0, 3).setText('-25')
            self.assertEqual(table.item(0, 4).text(), '131')
            with patch.object(QMessageBox, 'question', return_value=QMessageBox.StandardButton.Cancel):
                self.assertFalse(panel.confirm_stock_leave())
            self.assertTrue(panel.save_stock())
            self.assertNotIn('stock_balance', json.loads(settings.value(form.storage_key(form.code))))
            self.assertNotIn('net_soh', json.loads(settings.value(form.storage_key(form.code))))
            self.assertEqual(table.item(0, 2).text(), '14')
            self.assertEqual(form.stored_values['out_stock'], 'Dec 2027')
            panel.begin_stock_edit(); table.item(0, 3).setText('invalid'); self.assertEqual(table.item(0, 4).text(), '-'); panel.cancel_stock_edit()
            self.assertEqual(table.item(0, 2).text(), '14')
            self.assertEqual(table.item(0, 4).text(), '131')
            panel.begin_stock_edit(); table.setCurrentCell(0, 3); table.setFocus()
            table.editItem(table.item(0, 3)); self.app.processEvents()
            editor = table.findChild(QLineEdit); self.assertIsNotNone(editor)
            QTest.keyClick(editor, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
            QTest.keyClicks(editor, '-25'); self.assertEqual(table.item(0, 4).text(), '131')
            table.itemDelegate().commitData.emit(editor)
            table.itemDelegate().closeEditor.emit(editor)
            self.assertTrue(panel.save_stock()); self.assertEqual(table.item(0, 2).text(), '14')
            self.assertEqual(len(form.edits), sum(len(fields) for _, fields in SECTIONS) - 38)
            self.assertEqual(len(form.edits), len(set(form.edits)))
            self.assertNotIn('manager', form.edits)
            self.assertNotIn('out_stock', form.edits)
            self.assertTrue(form.content.cards[1].isAncestorOf(form.edits['sa_value']))
            self.assertTrue(form.content.cards[2].isAncestorOf(form.edits['latest_award']))
            self.assertEqual(form.edits['sa_value'].text(), '')
            self.assertEqual(form.edits['sa_value'].placeholderText(), 'Unavailable')
            self.assertEqual([form.edits[key].text() for key in ('contract_number', 'original_qty', 'previous_qty')], ['C-123', '1,000', '250'])
            self.assertEqual(form.edits['latest_award'].toPlainText(), 'Award')
            self.assertEqual(form.edits['legal_status'].toPlainText(), 'Active')
            self.assertEqual(form.edits['mpp_msp'].toPlainText(), 'old')
            self.assertEqual([item.layout().itemAt(1).widget().accessibleName() for item in form.content.cards[2].items], ['Legal status', 'Latest GPO Award', 'MPP & MSP', "Buyer's Note", 'JOW Remarks', 'Drug Master / iPharm remarks', 'Remarks'])
            form.edits['drug_master_remarks'].setPlainText('Drug note')
            self.assertTrue(form.content.cards[2].isAncestorOf(form.edits['mpp_msp']))
            form.edits['mpp_msp'].setPlainText('updated')
            form.edits['additional_qty'].setText('123.45')
            form.edits['purchaser'].setPlainText('Purchaser projection')
            form.edits['pharmacist'].setPlainText('Pharmacist approval')
            form.edits['buyer'].setPlainText('First line\nSecond line')
            self.assertTrue(form.dirty)
            self.assertTrue(form.save()); self.assertFalse(form.dirty)
            document = json.loads(form.document_path.read_text())
            self.assertEqual(document['stock_projection'], {
                'stock_balance': '100', 'excluded_soh': '42', 'outstanding_po_sa': '14',
                'ad_hoc_qty_adjustment': '-25', 'net_soh': '131', 'start_date': date.today().isoformat(),
                'out_stock': '', 'projection_until': 'Jan 2028'})
            self.assertEqual(json.loads(settings.value(form.storage_key(form.code)))['pp2027'], 'existing')
            self.assertEqual(json.loads(settings.value(form.storage_key(form.code)))['sourcing'], 'saved guidance')
            self.assertEqual(json.loads(settings.value(form.storage_key(form.code)))['manager'], 'saved approval')
            self.assertEqual(json.loads(settings.value(form.storage_key(form.code)))['ata_amount'], 'legacy amount')
            self.assertEqual(json.loads(settings.value(form.storage_key(form.code)))['term_contract_qty_to_raise'], '12')
            self.assertEqual(json.loads(settings.value(form.storage_key(form.code)))['contract_balance_qty'], '33')
            self.assertEqual(json.loads(settings.value(form.storage_key(form.code)))['projection_until'], 'Jan 2028')
            overlay.reject(); self.app.processEvents()
            page.open_row(page.proxy.index(1, 0)); self.app.processEvents()
            self.assertEqual(page.overlay.request_form.edits['additional_qty'].text(), '')
            page.overlay.reject(); self.app.processEvents()
            page.open_row(page.proxy.index(0, 0)); self.app.processEvents()
            form = page.overlay.request_form
            self.assertEqual(page.overlay.panels[0].stock_table.item(0, 2).text(), '14')
            self.assertEqual(page.overlay.panels[0].stock_table.item(0, 3).text(), '-25')
            self.assertEqual([page.overlay.panels[0].stock_table.item(0, col).text() for col in (4, 5)], ['131', date.today().isoformat()])
            self.assertEqual(form.edits['drug_master_remarks'].toPlainText(), 'Drug note')
            self.assertEqual(form.edits['additional_qty'].text(), '123.45')
            self.assertEqual(form.edits['ata_new_value'].text(), 'Unavailable')
            self.assertEqual(form.edits['purchaser'].toPlainText(), 'Purchaser projection')
            self.assertEqual(form.edits['pharmacist'].toPlainText(), 'Pharmacist approval')
            self.assertEqual(form.edits['contract_number'].text(), 'C-123')
            self.assertIn('legacy', form.content.plant_saved.text())
            from PySide6.QtWidgets import QAbstractItemView
            self.assertEqual(form.content.plant_table.editTriggers(), QAbstractItemView.EditTrigger.NoEditTriggers)
            self.assertEqual(form.edits['buyer'].toPlainText(), 'First line\nSecond line')
            self.assertEqual(form.edits['mpp_msp'].toPlainText(), 'updated')
            form.edits['additional_qty'].setText('unsaved')
            with patch.object(QMessageBox, 'question', return_value=QMessageBox.StandardButton.Cancel):
                page.overlay.reject()
            self.assertIsNotNone(page.overlay)
            with patch.object(QMessageBox, 'question', return_value=QMessageBox.StandardButton.Discard):
                page.overlay.reject()
            self.app.processEvents(); page.close()
            page2 = ContractRenewalPage(settings=QSettings(str(Path(directory) / 'settings.ini'), QSettings.Format.IniFormat))
            page2.file_loaded(None, 'validated', 'source.xlsx', rows, '')
            page2.file_loaded(None, 'consumption', 'actual.csv', {}, '')
            page2.file_loaded(None, 'past_12_months', 'report.xlsx', {'months': (), 'records': {}}, '')
            page2.open_row(page2.proxy.index(0, 0)); self.app.processEvents()
            self.assertEqual(page2.overlay.request_form.edits['additional_qty'].text(), '123.45')
            page2.overlay.reject(); page2.close()

    def test_source_values_overrides_and_edit_mode(self):
        from types import SimpleNamespace
        from desktop_app.ui.request_form import RequestForm
        with tempfile.TemporaryDirectory() as directory:
            settings = QSettings(str(Path(directory) / 'settings.ini'), QSettings.Format.IniFormat)
            medication = SimpleNamespace(code='1-First', name='First')
            page = SimpleNamespace(settings=settings, validated_path='source.xlsx', by_code={medication.code: medication},
                validated_rows=[(('A', 'First', '001', '', '', '', '', '', '', ''), '1')])
            with patch('desktop_app.ui.request_form.load_request_sources', return_value=({'mpp_msp': 'source one', 'drug_master_remarks': 'new source'}, [])):
                form = RequestForm(page, medication)
                for _ in range(100):
                    self.app.processEvents()
                    if not form.source_workers: break
                    QTest.qWait(10)
                self.assertFalse(form.source_workers)
                self.assertTrue(form.edits['mpp_msp'].isReadOnly())
                self.assertEqual(form.edits['mpp_msp'].toPlainText(), 'source one')
                from desktop_app.renewal_sources import SOURCE_KEYS
                self.assertTrue(all(form.edits[key].placeholderText() == '-' for key in SOURCE_KEYS))
                self.assertEqual(form.edits['buyer'].toPlainText(), '')
                self.assertEqual(form.edits['general_remarks'].placeholderText(), '')
                self.assertNotIn('buyer', form.source_values)
                form.edit_button.click(); self.assertFalse(form.edits['mpp_msp'].isReadOnly())
                form.edits['mpp_msp'].setPlainText('local edit'); self.assertTrue(form.save())
                data = json.loads(settings.value(form.storage_key(medication.code)))
                self.assertEqual(data['mpp_msp'], 'local edit')
                self.assertNotIn('drug_master_remarks', data)
                self.assertNotIn('buyer', data)
                data['ipharm'] = 'old iPharm'; data['drug_master_remarks'] = 'old drug remark'
                settings.setValue(form.storage_key(medication.code), json.dumps(data))
            with patch('desktop_app.ui.request_form.load_request_sources', return_value=({'mpp_msp': 'source changed', 'drug_master_remarks': 'changed drug source'}, [])):
                form.load(medication.code)
                for _ in range(100):
                    self.app.processEvents()
                    if not form.source_workers: break
                    QTest.qWait(10)
                self.assertEqual(form.edits['mpp_msp'].toPlainText(), 'local edit')
                self.assertEqual(form.edits['drug_master_remarks'].toPlainText(), 'old drug remark')
                self.assertEqual(form.source_values['mpp_msp'], 'source changed')
                self.assertEqual(form.stored_values['ipharm'], 'old iPharm')
                form.edit_button.click(); form.save()
                self.assertEqual(json.loads(settings.value(form.storage_key(medication.code)))['ipharm'], 'old iPharm')
            form.close()

    def test_remark_field_handles_resize_without_changing_form_values(self):
        from types import SimpleNamespace
        from PySide6.QtCore import QPoint, QPointF
        from PySide6.QtGui import QMouseEvent
        from PySide6.QtWidgets import QPlainTextEdit
        from desktop_app.ui.request_form import FieldResizeHandle, RequestForm
        with tempfile.TemporaryDirectory() as directory:
            medication = SimpleNamespace(code='1-First', name='First')
            page = SimpleNamespace(settings=QSettings(str(Path(directory) / 'settings.ini'), QSettings.Format.IniFormat),
                validated_path='source.xlsx', by_code={medication.code: medication},
                validated_rows=[(('A', 'First', '001', '', '', '', '', '', '', ''), '1')])
            with patch('desktop_app.ui.request_form.load_request_sources', return_value=({}, [])):
                form = RequestForm(page, medication); form.resize(1000, 850); form.show()
                for _ in range(100):
                    self.app.processEvents()
                    if not form.source_workers: break
                    QTest.qWait(10)
                section = form.content.cards[2]
                self.assertEqual(len(section.handles), 7)
                self.assertTrue(all(isinstance(form.edits[key], QPlainTextEdit) for key in section.handles))
                for key, resize_handle in section.handles.items():
                    before = form.edits[key].height()
                    QTest.keyClick(resize_handle, Qt.Key.Key_Down)
                    self.assertEqual(form.edits[key].height(), before + 16)
                self.assertFalse(form.dirty)
                field = form.edits['general_remarks']; handle = section.handles['general_remarks']
                paragraph = 'A long paragraph with words to wrap. ' * 30 + '\nSecond line.'
                field.setPlainText(paragraph); form.saved_values = form.values(); form.dirty = False
                self.assertTrue(field.isReadOnly())
                self.assertEqual(field.lineWrapMode(), QPlainTextEdit.LineWrapMode.WidgetWidth)
                self.app.processEvents()
                self.assertEqual(field.verticalScrollBarPolicy(), Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
                self.assertIs(handle.parentWidget(), field)
                start = field.height(); local = QPointF(handle.rect().center()); origin = QPointF(handle.mapToGlobal(local.toPoint()))
                press = QMouseEvent(QMouseEvent.Type.MouseButtonPress, local, origin, Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
                move = QMouseEvent(QMouseEvent.Type.MouseMove, local + QPointF(0, 90), origin + QPointF(0, 90), Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
                release = QMouseEvent(QMouseEvent.Type.MouseButtonRelease, local, origin + QPointF(0, 90), Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier)
                QApplication.sendEvent(handle, press); QApplication.sendEvent(handle, move); QApplication.sendEvent(handle, release)
                self.app.processEvents()
                self.assertEqual(field.height(), start + 90)
                self.assertEqual(field.toPlainText(), paragraph); self.assertFalse(form.dirty)
                handle.setFocus(); QTest.keyClick(handle, Qt.Key.Key_Up)
                self.assertEqual(field.height(), start + 74)
                handle.resize_field(1); self.assertEqual(field.height(), FieldResizeHandle.MINIMUM_HEIGHT)
                form.edit_button.click(); self.assertFalse(field.isReadOnly())
                QTest.keyClick(handle, Qt.Key.Key_Down)
                self.assertFalse(form.dirty); self.assertEqual(field.toPlainText(), paragraph)
                form.close()
                from desktop_app.ui.request_form import RequestLayout
                content = RequestLayout({}); content.show()
                for width in (1000, 500):
                    content.resize(width, 1200); self.app.processEvents()
                    section = content.cards[2]
                    section.handles['general_remarks'].resize_field(250); self.app.processEvents()
                    self.assertEqual(section.columns, 2 if width == 1000 else 1)
                    positions = [item.geometry() for item in section.items]
                    for i, first in enumerate(positions):
                        for second in positions[i + 1:]: self.assertFalse(first.intersects(second))
                content.close()

    def test_action_switch_preserves_values_and_compact_remark_expands(self):
        from types import SimpleNamespace
        from desktop_app.ui.request_form import RequestForm
        with tempfile.TemporaryDirectory() as directory:
            medication = SimpleNamespace(code='1-First', name='First')
            settings = QSettings(str(Path(directory) / 'settings.ini'), QSettings.Format.IniFormat)
            page = SimpleNamespace(settings=settings, validated_path='source.xlsx', by_code={medication.code: medication},
                validated_rows=[(('A', 'First', '001'), '1')])
            with patch('desktop_app.ui.request_form.QThreadPool.globalInstance'):
                form = RequestForm(page, medication); form.resize(1000, 850); form.show(); self.app.processEvents()
                self.assertEqual(form.action_picker.currentData(), 'renewal')
                form.action_picker.setCurrentIndex(1)
                form.edit_button.click()
                form.edits['vendor'].setText('Vendor')
                form.action_picker.setFocus(); QTest.keyClick(form.action_picker, Qt.Key.Key_Home); self.app.processEvents()
                self.assertEqual(form.action_picker.currentData(), 'renewal')
                self.assertFalse(form.content.cards[3].isVisible())
                self.assertIs(form.content.column_layouts[0].itemAt(0).widget(), form.content.cards[0])
                self.assertIs(form.content.column_layouts[1].itemAt(0).widget(), form.content.cards[1])
                form.content.resize(500, 1200); self.app.processEvents()
                self.assertEqual(form.content.columns, 1)
                self.assertFalse(form.content.cards[3].isVisible())
                self.assertEqual(form.edits['ata_new_value'].text(), 'Unavailable')
                self.assertTrue(form.save())
                saved = json.loads(settings.value(form.storage_key(form.code)))
                self.assertEqual((saved['_contract_action'], saved['ata_new_value'], saved['vendor']), ('renewal', 'Unavailable', 'Vendor'))
                form.load(form.code); self.app.processEvents()
                self.assertEqual(form.action_picker.currentData(), 'renewal')
                form.edit_button.click(); form.action_picker.setCurrentIndex(1); self.app.processEvents()
                self.assertTrue(form.content.cards[3].isVisible())
                self.assertEqual(form.edits['ata_new_value'].text(), 'Unavailable')
                remark = form.edits['buyer']; value = 'Long source remark. ' * 20
                remark.setPlainText(value); handle = form.content.cards[2].handles['buyer']
                self.app.processEvents(); before = remark.height()
                handle.setFocus(); QTest.keyClick(handle, Qt.Key.Key_Down)
                self.assertEqual(remark.height(), before + 16); self.assertEqual(remark.toPlainText(), value)
                self.assertEqual(remark.verticalScrollBarPolicy(), Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
                form.close()

    def test_sections_reflow_at_narrow_width(self):
        from desktop_app.ui.request_form import FormSection
        edits = {}; section = FormSection('Example', SECTIONS[0][1], edits)
        section.resize(450, 800); section.show(); self.app.processEvents()
        self.assertEqual(section.columns, 1)
        section.resize(800, 800); self.app.processEvents()
        self.assertEqual(section.columns, 2)
        section.close()

    def test_request_cards_reflow_without_replacing_edits(self):
        from desktop_app.ui.request_form import RequestLayout
        edits = {}; content = RequestLayout(edits)
        content.resize(1300, 900); content.show(); self.app.processEvents()
        self.assertEqual(content.columns, 2)
        self.assertEqual(content.cards[2].width(), content.width() - 4)
        self.assertEqual(content.cards[2].columns, 2)
        self.assertEqual(len(content.cards), 5)
        for key in ('contract_number', 'original_qty', 'previous_qty', 'ata_new_value', 'allowance', 'ata_letter'):
            self.assertTrue(content.cards[3].isAncestorOf(edits[key]))
        for key in ('purchaser', 'pharmacist'):
            self.assertTrue(content.cards[4].isAncestorOf(edits[key]))
        self.assertNotIn('ata_amount', edits)
        from PySide6.QtWidgets import QLabel
        headings = [child.text() for card in content.cards for child in card.findChildren(QLabel)]
        self.assertEqual(headings.count('ATA VALUE FOR ADDITIONAL QUANTITY'), 1)
        self.assertIn('APPROVAL', headings)
        self.assertNotIn('APPROVAL DETAILS', headings)
        self.assertIs(content.column_layouts[0].itemAt(0).widget(), content.cards[0])
        self.assertIs(content.column_layouts[0].itemAt(1).widget(), content.cards[1])
        contract_grid = content.cards[3].layout().itemAt(1).layout()
        for row, key in enumerate(('contract_number', 'original_qty', 'previous_qty')):
            self.assertIs(contract_grid.itemAtPosition(row, 1).widget(), edits[key])
        self.assertTrue(content.cards[3].isAncestorOf(content.rules_popover.badge))
        field = edits['ata_new_value']; field.setText('123')
        content.resize(850, 900); self.app.processEvents()
        self.assertEqual(content.columns, 2)
        content.resize(600, 900); self.app.processEvents()
        self.assertEqual(content.columns, 1)
        self.assertEqual(content.cards[2].width(), content.width() - 4)
        self.assertEqual(content.cards[2].columns, 1)
        self.assertIs(edits['ata_new_value'], field)
        self.assertEqual(field.text(), '123')
        self.assertTrue(all(card.isVisible() for card in content.cards))
        content.close()

    def test_popovers_open_by_keyboard_and_keep_plant_rows(self):
        from desktop_app.ui.request_form import RequestLayout
        edits = {}; content = RequestLayout(edits)
        content.resize(900, 700); content.show(); self.app.processEvents()
        for popup in (content.plant_popover, content.rules_popover):
            popup.badge.setFocus()
            QTest.keyClick(popup.badge, Qt.Key.Key_Space); self.app.processEvents()
            self.assertTrue(popup.isVisible())
            self.assertTrue(self.app.primaryScreen().availableGeometry().contains(popup.geometry()))
            if popup is content.rules_popover:
                labels = [popup.body_box.itemAt(i).widget() for i in range(3)]
                self.assertTrue(all(labels[i + 1].y() - labels[i].geometry().bottom() <= 6 for i in range(2)))
                self.assertEqual(popup.scroll.verticalScrollBar().maximum(), 0)
                self.assertEqual(popup.scroll.horizontalScrollBar().maximum(), 0)
            if popup is content.plant_popover:
                content.set_plant_rows({'ICH': [('001', {'mrp': 'ND'})]})
                self.assertIs(content.plant_table.window(), popup)
                self.assertEqual(content.plant_table.item(0, 3).text(), 'ND')
            QTest.keyClick(popup, Qt.Key.Key_Escape); self.app.processEvents()
            self.assertFalse(popup.isVisible())
        content.plant_popover.badge.click(); self.app.processEvents()
        self.assertEqual(content.plant_table.item(0, 3).text(), 'ND')
        content.plant_popover.close(); content.close()


if __name__ == '__main__': unittest.main()
