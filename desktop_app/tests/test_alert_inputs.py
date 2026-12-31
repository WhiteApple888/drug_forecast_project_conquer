import tempfile
import unittest
from pathlib import Path

from desktop_app.alert_inputs import build_medications, load_consumption
from desktop_app.alerts import calculate


class AlertInputsTest(unittest.TestCase):
    def load(self, content):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'consumption.csv'
            path.write_text(content, encoding='utf-8')
            return load_consumption(path)

    def test_missing_or_invalid_fields_and_duplicate_months_are_rejected(self):
        for csv in ('GPO_Key,Date\nA,01/01/2026\n',
                    'GPO_Key,Date,Consumption\nA,01/01/2026,invalid\n',
                    'GPO_Key,Date,Consumption\nA,01/01/2026,1\nA,15/01/2026,2\n'):
            with self.subTest(csv=csv), self.assertRaises(ValueError):
                self.load(csv)

    def test_final_codes_preserve_text_and_are_attached_to_medications(self):
        actual = self.load('GPO_Key,Date,Consumption,Final_Code\nA,01/01/2026,1,00012\nA,01/02/2026,2,00012\nA,01/03/2026,3,00013\n')
        medications = build_medications(actual, {'tsb': {'B': {'dates': ['2026-01-01'], 'values': [1]}}})
        self.assertEqual(medications[0].final_code, '00012; 00013')
        self.assertEqual(medications[1].final_code, '')

    def test_negative_consumption_is_included_in_comparisons(self):
        data = self.load('GPO_Key,Date,Consumption\nA,01/01/2026,-9\n')
        self.assertEqual(data.negative_count, 1)
        self.assertEqual(next(iter(data['A'].values())), -9)
        payload = {'dates': ['2026-01-01'], 'values': [10]}
        medication = build_medications(data, {'tsb': {'A': payload}})[0]
        result = calculate(medication, medication.models[0], 2026)
        self.assertEqual((result['consumed'], result['matched'], result['difference'], result['percentage']), (-9, [0], -19, -190))
        self.assertEqual(result['monthly'][0], -190)

    def test_matching_uses_key_and_month_and_preserves_gaps(self):
        actual = self.load('GPO_Key,Date,Consumption\nA,01/01/2026,12\nA,01/03/2026,8\nB,01/01/2026,4\n')
        payload = {'dates': ['2026-01-01', '2026-02-01'], 'values': [10, 10],
                   'metrics': {'validation': {'tsb': {'rmse': 2}}}}
        medications = build_medications(actual, {'tsb': {'A': payload, 'C': payload}})
        a, b, c = medications
        result = calculate(a, a.models[0], 2026)
        self.assertEqual(result['matched'], [0])
        self.assertEqual(result['difference'], 2)
        self.assertIsNone(result['actual'][1])
        self.assertEqual(b.models, ())
        self.assertEqual(c.actuals, {})

    def test_duplicate_forecast_months_are_rejected(self):
        payload = {'dates': ['2026-01-01', '2026-01-15'], 'values': [1, 2]}
        with self.assertRaisesRegex(ValueError, 'Duplicate forecast month'):
            build_medications({}, {'tsb': {'A': payload}})

    def test_negative_forecast_month_does_not_hide_other_months(self):
        payload = {'dates': ['2026-01-01', '2026-02-01'], 'values': [-2, 8]}
        actual = self.load('GPO_Key,Date,Consumption\nA,01/01/2026,4\nA,01/02/2026,10\n')
        medication = build_medications(actual, {'tsb': {'A': payload}})[0]
        result = calculate(medication, medication.models[0], 2026)
        self.assertEqual(result['matched'], [1])
        self.assertEqual(result['difference'], 2)
