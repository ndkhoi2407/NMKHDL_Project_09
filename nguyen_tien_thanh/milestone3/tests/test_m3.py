"""Entirely synthetic fixtures. No fixture labels or metrics describe the real corpus."""
import contextlib
import importlib.util
import io
import json
from pathlib import Path
import sys
import uuid
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import m3
import m3_export as ex
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import m3_review_ui as ui


def fixture(root, count=10):
    status = {}
    papers = []
    for i in range(1, count + 1):
        pid = f'2607.{i:05d}'
        p = root / pid.replace('.', '-')
        p.mkdir(parents=True)
        bib = [dict(arxiv_id=pid, citation_key=f'key{j}', entry_type='article',
                    title='Synthetic graph optimization' if j % 2 else 'Synthetic unrelated book',
                    authors=['Doe, Jane'], year=2020, doi=None, journal=None, url=None) for j in range(21)]
        parsed = dict(arxiv_id=pid, versions={'1': {'status': 'ok'}, '2': {'status': 'ok'}},
                      elements=[dict(element_id=pid+'#root', arxiv_id=pid, kind='document', content='synthetic')],
                      hierarchy=[dict(arxiv_id=pid, version=v, element_id=pid+'#root', parent_id=pid+'#root') for v in (1, 2)], bibtex=bib)
        m3.save_json(p / 'parsed.json', parsed)
        m3.save_json(p / 'metadata.json', dict(title='Synthetic paper', authors=['Jane Doe']))
        m3.save_json(p / 'references.json', {'2001-00001': dict(title='Synthetic graph optimization', authors=['Jane Doe'], year=2020),
                                            'hep-th/9901001': dict(title='Quantum physics', authors=['Other Author'], year=1999)})
        status[pid] = {'status': 'ok'}
        papers.append({'id': pid})
    m3.save_json(root / 'references_status.json', status)
    m3.save_json(root / 'discovery.json', {'papers': papers})
    return m3.Corpus(root, start=1, end=count)


def resolved_labels(corpus, run):
    selection = m3.read_json(run / 'selection.json')
    # Fixture truth is intentionally generated ONLY inside tests.
    for source in ('manual', 'auto'):
        rows = []
        for pid in selection[source]:
            _, bib, _ = corpus.load(pid)
            local = []
            for i, b in enumerate(bib):
                local.append(dict(publication_id=pid, citation_key=b['citation_key'],
                                  matched_arxiv_id='2001.00001' if i % 2 else '',
                                  status='matched' if i % 2 else 'no_match', source=source,
                                  reviewer=selection['owners'].get(pid, 'fixture'), confidence='', notes='SYNTHETIC TEST ONLY'))
            if source == 'auto':
                m3.write_csv(run / 'auto_parts' / (pid+'.csv'), m3.LABEL_FIELDS, local)
            rows.extend(local)
        if source == 'manual':
            path = run / 'manual_labels.csv'
            # Replacing only a temporary test fixture, not user labels.
            import csv
            with path.open('w', encoding='utf-8-sig', newline='') as f:
                w = csv.DictWriter(f, fieldnames=m3.LABEL_FIELDS)
                w.writeheader()
                w.writerows(rows)


