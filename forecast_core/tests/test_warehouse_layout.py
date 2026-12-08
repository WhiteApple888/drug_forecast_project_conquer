"""Portable warehouse layout and transactional file actions."""
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from forecast_core.storage import batch
from forecast_core.storage.index import read_index
from forecast_core.storage.warehouse_files import change_file, resolve_reference


class WarehouseLayoutTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name) / 'warehouse'
        self.root.mkdir()

    def tearDown(self):
        self.temp.cleanup()

    def test_every_model_writes_separate_kinds(self):
        for name, adapter in batch.MODELS.items():
            folder = self.root / 'model_parameters' / name
            def save(artifact, path):
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps(artifact))
            with self.subTest(model=name), patch.object(adapter, 'tune', return_value={'kind': 'tuning'}), \
                    patch.object(adapter, 'fit', return_value={'kind': 'fitted'}), \
                    patch.object(adapter, 'load_artifact', return_value={}), patch.object(adapter, 'save_artifact', side_effect=save):
                tuned = batch.run_batch('tuning', self.root / 'data', ['a'], folder, self.root, model_type=name)
                fitted = batch.run_batch('fitting', self.root / 'data', ['a'], folder, self.root, model_type=name)
                self.assertEqual(Path(tuned['successes']['a']).parent, folder / 'tuning')
                self.assertEqual(Path(fitted['successes']['a']).parent, folder / 'fitting')
                self.assertEqual(batch.latest(self.root, 'a', 'fitting', name), fitted['successes']['a'])
                self.assertEqual(resolve_reference(self.root, json.loads(Path(fitted['successes']['a']).read_text())['references']['Model_parametrs']), tuned['successes']['a'])

    def test_relocation_and_mutation_preserve_legacy_and_references(self):
        old = self.root / 'model_parameters' / 'tsb' / 'old.json'
        old.parent.mkdir(parents=True); old.write_text('{}')
        fitted = old.parent / 'fitting' / 'fit.json'; fitted.parent.mkdir()
        fitted.write_text(json.dumps({'references': {'Model_parametrs': str(old)}}))
        (self.root / '.forecast_latest.json').write_text(json.dumps({'a': {'tsb': {'tuning': str(old), 'fitting': str(fitted)}}}))
        (self.root / '.warehouse_tags.json').write_text(json.dumps(['model_parameters/tsb/old.json']))
        relocated = self.root.parent / 'relocated'; shutil.copytree(self.root, relocated)
        old = relocated / 'model_parameters' / 'tsb' / 'old.json'; fitted = relocated / 'model_parameters' / 'tsb' / 'fitting' / 'fit.json'
        self.assertEqual(read_index(relocated)['a']['tsb']['tuning'], str(old))
        renamed = old.with_name('new.json'); change_file(relocated, old, renamed)
        self.assertEqual(read_index(relocated)['a']['tsb']['tuning'], str(renamed))
        self.assertEqual(resolve_reference(relocated, json.loads(fitted.read_text())['references']['Model_parametrs']), str(renamed))
        self.assertEqual(json.loads((relocated / '.warehouse_tags.json').read_text()), ['model_parameters/tsb/new.json'])
        change_file(relocated, renamed)
        self.assertEqual(read_index(relocated)['a']['tsb']['tuning'], '')
        self.assertEqual(json.loads(fitted.read_text())['references']['Model_parametrs'], '')
        self.assertEqual(json.loads((relocated / '.warehouse_tags.json').read_text()), [])
        self.assertTrue((self.root / 'model_parameters' / 'tsb' / 'old.json').exists())

    def test_conflict_and_metadata_failure_leave_data_intact(self):
        source = self.root / 'consumption_data' / 'a.csv'; source.parent.mkdir(); source.write_text('data')
        target = source.with_name('b.csv'); target.write_text('existing')
        with self.assertRaises(FileExistsError): change_file(self.root, source, target)
        self.assertEqual(target.read_text(), 'existing')
        tags = self.root / '.warehouse_tags.json'; tags.write_text('["consumption_data/a.csv"]')
        with patch('forecast_core.storage.warehouse_files._atomic', side_effect=PermissionError('denied')):
            with self.assertRaises(PermissionError): change_file(self.root, source, source.with_name('c.csv'))
        self.assertEqual(source.read_text(), 'data')
        self.assertEqual(json.loads(tags.read_text()), ['consumption_data/a.csv'])


if __name__ == '__main__': unittest.main()
