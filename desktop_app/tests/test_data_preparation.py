import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication
from desktop_app.ui.main_window import MainWindow


class DataPreparationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_navigation_and_file_selection_persist(self):
        window = MainWindow(); window.show(); window.navigate(0)
        page = window.preparation
        self.assertIs(window.pages.currentWidget(), page)
        with patch("desktop_app.ui.data_preparation.QFileDialog.getOpenFileNames", return_value=(["/tmp/a.txt", "/tmp/b.txt"], "")):
            page.choose_files(0)
        self.assertIn("a.txt, b.txt", page.file_labels[0].text())
        page.next.click()
        with patch("desktop_app.ui.data_preparation.QFileDialog.getOpenFileName", return_value=("/tmp/master.xlsx", "")):
            page.choose_files(1)
        page.next.click()
        with patch("desktop_app.ui.data_preparation.QFileDialog.getOpenFileName", return_value=("/tmp/gpo.xls", "")):
            page.choose_files(2)
        page.next.click(); self.assertEqual(page.step, 3)
        page.next.click(); self.assertEqual(page.step, 4)
        self.assertTrue(page.next.isHidden())
        page.back.click(); page.step_buttons[0].click()
        self.assertEqual(page.files, [["/tmp/a.txt", "/tmp/b.txt"], ["/tmp/master.xlsx"], ["/tmp/gpo.xls"]])
        with patch("desktop_app.ui.data_preparation.QFileDialog.getOpenFileNames", return_value=([], "")):
            page.choose_files(0)
        self.assertEqual(len(page.files[0]), 2)
        window.toggle_theme(); window.resize(900, 700); self.app.processEvents()
        window.close()
