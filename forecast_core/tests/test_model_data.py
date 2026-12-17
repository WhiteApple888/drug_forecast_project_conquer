import tempfile
import unittest
from pathlib import Path

import pandas as pd

from forecast_core.preparation.model_data import inspect_workbook, prepare_model_data, _classify
from forecast_core.models.weighted_arima_es import load_series


class ModelDataTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.source = self.root / 'preparation.xlsx'
        self.gpo = pd.DataFrame([{'S/N': 1, 'Description': 'Drug', 'Final_Code': '123', 'Validation_Status': 'VALIDATED', 'Approx. \nContract Period': 'Apr 2024 - Mar 2025'},
                                 {'S/N': 2, 'Description': 'Unresolved', 'Final_Code': '', 'Validation_Status': 'UPDATE_MASTER_NEEDED', 'Approx. \nContract Period': 'Apr 2024 - Mar 2025'}])
        self.master = pd.DataFrame([{'ITEM_CODE': '123'}])
        self.audit = pd.DataFrame([{'source_row': 2, 'item_codes': '123', 'matched_codes': '123', 'missing_codes': '', 'invalid_source_codes': '', 'coverage_start': '2019-04-01', 'coverage_end': '2024-04-30'}, {'source_row': 3, 'item_codes': '', 'matched_codes': '', 'missing_codes': '', 'invalid_source_codes': '', 'coverage_start': '2019-04-01', 'coverage_end': '2024-04-30'}])

    def workbook(self, provenance=True, monthly_start='2019-04-01'):
        with pd.ExcelWriter(self.source) as writer:
            self.gpo.to_excel(writer, sheet_name='gpo_validated', index=False)
            self.master.to_excel(writer, sheet_name='drug_master', index=False)
            if provenance: self.audit.to_excel(writer, sheet_name='consumption_provenance', index=False)
            for freq, dates in [('daily', pd.date_range('2020-04-01', '2024-03-31', freq='D')), ('weekly', pd.date_range('2020-04-06', '2024-03-25', freq='W-MON')), ('monthly', pd.date_range(monthly_start, '2024-04-01', freq='MS'))]:
                values = pd.DataFrame([[1] * len(dates), [None] * len(dates)], columns=dates)
                pd.concat([self.gpo, values], axis=1).to_excel(writer, sheet_name=f'{freq}_consumption', index=False)

    def test_acknowledgement_window_and_forecast_contract(self):
        self.workbook()
        self.assertEqual(inspect_workbook(self.source)['unresolved'], 1)
        with self.assertRaisesRegex(ValueError, 'Acknowledge'):
            prepare_model_data(self.source, self.root / 'out')
        result = prepare_model_data(self.source, self.root / 'out', acknowledge_unresolved=True)
        self.assertEqual((result['included_rows'], result['excluded_rows']), (1, 1))
        series, source = load_series(result['paths']['monthly'], '1-Drug')
        self.assertNotIn('history_scope', source)
        for freq in ('daily', 'weekly', 'monthly'):
            self.assertNotIn('history_scope', pd.read_csv(result['paths'][freq]).columns)
        legacy = pd.read_csv(result['paths']['monthly'])
        legacy['history_scope'] = 'all_dates'
        legacy['contract_start'] = '01/04/2024'
        legacy_path = self.root / 'legacy.csv'
        legacy.to_csv(legacy_path, index=False)
        legacy_series, legacy_source = load_series(legacy_path, '1-Drug')
        self.assertEqual(len(legacy_series), 61)
        self.assertEqual(legacy_source['history_scope'], 'all_dates')
        self.assertEqual(len(series), 61)
        self.assertEqual(str(series.index[0].date()), '2019-04-01')
        self.assertEqual(str(series.index[-1].date()), '2024-04-01')
        self.assertEqual(pd.read_csv(result['paths']['monthly']).iloc[0]['SBA_Category'], 'Smooth')
        options = pd.read_csv(result['paths']['contract_options'])
        self.assertEqual(options.iloc[0]['source_column'], 'Approx. \nContract Period')
        self.assertEqual(options.iloc[0]['source_row'], 2)
        self.assertEqual(options.iloc[0]['status'], 'valid')
        self.assertEqual(result['contract_option_counts'], {'multiple': 0, 'missing': 0, 'invalid': 0, 'duplicate': 0})

    def test_unresolved_validation_explains_which_sources_to_check(self):
        self.gpo.loc[1, 'Validation_Action'] = 'SDD Code ABC not found in drug_master'
        self.workbook()
        result = prepare_model_data(self.source, self.root / 'unresolved_master', acknowledge_unresolved=True)
        issue = next(item['issue'] for item in result['issues'] if item['source_row'] == 3)
        self.assertIn('SDD Code ABC not found', issue)
        self.assertIn('GPO source file', issue)
        self.assertIn('drug master', issue)
        self.assertIn('rerun Validate source data', issue)

        self.gpo.loc[1, 'Validation_Status'] = 'UPDATE_GPO_FORM_NEEDED'
        self.gpo.loc[1, 'Validation_Action'] = ''
        self.workbook()
        result = prepare_model_data(self.source, self.root / 'unresolved_gpo', acknowledge_unresolved=True)
        issue = next(item['issue'] for item in result['issues'] if item['source_row'] == 3)
        self.assertIn('provide the missing GPO or SDD code', issue)

    def test_no_contract_column_is_a_missing_option_warning(self):
        self.gpo = self.gpo.drop(columns=['Approx. \nContract Period'])
        self.workbook()
        result = prepare_model_data(self.source, self.root / 'no_column', acknowledge_unresolved=True)
        self.assertEqual(result['contract_option_counts']['missing'], 1)
        self.assertIn('Missing contract period', str(result['issues']))
        self.assertEqual(len(load_series(result['paths']['monthly'], '1-Drug')[0]), 61)

    def test_missing_provenance_and_ambiguous_match_are_reported(self):
        self.workbook(provenance=False)
        result = prepare_model_data(self.source, self.root / 'old', acknowledge_unresolved=True)
        self.assertEqual(result['included_rows'], 0)
        self.assertIn('provenance unavailable', str(result['issues']))
        self.master = pd.concat([self.master, self.master], ignore_index=True)
        self.workbook()
        result = prepare_model_data(self.source, self.root / 'dup', acknowledge_unresolved=True)
        self.assertIn('No unique drug master match', str(result['issues']))

    def test_older_multiple_match_provenance_and_duplicate_gpo_are_excluded(self):
        self.gpo.loc[0, 'Final_Code'] = '123;456'
        self.master = pd.DataFrame([{'ITEM_CODE': '123'}, {'ITEM_CODE': '456'}])
        self.workbook()
        result = prepare_model_data(self.source, self.root / 'old_multiple', acknowledge_unresolved=True)
        self.assertEqual(result['included_rows'], 0)
        self.assertIn('lacks selected master row', str(result['issues']))

        self.gpo = pd.concat([self.gpo, self.gpo.iloc[[0]]], ignore_index=True)
        self.audit = pd.concat([self.audit, self.audit.iloc[[0]]], ignore_index=True)
        with pd.ExcelWriter(self.source) as writer:
            self.gpo.to_excel(writer, sheet_name='gpo_validated', index=False)
            self.master.to_excel(writer, sheet_name='drug_master', index=False)
            self.audit.to_excel(writer, sheet_name='consumption_provenance', index=False)
            for freq in ('daily', 'weekly', 'monthly'):
                pd.concat([self.gpo, pd.DataFrame({pd.Timestamp('2024-01-01'): [1, None, 1]})], axis=1).to_excel(writer, sheet_name=f'{freq}_consumption', index=False)
        result = prepare_model_data(self.source, self.root / 'duplicate_gpo', acknowledge_unresolved=True)
        self.assertEqual(result['included_rows'], 0)
        self.assertIn('Duplicate or missing GPO key', str(result['issues']))

    def test_invalid_source_quantity_or_date_excludes_item(self):
        self.audit.loc[0, 'invalid_source_codes'] = '123'
        self.workbook()
        result = prepare_model_data(self.source, self.root / 'invalid_source', acknowledge_unresolved=True)
        self.assertEqual(result['included_rows'], 0)
        self.assertIn('Invalid source quantity or date', str(result['issues']))

    def test_multiple_contracts_and_missing_codes_are_reported(self):
        self.gpo['Approx. \nContract Period_1'] = ['Apr 2025 - Mar 2026', None]
        self.workbook()
        result = prepare_model_data(self.source, self.root / 'out', acknowledge_unresolved=True)
        self.assertIn('Multiple contract periods', str(result['issues']))
        self.assertEqual(result['included_rows'], 1)
        self.assertEqual(result['contract_option_counts']['multiple'], 1)
        options = pd.read_csv(result['paths']['contract_options'])
        self.assertEqual(options['contract_start'].tolist(), ['2024-04-01', '2025-04-01'])
        self.assertEqual(len(load_series(result['paths']['monthly'], '1-Drug')[0]), 61)
        self.gpo = self.gpo.drop(columns=['Approx. \nContract Period_1'])
        self.audit.loc[0, 'missing_codes'] = 'old-code'
        self.workbook()
        result = prepare_model_data(self.source, self.root / 'out2', acknowledge_unresolved=True)
        self.assertIn('Consumption data not found for code', str(result['issues']))

    def test_missing_invalid_and_duplicate_contracts_do_not_exclude_history(self):
        for name, values, flag in [
            ('missing', [None, None], 'missing'),
            ('invalid', ['bad period', None], 'invalid'),
            ('duplicate', ['Apr 2024 - Mar 2025', 'Apr 2024 - Mar 2025'], 'duplicate'),
        ]:
            with self.subTest(name=name):
                self.gpo.loc[0, 'Approx. \nContract Period'] = values[0]
                self.gpo['Approx. \nContract Period_1'] = [values[1], None]
                self.workbook()
                result = prepare_model_data(self.source, self.root / name, acknowledge_unresolved=True)
                self.assertEqual(result['contract_option_counts'][flag], 1)
                series, _ = load_series(result['paths']['monthly'], '1-Drug')
                self.assertEqual(len(series), 61)
                self.assertTrue(series.index.is_unique)
                options = pd.read_csv(result['paths']['contract_options'])
                self.assertEqual(len(options), sum(v is not None for v in values))
                if name == 'duplicate': self.assertEqual(options.status.tolist(), ['duplicate', 'duplicate'])
                if name == 'invalid': self.assertEqual(options.iloc[0]['status'], 'invalid')

    def test_partial_source_month_is_retained_and_reported(self):
        self.audit.loc[0, 'coverage_start'] = '2020-04-02'
        self.workbook()
        result = prepare_model_data(self.source, self.root / 'partial', acknowledge_unresolved=True)
        self.assertIn('partial periods', str(result['issues']))
        self.assertEqual(result['included_by_frequency']['monthly'], 1)
        self.assertEqual(len(pd.read_csv(result['paths']['monthly'])), 61)

    def test_short_monthly_history_remains_available_for_custom_tuning(self):
        self.workbook(monthly_start='2022-05-01')
        result = prepare_model_data(self.source, self.root / 'short', acknowledge_unresolved=True)
        self.assertEqual(result['included_by_frequency']['monthly'], 1)
        self.assertIn('24 monthly observations', str(result['issues']))
        series, _ = load_series(result['paths']['monthly'], '1-Drug', min_months=24)
        self.assertEqual(len(series), 24)

    def test_sba_categories_and_insufficient_positive_values(self):
        self.assertEqual(_classify(pd.Series([1, 1, 1]))[0], 'Smooth')
        self.assertEqual(_classify(pd.Series([1, 9, 1]))[0], 'Erratic')
        self.assertEqual(_classify(pd.Series([0, 1, 0, 1]))[0], 'Intermittent')
        self.assertEqual(_classify(pd.Series([0, 1, 0, 9]))[0], 'Lumpy')
        self.assertIsNone(_classify(pd.Series([0, 1, 0]))[0])


if __name__ == '__main__': unittest.main()
