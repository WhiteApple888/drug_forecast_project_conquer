import base64
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from openpyxl import Workbook
from forecast_core.storage import warehouse_transfer as transfer
from forecast_core.storage.index import read_index
from forecast_core.storage.warehouse_files import resolve_reference


class WarehouseTransferTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.base = Path(self.temp.name)
        self.old = self.base / 'old'; self.new = self.base / 'new'; self.old.mkdir(); self.new.mkdir()
        self.data = self.old / 'consumption_data' / 'data.csv'; self.data.parent.mkdir(); self.data.write_text('month,value\n1,4\n')
        self.tune = self.old / 'model_parameters' / 'tsb' / 'tuning' / 'tune.json'; self.tune.parent.mkdir(parents=True)
        self.tune.write_text(json.dumps({'dataset': {'path': str(self.data)}}))
        self.fit = self.old / 'model_parameters' / 'tsb' / 'fitting' / 'fit.json'; self.fit.parent.mkdir()
        self.fit.write_text(json.dumps({'dataset': {'path': 'consumption_data/data.csv'}, 'references': {'Model_parametrs': str(self.tune)}}))
        (self.old / '.warehouse_tags.json').write_text('["consumption_data/data.csv"]')
        (self.old / '.forecast_latest.json').write_text(json.dumps({'drug': {'tsb': {'tuning': str(self.tune), 'fitting': str(self.fit)}}}))
        self.package = self.base / 'warehouse.zip'

    def tearDown(self): self.temp.cleanup()

    def export(self, selected=None):
        plan = transfer.plan_export(self.old, selected or [self.fit.relative_to(self.old).as_posix()])
        transfer.export_package(self.old, self.package, plan)
        return plan

    def test_round_trip_dependencies_and_selections(self):
        plan = self.export()
        self.assertEqual(len(plan['files']), 3); self.assertEqual(len(plan['dependencies']), 2)
        preview = transfer.inspect_package(self.new, self.package)
        self.assertEqual(preview['conflicts'], [])
        transfer.import_package(self.new, self.package, [])
        index = read_index(self.new)
        self.assertEqual(index['drug']['tsb']['fitting'], str(self.new / self.fit.relative_to(self.old)))
        artifact = json.loads((self.new / self.fit.relative_to(self.old)).read_text())
        self.assertEqual(resolve_reference(self.new, artifact['references']['Model_parametrs']), str(self.new / self.tune.relative_to(self.old)))
        self.assertEqual(json.loads((self.new / '.warehouse_tags.json').read_text()), ['consumption_data/data.csv'])

    def test_forecast_hidden_metadata_dependencies(self):
        result = self.old / 'forecast_results' / 'forecast.xlsx'; result.parent.mkdir()
        book = Workbook(); meta = book.create_sheet('_conquer_data'); meta.append(['Series', 'Part', 'Payload'])
        payload = base64.b64encode(json.dumps({'dataset': {'path': str(self.data)}, 'source_artifact': str(self.fit)}).encode()).decode()
        meta.append(['key', 0, payload]); meta.append([None, -1, json.dumps({'schema': 2, 'model_id': 'tsb'})]); meta.sheet_state = 'hidden'; book.save(result); book.close()
        plan = self.export(['forecast_results/forecast.xlsx'])
        self.assertEqual(len(plan['files']), 4)

    def test_missing_dependency_refuses_export(self):
        self.data.unlink()
        with self.assertRaisesRegex(transfer.TransferError, 'Missing or inaccessible dependencies'):
            transfer.plan_export(self.old, [self.fit.relative_to(self.old).as_posix()])
        self.assertFalse(self.package.exists())

    def test_conflicts_require_approval_and_keep_unrelated_data(self):
        self.export(); target = self.new / self.fit.relative_to(self.old); target.parent.mkdir(parents=True); target.write_text('existing')
        unrelated = self.new / 'consumption_data' / 'other.csv'; unrelated.parent.mkdir(); unrelated.write_text('keep')
        preview = transfer.inspect_package(self.new, self.package)
        with self.assertRaisesRegex(transfer.TransferError, 'Conflicts changed'):
            transfer.import_package(self.new, self.package, [])
        self.assertEqual(target.read_text(), 'existing')
        transfer.import_package(self.new, self.package, preview['conflicts'] + preview['selection_conflicts'])
        self.assertEqual(unrelated.read_text(), 'keep')
        self.assertEqual(target.read_text(), self.fit.read_text())

    def test_corrupt_and_unsafe_package_rejected(self):
        self.export()
        with zipfile.ZipFile(self.package) as z:
            files = {name: z.read(name) for name in z.namelist()}
        files['files/consumption_data/data.csv'] = b'changed'
        with zipfile.ZipFile(self.package, 'w') as z:
            for name, content in files.items(): z.writestr(name, content)
        with self.assertRaisesRegex(transfer.TransferError, 'size|Integrity'):
            transfer.inspect_package(self.new, self.package)
        files['manifest.json'] = json.dumps({'format': 'purchaser-notes-warehouse', 'version': 1, 'files': [{'path': '../escape', 'size': 0, 'sha256': '0'*64}], 'metadata': {n: {} for n in transfer.METADATA}}).encode()
        with zipfile.ZipFile(self.package, 'w') as z:
            z.writestr('manifest.json', files['manifest.json']); z.writestr('files/../escape', b'')
        with self.assertRaisesRegex(transfer.TransferError, 'Unsafe'):
            transfer.inspect_package(self.new, self.package)

    def test_failed_commit_restores_existing_files_and_metadata(self):
        self.export(); target = self.new / self.fit.relative_to(self.old); target.parent.mkdir(parents=True); target.write_text('existing')
        metadata = self.new / '.warehouse_tags.json'; metadata.write_text('[]')
        preview = transfer.inspect_package(self.new, self.package)
        real_link = transfer.os.link
        def fail_once(src, dest):
            if Path(src).name == '.forecast_latest.json' and 'stage' in str(src): raise PermissionError('simulated failure')
            return real_link(src, dest)
        with patch.object(transfer.os, 'link', side_effect=fail_once):
            with self.assertRaisesRegex(transfer.TransferError, 'restored'):
                transfer.import_package(self.new, self.package, preview['conflicts'])
        self.assertEqual(target.read_text(), 'existing'); self.assertEqual(metadata.read_text(), '[]')
        self.assertFalse((self.new / 'consumption_data' / 'data.csv').exists())

    def test_cancel_staging_preserves_data(self):
        self.export()
        with self.assertRaises(transfer.TransferCancelled): transfer.import_package(self.new, self.package, [], lambda: True)
        self.assertEqual(list(self.new.iterdir()), [])

    def test_changed_after_preview_requires_new_confirmation(self):
        self.export()
        target = self.new / self.fit.relative_to(self.old); target.parent.mkdir(parents=True); target.write_text('first')
        preview = transfer.inspect_package(self.new, self.package)
        target.write_text('changed since confirmation')
        with self.assertRaisesRegex(transfer.TransferError, 'changed since preview'):
            transfer.import_package(self.new, self.package, preview['conflicts'], preview_token=preview['token'])
        self.assertEqual(target.read_text(), 'changed since confirmation')

    def test_unsupported_version_is_rejected(self):
        self.export()
        with zipfile.ZipFile(self.package) as z:
            contents = {name: z.read(name) for name in z.namelist()}
        manifest = json.loads(contents['manifest.json']); manifest['version'] = 999
        contents['manifest.json'] = json.dumps(manifest).encode()
        with zipfile.ZipFile(self.package, 'w') as z:
            for name, content in contents.items(): z.writestr(name, content)
        with self.assertRaisesRegex(transfer.TransferError, 'Unsupported package version'):
            transfer.inspect_package(self.new, self.package)

    def test_selection_metadata_integrity_is_checked(self):
        self.export()
        with zipfile.ZipFile(self.package) as z:
            contents = {name: z.read(name) for name in z.namelist()}
        manifest = json.loads(contents['manifest.json']); manifest['metadata']['.warehouse_tags.json'] = []
        contents['manifest.json'] = json.dumps(manifest).encode()
        with zipfile.ZipFile(self.package, 'w') as z:
            for name, content in contents.items(): z.writestr(name, content)
        with self.assertRaisesRegex(transfer.TransferError, 'metadata failed its integrity'):
            transfer.inspect_package(self.new, self.package)

    def test_unsafe_paths_and_links_are_rejected(self):
        for path in ('/absolute', 'C:/outside', 'consumption_data/../escape',
                     'consumption_data/a\\b', 'consumption_data/CON.txt'):
            with self.subTest(path=path), self.assertRaises(transfer.TransferError):
                transfer._relative(path)
        self.export()
        with zipfile.ZipFile(self.package) as z:
            contents = {name: z.read(name) for name in z.namelist()}
        with zipfile.ZipFile(self.package, 'w') as z:
            for name, content in contents.items():
                if name == 'files/consumption_data/data.csv':
                    info = zipfile.ZipInfo(name); info.create_system = 3; info.external_attr = (0o120777 << 16)
                    z.writestr(info, content)
                else: z.writestr(name, content)
        with self.assertRaisesRegex(transfer.TransferError, 'Unsupported package entry'):
            transfer.inspect_package(self.new, self.package)

    def test_active_selection_conflict_is_reported(self):
        self.export()
        (self.new / '.forecast_latest.json').write_text(json.dumps({'drug': {'tsb': {'fitting': 'model_parameters/tsb/fitting/other.json'}}}))
        preview = transfer.inspect_package(self.new, self.package)
        self.assertEqual(len(preview['selection_conflicts']), 1)
        self.assertIn('Active fitting', preview['selection_conflicts'][0])
        with self.assertRaisesRegex(transfer.TransferError, 'Conflicts changed'):
            transfer.import_package(self.new, self.package, [])

    def test_incomplete_rollback_keeps_backup_for_recovery(self):
        self.export()
        target = self.new / self.fit.relative_to(self.old); target.parent.mkdir(parents=True); target.write_text('original')
        preview = transfer.inspect_package(self.new, self.package)
        real_link, real_replace = transfer.os.link, transfer.os.replace
        def fail_install(src, dest):
            if Path(src).name == '.forecast_latest.json': raise PermissionError('install failed')
            return real_link(src, dest)
        def fail_restore(src, dest):
            if 'backup' in Path(src).parts and Path(dest) == target: raise PermissionError('restore failed')
            return real_replace(src, dest)
        with patch.object(transfer.os, 'link', side_effect=fail_install), patch.object(transfer.os, 'replace', side_effect=fail_restore):
            with self.assertRaisesRegex(transfer.TransferError, 'Rollback incomplete'):
                transfer.import_package(self.new, self.package, preview['conflicts'])
        recovery = list(self.new.glob('.warehouse-import-*'))
        self.assertEqual(len(recovery), 1)
        self.assertEqual((recovery[0] / 'backup' / self.fit.relative_to(self.old)).read_text(), 'original')

    def test_imported_real_tuning_artifact_can_be_fitted(self):
        from forecast_core.storage import batch
        from forecast_core.tests.test_tsb import make_data
        make_data(self.data)
        result = batch.run_batch('tuning', self.data, ['a'], self.old / 'model_parameters' / 'tsb', self.old, model_type='tsb')
        self.assertFalse(result['errors'])
        tuned = Path(result['successes']['a'])
        plan = transfer.plan_export(self.old, [tuned.relative_to(self.old).as_posix()])
        transfer.export_package(self.old, self.package, plan)
        transfer.import_package(self.new, self.package, [])
        result = batch.run_batch('fitting', self.new / 'consumption_data' / 'data.csv', ['a'],
                                 self.new / 'model_parameters' / 'tsb', self.new, model_type='tsb')
        self.assertFalse(result['errors'])
        self.assertTrue(Path(result['successes']['a']).is_file())

    def test_reference_files_are_included_and_restored_at_original_paths(self):
        for rel in transfer.REFERENCE_FILES:
            path = self.old / rel; path.parent.mkdir(parents=True, exist_ok=True); path.write_bytes(rel.encode())
        (self.old / 'misc' / 'unrelated.txt').write_text('not a reference')
        plan = self.export(['consumption_data/data.csv'])
        self.assertEqual(plan['missing_references'], [])
        self.assertTrue(set(transfer.REFERENCE_FILES).issubset(plan['files']))
        self.assertNotIn('misc/unrelated.txt', plan['files'])
        self.assertIn('misc/sg_school_holiday.csv', transfer.list_files(self.old))
        preview = transfer.inspect_package(self.new, self.package)
        self.assertEqual(preview['missing_references'], [])
        transfer.import_package(self.new, self.package, [], preview_token=preview['token'])
        for rel in transfer.REFERENCE_FILES:
            self.assertEqual((self.new / rel).read_bytes(), rel.encode())
        self.assertFalse((self.new / 'misc' / 'unrelated.txt').exists())

    def test_missing_references_reported_and_reference_conflicts_confirmed(self):
        rel = transfer.REFERENCE_FILES[2]
        source = self.old / rel; source.parent.mkdir(); source.write_text('new calendar')
        plan = self.export(['consumption_data/data.csv'])
        self.assertEqual(set(plan['missing_references']), set(transfer.REFERENCE_FILES[:2]))
        target = self.new / rel; target.parent.mkdir(); target.write_text('local calendar')
        preview = transfer.inspect_package(self.new, self.package)
        self.assertEqual(set(preview['missing_references']), set(transfer.REFERENCE_FILES[:2]))
        self.assertIn(rel, preview['conflicts'])
        with self.assertRaisesRegex(transfer.TransferError, 'Conflicts changed'):
            transfer.import_package(self.new, self.package, [])
        self.assertEqual(target.read_text(), 'local calendar')
        transfer.import_package(self.new, self.package, preview['conflicts'], preview_token=preview['token'])
        self.assertEqual(target.read_text(), 'new calendar')

    def test_reference_appearing_after_export_review_requires_review_again(self):
        plan = transfer.plan_export(self.old, ['consumption_data/data.csv'])
        path = self.old / transfer.REFERENCE_FILES[2]; path.parent.mkdir(); path.write_text('calendar')
        with self.assertRaisesRegex(transfer.TransferError, 'changed'):
            transfer.export_package(self.old, self.package, plan)
        self.assertFalse(self.package.exists())

    def test_version_one_package_remains_importable(self):
        self.export(['consumption_data/data.csv'])
        with zipfile.ZipFile(self.package) as z: contents = {name: z.read(name) for name in z.namelist()}
        manifest = json.loads(contents['manifest.json']); manifest['version'] = 1
        contents['manifest.json'] = json.dumps(manifest).encode()
        with zipfile.ZipFile(self.package, 'w') as z:
            for name, data in contents.items(): z.writestr(name, data)
        preview = transfer.inspect_package(self.new, self.package)
        self.assertIn(transfer.REFERENCE_FILES[2], preview['missing_references'])
        transfer.import_package(self.new, self.package, [], preview_token=preview['token'])
        self.assertEqual((self.new / 'consumption_data' / 'data.csv').read_bytes(), self.data.read_bytes())

    def test_other_misc_paths_are_not_allowed(self):
        for path in ('misc/other.csv', 'misc/subdir/sg_school_holiday.csv', 'misc/../other'):
            with self.subTest(path=path), self.assertRaises(transfer.TransferError): transfer._relative(path)

    def test_imported_reference_files_are_usable_by_existing_readers(self):
        from desktop_app.tests.test_plant_parameters import workbook
        from desktop_app.plant_parameters import load_plant_parameters
        from desktop_app.purchase_reference import load_references
        from forecast_core.models.tree import _calendar
        contracts = self.old / 'existing_contract'; contracts.mkdir()
        workbook(contracts / 'MRP.xlsx')
        book = Workbook(); book.active.append(['ITEM_CODE', 'MPP & MSP', "Buyer's note"])
        book.active.append(['001', 'price', 'note']); book.save(contracts / 'Purchase & Award reference.xlsx'); book.close()
        calendar = self.old / 'misc' / 'sg_school_holiday.csv'; calendar.parent.mkdir()
        calendar.write_text('Start,End\n01/03/2026,07/03/2026\n01/06/2026,07/06/2026\n01/09/2026,07/09/2026\n01/12/2026,07/12/2026\n')
        self.export(['consumption_data/data.csv'])
        transfer.import_package(self.new, self.package, [])
        with patch('desktop_app.workspace_paths.default_warehouse_root', return_value=self.new):
            rows, issues = load_plant_parameters('001')
            self.assertFalse(issues); self.assertTrue(rows['ICH'])
            self.assertEqual(_calendar()['start_year'], 2026)
        self.assertEqual(load_references(self.new)['001'][0]['code'], '001')


if __name__ == '__main__': unittest.main()
