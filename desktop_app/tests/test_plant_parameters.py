import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from openpyxl import Workbook
from PySide6.QtCore import QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from desktop_app.plant_parameters import FIELDS, PLANTS, displayable, load_plant_parameters
from desktop_app.ui.request_form import RequestForm


def workbook(path):
    book = Workbook(); book.remove(book.active)
    for plant in PLANTS:
        sheet = book.create_sheet(plant + ' MRP'); sheet.append(['Last run'])
        sheet.append(['Material', *FIELDS.values()])
        sheet.append(['001', 0, '0.00', 'VB', None, 7])
        sheet.append(['001', 0, '0.00', 'VB', None, 7])
        sheet.append(['01', 12, 5, 'ND', 0, '0e2'])
        sheet.append(['0010', 99, 1, 'X', 1, 1])
    book.save(path)


class PlantParametersTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.app = QApplication.instance() or QApplication([])

    def test_matching_and_missing_inputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'MRP.xlsx'; workbook(path)
            rows, issues = load_plant_parameters(' 001 ; 01 ; missing ', path)
            for plant in PLANTS:
                self.assertEqual([code for code, _ in rows[plant]], ['001', '001', '01'])
                self.assertEqual(rows[plant][0][1], {'rop': '0', 'lot': '0.00', 'mrp': 'VB', 'gr': '', 'delivery': '7'})
            self.assertEqual(len(issues), 3)
            self.assertTrue(all(not displayable(v) for v in ('', '  ', '0', '-0.00', '0e2')))
            self.assertTrue(all(displayable(v) for v in ('VB', '0.01', '100')))
            self.assertIn('Final_Code', load_plant_parameters('', path)[1][0])
            self.assertIn('could not be read', load_plant_parameters('001', path.with_name('missing.xlsx'))[1][0])
            book = Workbook(); book.active.title = 'ICH MRP'; book.active.append(['Material']); book.save(path)
            errors = load_plant_parameters('001', path)[1]
            self.assertTrue(any('column' in x for x in errors)); self.assertTrue(any('missing sheet' in x for x in errors))

    def test_form_read_only_details_saved_and_switching(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'MRP.xlsx'; workbook(path)
            rows, _ = load_plant_parameters('001;01', path)
            meds = [SimpleNamespace(code='1-First', name='First'), SimpleNamespace(code='2-Second', name='Second')]
            settings = QSettings(str(Path(tmp) / 'settings.ini'), QSettings.Format.IniFormat)
            page = SimpleNamespace(settings=settings, validated_path='source.xlsx', medications=meds,
                by_code={m.code: m for m in meds}, validated_rows=[(('A', 'First', '001;01'), '1'), (('B', 'Second', '01'), '2')])
            with patch('desktop_app.ui.request_form.load_request_sources', return_value=({}, [])), patch('desktop_app.ui.request_form.load_plant_parameters', return_value=(rows, [])):
                form = RequestForm(page, meds[0], comparison=True)
                settings.setValue(form.storage_key(meds[0].code), json.dumps({'ich_mrp': 'legacy', 'additional_qty': '5'}))
                form.load(meds[0].code); form.show()
                for _ in range(100):
                    self.app.processEvents()
                    if not form.plant_workers and not form.source_workers: break
                    QTest.qWait(10)
                table = form.content.plant_table
                self.assertEqual(table.rowCount(), 9)
                self.assertEqual(table.columnCount(), 7)
                self.assertEqual([table.item(0, col).text() for col in range(7)], ['ICH', '0', '0', 'VB', '–', '7', '001'])
                self.assertEqual([table.item(1, col).text() for col in range(7)], ['ICH', '0', '0', 'VB', '–', '7', '001'])
                self.assertEqual(table.item(2, 6).text(), '01')
                self.assertIn('legacy', form.content.plant_saved.text())
                form.set_editing(True)
                self.assertFalse(form.edits['additional_qty'].isReadOnly())
                form.content.plant_popover.badge.click(); self.app.processEvents()
                self.assertTrue(table.isVisible()); table.setFocus(); table.setCurrentCell(0, 0)
                QTest.keyClick(table, Qt.Key.Key_Down); self.assertEqual(table.currentRow(), 1)
                QTest.keyClick(table, Qt.Key.Key_F2); self.assertEqual(table.item(1, 0).text(), 'ICH')
                self.assertGreater(table.verticalScrollBar().maximum(), 0)
                form.content.plant_popover.close(); self.assertTrue(form.save())
                self.assertEqual(json.loads(settings.value(form.storage_key(meds[0].code)))['ich_mrp'], 'legacy')
                self.assertNotIn('ich_rop', json.loads(settings.value(form.storage_key(meds[0].code))))
                old_token = form.source_token; form.load(meds[1].code)
                form.plants_loaded(old_token, rows, [])
                self.assertEqual(table.rowCount(), 0)
                form.plants_loaded(form.source_token, {'NCID': [('01', {'mrp': 'ND'})]}, [])
                self.assertEqual(form.content.plant_code.text(), 'Item code: 01')
                self.assertEqual(table.item(0, 1).text(), '-')
                self.assertEqual(table.item(1, 3).text(), 'ND')
                form.load(meds[0].code); self.assertIn('legacy', form.content.plant_saved.text())
                form.close()

    def test_adaptive_grid_single_code_missing_and_cross_plant_codes(self):
        from desktop_app.ui.request_form import RequestLayout
        content = RequestLayout({})
        values = {'ICH': [('001', {'rop': '0e2', 'lot': '', 'mrp': 'ND', 'gr': '-0.00', 'delivery': '5'})],
                  'NCID': [('001', {'rop': '2'})], 'TPHD': []}
        content.set_plant_rows(values)
        table = content.plant_table
        self.assertEqual(content.plant_code.text(), 'Item code: 001')
        self.assertEqual(table.columnCount(), 6)
        self.assertEqual([table.item(0, col).text() for col in range(6)], ['ICH', '0', '–', 'ND', '0', '5'])
        self.assertEqual([table.item(2, col).text() for col in range(6)], ['TPHD', '-', '-', '-', '-', '-'])
        values['NCID'] = [('other', {'rop': '3'})]
        content.set_plant_rows(values)
        self.assertEqual(content.plant_code.text(), '')
        self.assertEqual(table.horizontalHeaderItem(6).text(), 'Item code')
        self.assertEqual([table.item(row, 6).text() for row in (0, 1)], ['001', 'other'])
        self.assertEqual([table.item(2, col).text() for col in range(7)], ['TPHD', '-', '-', '-', '-', '-', '-'])
        content.set_plant_rows({})
        self.assertEqual(table.rowCount(), 3)
        self.assertTrue(all(table.item(row, col).text() == '-' for row in range(3) for col in range(1, 6)))
        content.close()


if __name__ == '__main__': unittest.main()
