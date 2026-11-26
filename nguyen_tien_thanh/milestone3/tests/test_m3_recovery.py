"""Recovery artifact safety; fixtures do not validate matching accuracy."""
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from m3_recovery import snapshot, write_diagnostic_csv


class RecoveryTests(unittest.TestCase):
    def test_manifest_paths_are_portable(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / 'auto_parts').mkdir()
            (root / 'auto_parts' / 'test.csv').write_text('fixture')
            self.assertEqual(list(snapshot(root)), ['auto_parts/test.csv'])

    def test_csv_resume_and_reviewer_edit_guard(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'triage.csv'
            write_diagnostic_csv(path, ['key'], [{'key': 'a'}])
            before = path.read_bytes()
            write_diagnostic_csv(path, ['key'], [{'key': 'a'}])
            self.assertEqual(path.read_bytes(), before)
            with self.assertRaisesRegex(ValueError, 'Diagnostic edited'):
                write_diagnostic_csv(path, ['key'], [{'key': 'changed'}])
            self.assertEqual(path.read_bytes(), before)
