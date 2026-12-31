import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import tempfile
import unittest
from pathlib import Path
from unittest.mock import PropertyMock, patch

from PySide6.QtCore import QSettings, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QBoxLayout, QDoubleSpinBox, QPushButton
from desktop_app.alert_inputs import load_consumption
from desktop_app.alerts import Medication, sample_medications
from desktop_app.ui.alerts import AlertsPage, ThresholdDialog


class WorkflowTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.app = QApplication.instance() or QApplication([])

    def test_loading_consumption_queues_latest_forecasts(self):
        from desktop_app.fitting import LocalForecastController
        from desktop_app.ui.main_window import MainWindow
        window = MainWindow(); calls = []
        self.assertEqual(window.nav_names[6], 'Contract Renewal / Extension')
        window.navigate(7)
        with patch.object(window, '_start_local', side_effect=lambda operation, inputs: calls.append(operation) or True):
            with patch.object(LocalForecastController, 'busy', new_callable=PropertyMock, return_value=True):
                window.alerts.file_loaded(None, 'consumption', 'actual.csv', {}, '')
                self.assertTrue(window._renewal_forecast_pending)
                self.assertEqual(calls, [])
            window._local_stopped()
            self.assertEqual(calls, ['load_forecasts'])
            self.assertTrue(window._renewal_forecast_loading)
            self.assertIs(window.pages.currentWidget(), window.alerts)
            window._local_stopped()
            window.alerts.file_loaded(None, 'consumption', 'bad.csv', None, 'Invalid file')
            self.assertEqual(calls, ['load_forecasts'])
        window.close(); self.app.processEvents()

    def test_file_cards_reflow_for_narrow_windows(self):
        page = AlertsPage(); page.resize(900, 700); page.show(); self.app.processEvents()
        self.assertEqual(page.file_cards_layout.direction(), QBoxLayout.Direction.LeftToRight)
        self.assertIs(page.file_cards_layout.itemAt(0).widget(), page.file_cards['consumption'])
        page.resize(550, 700); self.app.processEvents()
        self.assertEqual(page.file_cards_layout.direction(), QBoxLayout.Direction.TopToBottom)
        page.close(); page.deleteLater()

    def test_selection_results_and_failed_replacement(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder); actual = root / 'actual.csv'
            actual.write_text('GPO_Key,Date,Consumption,Final_Code\nA,01/01/2026,12,00123\n')
            page = AlertsPage(settings=QSettings(str(root / 'settings.ini'), QSettings.Format.IniFormat)); page.show(); self.app.processEvents()
            self.assertTrue(page.table_frame.isHidden())
            result = {'dates': ['2026-01-01'], 'values': [10], 'split': {'validation_start': '2025-01-01', 'validation_end': '2025-12-01'}, 'metrics': {'validation': {'tsb': {'rmse': 1}}}}
            page.set_forecasts({'tsb': {'A': result}})
            page.file_loaded(None, 'consumption', str(actual), load_consumption(actual), '')
            self.assertFalse(page.table_frame.isHidden()); self.assertTrue(page.files.isHidden()); self.assertEqual(page.model.rowCount(), 1)
            self.assertEqual(page.model.columnCount(), 7)
            self.assertEqual(page.table.horizontalHeader().logicalIndex(0), 6)
            self.assertEqual(page.model.headerData(6, Qt.Orientation.Horizontal), 'Final_Code')
            self.assertEqual(page.model.index(0, 6).data(), '00123')
            page.search.setText('00123'); self.assertEqual(page.proxy.rowCount(), 1); page.search.clear()
            self.assertEqual(page.model.index(0, 4).data(), '↗ +20.00%')
            self.assertEqual(page.model.index(0, 4).data(Qt.ItemDataRole.ToolTipRole), '+2.00 units · Compared: Jan 2026')
            self.assertIsNone(page.findChild(QDoubleSpinBox, 'alertsThreshold'))
            self.assertGreaterEqual(page.table.columnWidth(0), 160)
            self.assertIn('matching months', page.model.headerData(4, Qt.Orientation.Horizontal, Qt.ItemDataRole.ToolTipRole))
            page.reselect.click(); self.app.processEvents(); overlay = page.files_overlay
            self.assertIsNotNone(overlay); self.assertEqual(overlay.labels['consumption'].text(), actual.name); self.assertEqual(set(overlay.labels), {'consumption'})
            page.file_loaded(None, 'consumption', 'invalid.csv', None, 'Invalid data')
            self.assertEqual(overlay.labels['consumption'].text(), actual.name); self.assertIn('Previous file retained', overlay.status.text())
            replacement = root / 'replacement.csv'; replacement.write_text('GPO_Key,Date,Consumption\nA,01/01/2026,13\n')
            page.file_loaded(None, 'consumption', str(replacement), load_consumption(replacement), '')
            self.assertEqual(overlay.labels['consumption'].text(), replacement.name); self.assertEqual(page.model.rows[0][2]['consumed'], 13)
            overlay.reject(); self.app.processEvents(); self.assertIsNone(page.files_overlay)
            row = page.model.rows[0]; self.assertEqual(row[2]['state'], 'High Demand')
            page.open_row(page.proxy.index(0, 0)); panel = page.overlay.panels[0]
            self.assertIn(row[2]['state'], panel.status.text()); self.assertIn('20%', panel.status.text())
            page.overlay.reject(); self.app.processEvents()
            page.file_loaded(None, 'consumption', 'invalid.csv', None, 'Invalid data')
            self.assertEqual(page.consumption_path, str(replacement)); self.assertEqual(page.model.rowCount(), 1)
            page.close(); page.deleteLater()

    def test_threshold_buttons_save_and_change_state(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder); path = root / 'settings.ini'
            actual = root / 'actual.csv'; actual.write_text('GPO_Key,Date,Consumption\nA,01/01/2026,12\n')
            page = AlertsPage(settings=QSettings(str(path), QSettings.Format.IniFormat)); page.consumption_path = str(actual)
            page.consumption = load_consumption(actual)
            page.set_forecasts({'tsb': {'A': {'dates':['2026-01-01'], 'values':[10], 'split':{'validation_start':'2025-01-01','validation_end':'2025-12-01'}, 'metrics':{'validation':{'tsb':{'rmse': 1}}}}}})
            page.show(); self.app.processEvents(); self.assertEqual(page.model.rows[0][2]['state'], 'High Demand')
            def edit():
                dialog = next(w for w in self.app.topLevelWidgets() if isinstance(w, ThresholdDialog) and w.isVisible())
                custom, spin = dialog.fields['A']; self.assertTrue(spin.isEnabled()); self.assertFalse(custom.isChecked())
                QTest.mouseClick(spin, Qt.MouseButton.LeftButton); spin.selectAll(); QTest.keyClicks(spin, '50'); spin.interpretText()
                self.assertTrue(custom.isChecked()); self.assertEqual(spin.value(), 50)
                save = next(b for b in dialog.findChildren(QPushButton) if b.text() == 'Save thresholds'); QTest.mouseClick(save, Qt.MouseButton.LeftButton)
            QTimer.singleShot(0, edit); QTest.mouseClick(page.configure, Qt.MouseButton.LeftButton)
            self.assertEqual(page.thresholds['A'], 50); self.assertEqual(page.model.rows[0][2]['state'], 'Normal')
            restored = AlertsPage(settings=QSettings(str(path), QSettings.Format.IniFormat)); self.assertEqual(restored.thresholds['A'], 50)
            page.close(); page.deleteLater(); restored.deleteLater()

    def test_threshold_controls_stay_visible_for_long_names(self):
        key = '3.0-ACTIVATED CHARCOAL 50G IN SORBITOL 96G SUSP 240ML'
        page = AlertsPage(medications=(Medication(key, key, None, {}, ()),))
        dialog = ThresholdDialog(page); dialog.resize(680, 520); dialog.show(); self.app.processEvents()
        custom, spin = dialog.fields[key]
        from PySide6.QtWidgets import QScrollArea
        scroll = dialog.findChild(QScrollArea); area = scroll.viewport().rect()
        self.assertTrue(area.contains(custom.mapTo(scroll.viewport(), custom.rect().center())))
        self.assertTrue(area.contains(spin.mapTo(scroll.viewport(), spin.rect().center())))
        self.assertEqual(scroll.horizontalScrollBar().maximum(), 0)
        dialog.resize(480, 520); self.app.processEvents(); area = scroll.viewport().rect()
        self.assertTrue(area.contains(custom.mapTo(scroll.viewport(), custom.rect().center())))
        self.assertTrue(area.contains(spin.mapTo(scroll.viewport(), spin.rect().center())))
        self.assertTrue(spin.isEnabled()); spin.setValue(35); self.assertTrue(custom.isChecked())
        custom.setChecked(False); self.assertEqual(spin.value(), dialog.default.value())
        dialog.default.setValue(25); self.assertFalse(custom.isChecked()); self.assertEqual(spin.value(), 25)
        dialog.close(); page.deleteLater()

    def test_negative_consumption_is_consistent_in_grid_and_chart(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder); actual = root / 'actual.csv'; actual.write_text('GPO_Key,Date,Consumption\nA,01/01/2026,-9\n')
            page = AlertsPage(settings=QSettings(str(root / 'settings.ini'), QSettings.Format.IniFormat))
            page.consumption_path = str(actual); page.consumption = load_consumption(actual)
            page.set_forecasts({'tsb': {'A': {'dates':['2026-01-01'], 'values':[10], 'split':{'validation_start':'2025-01-01','validation_end':'2025-12-01'}, 'metrics':{'validation':{'tsb':{'rmse': 1}}}}}})
            page.show(); self.app.processEvents(); row = page.model.rows[0]
            self.assertEqual((row[2]['consumed'], row[2]['state'], row[2]['percentage']), (-9, 'Low Demand', -190))
            self.assertIn('included as recorded', page.message.text())
            page.open_row(page.proxy.index(0, 0)); panel = page.overlay.panels[0]
            self.assertIn('Low Demand', panel.status.text()); self.assertIn('−190', panel.month_labels[0].text().replace('-', '−'))
            self.assertTrue(any(y == -9 and kind == 'Actual consumption' for _, y, kind, _, _ in panel.chart.points))
            self.assertLess(panel.chart.ax.get_ylim()[0], -9)
            page.overlay.reject(); page.close(); self.app.processEvents()

    def test_comparison_persists_and_row_opens_only_selected_chart(self):
        with tempfile.TemporaryDirectory() as folder:
            path = str(Path(folder) / 'settings.ini'); medications = sample_medications()
            def make_page():
                page = AlertsPage(medications=medications, settings=QSettings(path, QSettings.Format.IniFormat))
                page.consumption_path = 'actual'; page.forecast_results = {'demo': {}}
                page.resize(1100, 800); page.show(); page.refresh(); self.app.processEvents(); return page
            page = make_page(); page.open_comparison(); overlay = page.overlay
            overlay.add_panel(medications[1]); overlay.panels[0].model.setCurrentIndex(1)
            model = overlay.panels[0].model.currentData(); overlay.reject(); self.app.processEvents()
            page.close(); page.deleteLater(); self.app.processEvents()
            restored = make_page(); restored.open_comparison(); overlay = restored.overlay
            self.assertEqual([p.medication.code for p in overlay.panels], [medications[0].code, medications[1].code])
            self.assertEqual(overlay.panels[0].model.currentData(), model)
            overlay.reject(); self.app.processEvents()
            restored.open_row(restored.proxy.index(0, 0)); single = restored.overlay
            self.assertFalse(single.comparison); self.assertEqual(len(single.panels), 1); self.assertTrue(single.panels[0].picker.isHidden())
            code = single.panels[0].medication.code
            single.panels[0].model.setCurrentIndex(0); chosen_model = single.panels[0].model.currentData()
            single.compare_button.click(); self.app.processEvents()
            self.assertTrue(restored.overlay.comparison); self.assertTrue(any(p.medication.code == code for p in restored.overlay.panels))
            self.assertEqual(next(p for p in restored.overlay.panels if p.medication.code == code).model.currentData(), chosen_model)
            restored.overlay.reject(); restored.close(); self.app.processEvents()

    def test_single_chart_with_large_catalog_does_not_open_picker(self):
        medications = tuple(Medication(f'{i}-' + 'VERY LONG MEDICATION NAME ' * 4,
                            f'{i}-' + 'VERY LONG MEDICATION NAME ' * 4, None, {2026: (1,)}, ()) for i in range(200))
        page = AlertsPage(medications=medications); page.resize(1100, 800); page.consumption_path = 'actual'
        page.show(); page.refresh(); self.app.processEvents()
        index = page.proxy.index(20, 0); page.table.scrollTo(index); self.app.processEvents()
        QTest.mouseClick(page.table.viewport(), Qt.MouseButton.LeftButton, pos=page.table.visualRect(index).center()); self.app.processEvents()
        self.assertIsNotNone(page.overlay); self.assertEqual(len(page.overlay.panels), 1)
        self.assertTrue(page.overlay.panels[0].picker.isHidden()); self.assertFalse(page.overlay.panels[0].picker.view().isVisible())
        self.assertEqual(page.overlay.panels[0].medication.code, page.model.rows[page.proxy.mapToSource(index).row()][0].code)
        page.overlay.compare_button.click(); self.app.processEvents()
        picker = page.overlay.panels[0].picker; self.assertEqual(picker.maxVisibleItems(), 10)
        picker.showPopup(); self.app.processEvents()
        self.assertLess(picker.view().window().height(), page.height() // 2)
        picker.hidePopup()
        page.overlay.reject(); page.close(); self.app.processEvents()
