"""Headless end-to-end checks for the mock state flow and shared selections."""
import os
import tempfile
import time
from pathlib import Path
import unittest
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from matplotlib.backend_bases import MouseEvent
from PySide6.QtCore import Qt, QEvent, QPointF
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QComboBox, QLabel
from desktop_app.ui.comparison import ComparisonDialog, ComparisonPanel
from desktop_app.mock_data import MOCK_OUTPUTS, DRUGS, MODEL_NAMES, METRIC_NAMES
from desktop_app.ui.main_window import MainWindow

class ForecastShellTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.window = MainWindow()
        self.window.show()
        self.app.processEvents()

    def tearDown(self):
        self.window.close()
        self.app.processEvents()

    def wait_for_forecast_worker(self):
        deadline = time.monotonic() + 15
        while self.window.local_controller.busy and time.monotonic() < deadline:
            QTest.qWait(20)
        self.assertFalse(self.window.local_controller.busy)

    def test_warehouse_omits_forecast_sections_and_drug_selection_stays_available(self):
        w = self.window
        texts = {item.text() for item in w.inputs.findChildren(QLabel)}
        self.assertNotIn("DRUG SELECTION", texts)
        self.assertNotIn("MODEL LIFECYCLE", texts)
        self.assertNotIn("SAMPLE FORECAST SETTINGS", texts)
        self.assertTrue(w.forecast.isAncestorOf(w.forecast.drug))
        self.assertTrue(w.forecast.drug.isEditable())
        self.assertFalse(hasattr(w.forecast, 'version'))

    def test_contract_tags_reach_controller(self):
        w = self.window
        w.inputs.browser.tags_changed.emit({"existing_contract": ["/warehouse/existing_contract/contract.xlsx"]})
        self.assertEqual(w.controller.tagged_files["existing_contract"], ["/warehouse/existing_contract/contract.xlsx"])

    def test_forecast_comparison_action_tracks_loaded_results(self):
        from forecast_core.tests.test_forecast_results import result
        w = self.window
        self.assertTrue(w.forecast.local_compare.isHidden())
        self.assertFalse(hasattr(w.forecast, 'local_search'))
        self.assertFalse(hasattr(w.forecast, 'subtitle'))
        self.assertFalse(hasattr(w.forecast, 'tagged_summary'))
        w.forecast_results = {'drug': result()}
        w.catalog_keys = ['drug', 'other']
        w._populate_forecast_drugs(prefer_result=True)
        w._display_forecast(); self.app.processEvents()
        self.assertTrue(w.forecast.local_compare.isVisible())
        self.assertLess(w.forecast.local_compare.mapTo(w.forecast, w.forecast.local_compare.rect().center()).x(),
                        w.load_latest_button.mapTo(w.forecast, w.load_latest_button.rect().center()).x())
        w.forecast.drug.setCurrentText('other')
        self.assertTrue(w.forecast.local_compare.isVisible())
        w.forecast.local_compare.click(); self.app.processEvents()
        self.assertIsNotNone(w.comparison_overlay)
        w.comparison_overlay.reject(); self.app.processEvents()
        w.forecast_results = {}
        w._display_forecast()
        self.assertTrue(w.forecast.local_compare.isHidden())

    def test_run_selection_and_empty_flow(self):
        w = self.window
        with tempfile.TemporaryDirectory() as directory:
            w.inputs.browser.root = Path(directory)
            w.period.setCurrentIndex(3)
            w.run_forecast()
            w.fitting_dialog.checkboxes['weighted_arima_es'].click(); w.fitting_dialog.run.click()
            self.assertTrue(w.local_controller.busy)
            self.assertFalse(w.run_button.isEnabled())
            self.assertFalse(w.forecast.drug.isEnabled())
            self.wait_for_forecast_worker()
            self.assertEqual(w.forecast_results, {})
            self.assertIn('No latest fitted models', w.statusBar().currentMessage())
            w.period.setCurrentIndex(0)
            w.run_forecast()
            self.assertIn('Select at least one month', w.statusBar().currentMessage())
            self.assertFalse(w.local_controller.busy)

    def test_forecast_header_actions_and_busy_state(self):
        w = self.window
        self.assertTrue(w.forecast.isAncestorOf(w.run_button))
        self.assertTrue(w.forecast.isAncestorOf(w.load_latest_button))
        self.assertFalse(hasattr(w, 'version'))
        self.assertTrue(w.forecast.isAncestorOf(w.period))
        self.assertEqual(w.sidebar_toggle.cursor().shape(), Qt.CursorShape.PointingHandCursor)
        self.assertTrue(all(button.cursor().shape() == Qt.CursorShape.PointingHandCursor for button in w.nav))
        self.assertLess(w.load_latest_button.mapTo(w.forecast, w.load_latest_button.rect().center()).x(),
                        w.run_button.mapTo(w.forecast, w.run_button.rect().center()).x())
        with tempfile.TemporaryDirectory() as directory:
            w.inputs.browser.root = Path(directory)
            w.load_latest_button.click()
            self.assertFalse(w.load_latest_button.isEnabled())
            self.assertFalse(w.run_button.isEnabled())
            self.wait_for_forecast_worker()
            self.assertIn('No active saved forecast', w.statusBar().currentMessage())
            self.assertTrue(w.load_latest_button.isEnabled())
            self.assertTrue(w.run_button.isEnabled())

    def test_model_selection_updates_dashboard_and_independent_panels(self):
        w = self.window
        w.period.setCurrentIndex(3)
        # The comparison panels still use explicitly labeled example series.
        w.controller.run(); QTest.qWait(1100)
        self.assertEqual(w.forecast.model_rmse.text(), "RMSE 42.8 · Lowest")
        self.assertEqual(w.forecast.model_rmse.objectName(), "rmseLowest")
        w.forecast.model_selector.setCurrentIndex(1)
        self.assertEqual(w.forecast.model_rmse.text(), "RMSE 48.6")
        self.assertEqual(w.forecast.model_rmse.objectName(), "rmseOther")
        w.toggle_theme()
        self.assertEqual(w.forecast.model_rmse.objectName(), "rmseOther")
        expected = MOCK_OUTPUTS[(DRUGS[0].code, MODEL_NAMES[1])][:3]
        self.assertEqual(w.forecast.kpi_values[0].text(), f"{sum(expected):,}")
        self.assertEqual(w.forecast.kpi_values[1].text(), "48.6")
        self.assertEqual(w.forecast.model.rows[0][1], expected[0])
        self.assertEqual(w.forecast.model.rows[0][3], MODEL_NAMES[1])
        self.assertEqual(w.forecast.chart.forecast, expected)
        dialog = ComparisonDialog(3, False, w)
        combos = dialog.findChildren(QComboBox)
        combos[0].setCurrentIndex(0); combos[1].setCurrentIndex(2)
        combos[2].setCurrentIndex(1); combos[3].setCurrentIndex(3)
        from desktop_app.widgets.chart import ForecastChart
        charts = dialog.findChildren(ForecastChart)
        self.assertEqual(charts[0].forecast, MOCK_OUTPUTS[(DRUGS[0].code, MODEL_NAMES[2])][:3])
        self.assertEqual(charts[1].forecast, MOCK_OUTPUTS[(DRUGS[1].code, MODEL_NAMES[3])][:3])
        dialog.close()

    def test_comparison_close_is_in_header(self):
        dialog = ComparisonDialog(12, False, self.window, allow_maximize=True)
        dialog.show(); QApplication.processEvents()
        self.assertGreater(dialog.close_button.mapTo(dialog, dialog.close_button.rect().center()).x(),
                           dialog.maximize_button.mapTo(dialog, dialog.maximize_button.rect().center()).x())
        self.assertLess(dialog.close_button.mapTo(dialog, dialog.close_button.rect().center()).y(),
                        dialog.scroll.mapTo(dialog, dialog.scroll.rect().center()).y())
        dialog.close_button.click(); self.assertEqual(dialog.result(), dialog.DialogCode.Accepted)

    def test_comparison_total_and_automatic_window_resize(self):
        dialog = ComparisonDialog(12, False, self.window)
        dialog.resize(1600, 1200); dialog.show()
        panels = dialog.findChildren(ComparisonPanel)
        for index, panel in enumerate(panels):
            panel.picker.setCurrentIndex(index)
        QTest.qWait(150)
        self.assertEqual(panels[0].total.text(), f"{sum(MOCK_OUTPUTS[(DRUGS[0].code, MODEL_NAMES[0])][:12]):,}")
        original_height = panels[0].chart.height()
        dialog.resize(1900, 1500); QTest.qWait(150)
        self.assertGreater(panels[0].chart.height(), original_height)
        self.assertGreater(panels[1].chart.height(), original_height)
        self.assertLess(abs(panels[0].chart.height() - panels[1].chart.height()), 5)
        panels[0].model.setCurrentIndex(1)
        self.assertEqual(panels[0].total.text(), f"{sum(MOCK_OUTPUTS[(DRUGS[0].code, MODEL_NAMES[1])][:12]):,}")
        self.assertEqual(panels[1].model.currentIndex(), 0)
        panels[0].picker.setCurrentIndex(4)
        self.assertTrue(panels[0].result.isHidden())
        self.assertIn("No example forecast", panels[0].status.text())
        dialog.add_panel()
        self.assertEqual(len(dialog.findChildren(ComparisonPanel)), 3)
        dialog.close()

    def test_comparison_resize_remove_and_reflow(self):
        dialog = ComparisonDialog(3, False, self.window)
        dialog.show()
        self.assertEqual(len(dialog.panels), 2)
        dialog.add_panel(); dialog.add_panel()
        panels = list(dialog.panels)
        for index, panel in enumerate(panels):
            panel.picker.setCurrentIndex(index)
        self.app.processEvents()
        original = panels[0].chart.height()
        QTest.keyClick(panels[0].resize_handle, Qt.Key.Key_Down); QTest.qWait(150)
        self.assertGreater(panels[0].chart.height(), original)
        self.assertEqual(panels[1].chart_height, panels[1].MIN_CHART_HEIGHT)
        QTest.keyClick(panels[0].resize_handle, Qt.Key.Key_Up); QTest.qWait(150)
        self.assertEqual(panels[0].chart_height, panels[0].MIN_CHART_HEIGHT)
        panels[1].remove.click(); self.app.processEvents()
        self.assertEqual(dialog.panels, [panels[0], panels[2], panels[3]])
        self.assertEqual(dialog.grid.getItemPosition(dialog.grid.indexOf(panels[2]))[:2], (0, 1))
        self.assertEqual(panels[2].picker.currentIndex(), 2)
        for panel in list(dialog.panels): panel.remove.click()
        self.assertEqual(dialog.count, 0)
        self.assertFalse(dialog.empty_hint.isHidden())
        dialog.add_panel()
        self.assertEqual(dialog.count, 1)
        self.assertTrue(dialog.empty_hint.isHidden())
        dialog.close()

    def test_comparison_overlay_tracks_window_and_closes(self):
        from forecast_core.tests.test_forecast_results import result
        w = self.window
        w.forecast_results = {'drug': result()}
        w.navigate(2); w.open_comparison(); self.app.processEvents()
        overlay = w.comparison_overlay
        self.assertIsNotNone(overlay)
        self.assertFalse(overlay.isWindow())
        self.assertEqual(overlay.geometry(), w.rect())
        self.assertTrue(overlay.comparison.isVisible())
        w.showMaximized(); self.app.processEvents()
        self.assertEqual(overlay.geometry(), w.rect())
        w.showNormal(); w.resize(900, 700); self.app.processEvents()
        self.assertEqual(overlay.geometry(), w.rect())
        self.assertLessEqual(overlay.comparison.width(), overlay.width() - 48)
        self.assertLessEqual(overlay.comparison.height(), overlay.height() - 48)
        overlay.comparison.panels[0].picker.setCurrentIndex(overlay.comparison.panels[0].picker.findText('drug'))
        self.assertFalse(overlay.comparison.panels[0].result.isHidden())
        button = overlay.comparison.maximize_button
        button.click(); self.app.processEvents()
        self.assertEqual(overlay.comparison.geometry(), overlay.rect())
        self.assertEqual(button.accessibleName(), "Restore comparison")
        w.resize(1000, 750); self.app.processEvents()
        self.assertEqual(overlay.comparison.geometry(), overlay.rect())
        button.click(); self.app.processEvents()
        self.assertLess(overlay.comparison.width(), overlay.width())
        self.assertEqual(button.accessibleName(), "Maximize comparison")
        self.assertEqual(overlay.comparison.panels[0].picker.currentText(), 'drug')
        QTest.keyClick(overlay.comparison.panels[0].picker, Qt.Key.Key_1, Qt.KeyboardModifier.AltModifier)
        self.assertEqual(w.pages.currentIndex(), 2)
        overlay.comparison.accept(); self.app.processEvents()
        self.assertIsNone(w.comparison_overlay)

    def test_comparison_reopens_previous_panels_with_current_period(self):
        from forecast_core.tests.test_forecast_results import result
        w = self.window
        w.forecast_results = {key: result(key, [1, 2]) for key in ('a', 'b', 'c')}
        w.open_comparison(); overlay = w.comparison_overlay; dialog = overlay.comparison
        dialog.panels[0].picker.setCurrentIndex(dialog.panels[0].picker.findText('a'))
        dialog.panels[0].model.setCurrentIndex(2)
        dialog.panels[0].resize_chart(50)
        height = dialog.panels[0].chart_height
        dialog.panels[1].picker.setCurrentIndex(dialog.panels[1].picker.findText('b'))
        dialog.add_panel(); dialog.panels[2].picker.setCurrentIndex(dialog.panels[2].picker.findText('c'))
        dialog.panels[2].model.setCurrentIndex(4)
        overlay.toggle_maximize()
        dialog.accept(); self.app.processEvents()
        w.period.setCurrentIndex(3)
        w.toggle_theme()
        w.open_comparison(); self.app.processEvents()
        restored = w.comparison_overlay
        panels = restored.comparison.panels
        self.assertTrue(restored.maximized)
        self.assertEqual([(p.picker.currentText(), p.model.currentIndex()) for p in panels], [('a', 0), ('b', 0), ('c', 0)])
        self.assertTrue(panels[0].manual_height)
        self.assertEqual(panels[0].chart_height, height)
        self.assertEqual(panels[0].months, 3)
        self.assertTrue(panels[0].chart.dark)
        self.assertEqual(panels[0].total.text(), '3')
        for panel in list(panels): restored.comparison.remove_panel(panel)
        restored.reject(); self.app.processEvents()
        w.open_comparison(); self.app.processEvents()
        self.assertEqual(len(w.comparison_overlay.comparison.panels), 0)
        w.comparison_overlay.reject()

    def test_drag_handle_resizes_one_chart_and_clamps(self):
        dialog = ComparisonDialog(3, False, self.window)
        dialog.show(); panel = dialog.panels[0]; other = dialog.panels[1]
        panel.picker.setCurrentIndex(0); QTest.qWait(100)
        handle = panel.resize_handle
        original_height = panel.chart.height()
        local = QPointF(18, 12)
        start = QPointF(handle.mapToGlobal(local.toPoint()))
        def send(kind, position, button, buttons):
            event = QMouseEvent(kind, local, local, position, button, buttons, Qt.KeyboardModifier.NoModifier)
            QApplication.sendEvent(handle, event)
        send(QEvent.Type.MouseButtonPress, start, Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton)
        send(QEvent.Type.MouseMove, start + QPointF(0, 180), Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton)
        QTest.qWait(150)
        self.assertEqual(panel.chart_height, original_height + 180)
        self.assertEqual(panel.chart.height(), panel.chart_height)
        self.assertEqual(other.chart_height, other.MIN_CHART_HEIGHT)
        send(QEvent.Type.MouseMove, start + QPointF(0, 10000), Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton)
        self.assertEqual(panel.chart_height, panel.MAX_CHART_HEIGHT)
        send(QEvent.Type.MouseMove, start - QPointF(0, 10000), Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton)
        self.assertEqual(panel.chart_height, panel.MIN_CHART_HEIGHT)
        send(QEvent.Type.MouseButtonRelease, start, Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton)
        send(QEvent.Type.MouseMove, start + QPointF(0, 200), Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton)
        self.assertEqual(panel.chart_height, panel.MIN_CHART_HEIGHT)
        QTest.mouseDClick(handle, Qt.MouseButton.LeftButton)
        self.assertFalse(panel.manual_height)
        self.assertGreater(panel.chart.maximumHeight(), panel.MAX_CHART_HEIGHT)
        panel.picker.setCurrentIndex(4)
        self.assertTrue(handle.isHidden())
        dialog.close()

    def test_chart_hover_reports_monthly_values_and_survives_theme_change(self):
        w = self.window
        w.period.setCurrentIndex(3); w.controller.run(); QTest.qWait(1100)
        chart = w.forecast.chart
        chart.canvas.draw()
        def hover(index, value):
            x, y = chart.ax.transData.transform((index, value))
            chart.canvas.callbacks.process("motion_notify_event", MouseEvent("motion_notify_event", chart.canvas, x, y))
        hover(2, chart.drug.history[2])
        self.assertIn("Mar 2025", chart._annotation.get_text())
        self.assertIn("796 units", chart._annotation.get_text())
        self.assertEqual(chart._annotation.get_color(), "#0066b2")
        w.forecast.model_selector.setCurrentIndex(1)
        w.toggle_theme(); chart.canvas.draw()
        hover(6, chart.forecast[0])
        self.assertIn("Jul 2025", chart._annotation.get_text())
        self.assertIn(f"{chart.forecast[0]:,} units", chart._annotation.get_text())
        self.assertEqual(chart._annotation.get_color(), "#72dfac")
        self.assertEqual(w.forecast.period_value.text(), "Jul 2025 – Sep 2025")
        self.assertEqual(w.forecast.kpi_values[0].text(), f"{sum(chart.forecast):,}")
        self.assertTrue(chart._annotation.get_visible())
        chart._clear_hover()
        self.assertFalse(chart._annotation.get_visible())
        self.assertFalse(any(line.get_visible() for line in chart.ax.get_ygridlines()))

    def test_theme_navigation_and_resize(self):
        w = self.window
        w.toggle_theme()
        self.assertTrue(w.dark)
        self.assertTrue(w.forecast.chart.dark)
        QTest.keyClick(w, Qt.Key.Key_4, Qt.KeyboardModifier.AltModifier)
        self.assertEqual(w.pages.currentIndex(), 3)
        self.assertTrue(w.nav[3].isChecked())
        w.resize(900, 700)
        self.app.processEvents()
        self.assertLessEqual(w.width(), 900)

    def _metrics_fixture(self):
        deadline = time.monotonic() + 15
        while self.window.catalog_controller.busy and time.monotonic() < deadline:
            QTest.qWait(20)
        self.assertFalse(self.window.catalog_controller.busy)
        self.window.metrics.search.setCurrentIndex(-1)
        self.window.metrics.search.clearEditText()
        models = ("weighted_arima_es", "willemain_bootstrap", "tsb", "random_forest", "xgboost", "lightgbm")
        records = {}
        for i, model_id in enumerate(models):
            family = "ensemble" if model_id == "weighted_arima_es" else model_id
            records[model_id] = {}
            for drug, offset in (("A-001", 0), ("B-002", 100)):
                scores = dict(zip(("rmse", "mae", "mape", "wmape", "rmsse", "msse"),
                                  (i + 1 + offset, 2, 3, 4, 5, 6)))
                training = {family: {"rmse": i + 10 + offset, "wmape": 7}} if model_id not in ("weighted_arima_es", "willemain_bootstrap") else {"es": {"rmse": 999}}
                records[model_id][drug] = {"metrics": {"validation": {family: scores}, "training": training}}
        return records

    def test_metrics_views_search_empty_and_navigation(self):
        w = self.window; w.navigate(3); page = w.metrics
        self.assertIn("No forecast results", page.empty.text())
        page.set_results(self._metrics_fixture(), ["A-001", "B-002", "no-result"])
        page.search.setCurrentIndex(page.search.findData("A-001"))
        self.assertEqual(page.search.currentData(), "A-001")
        self.assertEqual(page.model.rowCount(), 6)
        self.assertEqual(page.model.HEADERS[1:], METRIC_NAMES)
        self.assertEqual(page.model.data(page.model.index(0, 1)), "1.0")
        self.assertEqual(page.training_model.data(page.training_model.index(0, 1)), "—")
        self.assertEqual(page.training_model.data(page.training_model.index(1, 1)), "—")
        self.assertEqual(page.training_model.data(page.training_model.index(3, 1)), "13.0")
        page.chart_button.click()
        self.assertIs(page.views.currentWidget(), page.chart)
        for split, model in enumerate((page.model, page.training_model)):
            for metric in range(6):
                bars = page.chart.bars[split * 6 + metric]
                for bar in bars:
                    row = round(bar.get_x() + bar.get_width() / 2)
                    self.assertEqual(bar.get_height(), model.rows[row][1][metric])
        page.search.setCurrentIndex(page.search.findData("B-002"))
        self.assertEqual(page.model.data(page.model.index(0, 1)), "101.0")
        page.search.setEditText("not found")
        self.assertIs(page.views.currentWidget(), page.empty)
        self.assertIn("No matching", page.empty.text())
        page.search.setCurrentIndex(page.search.findData("no-result"))
        self.assertIn("No metrics", page.empty.text())
        page.search.setCurrentIndex(-1); page.search.clearEditText()
        page.set_results(self._metrics_fixture(), ["A-001", "B-002", "no-result"])
        self.assertEqual(page.search.currentText(), "")
        self.assertIn("Choose a medication", page.empty.text())
        page.search.setCurrentIndex(page.search.findData("A-001"))
        self.assertIs(page.views.currentWidget(), page.chart)
        page.table_button.click(); self.assertIs(page.views.currentWidget(), page.table_view)
        labels = " ".join(item.text() for item in page.findChildren(QLabel))
        for demo in ("DEMO DATA", "Illustrative scores", "example metrics"):
            self.assertNotIn(demo, labels)

    def test_metric_bar_hover_theme_and_refresh(self):
        w = self.window; w.navigate(3); page = w.metrics
        records = self._metrics_fixture(); page.set_results(records, ["A-001", "B-002"])
        page.search.setCurrentIndex(page.search.findData("A-001"))
        page.chart_button.click(); chart = page.chart; chart.canvas.draw()
        bar = chart.bars[3][0]
        x, y = chart.axes[3].transData.transform((bar.get_x() + bar.get_width() / 2, bar.get_height() / 2))
        chart.canvas.callbacks.process("motion_notify_event", MouseEvent("motion_notify_event", chart.canvas, x, y))
        self.assertEqual(chart.annotations[3].get_text(), "Validation · ES + ARIMA\nWMAPE: 4.0%")
        records["weighted_arima_es"]["A-001"]["metrics"]["validation"]["ensemble"]["rmse"] = 44
        page.set_results(records, ["A-001", "B-002"])
        self.assertEqual(page.model.data(page.model.index(0, 1)), "44.0")
        self.assertEqual(chart.bars[0][0].get_height(), 44)
        w.toggle_theme(); self.assertTrue(chart.dark)

    def test_metrics_layout_and_keyboard_search(self):
        w = self.window; w.navigate(3); page = w.metrics
        page.set_results(self._metrics_fixture(), ["A-001", "B-002"])
        page.search.setCurrentIndex(page.search.findData("A-001"))
        for width, height in ((1366, 768), (900, 700)):
            w.resize(width, height); self.app.processEvents()
            self.assertLessEqual(page.search.mapTo(page, page.search.rect().topRight()).x(), page.width())
            self.assertGreaterEqual(page.search.width(), 180)
        page.search.setFocus(); page.search.lineEdit().selectAll()
        QTest.keyClicks(page.search.lineEdit(), "B-002"); self.app.processEvents()
        self.assertEqual(page.model.data(page.model.index(0, 1)), "101.0")
        completer = page.search.completer(); completer.setCompletionPrefix("002")
        self.assertEqual(completer.completionCount(), 1)
        self.assertEqual(completer.completionModel().index(0, 0).data(), "B-002")
        page.chart_button.click(); self.app.processEvents()
        self.assertGreater(page.chart.scroll.horizontalScrollBar().maximum(), 0)
        for button, expected in ((page.table_button, page.table_view), (page.chart_button, page.chart)):
            QTest.mouseClick(button, Qt.MouseButton.LeftButton); self.app.processEvents()
            self.assertIs(page.views.currentWidget(), expected)

if __name__ == "__main__":
    unittest.main()
