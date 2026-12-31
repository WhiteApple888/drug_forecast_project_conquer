import unittest
from datetime import date
from desktop_app.alerts import ForecastModel
from desktop_app.renewal_consumption import project_stockout, stock_projection_values


class StockProjectionTests(unittest.TestCase):
    def model(self, values):
        return ForecastModel('test', 1, {2024: values}, horizon=len(values))

    def test_default_start_date_preserves_saved_value(self):
        self.assertEqual(stock_projection_values({}, None, '', '')['start_date'], date.today().isoformat())
        self.assertEqual(stock_projection_values({'start_date': ''}, None, '', '')['start_date'], date.today().isoformat())
        self.assertEqual(stock_projection_values({'start_date': '2024-01-08'}, None, '', '')['start_date'], '2024-01-08')
        _, message = project_stockout(self.model([31]), date.today().isoformat(), '1')
        if date.today().year != 2024 or date.today().month != 1:
            self.assertIn('Start Date must be between', message)

    def test_partial_month_and_leap_february(self):
        model = self.model([31, 29, 31])
        self.assertEqual(project_stockout(model, '2024-01-20', '15')[0], date(2024, 2, 3))
        self.assertEqual(project_stockout(model, '20-01-2024', '15')[0], date(2024, 2, 3))
        self.assertEqual(project_stockout(model, '2024-02-01', '29')[0], date(2024, 2, 29))

    def test_exact_end_of_day_and_insufficient_stock(self):
        model = self.model([31])
        for amount, expected in [('1', 1), ('1.01', 2), ('0', 1), ('-2', 1)]:
            self.assertEqual(project_stockout(model, '2024-01-01', amount)[0], date(2024, 1, expected))

    def test_missing_at_period_boundaries(self):
        model = ForecastModel('test', 1, {2024: [None, 29, None]}, horizon=3,
                              forecast_bounds=(2024 * 12, 2024 * 12 + 2))
        self.assertIn('Jan 2024', project_stockout(model, '2024-01-01', '1')[1])
        self.assertIn('Mar 2024', project_stockout(model, '2024-02-01', '30')[1])

    def test_missing_invalid_and_beyond(self):
        model = self.model([31, None, 31])
        self.assertIn('Feb 2024', project_stockout(model, '2024-01-01', '100')[1])
        self.assertEqual(project_stockout(model, '2024-01-01', '1')[0], date(2024, 1, 1))
        self.assertIn('Feb 2024', project_stockout(self.model([31, -1]), '2024-01-01', '100')[1])
        self.assertEqual(project_stockout(self.model([31]), '2024-01-01', '32')[1], 'No stockout within forecast period.')
        self.assertIn('between', project_stockout(self.model([31]), '2024-02-01', '2')[1])
