import unittest
from decimal import Decimal
from desktop_app.alerts import ForecastModel, Medication
from desktop_app.request_calculations import calculate, choose_model


def model(name, score, values):
    return ForecastModel(name, score, {2028: tuple(values)})


class RequestCalculationTests(unittest.TestCase):
    def setUp(self):
        self.a = model('a', 4, [5, 6, 8])
        self.b = model('b', 2, [11, 14, 15])
        self.medication = Medication('A', 'A', None, {}, (self.a, self.b, model('bad', float('nan'), [1])))
        self.args = ('Jan 2028', 'Mar 2028', '10', '1.25', [{'mrp': 'PD', 'lot': '15'}], {})

    def test_model_selection_and_selected_model(self):
        self.assertIs(choose_model(self.medication), self.b)
        self.assertIs(choose_model(self.medication, 'a'), self.a)
        self.assertIsNone(choose_model(self.medication, 'bad'))
        self.assertIsNone(choose_model(self.medication, 'missing'))
        self.assertEqual(calculate(self.a, *self.args)[0]['additional_qty'], Decimal('20'))
        self.assertEqual(calculate(self.b, *self.args)[0]['additional_qty'], Decimal('40'))

    def test_coverage_and_round_up(self):
        values, reasons = calculate(self.a, *self.args)
        self.assertEqual(values['additional_qty'], Decimal('20'))
        self.assertEqual(values['lots'], Decimal('2'))
        self.assertEqual(values['packs'], Decimal('2'))
        self.assertEqual(values['sa_value'], Decimal('2.50'))
        values, reasons = calculate(self.a, 'Feb 2028', 'Apr 2028', '10', '1', [{'mrp': 'PD', 'lot': '15'}], {})
        self.assertIsNone(values['additional_qty']); self.assertIn('missing', reasons['additional_qty'])
        values, _ = calculate(model('x', 1, [10, 10, 10]), *self.args)
        self.assertEqual(values['additional_qty'], Decimal('30'))

    def test_nd_and_missing_inputs(self):
        result, _ = calculate(self.a, 'Jan 2028', 'Mar 2028', '10', '1', [{'mrp': 'ND', 'lot': ''}], {})
        self.assertEqual(result['lots'], Decimal(6))
        for pack in ('', '0', '-1', 'NaN'):
            result, _ = calculate(self.a, 'Jan 2028', 'Mar 2028', pack, '1', [{'mrp': 'PD', 'lot': '2'}], {})
            self.assertIsNone(result['additional_qty']); self.assertIsNone(result['packs'])
        for plants in ([], [{'mrp':'PD', 'lot':'0'}], [{'mrp':'ND'}, {'mrp':'ND'}]):
            result, _ = calculate(self.a, 'Jan 2028', 'Mar 2028', '10', '', plants, {})
            self.assertIsNone(result['lots']); self.assertIsNone(result['sa_value'])

    def test_overrides_feed_dependent_values(self):
        result, _ = calculate(self.a, 'Jan 2028', 'Mar 2028', '10', '0.10', [{'mrp':'PD', 'lot':'12'}], {'additional_qty':'25', 'packs':'3'})
        self.assertEqual(result['lots'], Decimal(3))
        self.assertEqual(result['sa_value'], Decimal('0.30'))
        result, _ = calculate(self.a, 'Jan 2028', 'Mar 2028', '10', '1', [{'mrp':'PD', 'lot':'12'}], {'additional_qty':'bad'})
        self.assertIsNone(result['packs']); self.assertIsNone(result['lots'])

if __name__ == '__main__': unittest.main()
