"""Selection and clipboard behavior shared by the desktop interface."""
import os
import unittest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QAbstractItemView, QLineEdit, QTableWidget, QTableWidgetItem

from desktop_app.widgets.common import enable_table_copy, label


class TextCopyTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        enable_table_copy()

    def test_label_selection_can_be_copied_and_pasted(self):
        text = label('Selectable text')
        text.show()
        text.setSelection(0, 10)
        text.setFocus()
        QTest.keyClick(text, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
        field = QLineEdit()
        field.show()
        field.setFocus()
        QTest.keyClick(field, Qt.Key.Key_V, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(field.text(), 'Selectable')
        text.close()
        field.close()

    def test_selected_table_cells_copy_as_tab_separated_text(self):
        table = QTableWidget(2, 2)
        for row, values in enumerate((('A', '10'), ('B', '20'))):
            for column, value in enumerate(values):
                table.setItem(row, column, QTableWidgetItem(value))
        table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        table.show()
        table.selectAll()
        table.setFocus()
        QTest.keyClick(table, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(self.app.clipboard().text(), 'A\t10\nB\t20')
        table.close()
