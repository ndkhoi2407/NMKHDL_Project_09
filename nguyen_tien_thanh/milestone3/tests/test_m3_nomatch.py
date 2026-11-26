import hashlib
from pathlib import Path
import shutil
import sys
import unittest
from unittest.mock import patch
import test_m3
import m3
from m3_nomatch import verify_empty_pool, reject_proposal

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import m3_apply_nomatch as app
from m3_refine_evidence import encoded_rows


class NoMatchTests(unittest.TestCase):
    setUp = test_m3.IntegrationTests.setUp
    tearDown = test_m3.IntegrationTests.tearDown

    def empty(self):
        pid = m3.read_json(self.run/'selection.json')['auto'][0]
        folder = self.corpus.folder(pid)
        m3.save_json(folder/'references.json',{})
        meta = m3.read_json(folder/'metadata.json')
        meta['submission_date']='2020-01-01'
        m3.save_json(folder/'metadata.json',meta)
        self.corpus.status[pid] = dict(status='ok',total_refs=3,refs_with_arxiv_id=0,refs_saved=0,refs_metadata_ok=0)
        m3.save_json(self.corpus.root/'references_status.json',self.corpus.status)
        return pid,folder

    def test_verified_empty_matrix(self):
        pid,_ = self.empty()
        e = verify_empty_pool(self.corpus,pid)
        self.assertEqual(e['matrix_shape'],[21,0])
        self.assertEqual(list(m3.pairs(self.corpus.load(pid)[1],{},{})),[])

    def test_failed_missing_inconsistent_pool(self):
        pid,folder = self.empty()
        self.corpus.status[pid]['status']='no_s2_record'
        with self.assertRaises(ValueError):
            verify_empty_pool(self.corpus,pid)
        self.corpus.status[pid]['status']='ok'
        self.corpus.status[pid]['refs_with_arxiv_id']=1
        with self.assertRaises(ValueError):
            verify_empty_pool(self.corpus,pid)
        self.corpus.status[pid]['refs_with_arxiv_id']=0
        (folder/'references.json').rename(folder/'references.saved.json')
        with self.assertRaises(OSError):
            verify_empty_pool(self.corpus,pid)

    def test_nonempty_reject_needs_multiple_evidence(self):
        b = dict(title='Graph classification using neural networks',authors=['Jane Doe'],year=2020,eprint='2001.00002')
        refs = {'2001.00001':dict(title='Quantum gravity black hole entropy',authors=['John Smith'],year=1995)}
        self.assertTrue(reject_proposal(b,refs))
        self.assertFalse(reject_proposal(dict(b,eprint=''),refs))
        self.assertFalse(reject_proposal(b,{'2001.00002':refs['2001.00001']}))
        self.assertFalse(reject_proposal(b,{'2001.00001':dict(refs['2001.00001'],authors=[])}))
        self.assertFalse(reject_proposal(dict(b,doi='10.1000/x'),{'2001.00001':dict(refs['2001.00001'],doi='10.1000/x')}))
        self.assertFalse(reject_proposal(dict(b,note='arXiv:2001.00003'),refs))
        self.assertFalse(reject_proposal(b,{'2001.00001':dict(b)}))

    def test_apply_resume_preserves_manual_and_confirmed(self):
        test_m3.resolved_labels(self.corpus,self.run)
        pid,folder = self.empty()
        selection = m3.read_json(self.run/'selection.json')
        selection['fingerprints'][pid]=self.corpus.fingerprint(pid)
        m3.save_json(self.run/'selection.json',selection)
        path = self.run/'auto_parts'/(pid+'.csv')
        rows = list(m3.read_csv(path))
        for r in rows:
            if r['status']=='matched':
                r.update(status='unknown',matched_arxiv_id='')
        path.write_bytes(encoded_rows(rows))
        backup = self.root/'backup'
        shutil.copytree(self.run,backup)
        m3.save_json(backup/'backup_manifest.json',dict(sha256={p.relative_to(backup).as_posix():m3.digest(p) for p in backup.rglob('*') if p.is_file()}))
        old_hash = m3.digest(self.run/'manual_labels.csv')
        original = app.commit_part
        def interrupted(path,cp):
            original(path,cp)
            raise RuntimeError('crash after atomic replace')
        with patch.object(app,'commit_part',side_effect=interrupted):
            with self.assertRaises(RuntimeError):
                app.run(self.corpus,self.run,backup)
        result = app.run(self.corpus,self.run,backup)
        repeat = app.run(self.corpus,self.run,backup)
        self.assertEqual(result['after_statuses'],repeat['after_statuses'])
        self.assertEqual(result['promoted']['verified_empty_candidate_pool'],10)
        self.assertEqual(m3.digest(self.run/'manual_labels.csv'),old_hash)
        self.assertTrue(all(r['status']=='no_match' for r in m3.read_csv(path)))
