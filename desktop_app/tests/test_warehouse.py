"""Warehouse navigation and persistent file actions against temporary data."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from desktop_app.ui.warehouse import WarehouseBrowser, default_warehouse_root
import desktop_app.ui.warehouse as warehouse


class WarehouseTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.root = Path(self.temp.name)
        for name in ("consumption_data", "model_parameters", "existing_contract"): (self.root / name).mkdir()
        self.workbook = self.root / "consumption_data" / "sba_category.xlsx"; self.workbook.write_bytes(b"workbook")
        self.model_file = self.root / "model_parameters" / "fitted.joblib"; self.model_file.write_bytes(b"model")
        self.contract_file = self.root / "existing_contract" / "contract.xlsx"; self.contract_file.write_bytes(b"contract")
        self.browser = WarehouseBrowser(self.root); self.browser.show(); self.app.processEvents()

    def tearDown(self):
        self.browser.close(); self.app.processEvents(); self.temp.cleanup()

    def wait_for_rows(self, count):
        for _ in range(100):
            self.app.processEvents()
            if self.browser.proxy.rowCount(self.browser.view.rootIndex()) == count: return
            QTest.qWait(10)
        self.fail(f"Expected {count} visible entries")

    def test_source_and_compiled_locations(self):
        self.assertEqual(default_warehouse_root(), Path(warehouse.__file__).resolve().parents[1])
        with patch.dict(warehouse.__dict__, {"__compiled__": object()}), \
             patch.object(warehouse.QStandardPaths, "writableLocation", return_value=str(self.root)):
            self.assertEqual(default_warehouse_root(), self.root / "warehouse")
            compiled_browser = WarehouseBrowser()
            self.assertEqual(compiled_browser.root, self.root / "warehouse")
            compiled_browser.open_category("Consumption Data")
            self.assertTrue((self.root / "warehouse" / "consumption_data").is_dir())
            compiled_browser.open_category("Forecast Results")
            self.assertTrue((self.root / "warehouse" / "forecast_results").is_dir())
            compiled_browser.open_category("Existing Contracts")
            contract_dir = self.root / "warehouse" / "existing_contract"
            self.assertTrue(contract_dir.is_dir())
            contract_file = contract_dir / "contract.xlsx"; contract_file.write_bytes(b"contract")
            compiled_browser.toggle_tag(contract_file)
            compiled_browser.close()
            reopened = WarehouseBrowser()
            self.assertEqual(reopened.tagged_paths()["existing_contract"], [str(contract_file)])
            self.assertEqual(contract_file.read_bytes(), b"contract")
            reopened.close()
        with patch.dict(warehouse.__dict__, {"__compiled__": object()}), \
             patch.object(warehouse.QStandardPaths, "writableLocation", return_value=""):
            with self.assertRaises(RuntimeError): default_warehouse_root()

    def test_fixed_roots_and_filter(self):
        self.assertEqual([self.browser.root_model.item(i).text() for i in range(4)], ["Consumption Data", "Model Parameters", "Existing Contracts", "Forecast Results"])
        self.browser.activate(self.browser.root_model.index(0, 0)); self.wait_for_rows(1)
        self.browser.search.setText("missing"); self.wait_for_rows(0)
        self.browser.search.clear(); self.wait_for_rows(1)
        self.browser.go_up(); self.assertFalse(self.browser.back.isEnabled())
        self.browser.open_category("Model Parameters"); self.wait_for_rows(7)
        names = {self.browser.proxy.index(i, 0, self.browser.view.rootIndex()).data() for i in range(7)}
        self.assertTrue(set(warehouse.MODEL_FOLDERS.values()).issubset(names))
        index = next(self.browser.proxy.index(i, 0, self.browser.view.rootIndex()) for i in range(7) if self.browser.proxy.index(i, 0, self.browser.view.rootIndex()).data() == 'Weighted ARIMA_ES')
        self.browser.activate(index); self.wait_for_rows(2)
        self.assertEqual(self.browser.current_directory, self.root / 'model_parameters' / 'weighted_arima_es')
        self.browser.go_up(); self.wait_for_rows(7)

    def test_model_kind_navigation_and_back(self):
        self.browser.open_category('Model Parameters'); self.wait_for_rows(7)
        def select(label):
            return next(self.browser.proxy.index(i, 0, self.browser.view.rootIndex())
                        for i in range(self.browser.proxy.rowCount(self.browser.view.rootIndex()))
                        if self.browser.proxy.index(i, 0, self.browser.view.rootIndex()).data() == label)
        self.browser.activate(select('TSB')); self.wait_for_rows(2)
        self.assertEqual({select('Tuning').data(), select('Fitting').data()}, {'Tuning', 'Fitting'})
        self.browser.activate(select('Tuning')); self.wait_for_rows(0)
        self.assertEqual(self.browser.current_directory, self.root / 'model_parameters' / 'tsb' / 'tuning')
        self.browser.go_up(); self.wait_for_rows(2)
        self.assertEqual(self.browser.current_directory, self.root / 'model_parameters' / 'tsb')

    def test_forecast_results_navigation_and_tags(self):
        result_dir = self.root / "forecast_results"
        self.browser.activate(self.browser.root_model.index(3, 0))
        self.assertTrue(result_dir.is_dir())
        result = result_dir / "forecast.csv"
        result.write_text("forecast\n", encoding="utf-8")
        self.wait_for_rows(1)
        self.assertEqual(self.browser.path_for_index(self.browser.proxy.index(0, 0, self.browser.view.rootIndex())), result)
        self.browser.toggle_tag(result)
        restored = WarehouseBrowser(self.root)
        self.assertEqual(restored.tagged_paths()["forecast_results"], [str(result)])
        restored.close()

    def test_existing_contract_navigation_search_and_tags(self):
        self.browser.activate(self.browser.root_model.index(2, 0)); self.wait_for_rows(1)
        self.assertEqual(self.browser.path_for_index(self.browser.proxy.index(0, 0, self.browser.view.rootIndex())), self.contract_file)
        self.browser.search.setText("missing"); self.wait_for_rows(0)
        self.browser.search.clear(); self.wait_for_rows(1)
        self.browser.toggle_tag(self.contract_file)
        restored = WarehouseBrowser(self.root)
        self.assertEqual(restored.tagged_paths()["existing_contract"], [str(self.contract_file)])
        restored.close()
        self.assertTrue(self.browser.rename_file(self.contract_file, "renewed.xlsx"))
        renamed = self.contract_file.with_name("renewed.xlsx")
        self.assertTrue(self.browser.is_tagged(renamed))
        self.assertTrue(self.browser.delete_file(renamed))
        self.assertEqual(self.browser.tagged_paths()["existing_contract"], [])

    def test_file_menu_and_keyboard_selection(self):
        self.browser.open_category("Consumption Data"); self.wait_for_rows(1)
        index = self.browser.proxy.index(0, 0, self.browser.view.rootIndex())
        self.browser.view.setCurrentIndex(index)
        self.assertTrue(self.browser.actions_button.isEnabled())
        rect = self.browser.view.visualRect(index)
        with patch.object(self.browser, "show_menu") as show_menu:
            QTest.mouseClick(self.browser.view.viewport(), Qt.MouseButton.LeftButton,
                             pos=QPoint(rect.right() - 18, rect.top() + 12))
            show_menu.assert_called_once()

    def test_card_selection_and_hover_feedback(self):
        self.browser.open_category("Consumption Data"); self.wait_for_rows(1)
        view = self.browser.view
        index = self.browser.proxy.index(0, 0, view.rootIndex())
        rect = view.visualRect(index)
        QTest.mouseMove(view.viewport(), rect.center()); self.app.processEvents()
        self.assertEqual(view.viewport().cursor().shape(), Qt.CursorShape.PointingHandCursor)
        view.setCurrentIndex(index); self.app.processEvents()
        image = view.viewport().grab().toImage()
        self.assertEqual(image.pixelColor(rect.left() + 18, rect.top() + 18).name(), "#ffffff")
        self.assertEqual(image.pixelColor(rect.center().x() - 20, rect.top() + 30).name(), "#edf1f2")
        QTest.mouseMove(view.viewport(), QPoint(view.viewport().width() - 5, view.viewport().height() - 5))
        self.app.processEvents()
        self.assertEqual(view.viewport().cursor().shape(), Qt.CursorShape.ArrowCursor)

    def test_tags_persist_follow_rename_and_delete(self):
        self.browser.open_category("Consumption Data"); self.wait_for_rows(1)
        self.browser.toggle_tag(self.workbook)
        self.assertEqual(self.browser.tagged_paths()["consumption_data"], [str(self.workbook)])
        restored = WarehouseBrowser(self.root)
        self.assertTrue(restored.is_tagged(self.workbook)); restored.close()
        self.assertFalse(self.browser.rename_file(self.workbook, "../bad.xlsx"))
        self.assertTrue(self.browser.rename_file(self.workbook, "renamed.xlsx"))
        renamed = self.workbook.with_name("renamed.xlsx")
        self.assertTrue(self.browser.is_tagged(renamed))
        self.browser.toggle_tag(renamed); self.assertFalse(self.browser.is_tagged(renamed))
        self.browser.toggle_tag(renamed); self.assertTrue(self.browser.delete_file(renamed))
        self.assertFalse(renamed.exists()); self.assertEqual(self.browser.tagged_paths()["consumption_data"], [])

    def test_delete_failure_preserves_existing_tag_only(self):
        self.browser.open_category("Consumption Data"); self.wait_for_rows(1)
        with patch.object(Path, "unlink", side_effect=PermissionError("denied")):
            self.assertFalse(self.browser.delete_file(self.workbook))
        self.assertFalse(self.browser.is_tagged(self.workbook))
        self.browser.toggle_tag(self.workbook)
        with patch.object(Path, "unlink", side_effect=PermissionError("denied")):
            self.assertFalse(self.browser.delete_file(self.workbook))
        self.assertTrue(self.browser.is_tagged(self.workbook))

    def test_download_copies_bytes_in_background(self):
        destination = self.root / "export.xlsx"
        self.browser.download_file(self.workbook, destination)
        for _ in range(100):
            self.app.processEvents()
            if self.browser.copy_task is None: break
            QTest.qWait(10)
        self.assertIsNone(self.browser.copy_task)
        self.assertEqual(destination.read_bytes(), b"workbook")
