"""Regression tests for evidence safety, not corpus performance estimates."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from m3_matching import Matcher, cited_ids, normalized_doi, no_match_gate, surnames, title


class MatchingTests(unittest.TestCase):
    def test_identifiers_require_context(self):
        self.assertEqual(cited_ids(dict(arxiv_id='2001.00001', journal='Volume 2001.00001')), set())
        self.assertEqual(cited_ids(dict(url='https://arxiv.org/pdf/2001.00001v2.pdf')), {'2001.00001'})
        self.assertEqual(cited_ids(dict(doi='https://doi.org/10.48550/arXiv.2001.00001')), {'2001.00001'})
        self.assertEqual(cited_ids(dict(eprint='hep-th/9901001v2')), {'hep-th/9901001'})

    def test_doi_and_author_normalization(self):
        self.assertEqual(normalized_doi('{https://doi.org/10.1000%2FABC}'), '10.1000/abc')
        self.assertEqual(normalized_doi('unverified text'), '')
        self.assertEqual(surnames(('Doe, Jane',)), surnames(('J. Doe',)))

    def test_conflicting_ids_abstain(self):
        refs = {'2001.00001': dict(doi='10.1000/abc'), '2001.00002': {}}
        d = Matcher(refs).decide(dict(doi='10.1000/abc', eprint='2001.00002'))
        self.assertEqual(d['status'], 'unknown')
        self.assertEqual(d['reason'], 'conflicting_identifiers')

    def test_doi_conflict_vetoes_title_and_arxiv(self):
        b = dict(title='A long title about graph structure learning', authors=['Jane Doe'], year=2021, doi='10.1000/wrong')
        ref = dict(b, doi='10.1000/correct')
        for entry in (b, dict(b,eprint='2001.00001')):
            d = Matcher({'2001.00001':ref}).decide(entry)
            self.assertEqual(d['status'],'unknown')
            self.assertEqual(d['reason'],'conflicting_identifiers')

    def test_duplicate_doi_and_multiple_absent_ids_abstain(self):
        b = dict(doi='10.1000/abc')
        self.assertEqual(Matcher({'2001.00001':b,'2001.00002':b}).decide(b)['status'],'unknown')
        d = Matcher({'2001.00003':{}}).decide(dict(note='arXiv:2001.00001 arXiv:2001.00002'), True)
        self.assertEqual(d['status'],'unknown')

    def test_exact_doi_normalized(self):
        d = Matcher({'2001.00001':dict(doi='10.1000/abc')}).decide(dict(doi='{https://doi.org/10.1000%2FABC}'))
        self.assertEqual(d['matched_arxiv_id'],'2001.00001')

    def test_id_title_conflict_abstains(self):
        d = Matcher({'2001.00001': dict(title='Quantum black hole thermodynamics')}).decide(
            dict(eprint='2001.00001', title='Neural networks for image classification'))
        self.assertEqual(d['reason'], 'identifier_metadata_conflict')
        self.assertEqual(d['status'], 'unknown')

    def test_same_title_is_ambiguous(self):
        b = dict(title='A long title about graph structure learning', authors=['Jane Doe'], year=2021)
        self.assertEqual(Matcher({'2001.00001': b, '2001.00002': b}).decide(b)['status'], 'unknown')

    def test_greek_spelling(self):
        self.assertEqual(title('Emission from η Carinae'), title(r'Emission from \eta Carinae'))

    def test_compatibility_greek_before_transliteration(self):
        self.assertEqual(title('𝛼 decay'), title(r'\alpha decay'))

    def test_exact_identifier_does_not_override_disjoint_authors(self):
        ref = dict(title='A study of graph structure', authors=['Jane Doe'], doi='10.1000/abc')
        matcher = Matcher({'2001.00001': ref})
        for identifier in (dict(eprint='2001.00001'), dict(doi='10.1000/abc')):
            b = dict(title=ref['title'], authors=['Other Person'], **identifier)
            self.assertEqual(matcher.decide(b)['reason'], 'identifier_author_conflict')
            self.assertEqual(matcher.decide(b)['status'], 'unknown')
            b['authors'] = []
            self.assertEqual(matcher.decide(b)['status'], 'matched')

    def test_shifted_title_requires_other_evidence_and_preserves_input(self):
        import copy
        phrase = 'Analytic control methods for operations in a nonlinear oscillator'
        b = dict(title='Rev', authors=['J. Doe', phrase, 'Phys'], year=2021)
        before = copy.deepcopy(b)
        refs = {'2001.00001': dict(title=phrase, authors=['Jane Doe'], year=2020)}
        d = Matcher(refs).decide(b)
        self.assertEqual(d['status'], 'matched')
        self.assertTrue(d['top']['title_recovered'])
        self.assertEqual(b, before)
        refs['2001.00001']['authors'] = ['Other Author']
        self.assertEqual(Matcher(refs).decide(b)['status'], 'unknown')

    def test_missing_and_low_similarity_never_imply_no_match(self):
        for refs in ({}, {'2001.00001': {}}, {'2001.00001': dict(title='Unrelated science')}):
            self.assertEqual(Matcher(refs).decide(dict(title='Graph learning'), True)['status'], 'unknown')

    def test_explicit_absence_requires_validation(self):
        matcher = Matcher({'2001.00001': dict(title='Unrelated science')})
        b = dict(title='Graph learning', eprint='2001.00002')
        self.assertTrue(matcher.decide(b)['no_match_proposal'])
        self.assertEqual(matcher.decide(b)['status'], 'unknown')
        self.assertEqual(matcher.decide(b, True)['status'], 'no_match')
        self.assertFalse(no_match_gate([dict(no_match_proposal=True, truth_status='no_match')])['enabled'])
        self.assertFalse(no_match_gate([dict(no_match_proposal=True, truth_status='matched')]*100)['enabled'])
        self.assertTrue(no_match_gate([dict(no_match_proposal=True, truth_status='no_match')]*100)['enabled'])


if __name__ == '__main__':
    unittest.main()
