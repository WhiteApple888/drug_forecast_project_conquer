import tempfile
import unittest
from pathlib import Path
from PySide6.QtCore import QDate, QSettings, Qt
from PySide6.QtWidgets import QApplication, QPushButton, QScrollArea, QWidget
from desktop_app.model_settings import ModelSettings
from desktop_app.ui.model_settings import ModelSettingsDialog
from forecast_core.training.config import defaults


class ModelSettingsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.app = QApplication.instance() or QApplication([])

    def test_save_close_restart_restore_and_invalid(self):
        with tempfile.TemporaryDirectory() as directory:
            path = str(Path(directory) / 'settings.ini')
            store = ModelSettings(QSettings(path, QSettings.Format.IniFormat))
            parent = QWidget(); parent.resize(900, 650); parent.show()
            d = ModelSettingsDialog(parent, 'tsb', 'TSB', store)
            d.show(); self.app.processEvents()
            d.fields['training_months'].setText('25'); d.reject()
            reopened = ModelSettings(QSettings(path, QSettings.Format.IniFormat))
            self.assertEqual(reopened.load('tsb')['training_months'], 25)
            self.assertEqual(reopened.load('random_forest'), defaults('random_forest'))
            d = ModelSettingsDialog(parent, 'tsb', 'TSB', reopened); d.show(); self.app.processEvents()
            self.assertEqual(d.fields['training_months'].text(), '25')
            d.fields['alphas'].setText('[2]'); d.findChild(QPushButton, 'modelSettingsClose').click(); self.app.processEvents()
            self.assertTrue(d.isVisible()); self.assertIn('Not saved', d.status.text())
            self.assertEqual(reopened.load('tsb')['alphas'], defaults('tsb')['alphas'])
            d.restore_defaults(); self.assertEqual(reopened.load('tsb'), defaults('tsb'))
            self.assertIn('saved', d.status.text()); d.reject(); parent.close()

    def test_custom_start_entry_calendar_and_restore(self):
        with tempfile.TemporaryDirectory() as directory:
            path = str(Path(directory) / 'settings.ini')
            store = ModelSettings(QSettings(path, QSettings.Format.IniFormat))
            parent = QWidget(); parent.resize(900, 650); parent.show()
            dialog = ModelSettingsDialog(parent, 'tsb', 'TSB', store); dialog.show()
            self.assertFalse(dialog.start_date.isEnabled()); self.assertFalse(dialog.calendar_button.isEnabled())
            dialog.custom_start.setChecked(True)
            self.assertTrue(dialog.start_date.isEnabled()); self.assertTrue(dialog.calendar_button.isEnabled())
            dialog.start_date.setText('2020-02-30'); self.assertFalse(dialog._save())
            self.assertIn('valid date', dialog.status.text())
            dialog.start_date.setText('2020-02-21'); self.assertTrue(dialog._save())
            self.assertEqual(ModelSettings(QSettings(path, QSettings.Format.IniFormat)).load('tsb')['custom_start_date'], '2020-02-21')
            dialog.calendar_button.menu().aboutToShow.emit()
            self.assertEqual(dialog.calendar.selectedDate(), QDate(2020, 2, 21))
            self.assertEqual(dialog.calendar.verticalHeaderFormat(), dialog.calendar.VerticalHeaderFormat.NoVerticalHeader)
            self.assertGreaterEqual(dialog.calendar.minimumWidth(), 320)
            dialog.calendar.activated.emit(QDate(2019, 4, 15))
            self.assertEqual(dialog.start_date.text(), '2019-04-15')
            dialog.restore_defaults(); self.assertFalse(dialog.custom_start.isChecked())
            self.assertFalse(dialog.start_date.isEnabled()); self.assertEqual(store.load('tsb'), defaults('tsb'))
            dialog.reject(); parent.close()

    def test_compact_responsive_overlay_and_close_button_persists(self):
        with tempfile.TemporaryDirectory() as directory:
            store = ModelSettings(QSettings(str(Path(directory) / 'settings.ini'), QSettings.Format.IniFormat))
            parent = QWidget(); parent.resize(1100, 760); parent.show()
            for tuning in (False, True):
                dialog = ModelSettingsDialog(parent, 'tsb', 'TSB', store, tuning=tuning)
                dialog.show(); self.app.processEvents()
                self.assertTrue(dialog.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground))
                self.assertLessEqual(dialog.panel.width(), 620 if tuning else 500)
                self.assertLessEqual(dialog.panel.height(), 840 if tuning else 390)
                self.assertFalse(any(button.text() == 'Save and close' for button in dialog.findChildren(QPushButton)))
                if tuning:
                    dialog.fields['training_months'].setText('25')
                else:
                    dialog.custom.setChecked(True)
                    for key in ('start', 'end'):
                        dialog.month_fields[key][1].setValue(2020)
                parent.resize(360, 300); self.app.processEvents()
                self.assertLessEqual(dialog.panel.width(), parent.width() - 32)
                self.assertLessEqual(dialog.panel.height(), parent.height() - 32)
                self.assertGreater(dialog.findChild(QScrollArea, 'modelSettingsScroll').verticalScrollBar().maximum(), 0)
                self.assertTrue(dialog.findChild(QPushButton, 'primaryButton').isVisible())
                dialog.findChild(QPushButton, 'modelSettingsClose').click(); self.app.processEvents()
                self.assertFalse(dialog.isVisible())
                if tuning: self.assertEqual(store.load('tsb')['training_months'], 25)
                else: self.assertEqual(store.load_fitting('tsb')['mode'], 'custom')
                parent.resize(1100, 760)
            parent.close()

    def test_tuning_forms_fit_when_window_has_room(self):
        with tempfile.TemporaryDirectory() as directory:
            store = ModelSettings(QSettings(str(Path(directory) / 'settings.ini'), QSettings.Format.IniFormat))
            parent = QWidget(); parent.resize(1100, 920); parent.show()
            for model in ('weighted_arima_es', 'lightgbm', 'random_forest', 'xgboost'):
                dialog = ModelSettingsDialog(parent, model, model, store, tuning=True)
                dialog.show(); self.app.processEvents()
                self.assertEqual(dialog.findChild(QScrollArea, 'modelSettingsScroll').verticalScrollBar().maximum(), 0, model)
                dialog.reject()
            parent.close()

if __name__ == '__main__': unittest.main()
