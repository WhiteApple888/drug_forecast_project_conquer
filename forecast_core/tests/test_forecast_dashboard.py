"""The restored dashboard and comparison panels use loaded forecast values."""
import os
import unittest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from desktop_app.ui.main_window import MainWindow
from forecast_core.tests.test_forecast_results import result


class ForecastDashboardTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.window = MainWindow(); self.window.show(); self.app.processEvents()
        first = result('a'); first['dataset'] = {'category': 'Smooth'}
        second = result('b', [3, 8]); second['metrics']['validation']['ensemble']['rmse'] = None
        self.window.catalog_keys = ['a', 'b', 'missing']
        self.window.forecast_results = {'a': first, 'b': second}
        self.window._populate_forecast_drugs(prefer_result=True)
        self.window._display_forecast(); self.app.processEvents()

    def tearDown(self):
        if self.window.comparison_overlay is not None:
            self.window.comparison_overlay.reject(); self.app.processEvents()
        self.window.close(); self.app.processEvents()

    def test_cards_and_table_use_selected_result(self):
        page = self.window.forecast
        self.assertFalse(page.local_cards.isHidden())
        self.assertEqual(page.local_period_value.text(), 'Mar 2024 – Apr 2024')
        self.assertEqual(page.local_total_value.text(), '7.625')
        self.assertEqual(page.local_rmse_value.text(), '1.25')
        self.assertEqual(page.local_model_selector.currentText(), 'Weighted ARIMA_ES')
        self.assertEqual(page.local_model_selector.count(), 1)
        self.assertEqual(page.local_table.columnCount(), 4)
        self.assertEqual([page.local_table.item(0, column).text() for column in range(4)],
                         ['2024-03-01', '9.125', 'Smooth', 'Weighted ARIMA_ES'])
        self.assertLess(page.layout.indexOf(page.local_cards), page.layout.indexOf(page.local_chart_card))
        self.assertLess(page.layout.indexOf(page.local_chart_card), page.layout.indexOf(page.local_result))
        self.assertLess(page.layout.indexOf(page.local_controls), page.layout.indexOf(page.local_cards))
        self.assertFalse(hasattr(page, 'version'))
        self.assertEqual(page.local_chart.forecast, (9.125, -1.5))
        page.local_search.setCurrentIndex(page.local_search.findText('b'))
        self.app.processEvents()
        self.assertEqual(page.drug.currentText(), 'b')
        self.assertEqual(page.local_total_value.text(), '11')
        self.assertEqual(page.local_rmse_value.text(), '—')
        self.assertEqual(page.local_table.item(0, 2).text(), '—')
        self.assertEqual(page.local_chart.forecast, (3, 8))
        page.local_search.setEditText('a'); self.app.processEvents()
        self.assertEqual(page.drug.currentText(), 'a')
        self.assertEqual(page.local_total_value.text(), '7.625')
        page.drug.setCurrentText('missing'); self.app.processEvents()
        self.assertTrue(page.local_cards.isHidden())
        self.assertTrue(page.local_result.isHidden())
        self.assertFalse(page.local_controls.isHidden())
        self.assertEqual(page.state_stack.currentWidget(), page.empty)

    def test_single_month_and_zero_metric_are_not_treated_as_missing(self):
        page = self.window.forecast
        one = result('single')
        one['dates'] = one['dates'][:1]; one['values'] = [0.0]
        one['metrics']['validation']['ensemble']['rmse'] = 0.0
        self.window.forecast_results = {'single': one}
        self.window.catalog_keys = ['single']
        self.window._populate_forecast_drugs(prefer_result=True)
        self.window._display_forecast(); self.app.processEvents()
        self.assertEqual(page.local_period_value.text(), 'Mar 2024')
        self.assertEqual(page.local_total_value.text(), '0')
        self.assertEqual(page.local_rmse_value.text(), '0')
        self.assertEqual(page.local_table.rowCount(), 1)

    def test_compare_panels_use_loaded_values_and_preserve_keys(self):
        page = self.window.forecast
        self.assertFalse(page.local_compare.isHidden())
        page.local_compare.setFocus(); QTest.keyClick(page.local_compare, Qt.Key.Key_Space); self.app.processEvents()
        overlay = self.window.comparison_overlay
        self.assertIsNotNone(overlay)
        self.assertEqual(overlay.comparison.windowTitle(), 'Compare forecasts')
        first, second = overlay.comparison.panels
        first.picker.setCurrentIndex(first.picker.findText('a'))
        second.picker.setCurrentIndex(second.picker.findText('b'))
        self.app.processEvents()
        self.assertEqual(first.total.text(), '7.625')
        self.assertEqual(second.total.text(), '11')
        self.assertEqual(first.chart.forecast, (9.125, -1.5))
        self.assertEqual(second.chart.forecast, (3, 8))
        self.assertNotIn('example', first.status.text().lower())
        self.assertIn('unavailable', second.status.text().lower())
        self.assertEqual(first.model.count(), 1)
        self.assertTrue(first.model.isEnabled())
        second.picker.setCurrentIndex(second.picker.findText('missing'))
        self.assertTrue(second.result.isHidden())
        self.assertIn('No loaded forecast', second.status.text())
        second.picker.setCurrentIndex(second.picker.findText('b'))
        overlay.comparison.accept(); self.app.processEvents()
        self.window.catalog_keys.append('0-earlier')
        page.local_compare.click(); self.app.processEvents()
        restored = self.window.comparison_overlay
        self.assertEqual([panel.picker.currentText() for panel in restored.comparison.panels], ['a', 'b'])
        self.assertEqual(restored.comparison.panels[0].chart.forecast, (9.125, -1.5))
        restored.reject(); self.app.processEvents()

    def test_long_unbroken_medication_does_not_clip_dashboard_or_panels(self):
        key = 'X' * 220
        self.window.resize(900, 700)
        self.window.forecast_results = {key: result(key)}
        self.window.catalog_keys = [key]
        self.window._populate_forecast_drugs(prefer_result=True)
        self.window._display_forecast(); self.app.processEvents()
        page = self.window.forecast
        self.assertLessEqual(page.layout.parentWidget().width(), page.width() + 4)
        self.assertEqual(page._local_card_columns, 2)
        page.local_compare.click(); self.app.processEvents()
        overlay = self.window.comparison_overlay
        panel = overlay.comparison.panels[0]
        panel.picker.setCurrentIndex(panel.picker.findText(key)); self.app.processEvents()
        self.assertEqual(overlay.comparison.scroll.horizontalScrollBar().maximum(), 0)
        self.assertEqual(panel.chart.forecast, (9.125, -1.5))

    def test_responsive_cards_reflow_without_losing_values(self):
        page = self.window.forecast
        page._reflow_local_cards(2)
        self.assertEqual(page.local_cards_layout.getItemPosition(page.local_cards_layout.indexOf(page.local_rmse_card))[:2], (1, 0))
        self.assertEqual(page.local_total_value.text(), '7.625')
        page._reflow_local_cards(4)
        self.assertEqual(page.local_cards_layout.getItemPosition(page.local_cards_layout.indexOf(page.local_model_card))[:2], (0, 3))
        self.assertEqual(page.local_rmse_value.text(), '1.25')

if __name__ == '__main__':
    unittest.main()
