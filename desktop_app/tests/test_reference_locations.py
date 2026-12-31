"""Reference workbooks and calendar follow the active warehouse location."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from desktop_app.plant_parameters import load_plant_parameters
from desktop_app.renewal_sources import load_request_sources
from forecast_core.models import tree


class ReferenceLocationTests(unittest.TestCase):
    def test_default_reference_paths_follow_warehouse(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with patch('desktop_app.workspace_paths.default_warehouse_root', return_value=root), \
                    patch('desktop_app.plant_parameters.load_workbook', side_effect=OSError('test')) as mrp, \
                    patch('desktop_app.renewal_sources.load_workbook', side_effect=OSError('test')) as purchase:
                load_plant_parameters('001')
                load_request_sources(None, '001')
            self.assertEqual(mrp.call_args.args[0], root / 'existing_contract' / 'MRP.xlsx')
            self.assertEqual(purchase.call_args.args[0], root / 'existing_contract' / 'Purchase & Award reference.xlsx')

    def test_calendar_follows_warehouse_and_reports_its_location(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with patch('desktop_app.workspace_paths.default_warehouse_root', return_value=root):
                with self.assertRaises(tree.ForecastError) as error:
                    tree._calendar()
            self.assertIn(str(root / 'misc' / 'sg_school_holiday.csv'), str(error.exception))

    def test_explicit_missing_purchase_reference_is_still_supported(self):
        with patch('desktop_app.renewal_sources.load_workbook') as load:
            _, issues = load_request_sources(None, '001', None)
        load.assert_not_called()
        self.assertTrue(any('Purchase reference: no file selected' in issue for issue in issues))
