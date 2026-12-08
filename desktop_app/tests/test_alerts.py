import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import unittest
import tempfile
from pathlib import Path
from types import SimpleNamespace

from PySide6.QtCore import Qt, QSettings, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPushButton
from desktop_app.alerts import Medication, ForecastModel, best_model, calculate, is_alert, demand_state
from desktop_app.ui.main_window import MainWindow
from desktop_app.ui.alerts import AlertsPage, StateBadgeDelegate, ThresholdDialog


def fixture(forecast, actual, rmse=5):
    model = ForecastModel('Model A', rmse, {2026: forecast})
    return Medication('X', 'Test medication', 999, {2026: actual}, (model,))


class AlertCalculationsTest(unittest.TestCase):
    def test_incomplete_year_compares_matching_months_but_balance_is_annual(self):
        drug = fixture((100,) * 12, (120, 80))
        result = calculate(drug, best_model(drug), 2026)
        self.assertEqual((result['annual'], result['consumed'], result['balance']), (1200, 200, 1000))
        self.assertEqual((result['difference'], result['percentage']), (0, 0))
        self.assertFalse(is_alert(result, 20))
        self.assertEqual(result['monthly'][:3], (20, -20, None))

    def test_missing_and_zero_forecasts(self):
        drug = fixture((0, None, 100), (5, 200, 150))
        result = calculate(drug, best_model(drug), 2026)
        self.assertEqual(result['matched'], [0, 2])
        self.assertEqual(result['difference'], 55)
        self.assertAlmostEqual(result['percentage'], 55)
        self.assertIsNone(result['annual']); self.assertIsNone(result['balance'])
        self.assertIsNone(result['monthly'][0]); self.assertIsNone(result['monthly'][1])
        zero = fixture((0,) * 12, (5,))
        result = calculate(zero, best_model(zero), 2026)
        self.assertIsNone(result['percentage']); self.assertTrue(is_alert(result, 20))
        no_actual = calculate(fixture((100,) * 12, ()), zero.models[0], 2026)
        self.assertIsNone(no_actual['consumed']); self.assertFalse(is_alert(no_actual, 20))

    def test_best_model_uses_available_rmse(self):
        drug = Medication('X', 'Name', None, {}, (ForecastModel('unscored', None, {}),
            ForecastModel('worse', 10, {}), ForecastModel('best', 2, {})))
        self.assertEqual(best_model(drug).name, 'best')
        self.assertIsNone(best_model(Medication('X', 'Name', None, {}, ())))


    def test_demand_states_follow_threshold_and_handle_missing(self):
        drug = fixture((100,) * 12, (120,))
        result = calculate(drug, best_model(drug), 2026)
        self.assertEqual(demand_state(result, 20), 'High Demand')
        self.assertEqual(demand_state(result, 21), 'Normal')
        result = calculate(fixture((100,) * 12, (80,)), best_model(drug), 2026)
        self.assertEqual(demand_state(result, 20), 'Low Demand')
        self.assertEqual(demand_state(calculate(fixture((100,) * 12, ()), best_model(drug), 2026), 20), 'Unavailable')
        self.assertEqual(StateBadgeDelegate.COLORS['High Demand'][1], '#a52632')
        self.assertEqual(StateBadgeDelegate.COLORS['Low Demand'][1], '#795300')
        self.assertEqual(StateBadgeDelegate.COLORS['Normal'][1], '#126b3d')


