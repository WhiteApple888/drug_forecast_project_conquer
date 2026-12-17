import os
import unittest
import tempfile
from datetime import datetime
from pathlib import Path
from threading import Event
from PySide6.QtTest import QTest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication
from desktop_app.ui.main_window import MainWindow


class DataPreparationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_view_logs_opens_preparation_report(self):
        from desktop_app.run_logs import save_report
        with tempfile.TemporaryDirectory() as directory:
            report = {'version': 1, 'operation': 'data_preparation', 'started_at': datetime.now().astimezone().isoformat(),
                      'finished_at': datetime.now().astimezone().isoformat(), 'status': 'failed', 'error': 'bad input',
                      'stages': {'GSM': {'status': 'failed', 'error': 'bad input'}, 'Export': {'status': 'not reached', 'error': ''}},
                      'validation_counts': {'total_rows': 323, 'validated_rows': 197, 'update_master_needed': 123, 'update_gpo_form_needed': 3},
                      'inputs': {'gsm': ['/tmp/a.txt'], 'drug_master': '/tmp/master.xlsx', 'gpo': '/tmp/gpo.xlsx'}, 'output': '/tmp/output.xlsx'}
            save_report(report, directory)
            with patch('desktop_app.ui.run_history.logs_directory', return_value=Path(directory)):
                window = MainWindow(); window.show(); window.navigate(0)
                window.preparation.view_logs.click(); self.app.processEvents()
                history = window.run_history
                self.assertEqual(history.history.count(), 1)
                self.assertIn('197 of 323 GPO rows validated', history.history.item(0).text())
                self.assertIn('output.xlsx', history.history.item(0).text())
                history._open_item(history.history.item(0))
                self.assertEqual(history.stack.currentIndex(), 2)
                self.assertEqual([history.preparation_counts[key].text() for key in ('total_rows', 'validated_rows', 'update_master_needed', 'update_gpo_form_needed')], ['323', '197', '123', '3'])
                self.assertEqual(history.preparation_source.rowCount(), 2)
                self.app.processEvents()
                self.assertGreater(history.preparation_table.columnWidth(1), 300)
                self.assertIn('bad input', history.preparation_details.toPlainText())
                self.assertIn('/tmp/output.xlsx', history.preparation_details.toPlainText())
                history.preparation_table.selectRow(1); self.app.processEvents()
                self.assertIn('Not reached · Export', history.preparation_details.toPlainText())
                history.back.click(); self.assertEqual(history.stack.currentIndex(), 0)
                history._open_item(history.history.item(0))
                report['validation_counts'] = {key: 'unavailable' for key in report['validation_counts']}
                history.show_preparation_report(report)
                self.assertTrue(all(value.text() == '—' for value in history.preparation_counts.values()))
                history.reject(); window.close(); self.app.processEvents()

    def test_toast_shows_worker_progress_while_ui_is_responsive(self):
        from desktop_app.ui.data_preparation import DataPreparationPage
        started, release = Event(), Event()
        def work(*args, progress, validation_complete):
            progress('Processing drug master'); started.set(); release.wait(5)
            raise ValueError('example failure')
        page = DataPreparationPage(); page.show()
        page.files = [['/tmp/gsm.txt'], ['/tmp/master.xlsx'], ['/tmp/gpo.xlsx']]
        try:
            with patch('desktop_app.ui.data_preparation.QFileDialog.getSaveFileName', return_value=('/tmp/out.xlsx', '')), \
                 patch('forecast_core.preparation.prepare_data', side_effect=work), \
                 patch('desktop_app.run_logs.save_report'):
                page.start_preparation()
                for _ in range(200):
                    self.app.processEvents()
                    if started.is_set() and page.toast.message.text() == 'Processing drug master': break
                    QTest.qWait(5)
                self.assertTrue(started.is_set())
                self.assertEqual(page.toast.message.text(), 'Processing drug master')
                page.set_step(1); self.assertEqual(page.step, 1)
                release.set()
                for _ in range(200):
                    self.app.processEvents()
                    if page.thread is None: break
                    QTest.qWait(5)
                self.assertIsNone(page.thread)
                self.assertEqual(page.toast.title.text(), 'Preparation failed')
                self.assertIn('example failure', page.toast.message.text())
        finally:
            release.set(); page.close()

    def test_navigation_and_file_selection_persist(self):
        window = MainWindow(); window.show(); window.navigate(0)
        page = window.preparation
        self.assertTrue(page.run_button.isHidden())
        self.assertEqual(page.run_button.objectName(), window.forecast.run_button.objectName())
        self.assertEqual(page.run_button.cursor().shape(), window.forecast.run_button.cursor().shape())
        self.assertEqual(len(page.step_buttons), 3)
        self.assertIs(window.pages.currentWidget(), page)
        with patch("desktop_app.ui.data_preparation.QFileDialog.getOpenFileNames", return_value=(["/tmp/a.txt", "/tmp/b.txt"], "")):
            page.choose_files(0)
        self.assertIn("a.txt, b.txt", page.file_labels[0].text())
        page.next.click()
        with patch("desktop_app.ui.data_preparation.QFileDialog.getOpenFileName", return_value=("/tmp/master.xlsx", "")):
            page.choose_files(1)
        page.next.click()
        self.assertTrue(page.run_button.isHidden())
        with patch("desktop_app.ui.data_preparation.QFileDialog.getOpenFileName", return_value=("/tmp/gpo.xlsx", "")):
            page.choose_files(2)
        self.assertEqual(page.step, 2)
        self.assertFalse(page.run_button.isHidden())
        self.assertTrue(page.next.isHidden())
        page.back.click(); page.step_buttons[0].click()
        self.assertEqual(page.files, [["/tmp/a.txt", "/tmp/b.txt"], ["/tmp/master.xlsx"], ["/tmp/gpo.xlsx"]])
        with patch("desktop_app.ui.data_preparation.QFileDialog.getOpenFileNames", return_value=([], "")):
            page.choose_files(0)
        self.assertEqual(len(page.files[0]), 2)
        window.toggle_theme(); window.resize(900, 700); self.app.processEvents()
        window.close()
