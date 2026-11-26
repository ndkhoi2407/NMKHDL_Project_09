"""Offline unit tests. Place under repository/tests/ and run with unittest."""
import csv
from pathlib import Path
import sys
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))
sys.path.insert(0,str(ROOT/'scripts'))
import m3_batch_autolabel as batch
from m3_matching import Matcher


def b(title,authors,year,url=''):
    return dict(title=title,authors=authors,year=year,doi='',journal='',url=url)


def r(title,authors,year):
    return dict(title=title,authors=authors,year=year,doi='',journal='')

class BatchLabelTests(unittest.TestCase):
    def test_reject_single_absent_arxiv_id(self):
        refs={'2501.11111':r('Different unrelated subject on stars',['Beta'],2010)}
        inp=b('Precise measure of quantum error mitigation',['Alpha'],2021,'https://arxiv.org/abs/2301.55555')
        result=batch.propose(inp,refs,Matcher(refs))
        self.assertEqual(result[0],'cited_id_outside_pool')
        self.assertEqual(result[1],'no_match')

    def test_do_not_reject_candidate_with_matching_doi(self):
        inp=b('Strange title that differs',['Alpha'],2024,'https://arxiv.org/abs/2301.55555')
        inp['doi']='10.1234/exact'
        refs={'2401.00001':dict(r('A random reference',['Gamma'],2021),doi='10.1234/exact')}
        result=batch.propose(inp,refs,Matcher(refs))
        self.assertNotEqual(result[1],'no_match')

    def test_empty_pool_needs_evidence(self):
        inp=b('Some title',['Alpha'],2024)
        self.assertEqual(batch.propose(inp,{},Matcher({}),False)[1],'unknown')
        self.assertEqual(batch.propose(inp,{},Matcher({}),True)[1],'no_match')

    def test_strong_metadata_conflict(self):
        inp=b('A novel approach to quantum networking security',['Smith'],2025)
        refs={'2001.00001':r('Gravitational lensing in distant clusters',['Adams'],2014),
              '2001.00002':r('Coral ecology and ocean currents',['Jones'],2015)}
        self.assertEqual(batch.propose(inp,refs,Matcher(refs))[0],'joint_metadata_reject')

    def test_exact_title_can_match_when_metadata_supports(self):
        inp=b('A novel complete approach for scientific machine learning evaluation',['Smith'],2024)
        refs={'2001.00001':r('A novel complete approach for scientific machine learning evaluation',['Jane Smith'],2025)}
        self.assertEqual(batch.propose(inp,refs,Matcher(refs))[1],'matched')

    def test_sample_selection_deterministic_and_publication_cap(self):
        rows=[]
        for p in range(6):
            for i in range(9):
                rows.append({**{k:'' for k in batch.PROPOSAL_FIELDS},
                             'publication_id':f'2607.{p:05}', 'citation_key':f'key{i}',
                             'rule':'joint_metadata_reject','proposed_status':'no_match'})
        sample=batch.select_sample(rows,9,40,3)
        self.assertEqual(sample,batch.select_sample(rows,9,40,3))
        from collections import Counter
        self.assertTrue(all(n<=3 for n in Counter(r['publication_id'] for r in sample).values()))

if __name__=='__main__':
    unittest.main()
