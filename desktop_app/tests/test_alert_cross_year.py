import unittest
from desktop_app.alerts import ForecastModel, Medication, calculate_period


class CrossYearAlertsTest(unittest.TestCase):
    def test_matching_months_and_gaps_across_years(self):
        model = ForecastModel('m', 1, {2025: (None,) * 11 + (10,), 2026: (None, 20)}, ('a', 'b'), 3)
        medication = Medication('a', 'A', None, {2025: (None,) * 11 + (15,), 2026: (100, 10)}, (model,))
        result = calculate_period(medication, model)
        self.assertEqual(result['months'], [(2025, 11), (2026, 0), (2026, 1)])
        self.assertEqual(result['matched'], [0, 2])
        self.assertEqual(result['difference'], -5)
        self.assertAlmostEqual(result['percentage'], -100 / 6)
        self.assertIsNone(result['annual'])
        self.assertIsNone(result['monthly'][1])

    def test_no_matching_data_is_unavailable(self):
        model = ForecastModel('m', 1, {2026: (5,)}, ('a', 'b'), 1)
        result = calculate_period(Medication('a', 'A', None, {}, (model,)), model)
        self.assertIsNone(result['difference'])
        self.assertIsNone(result['percentage'])

class RangeTest(unittest.TestCase):
    def test_default_and_reset_show_latest_four_years_in_both_panels(self):
        from PySide6.QtWidgets import QApplication
        from desktop_app.ui.alerts import AlertsPage, AlertPanel
        from desktop_app.ui.contract_renewal import AlertPanel as RenewalAlertPanel
        app = QApplication.instance() or QApplication([])
        model = ForecastModel('m', 1, {2027: (10,) * 11}, ('a', 'b'), 11)
        med = Medication('a', 'A', None, {}, (model,), {2020: (2,) * 12})
        page = AlertsPage(medications=(med,))
        for panel_class in (AlertPanel, RenewalAlertPanel):
            with self.subTest(panel=panel_class.__module__):
                panel = panel_class(page, med, False, comparison=False)
                self.assertEqual(panel.range_from.currentText(), 'Dec 2023')
                self.assertEqual(panel.range_to.currentText(), 'Nov 2027')
                self.assertEqual(len(panel.chart.display_months), 48)
                panel.range_from.setCurrentIndex(0)
                panel.range_to.setCurrentIndex(1)
                panel.range_reset.click()
                self.assertEqual(panel.range_from.currentText(), 'Dec 2023')
                self.assertEqual(panel.range_to.currentText(), 'Nov 2027')
                panel.close()
        page.close(); app.processEvents()

    def test_range_is_local_and_resettable(self):
        from PySide6.QtWidgets import QApplication
        from desktop_app.ui.alerts import AlertsPage, AlertPanel
        app = QApplication.instance() or QApplication([])
        model = ForecastModel('m', 1, {2025: (None,) * 11 + (10,), 2026: (12, 15)}, ('a', 'b'), 3)
        med = Medication('a', 'A', None, {2025: (None,) * 11 + (15,), 2026: (12,)}, (model,), {2025: (2,)})
        page = AlertsPage(medications=(med,))
        panel = AlertPanel(page, med, False, comparison=False)
        before = page.result_for(med, model)['difference']
        panel.range_from.setCurrentIndex(panel.range_from.findData(2026 * 12))
        self.assertIn('Jan 2026', panel.range_message.text())
        self.assertEqual(before, page.result_for(med, model)['difference'])
        panel.range_to.setCurrentIndex(0)
        self.assertIn('From must', panel.range_message.text())
        panel.range_reset.click()
        self.assertEqual(panel.range_from.currentIndex(), 0)
        self.assertEqual(panel.range_to.currentIndex(), panel.range_to.count() - 1)
        panel.close(); page.close(); app.processEvents()
