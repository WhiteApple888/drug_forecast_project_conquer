import unittest
from datetime import date
from decimal import Decimal
from desktop_app.alerts import ForecastModel
from desktop_app.projection_dates import automatic_projection, display_projection_date, effective_projection, parse_projection_date
from desktop_app.request_calculations import calculate


class ProjectionDateTests(unittest.TestCase):
    def test_date_display_and_legacy_formats(self):
        for value in ('2024-02-29', '29/02/2024', '29-02-2024'):
            self.assertEqual(parse_projection_date(value), date(2024, 2, 29))
            self.assertEqual(display_projection_date(value), '29-02-2024')
        self.assertIsNone(parse_projection_date('31-02-2024'))
        self.assertEqual(display_projection_date('Jan 2028'), 'Jan 2028')

    def test_automatic_and_overrides(self):
        self.assertEqual(automatic_projection('Award 30/11/2023', 'exT')[0], date(2024, 2, 29))
        self.assertEqual(automatic_projection('Award 25/12/2023', 'active')[0], date(2024, 1, 9))
        for award, legal in [('', 'EX'), ('Award 31/02/2024', 'EX'), ('Award 1/02/2024', 'EX'), ('01/01/2024', '')]:
            self.assertIsNone(automatic_projection(award, legal)[0])
            self.assertTrue(automatic_projection(award, legal)[1])
        self.assertEqual(effective_projection('01/01/2024', 'EX', '2024-06-30')[0], date(2024, 6, 30))
        self.assertEqual(effective_projection('01/02/2024', 'EX', '')[0], date(2024, 5, 31))
        self.assertIsNone(effective_projection('01/01/2024', 'EX', 'Jan 2028')[0])

    def test_inclusive_proration_and_pack_rounding(self):
        model = ForecastModel('m', 1, {2023: (0,)*11 + (31,), 2024: (31, 29, 31)})
        def calc(start, end, pack='1', overrides=None):
            return calculate(model, start, end, pack, '1', [{'mrp': 'ND'}], overrides or {})[0]
        self.assertEqual(calc('2023-12-31', '2024-02-01')['additional_qty'], Decimal(33))
        self.assertEqual(calc('2024-02-29', '2024-02-29')['additional_qty'], Decimal(1))
        self.assertEqual(calc('2024-02-28', '2024-03-01', '5')['additional_qty'], Decimal(5))
        self.assertIsNone(calc('2024-03-02', '2024-03-01')['lots'])
        self.assertIsNone(calc('2024-03-01', '2024-04-01')['additional_qty'])
        self.assertEqual(calc('2024-02-28', '2024-03-01', overrides={'additional_qty': '12'})['additional_qty'], Decimal(12))