class CoreTests(unittest.TestCase):
    def test_normalization(self):
        self.assertEqual(m3.arxiv('https://arxiv.org/abs/2607.03694v3'), '2607.03694')
        self.assertEqual(m3.arxiv('hep-th/9901001v2'), 'hep-th/9901001')
        self.assertEqual(m3.norm(r'{\textit{Caf\'e}}'), 'cafe')
        self.assertEqual(m3.doi('https://doi.org/10.1000/ABC'), '10.1000/abc')

    def test_invalid_id(self):
        with self.assertRaises(ValueError):
            m3.arxiv('not-an-id')

    def test_ceil(self):
        self.assertEqual(m3.auto_quota(5000, 5, 1), 500)
        self.assertEqual(m3.auto_quota(5000, 15, 3), 499)
        self.assertEqual(m3.auto_quota(11, 5, 1), 2)

    def test_mrr_denominator(self):
        scores = [m3.reciprocal_rank('a', ['b', 'a']), m3.reciprocal_rank(None, ['a']), m3.reciprocal_rank('z', [])]
        self.assertAlmostEqual(sum(scores) / 3, 1 / 6)
        self.assertEqual(m3.reciprocal_rank('f', list('abcdef')), 0)
        with self.assertRaises(ValueError):
            m3.reciprocal_rank('a', ['a', 'a'])

    def test_pairs_semantics(self):
        bib = [dict(citation_key='one'), dict(citation_key='two'), dict(citation_key='three')]
        refs = {'2001.00001': {'arxiv_id': '2001.00001'}}
        labels = {'one': dict(status='no_match', matched_arxiv_id=''), 'two': dict(status='unknown', matched_arxiv_id='')}
        self.assertEqual([y for _, y in m3.pairs(bib, refs, labels)], [0])
        self.assertEqual(list(m3.pairs(bib, {}, labels)), [])

    def test_citing_id_is_not_feature(self):
        x = m3.features({'arxiv_id': '2001.00001'}, {'arxiv_id': '2001.00001'})
        self.assertEqual(x[5], 0)
        self.assertEqual(m3.features({'journal': 'arXiv:2001.00001v2'}, {'arxiv_id': '2001.00001'})[5], 1)

    def test_ties_and_short_ranking(self):
        refs = {p: {'arxiv_id': p} for p in ['2001.00002', '2001.00001']}
        self.assertEqual([r for _, r in m3.ranked({}, refs)], sorted(refs))
        self.assertEqual(m3.ranked({}, {}), [])

    def test_ambiguous_and_empty_unknown(self):
        self.assertEqual(m3.auto_label({}, {})[1], 'unknown')
        refs = {p: dict(arxiv_id=p, title='Same title', authors=['Jane Doe']) for p in ['2001.00001', '2001.00002']}
        self.assertEqual(m3.auto_label(dict(title='Same title', authors=['Jane Doe']), refs)[1], 'unknown')

    def test_unique_cited_identifier_overrides_fuzzy_margin(self):
        refs = {'2001.00001': dict(arxiv_id='2001.00001', title='Similar title'),
                '2001.00002': dict(arxiv_id='2001.00002', title='Similar title')}
        b = dict(title='Similar title', journal='arXiv:2001.00001')
        self.assertEqual(m3.auto_label(b, refs)[0:2], ('2001.00001', 'matched'))

    def test_learning(self):
        def pairs():
            for _ in range(300):
                yield [1.] * len(m3.FEATURES), 1
                yield [0.] * len(m3.FEATURES), 0
        with contextlib.redirect_stdout(io.StringIO()):
            model = m3.fit_stream(pairs)
        self.assertGreater(m3.probability(model, [1.] * 10), m3.probability(model, [0.] * 10))
        with self.assertRaises(ValueError):
            m3.fit_stream(lambda: iter([([0.] * 10, 0)]))

    def test_group_splits_two_members(self):
        manual = [f'2607.{i:05d}' for i in range(10)]
        selection = dict(seed=9, members=2, owners={p: f'member_{i//5+1}' for i,p in enumerate(manual)})
        auto = [f'2607.{i:05d}' for i in range(10, 14)]
        qa = dict(manual_complete=manual, auto_complete=auto)
        splits = m3.split_publications(selection, qa)
        self.assertEqual(splits, m3.split_publications(selection, qa))
        for part in ('valid', 'test'):
            self.assertEqual(sum(splits[p] == part for p in manual), 2)
            self.assertEqual(sum(splits[p] == part for p in auto), 2)
        self.assertEqual(len(splits), 14)

    def test_schema_gate(self):
        with self.assertRaisesRegex(ValueError, 'GATE A'):
            ex.load_contract(None)


