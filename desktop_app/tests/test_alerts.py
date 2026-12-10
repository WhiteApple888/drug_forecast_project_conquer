import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import unittest
import tempfile
from pathlib import Path
from types import SimpleNamespace

from PySide6.QtCore import Qt, QSettings, QTimer, QRect
from PySide6.QtGui import QImage, QPainter
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QBoxLayout, QPushButton, QStyleOptionViewItem
from desktop_app.alerts import Medication, ForecastModel, best_model, calculate, is_alert, demand_state, sample_medications
from desktop_app.ui.main_window import MainWindow
from desktop_app.ui.alerts import AlertChart, AlertsPage, StateBadgeDelegate, ThresholdDialog, discrepancy, period


def fixture(forecast, actual, rmse=5):
    model = ForecastModel('Model A', rmse, {2026: forecast}, ('2025-01-01', '2025-12-01'), 12)
    return Medication('X', 'Test medication', 999, {2026: actual}, (model,))


class AlertCalculationsTest(unittest.TestCase):
    def test_period_uses_first_and_last_available_month(self):
        from desktop_app.alerts import valid_consumption
        self.assertEqual(period((None, 0, None, 3), 2026, valid_consumption), 'Feb 26 - Apr 26')
        self.assertEqual(period((None,) * 12, 2026, valid_consumption), 'Unavailable')
        self.assertEqual(period((1,), None, valid_consumption), 'Unavailable')

    def test_compact_discrepancy_handles_missing_zero_and_sign(self):
        self.assertEqual(discrepancy({'difference': None, 'percentage': None}), 'Unavailable')
        self.assertEqual(discrepancy({'difference': 0, 'percentage': None}), '—')
        self.assertEqual(discrepancy({'difference': 0, 'percentage': 0}), '0.00%')
        self.assertEqual(discrepancy({'difference': 1, 'percentage': 1.64}), '+1.64%')
        self.assertEqual(discrepancy({'difference': -1, 'percentage': -1.64}), '−1.64%')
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

    def test_negative_consumption_with_zero_forecast_is_low_without_percentage(self):
        drug = fixture((0,) * 12, (-9,))
        result = calculate(drug, best_model(drug), 2026)
        self.assertEqual(result['consumed'], -9)
        self.assertEqual(result['difference'], -9)
        self.assertIsNone(result['percentage'])
        self.assertEqual(demand_state(result, 20), 'Low Demand')

    def test_best_model_uses_available_rmse(self):
        drug = Medication('X', 'Name', None, {}, (ForecastModel('unscored', None, {}),
            ForecastModel('worse', 10, {}, ('2025-01-01', '2025-12-01'), 12), ForecastModel('best', 2, {}, ('2025-01-01', '2025-12-01'), 12)))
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
        self.settings_dir = tempfile.TemporaryDirectory(); self.page.settings = QSettings(str(Path(self.settings_dir.name) / 'alerts.ini'), QSettings.Format.IniFormat); self.page.overlay_state = None
        self.page.medications = sample_medications(); self.page.by_code = {m.code: m for m in self.page.medications}
        self.page.contract_path = 'test-contract'; self.page.consumption_path = 'test-consumption'; self.page.forecast_results = {'fixture': {}}
        self.page.year.addItem('2026', 2026); self.page.scope.setCurrentIndex(0); self.page.refresh()

    def tearDown(self):
        self.window.close(); self.app.processEvents(); self.settings_dir.cleanup()

    def test_demand_filter_order_colors_and_quantity(self):
        def drug(name, actual):
            return Medication(name, name, None, {2026: (actual,) if actual is not None else ()},
                              (ForecastModel('M', 1, {2026: (100,)}, ('2025-01-01', '2025-12-01'), 12),))
        self.page.medications = tuple(drug(*row) for row in [('Zed', 130), ('Beta', 50), ('Alpha', 130),
                                                               ('Normal', 105), ('High', 150), ('Missing', None)])
        self.page.refresh()
        self.assertEqual([self.page.scope.itemText(i) for i in range(self.page.scope.count())],
                         ['All', 'High Demand', 'Low Demand', 'Normal'])
        def names(): return [self.page.proxy.index(i, 0).data() for i in range(self.page.proxy.rowCount())]
        self.assertEqual(names(), ['High', 'Alpha', 'Zed', 'Beta', 'Normal', 'Missing'])
        for row, color, prefix in [(0, '#a52632', '↗ +'), (3, '#795300', '↘ −'), (4, '#126b3d', '↗ +')]:
            index = self.page.proxy.index(row, 5)
            self.assertTrue(index.data().startswith(prefix))
            self.assertEqual(index.data(Qt.ItemDataRole.ForegroundRole).name(), color)
            self.assertEqual(index.data(Qt.ItemDataRole.ToolTipRole), f"{self.page.model.rows[self.page.proxy.mapToSource(index).row()][2]['difference']:+,.2f} units")
        for state, expected in [('High Demand', ['High', 'Alpha', 'Zed']), ('Low Demand', ['Beta']), ('Normal', ['Normal'])]:
            self.page.scope.setCurrentIndex(self.page.scope.findText(state)); self.assertEqual(names(), expected)

    def test_compact_toolbar_and_dark_badge(self):
        self.window.resize(1600, 800); self.app.processEvents()
        self.assertEqual(self.page.toolbar_layout.direction(), QBoxLayout.Direction.LeftToRight)
        self.window.resize(950, 800); self.app.processEvents()
        self.assertEqual(self.page.toolbar_layout.direction(), QBoxLayout.Direction.TopToBottom)
        self.assertTrue(self.page.controls_widget.rect().contains(self.page.configure.geometry()))
        self.window.toggle_theme(); self.app.processEvents()
        index = self.page.proxy.index(0, 6)
        state = index.data(); self.assertIn(state, StateBadgeDelegate.DARK_COLORS)
        image = QImage(220, 48, QImage.Format.Format_ARGB32); image.fill(Qt.GlobalColor.transparent)
        option = QStyleOptionViewItem(); option.rect = QRect(0, 0, 220, 48); option.widget = self.page.table
        painter = QPainter(image); self.page.table.itemDelegateForColumn(6).paint(painter, option, index); painter.end()
        self.assertEqual(image.pixelColor(8, 24).name(), StateBadgeDelegate.DARK_COLORS[state][0])

    def test_chart_connects_only_recorded_adjacent_periods(self):
        model = ForecastModel('M', 1, {2026: (100,)}, ('2025-01-01', '2025-12-01'), 12)
        def chart_lines(december, january):
            drug = Medication('X', 'X', None, {2026: (january,)}, (model,), {2025: (None,) * 11 + (december,)})
            chart = AlertChart(); chart.set_data(drug, 2026, calculate(drug, model, 2026), False)
            return chart, [list(line.get_xdata()) for line in chart.ax.lines]
        chart, lines = chart_lines(90, 110)
        self.assertIn([11, 11.5], lines); self.assertIn([11.5, 12], lines)
        self.assertEqual(len(chart.points), 3)
        for december, january in [(None, 110), (90, None)]:
            chart, lines = chart_lines(december, january)
            self.assertNotIn([11, 11.5], lines); self.assertNotIn([11.5, 12], lines)

    def test_threshold_bulk_reset_cancel_and_default_persistence(self):
        with tempfile.TemporaryDirectory() as directory:
            settings = QSettings(str(Path(directory) / 'alerts.ini'), QSettings.Format.IniFormat)
            page = AlertsPage(settings=settings, medications=sample_medications()); page.thresholds = {'DEMO-001': 45}
            dialog = ThresholdDialog(page)
            self.assertIn('1 custom override', dialog.reset_info.text())
            dialog.search.setText('DEMO-001')
            self.assertTrue(dialog.row_widgets['DEMO-002'][0].isHidden())
            dialog.clear_overrides(); dialog.default.setValue(35); dialog.reject()
            self.assertEqual(page.thresholds, {'DEMO-001': 45})
            self.assertNotEqual(page.default_threshold, 35)
            page.default_threshold_changed(30)
            restored = AlertsPage(settings=settings)
            self.assertEqual(restored.default_threshold, 30)
            dialog.deleteLater(); page.deleteLater(); restored.deleteLater()

    def test_search_keyboard_modal_and_model_updates(self):
        self.assertEqual(self.page.model.rowCount(), len(self.page.medications))
        self.page.search.setText('DEMO-001'); self.assertEqual(self.page.proxy.rowCount(), 1)
        self.page.table.setFocus(); self.page.table.setCurrentIndex(self.page.proxy.index(0, 0))
        QTest.keyClick(self.page.table, Qt.Key.Key_Return); self.app.processEvents()
        overlay = self.page.overlay; self.assertIsNotNone(overlay)
        panel = overlay.panels[0]; before = self.page.model.rows[0][2]['annual']
        panel.model.setCurrentIndex(2); self.app.processEvents()
        row = next(row for row in self.page.model.rows if row[0].code == 'DEMO-001')
        self.assertNotEqual(before, row[2]['annual']); self.assertEqual(row[1].name, panel.model.currentData())
        self.assertEqual(panel.total.text(), f"{row[2]['annual']:,}"); self.assertIsNotNone(panel.chart.toolbar)
        close = next(b for b in overlay.findChildren(QPushButton) if b.text() == 'Close')
        self.assertLess(close.mapTo(overlay, close.rect().center()).y(), overlay.scroll.mapTo(overlay, overlay.scroll.rect().center()).y())
        self.assertEqual(len(panel.month_labels), 12)
        self.assertEqual(len(overlay.panels), 1); self.assertTrue(panel.picker.isHidden())
        overlay.compare_button.click(); self.app.processEvents(); overlay = self.page.overlay
        self.assertTrue(overlay.comparison); self.assertEqual(overlay.panels[0].medication.code, 'DEMO-001')
        self.assertEqual(overlay.panels[0].model.currentData(), row[1].name)
        overlay.add_panel(self.page.medications[1]); self.assertEqual(len(overlay.panels), 2)
        QTest.keyClick(overlay, Qt.Key.Key_Escape); self.app.processEvents()
        self.assertIsNone(self.page.overlay)


    def test_threshold_override_persists_and_shows_normal(self):
        with tempfile.TemporaryDirectory() as directory:
            settings = QSettings(str(Path(directory) / 'alerts.ini'), QSettings.Format.IniFormat)
            page = AlertsPage(settings=settings, medications=sample_medications()); page.contract_path = 'test-contract'; page.consumption_path = 'test-consumption'; page.forecast_results = {'fixture': {}}; page.scope.setCurrentIndex(1); page.show(); self.app.processEvents()
            def edit_dialog():
                dialog = next(w for w in self.app.topLevelWidgets() if isinstance(w, ThresholdDialog) and w.isVisible())
                custom, spin = dialog.fields['DEMO-001']; custom.setChecked(True); spin.setValue(50); dialog.accept()
            QTimer.singleShot(0, edit_dialog); page.configure_thresholds()
            self.assertEqual(page.thresholds['DEMO-001'], 50)
            self.assertFalse(any(row[0].code == 'DEMO-001' for row in page.model.rows))
            page.scope.setCurrentIndex(0)
            row = next(row for row in page.model.rows if row[0].code == 'DEMO-001')
            self.assertEqual(row[2]['state'], 'Normal')
            self.assertEqual(row[2]['threshold'], 50)
            page.default_threshold_changed(10)
            row = next(row for row in page.model.rows if row[0].code == 'DEMO-001')
            self.assertEqual(row[2]['threshold'], 50); self.assertEqual(row[2]['state'], 'Normal')
            page.close(); page.deleteLater()
            restored = AlertsPage(settings=settings)
            self.assertEqual(restored.thresholds['DEMO-001'], 50)
            restored.close(); restored.deleteLater()

    def test_default_threshold_saves_from_dialog(self):
        with tempfile.TemporaryDirectory() as directory:
            settings = QSettings(str(Path(directory) / 'alerts.ini'), QSettings.Format.IniFormat)
            page = AlertsPage(settings=settings, medications=sample_medications())
            def edit_dialog():
                dialog = next(w for w in self.app.topLevelWidgets() if isinstance(w, ThresholdDialog) and w.isVisible())
                dialog.default.setValue(35); dialog.accept()
            QTimer.singleShot(0, edit_dialog); page.configure_thresholds()
            self.assertEqual(page.default_threshold, 35)
            restored = AlertsPage(settings=settings)
            self.assertEqual(restored.default_threshold, 35)
            page.deleteLater(); restored.deleteLater()

    def test_panel_layout_and_model_survive_reopening(self):
        page = self.page
        page.open_comparison(); overlay = page.overlay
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
        page.open_comparison(); overlay = page.overlay; self.app.processEvents()
        self.assertTrue(overlay.maximized); self.assertEqual([p.medication.code for p in overlay.panels], [code, second_code])
        self.assertEqual(overlay.panels[0].chart_height, height)
        self.assertEqual(overlay.panels[0].model.currentData(), selected_model)
        overlay.toggle_maximize(); self.assertFalse(overlay.maximized)
        overlay.reject(); self.app.processEvents()
        page.open_row(page.proxy.index(0, 0)); self.assertFalse(page.overlay.comparison); self.assertEqual(len(page.overlay.panels), 1)
        page.overlay.reject(); self.app.processEvents()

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
        self.page.scope.setCurrentIndex(1)
        self.page.default_threshold_changed(10000); self.assertEqual(self.page.proxy.rowCount(), 0)
        self.assertIn('No alerts', self.page.message.text())
        self.assertEqual(self.page.year.currentData(), 2026)

if __name__ == '__main__': unittest.main()
