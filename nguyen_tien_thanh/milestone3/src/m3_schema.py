"""Explicit mapping of the course schemas verified on 2026-11-20."""
from pathlib import Path
from m3 import fresh, save_json

BASE = 'https://hcmus-cs-ta.github.io/lab-book/intro-ds/statement/'


def official_contract():
    def f(name, typ='string', nullable=True, source=None, allow_missing=False):
        row = dict(name=name,type=typ,nullable=nullable,source=source or name)
        if allow_missing:
            row['allow_missing'] = True
        return row
    return dict(official_schema_source=[BASE+x+'/' for x in ('crawling','parsing','matching')],
        verified_by='Codex: compared user-supplied schema with official Requirement tables, 2026-11-20; no human verification claimed',
        conventions='Unspecified nullability is nullable. Official int uses Arrow int32; dictionary index width uses int32 (width not prescribed). Predictions retains existing int8 dictionary. No source value imputation.',
        tables=dict(
            papers=[f('arxiv_id',nullable=False,source='citing_arxiv_id'),f('title'),f('authors','list[string]'),
                    f('submission_date'),f('revised_dates','list[string]'),f('venue',allow_missing=True)],
            references=[f('arxiv_id',nullable=False,source='citing_arxiv_id'),f('ref_arxiv_id',nullable=False,source='reference_arxiv_id'),
                        f('ref_title',source='title'),f('ref_authors','list[string]',source='authors'),
                        f('ref_submission_date',source='submission_date'),f('ref_s2_id',source='semantic_scholar_id')],
            elements=[f('element_id',nullable=False),f('arxiv_id',nullable=False),f('kind','dictionary[int32,string]'),f('content')],
            hierarchy=[f('arxiv_id',nullable=False),f('version','int32'),f('element_id',nullable=False),f('parent_id',nullable=False)],
            bibtex=[f('arxiv_id',nullable=False),f('citation_key',nullable=False),f('entry_type','dictionary[int32,string]'),
                    f('title'),f('authors','list[string]'),f('year','int32'),f('doi'),f('journal'),f('url')]))


if __name__=='__main__':
    import argparse
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--output',type=Path,required=True)
    a = p.parse_args()
    fresh(a.output)
    save_json(a.output,official_contract())
