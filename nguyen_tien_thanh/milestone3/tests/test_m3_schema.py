import unittest
import test_m3
import m3
import m3_export as ex
from m3_schema import official_contract


class SchemaTests(unittest.TestCase):
    setUp = test_m3.IntegrationTests.setUp
    tearDown = test_m3.IntegrationTests.tearDown

    def test_official_mapping_types_and_empty_key(self):
        pa,_ = ex.arrow()
        c = official_contract()
        self.assertEqual(ex.contract_schema(c['tables']['elements']).field('kind').type,pa.dictionary(pa.int32(),pa.string()))
        self.assertEqual(ex.contract_schema(c['tables']['bibtex']).field('year').type,pa.int32())
        self.assertEqual(ex.prediction_schema().names,m3.PRED_FIELDS)
        fields = c['tables']['references']
        row = dict(citing_arxiv_id='2607.00001',reference_arxiv_id='2001.00001',title='Real title',authors=['A'],submission_date=None,semantic_scholar_id='s2')
        projected = ex.project(row,fields)
        self.assertEqual(projected['arxiv_id'],'2607.00001')
        self.assertEqual(projected['ref_arxiv_id'],'2001.00001')
        self.assertEqual(projected['ref_s2_id'],'s2')
        self.assertEqual(ex.project({'citation_key':''},[c['tables']['bibtex'][1]]),{'citation_key':''})
        self.assertIsNone(ex.project({},[c['tables']['papers'][-1]])['venue'])
        with self.assertRaises(ValueError):
            ex.project({},[c['tables']['papers'][0]])

    def test_source_qa_without_labels_or_predictions(self):
        # Enrich ONLY synthetic fixture fields required by the official mapping.
        for pid in self.corpus.ids:
            p = self.corpus.folder(pid)
            m = m3.read_json(p/'metadata.json')
            m.update(submission_date='2020-01-01',revised_dates=['2020-01-01'])
            m3.save_json(p/'metadata.json',m)
            refs = m3.read_json(p/'references.json')
            for r in refs.values():
                r.update(submission_date=None,semantic_scholar_id=None)
            m3.save_json(p/'references.json',refs)
        contract = self.root/'contract.json'
        m3.save_json(contract,official_contract())
        qa = ex.validate_source_schema(self.corpus,self.run,contract,batch_rows=30)
        self.assertTrue(qa['passed'])
        self.assertEqual(qa['tables']['bibtex']['rows'],210)
        self.assertFalse((self.run/'predictions.jsonl').exists())
        self.assertFalse(qa['prediction_data_validated'])