class AlertsUITest(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.window = MainWindow(); self.window.show(); self.window.navigate(6); self.app.processEvents()
        self.page = self.window.alerts

    def tearDown(self):
        self.window.close(); self.app.processEvents()

    def test_search_keyboard_modal_and_model_updates(self):
        self.assertEqual(self.page.model.rowCount(), 4)
        self.page.search.setText('DEMO-001'); self.assertEqual(self.page.proxy.rowCount(), 1)
        self.page.table.setFocus(); self.page.table.setCurrentIndex(self.page.proxy.index(0, 0))
        QTest.keyClick(self.page.table, Qt.Key.Key_Return); self.app.processEvents()
        overlay = self.page.overlay; self.assertIsNotNone(overlay)
        panel = overlay.panels[0]; before = self.page.model.rows[0][2]['annual']
        panel.model.setCurrentIndex(1); self.app.processEvents()
        row = next(row for row in self.page.model.rows if row[0].code == 'DEMO-001')
        self.assertNotEqual(before, row[2]['annual']); self.assertEqual(row[1].name, panel.model.currentData())
        self.assertEqual(panel.total.text(), f"{row[2]['annual']:,}"); self.assertIsNotNone(panel.chart.toolbar)
        close = next(b for b in overlay.findChildren(QPushButton) if b.text() == 'Close')
        self.assertLess(close.mapTo(overlay, close.rect().center()).y(), overlay.scroll.mapTo(overlay, overlay.scroll.rect().center()).y())
        self.assertEqual(len(panel.month_labels), 12)
        overlay.add_panel(self.page.medications[1]); self.assertEqual(len(overlay.panels), 2)
        QTest.keyClick(overlay, Qt.Key.Key_Escape); self.app.processEvents()
        self.assertIsNone(self.page.overlay)


    def test_threshold_override_persists_and_shows_normal(self):
        with tempfile.TemporaryDirectory() as directory:
            settings = QSettings(str(Path(directory) / 'alerts.ini'), QSettings.Format.IniFormat)
            page = AlertsPage(settings=settings); page.show(); self.app.processEvents()
            def edit_dialog():
                dialog = next(w for w in self.app.topLevelWidgets() if isinstance(w, ThresholdDialog) and w.isVisible())
                custom, spin = dialog.fields['DEMO-001']; custom.setChecked(True); spin.setValue(50); dialog.accept()
            QTimer.singleShot(0, edit_dialog); page.configure_thresholds()
            self.assertEqual(page.thresholds['DEMO-001'], 50)
            self.assertFalse(any(row[0].code == 'DEMO-001' for row in page.model.rows))
            page.scope.setCurrentIndex(1)
            row = next(row for row in page.model.rows if row[0].code == 'DEMO-001')
            self.assertEqual(row[2]['state'], 'Normal')
            self.assertEqual(row[2]['threshold'], 50)
            page.threshold.setValue(10)
            row = next(row for row in page.model.rows if row[0].code == 'DEMO-001')
            self.assertEqual(row[2]['threshold'], 50); self.assertEqual(row[2]['state'], 'Normal')
            page.close(); page.deleteLater()
            restored = AlertsPage(settings=settings)
            self.assertEqual(restored.thresholds['DEMO-001'], 50)
            restored.close(); restored.deleteLater()

    def test_panel_layout_and_model_survive_reopening(self):
        page = self.page
        page.open_row(page.proxy.index(0, 0)); overlay = page.overlay
        first = overlay.panels[0]; code = first.medication.code
        first.model.setCurrentIndex(1); selected_model = first.model.currentData()
        first.resize_handle.setFocus(); old_height = first.chart.height()
        QTest.keyClick(first.resize_handle, Qt.Key.Key_Down); height = first.chart_height
        self.assertGreaterEqual(height, old_height + 60)
        overlay.add_panel(page.medications[1]); second_code = overlay.panels[1].medication.code
        overlay.toggle_maximize(); self.assertTrue(overlay.maximized)
        self.assertEqual(first.remove.objectName(), 'alertsRemove')
        self.assertEqual([line.get_label() for line in first.chart.figure.axes[0].lines if not line.get_label().startswith('_')],
                         ['Historical consumption', 'Forecast', 'Actual consumption'])
        self.assertIn('2025 historical', first.chart.canvas.accessibleDescription())
        overlay.reject(); self.app.processEvents()
        index = next(page.proxy.index(i, 0) for i in range(page.proxy.rowCount()) if page.proxy.index(i, 0).data() == code)
        page.open_row(index); overlay = page.overlay; self.app.processEvents()
        self.assertTrue(overlay.maximized); self.assertEqual([p.medication.code for p in overlay.panels], [code, second_code])
        self.assertEqual(overlay.panels[0].chart_height, height)
        self.assertEqual(overlay.panels[0].model.currentData(), selected_model)
        overlay.toggle_maximize(); self.assertFalse(overlay.maximized)
        overlay.reject(); self.app.processEvents()

    def test_row_hover_chart_tooltips_and_default_fill(self):
        table = self.page.table; index = table.model().index(0, 0); rect = table.visualRect(index)
        QTest.mouseMove(table.viewport(), rect.center()); self.app.processEvents()
        image = table.viewport().grab().toImage()
        self.assertEqual(table.hover_row, 0)
        self.assertEqual(image.pixelColor(10, rect.top() + 5).name(), '#f1f4f4')
        self.page.open_row(index); self.app.processEvents()
        overlay = self.page.overlay; panel = overlay.panels[0]
        self.assertGreaterEqual(panel.height(), overlay.scroll.viewport().height() - 4)
        chart = panel.chart; chart.canvas.draw()
        colors = {'Historical consumption': ('#0066b2', '#70bdff'),
                  'Forecast': ('#006b42', '#72dfac'), 'Actual consumption': ('#805d00', '#f5d15a')}
        for dark in (False, True):
            if dark:
                panel.dark = True; panel.refresh(); chart.canvas.draw()
            for kind, expected in colors.items():
                point = next(point for point in chart.points if point[2] == kind)
                x, y = chart.ax.transData.transform(point[:2])
                chart._on_hover(SimpleNamespace(inaxes=chart.ax, x=x, y=y))
                self.assertTrue(chart._annotation.get_visible()); self.assertIn(kind, chart._annotation.get_text())
                self.assertEqual(chart._annotation.get_color(), expected[int(dark)])
        chart._clear_hover(); self.assertFalse(chart._annotation.get_visible())
        overlay.reject(); self.app.processEvents()

    def test_threshold_empty_and_year(self):
        self.page.threshold.setValue(10000); self.assertEqual(self.page.proxy.rowCount(), 0)
        self.assertIn('No alerts', self.page.message.text())
        self.assertEqual(self.page.year.currentData(), 2026)

if __name__ == '__main__': unittest.main()
