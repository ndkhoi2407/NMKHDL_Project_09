"""Refinement transactions and preservation; synthetic tests only."""
import hashlib
from pathlib import Path
import shutil
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import m3_refine_evidence as refine
import m3
import test_m3


class RefinementTests(unittest.TestCase):
    setUp = test_m3.IntegrationTests.setUp
    tearDown = test_m3.IntegrationTests.tearDown
    def test_refine_resume_preserves_all_confirmed_rows(self):
        test_m3.resolved_labels(self.corpus,self.run)
        selected = m3.read_json(self.run/'selection.json')['auto'][0]
        target = self.run/'auto_parts'/(selected+'.csv')
        rows = list(m3.read_csv(target))
        rows[1].update(status='unknown',matched_arxiv_id='')
        target.write_bytes(refine.encoded_rows(rows))
        backup = self.root/'backup'
        shutil.copytree(self.run,backup)
        manifest = {str(p.relative_to(backup)).replace('/','\\'):m3.digest(p) for p in backup.rglob('*') if p.is_file()}
        m3.save_json(backup/'backup_manifest.json',dict(sha256=manifest))
        original = refine.commit_part
        calls = []
        def interrupt_after_commit(path,cp):
            original(path,cp)
            calls.append(path)
            raise RuntimeError('simulated interruption')
        with patch.object(refine,'commit_part',side_effect=interrupt_after_commit):
            with self.assertRaisesRegex(RuntimeError,'interruption'):
                refine.run(self.corpus,self.run,backup,True)
        self.assertEqual(len(calls),1)
        report = refine.run(self.corpus,self.run,backup,True)
        report2 = refine.run(self.corpus,self.run,backup,True)
        self.assertEqual(report['after_statuses'],report2['after_statuses'])
        self.assertEqual(m3.digest(self.run/'manual_labels.csv'),manifest['manual_labels.csv'])
        for path in (backup/'auto_parts').glob('*.csv'):
            old = list(m3.read_csv(path))
            new = list(m3.read_csv(self.run/'auto_parts'/path.name))
            for a,b in zip(old,new):
                if a['status']!='unknown':
                    self.assertEqual(a,b)

    def test_transaction_staging_and_changed_labels(self):
        path = self.root/'transaction.csv'
        row = dict.fromkeys(m3.LABEL_FIELDS,'')
        row['status']='unknown'
        m3.write_csv(path,m3.LABEL_FIELDS,[row])
        new = dict(row,status='matched',matched_arxiv_id='2001.00001')
        payload = refine.encoded_rows([new])
        cp = dict(before_sha256=m3.digest(path),after_sha256=hashlib.sha256(payload).hexdigest(),rows=[new])
        path.with_suffix('.csv.refining').write_bytes(payload)
        refine.commit_part(path,cp)
        refine.commit_part(path,cp)
        self.assertEqual(path.read_bytes(),payload)
        path.write_bytes(b'concurrent reviewer edit')
        with self.assertRaisesRegex(ValueError,'Labels changed'):
            refine.commit_part(path,cp)