class IntegrationTests(unittest.TestCase):
    def setUp(self):
        # Keep synthetic runs inside the writable workspace; no recursive cleanup.
        self.root = Path(__file__).resolve().parents[1] / 'output/test_runs' / uuid.uuid4().hex
        self.root.mkdir(parents=True)
        self.corpus = fixture(self.root / 'data')
        self.run = self.root / 'run'
        self.quiet = contextlib.redirect_stdout(io.StringIO())
        self.quiet.__enter__()
        m3.audit(self.corpus, self.run)
        m3.prepare(self.corpus, self.run, 1, 9)

    def tearDown(self):
        self.quiet.__exit__(None, None, None)

    def test_audit_and_versions(self):
        d = m3.read_json(self.run / 'audit.json')
        self.assertEqual(d['counts']['publications_loaded'], 10)
        self.assertEqual(d['counts']['elements'], 10)
        self.assertEqual(d['counts']['hierarchy'], 20)
        self.assertEqual(d['counts']['bibtex'], 210)

    def test_manual_not_auto_filled(self):
        rows = list(m3.read_csv(self.run / 'manual_labels.csv'))
        self.assertEqual(len(rows), 105)
        self.assertTrue(all(r['status'] == 'unknown' and not r['matched_arxiv_id'] for r in rows))
        with self.assertRaisesRegex(ValueError, 'GATE B'):
            m3.check_labels(self.corpus, self.run)

    def test_review_save_resumes_and_protects_confirmed(self):
        selection = m3.read_json(self.run / 'selection.json')
        pid = selection['manual'][0]
        html, refs = ui.page(self.corpus, self.run, selection, pid, -1)
        self.assertIn('BibTeX entry', html)
        self.assertIn('2001.00001', html)
        self.assertEqual(len(refs), 2)
        ui.save_decision(self.corpus, self.run, selection, pid, 'key0', '2001.00001', 'unknown', '')
        row = next(r for r in m3.read_csv(self.run / 'manual_labels.csv') if r['publication_id']==pid and r['citation_key']=='key0')
        self.assertEqual((row['status'], row['matched_arxiv_id']), ('matched','2001.00001'))
        with self.assertRaisesRegex(ValueError, 'Confirmed labels are protected'):
            ui.save_decision(self.corpus, self.run, selection, pid, 'key0', 'no_match', 'matched', '')
        with self.assertRaisesRegex(ValueError, 'outside same-publication'):
            ui.save_decision(self.corpus, self.run, selection, pid, 'key1', '2001.99999', 'unknown', '')

    def test_auto_resume(self):
        m3.auto_labels(self.corpus, self.run)
        files = list((self.run / 'auto_parts').glob('*.csv'))
        hashes = [m3.digest(p) for p in files]
        m3.auto_labels(self.corpus, self.run)
        self.assertEqual(hashes, [m3.digest(p) for p in files])
        with self.assertRaises(ValueError):
            m3.check_labels(self.corpus, self.run)

    def test_changed_source_blocked(self):
        selection = m3.read_json(self.run / 'selection.json')
        p = self.corpus.folder(selection['manual'][0]) / 'metadata.json'
        m3.save_json(p, {'title': 'Changed', 'authors': ['Jane']})
        with self.assertRaisesRegex(ValueError, 'Corpus changed'):
            m3.verify_selection(self.corpus, selection)

    def test_duplicate_auto_selection_cannot_inflate_quota(self):
        selection = m3.read_json(self.run / 'selection.json')
        selection['auto'].append(selection['auto'][0])
        with self.assertRaisesRegex(ValueError, 'Duplicate auto'):
            m3.verify_selection(self.corpus, selection)

    def test_missing_selected_fingerprint_rejected(self):
        selection = m3.read_json(self.run / 'selection.json')
        del selection['fingerprints'][selection['auto'][0]]
        with self.assertRaisesRegex(ValueError, 'fingerprint missing'):
            m3.verify_selection(self.corpus, selection)

    def test_auto_unknown_does_not_count(self):
        resolved_labels(self.corpus, self.run)
        selection = m3.read_json(self.run / 'selection.json')
        grouped = m3.label_map(self.corpus, self.run, selection)
        pid = selection['auto'][0]
        first = next(iter(grouped[pid].values()))
        first.update(status='unknown', matched_arxiv_id='')
        qa = m3.quotas(self.corpus, selection, grouped)
        self.assertFalse(qa['passed'])
        self.assertNotIn(pid, qa['auto_complete'])

    def test_manual_unknown_prediction_not_evaluated(self):
        resolved_labels(self.corpus, self.run)
        selection = m3.read_json(self.run / 'selection.json')
        grouped = m3.label_map(self.corpus, self.run, selection)
        qa = m3.quotas(self.corpus, selection, grouped)
        splits = m3.split_publications(selection, qa)
        pid = next(p for p in selection['manual'] if splits[p] == 'test')
        # 21 -> 20 complete labels still satisfies the manual publication quota.
        import csv
        path = self.run / 'manual_labels.csv'
        rows = list(m3.read_csv(path))
        for r in rows:
            if r['publication_id'] == pid and r['citation_key'] == 'key0':
                r['status'] = 'unknown'
        with path.open('w', encoding='utf-8-sig', newline='') as f:
            w = csv.DictWriter(f, fieldnames=m3.LABEL_FIELDS)
            w.writeheader()
            w.writerows(rows)
        m3.train(self.corpus, self.run)
        m3.predict(self.corpus, self.run)
        metrics = m3.read_json(self.run / 'metrics.json')['metrics']
        self.assertEqual(metrics['test/logistic/all']['entries'], 41)
        self.assertEqual(len(list(ex.iter_jsonl(self.run / 'predictions.jsonl'))), 147)

    def test_missing_prediction_rejected(self):
        resolved_labels(self.corpus, self.run)
        m3.train(self.corpus, self.run)
        m3.predict(self.corpus, self.run)
        rows = list(ex.iter_jsonl(self.run / 'predictions.jsonl'))
        with self.assertRaisesRegex(ValueError, 'Incomplete predictions'):
            list(ex.validate_predictions(self.corpus, self.run, rows[:-1]))

    def test_checkpoint_resume(self):
        def factory():
            for _ in range(20):
                yield [1.] * 10, 1
                yield [0.] * 10, 0
        first = m3.fit_stream(factory, epochs=2)
        resumed = m3.fit_stream(factory, epochs=4, initial=first)
        uninterrupted = m3.fit_stream(factory, epochs=4)
        self.assertEqual(resumed['weights'], uninterrupted['weights'])

    def test_duplicate_bibtex_rejected(self):
        p = self.corpus.folder(self.corpus.ids[0]) / 'parsed.json'
        d = m3.read_json(p)
        d['bibtex'].append(d['bibtex'][0])
        m3.save_json(p, d)
        with self.assertRaisesRegex(ValueError, 'Duplicate unified'):
            self.corpus.load(self.corpus.ids[0])

    def test_empty_string_key_preserved_but_null_rejected(self):
        pid = self.corpus.ids[0]
        path = self.corpus.folder(pid) / 'parsed.json'
        d = m3.read_json(path)
        d['bibtex'][0]['citation_key'] = ''
        m3.save_json(path, d)
        self.assertEqual(self.corpus.load(pid)[1][0]['citation_key'], '')
        d['bibtex'][0]['citation_key'] = None
        m3.save_json(path, d)
        with self.assertRaises(ValueError):
            self.corpus.load(pid)

    def test_invalid_label(self):
        resolved_labels(self.corpus, self.run)
        p = self.run / 'manual_labels.csv'
        p.write_text(p.read_text(encoding='utf-8-sig').replace('2001.00001', '2001.99999'), encoding='utf-8-sig')
        with self.assertRaisesRegex(ValueError, 'outside same-publication'):
            m3.check_labels(self.corpus, self.run)

    def test_end_to_end_prediction(self):
        resolved_labels(self.corpus, self.run)
        m3.train(self.corpus, self.run)
        m3.predict(self.corpus, self.run)
        rows = list(ex.iter_jsonl(self.run / 'predictions.jsonl'))
        self.assertEqual(len(rows), 7 * 21)
        self.assertEqual(len(list(ex.validate_predictions(self.corpus, self.run, rows))), len(rows))
        metrics = m3.read_json(self.run / 'metrics.json')['metrics']
        self.assertEqual(metrics['test/logistic/all']['entries'], 42)
        self.assertEqual(metrics['test/logistic/all']['no_match'], 22)
        self.assertAlmostEqual(metrics['test/logistic/all']['mrr_at_5'], 20/42)
        rows[0]['cand_1'] = '2001.99999'
        with self.assertRaisesRegex(ValueError, 'cross-publication'):
            list(ex.validate_predictions(self.corpus, self.run, rows))

    @unittest.skipUnless(importlib.util.find_spec('pyarrow'), 'Optional pyarrow not installed')
    def test_parquet_full_export_qa_and_resume(self):
        resolved_labels(self.corpus, self.run)
        m3.train(self.corpus, self.run)
        m3.predict(self.corpus, self.run)
        # Explicit synthetic contract, NOT a claim about the official M1/M2 schema.
        def f(name, typ='string', nullable=True, source=None):
            return dict(name=name, type=typ, nullable=nullable, source=source or name)
        tables = {
            'papers': [f('arxiv_id', nullable=False, source='citing_arxiv_id'), f('title'), f('authors','list[string]')],
            'references': [f('arxiv_id', source='citing_arxiv_id'), f('reference_id', source='reference_arxiv_id'), f('title')],
            'elements': [f(n) for n in ['element_id','arxiv_id','kind','content']],
            'hierarchy': [f('arxiv_id'),f('version','int64'),f('element_id'),f('parent_id')],
            'bibtex': [f(n, 'list[string]' if n == 'authors' else 'int64' if n == 'year' else 'string') for n in
                       ['arxiv_id','citation_key','entry_type','title','authors','year','doi','journal','url']]}
        path = self.root / 'synthetic_contract.json'
        m3.save_json(path, dict(official_schema_source='SYNTHETIC UNIT TEST ONLY', verified_by='test', tables=tables))
        dest = self.root / 'hf'
        ex.export(self.corpus, self.run, dest, path, 40)
        ex.validate(self.corpus, self.run, dest, path)
        ex.export(self.corpus, self.run, dest, path, 40)
        qa = m3.read_json(dest / 'qa.json')
        self.assertEqual(qa['rows']['predictions'], 147)
        self.assertEqual(qa['rows']['bibtex'], 210)
        self.assertEqual((dest / 'README.md').read_text().count('config_name:'), 6)

    @unittest.skipUnless(importlib.util.find_spec('pyarrow'), 'Optional pyarrow not installed')
    def test_parquet_nullability(self):
        with self.assertRaises(ValueError):
            ex.write_shards([dict(zip(m3.PRED_FIELDS, [None] * 9))], self.root / 'invalid', ex.prediction_schema())


if __name__ == '__main__':
    unittest.main()
