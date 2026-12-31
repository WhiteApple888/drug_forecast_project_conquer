"""Exercise warehouse transfer actions using the application's QTest approach."""
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ['QT_QPA_PLATFORM'] = 'offscreen'
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QMessageBox, QPushButton

from desktop_app.ui.warehouse import WarehouseBrowser
from desktop_app.ui.warehouse_transfer import ReviewTransfer, SelectWarehouseFiles
from forecast_core.storage import warehouse_transfer as transfer


class WarehouseTransferUiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.base = Path(self.temp.name); self.root = self.base / 'warehouse'; self.root.mkdir()
        self.data = self.root / 'consumption_data' / 'data.csv'; self.data.parent.mkdir(); self.data.write_text('data')
        self.browser = WarehouseBrowser(self.root); self.browser.show(); self.app.processEvents()

    def tearDown(self):
        if self.browser.transfer_task is not None:
            self.browser.transfer_task.cancelled.set()
            self.wait(lambda: self.browser.transfer_task is None)
        if self.browser.artifact_task is not None:
            self.wait(lambda: self.browser.artifact_task is None and not self.browser.forecast_tag_refresh_pending)
        self.browser.close(); self.app.processEvents(); self.temp.cleanup()

    def wait(self, predicate):
        for _ in range(500):
            self.app.processEvents()
            if predicate(): return
            QTest.qWait(10)
        self.fail('Timed out waiting for warehouse transfer')

    def test_buttons_export_and_import_show_file_in_browser(self):
        package = self.base / 'export.zip'
        with patch.object(SelectWarehouseFiles, 'exec', return_value=QDialog.DialogCode.Accepted), \
             patch.object(SelectWarehouseFiles, 'selected', return_value=['consumption_data/data.csv']), \
             patch.object(ReviewTransfer, 'exec', return_value=QDialog.DialogCode.Accepted), \
             patch.object(QMessageBox, 'information') as info, \
             patch.object(QMessageBox, 'warning') as warning, \
             patch.object(QFileDialog, 'getSaveFileName', return_value=(str(package), '')):
            QTest.mouseClick(self.browser.export_button, Qt.MouseButton.LeftButton)
            self.wait(lambda: package.exists() and self.browser.transfer_task is None)
            self.assertIn('Exported', self.browser.status.text()); info.assert_called(); warning.assert_not_called()
        self.data.unlink()
        previews = []
        class AcceptReview(ReviewTransfer):
            def exec(self):
                previews.append(self.contents.toPlainText()); return QDialog.DialogCode.Accepted
        with patch.object(QFileDialog, 'getOpenFileName', return_value=(str(package), '')), \
             patch('desktop_app.ui.warehouse_transfer.ReviewTransfer', AcceptReview), \
             patch.object(QMessageBox, 'information'), patch.object(QMessageBox, 'warning') as warning:
            QTest.mouseClick(self.browser.import_button, Qt.MouseButton.LeftButton)
            self.wait(lambda: self.data.exists() and self.browser.transfer_task is None)
            self.assertIn('consumption_data/data.csv', previews[0]); warning.assert_not_called()
        self.browser.open_category('Consumption Data')
        self.wait(lambda: self.browser.proxy.rowCount(self.browser.view.rootIndex()) == 1)
        self.assertEqual(self.browser.proxy.index(0, 0, self.browser.view.rootIndex()).data(), 'data.csv')

    def test_conflict_cancel_and_invalid_package(self):
        package = self.base / 'export.zip'; plan = transfer.plan_export(self.root, ['consumption_data/data.csv']); transfer.export_package(self.root, package, plan)
        self.data.write_text('local')
        previews = []
        class RejectReview(ReviewTransfer):
            def exec(self):
                previews.append(self.contents.toPlainText()); return QDialog.DialogCode.Rejected
        with patch.object(QFileDialog, 'getOpenFileName', return_value=(str(package), '')), \
             patch('desktop_app.ui.warehouse_transfer.ReviewTransfer', RejectReview):
            QTest.mouseClick(self.browser.import_button, Qt.MouseButton.LeftButton)
            self.wait(lambda: previews and self.browser.transfer_task is None)
            self.assertIn('consumption_data/data.csv', previews[0]); self.assertEqual(self.data.read_text(), 'local')
        package.write_bytes(b'broken')
        with patch.object(QFileDialog, 'getOpenFileName', return_value=(str(package), '')), \
             patch.object(QMessageBox, 'warning') as warning:
            QTest.mouseClick(self.browser.import_button, Qt.MouseButton.LeftButton)
            self.wait(lambda: warning.called and self.browser.transfer_task is None)
            self.assertIn('Cannot validate', self.browser.status.text()); self.assertEqual(self.data.read_text(), 'local')

    def test_progress_and_cancellation(self):
        started = threading.Event()
        def slow(root, cancel):
            started.set()
            while not cancel(): threading.Event().wait(.01)
            raise transfer.TransferCancelled('Transfer cancelled.')
        with patch.object(transfer, 'list_files', side_effect=slow), patch.object(QMessageBox, 'warning') as warning:
            QTest.mouseClick(self.browser.export_button, Qt.MouseButton.LeftButton)
            self.wait(started.is_set)
            self.assertIsNotNone(self.browser.transfer_progress); self.assertFalse(self.browser.export_button.isEnabled())
            button = self.browser.transfer_progress.findChild(QPushButton)
            QTest.mouseClick(button, Qt.MouseButton.LeftButton)
            self.wait(lambda: self.browser.transfer_task is None)
            self.assertEqual(self.browser.status.text(), 'Transfer cancelled.'); warning.assert_not_called()

    def test_file_picker_keyboard_and_accessible_actions(self):
        self.assertEqual(self.browser.import_button.accessibleName(), 'Import warehouse package')
        self.assertEqual(self.browser.export_button.accessibleName(), 'Export warehouse files')
        dialog = SelectWarehouseFiles(['consumption_data/data.csv'], self.browser)
        dialog.show(); dialog.files.setFocus(); dialog.files.setCurrentRow(0)
        QTest.keyClick(dialog.files, Qt.Key.Key_Space)
        self.assertEqual(dialog.selected(), ['consumption_data/data.csv'])
        dialog.close()

    def test_export_search_preserves_hidden_selections(self):
        paths = ['consumption_data/data.csv', 'existing_contract/MRP.xlsx', 'misc/sg_school_holiday.csv']
        dialog = SelectWarehouseFiles(paths, self.browser); dialog.show()
        dialog.search.setText('MRP'); self.app.processEvents()
        self.assertEqual(dialog.count.text(), '1 shown · 0 selected')
        dialog.set_all(Qt.CheckState.Checked)
        dialog.search.setText('HOLIDAY'); self.app.processEvents()
        dialog.set_all(Qt.CheckState.Checked)
        self.assertEqual(set(dialog.selected()), {paths[1], paths[2]})
        dialog.search.setText('nothing'); self.assertIn('No files match', dialog.count.text())
        dialog.search.clear(); self.assertEqual(dialog.count.text(), '3 shown · 2 selected')
        dialog.close()

    def test_calendar_visible_in_reference_folder_without_other_misc_files(self):
        misc = self.root / 'misc'; misc.mkdir()
        (misc / 'sg_school_holiday.csv').write_text('Start,End\n')
        (misc / 'other.csv').write_text('unrelated')
        self.browser.open_category('Reference Files')
        self.wait(lambda: self.browser.proxy.rowCount(self.browser.view.rootIndex()) == 1)
        self.assertEqual(self.browser.proxy.index(0, 0, self.browser.view.rootIndex()).data(), 'sg_school_holiday.csv')

    def test_export_review_discloses_missing_reference_files(self):
        plan = transfer.plan_export(self.root, ['consumption_data/data.csv'])
        reviews = []
        class CaptureReview(ReviewTransfer):
            def exec(self):
                reviews.append((self.summary.text(), self.contents.toPlainText()))
                return QDialog.DialogCode.Rejected
        with patch('desktop_app.ui.warehouse_transfer.ReviewTransfer', CaptureReview):
            self.browser._export_plan_ready(plan)
        self.assertIn('missing', reviews[0][0])
        for path in transfer.REFERENCE_FILES: self.assertIn(path, reviews[0][1])

    def test_unchecked_reference_files_can_be_exported_by_themselves(self):
        for name in transfer.REFERENCE_FILES:
            path = self.root / name; path.parent.mkdir(parents=True, exist_ok=True); path.write_bytes(b'reference')
        with patch.object(SelectWarehouseFiles, 'exec', return_value=QDialog.DialogCode.Accepted), \
             patch.object(SelectWarehouseFiles, 'selected', return_value=[]), \
             patch.object(self.browser, '_transfer_start') as start:
            self.browser._choose_export_files(transfer.list_files(self.root))
        plan = start.call_args.args[1](lambda: False, lambda _: None)
        self.assertEqual(set(plan['files']), set(transfer.REFERENCE_FILES))


if __name__ == '__main__': unittest.main()
