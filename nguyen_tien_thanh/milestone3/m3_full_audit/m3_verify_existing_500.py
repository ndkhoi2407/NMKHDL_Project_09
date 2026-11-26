#!/usr/bin/env python3
"""Read-only structural and metadata audit of ALL 500 auto publications.

Flags questionable existing matched/no_match records. Does NOT adjudicate
accuracy, modify labels or alter Gate B. Requires original project src/m3.py,
src/m3_matching.py and actual `data/` directory.
"""
from __future__ import annotations
import argparse,collections,csv,json,sys
from pathlib import Path


def overlap(a,b):
    a,b=set(a.split()),set(b.split())
    return len(a&b)/len(a|b) if a and b else 0.0


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--run',required=True,type=Path)
    p.add_argument('--out',required=True,type=Path)
    p.add_argument('--data',type=Path,default=Path('data'))
    a=p.parse_args()
    if a.out.exists(): raise ValueError('Choose NEW output directory')
    sys.path.insert(0,str(Path.cwd()/'src'))
    import m3
    from m3_matching import cited_ids,prepared,title_variants,Matcher
    corpus=m3.Corpus(a.data)
    selection=m3.read_json(a.run/'selection.json')
    m3.verify_selection(corpus,selection)
    matched_flags=[];no_match_flags=[];stats=collections.Counter()
    for i,pid in enumerate(selection['auto'],1):
        _,bib,refs=corpus.load(pid)
        bmap={b['citation_key']:b for b in bib}
        lab=list(m3.read_csv(a.run/'auto_parts'/(pid+'.csv')))
        if len(lab)!=len(bib) or {r['citation_key'] for r in lab}!=set(bmap):
            raise ValueError('Label coverage mismatch '+pid)
        rp={rid:prepared(r) for rid,r in refs.items()}
        by_title=collections.defaultdict(list)
        for rid,r in rp.items():
            if r['title']:by_title[r['title']].append(rid)
        for row in lab:
            key=row['citation_key'];b=bmap[key]
            status=row['status'];stats[status]+=1
            if status=='unknown':continue
            ids=cited_ids(b)
            q=prepared(b)
            if status=='matched':
                rid=row['matched_arxiv_id']
                if rid not in refs:raise ValueError('Matched ID missing '+pid+'/'+key)
                r=rp[rid]
                variants=title_variants(b)
                titles=[x for x in variants if x and r['title']]
                title_sim=max((overlap(x,r['title']) for x in titles),default=0)
                author_overlap=bool(q['authors'] & r['authors'])
                dy=abs(q['year']-r['year']) if q['year'] is not None and r['year'] is not None else None
                why=[]
                if ids and rid not in ids:why.append('EXPLICIT_IDENTIFIER_DISAGREES')
                if q['doi'] and r['doi'] and q['doi']!=r['doi']:why.append('DOI_DISAGREES')
                if titles and title_sim<.14 and not author_overlap:why.append('TITLE_AND_AUTHORS_DISAGREE')
                if dy is not None and dy>12 and title_sim<.65:why.append('YEAR_GAP_GT12_WITHOUT_STRONG_TITLE')
                if why:
                    matched_flags.append(dict(publication_id=pid,citation_key=key,status=status,
                        matched_arxiv_id=rid,reasons=';'.join(why),
                        bib_title=b.get('title') or '',ref_title=refs[rid].get('title') or '',
                        title_jaccard=round(title_sim,3),bib_year=b.get('year'),ref_year=refs[rid].get('year'),
                        note='Potential inconsistency only; verify raw metadata before changing label'))
            elif status=='no_match':
                why=[]; hits=sorted(ids&refs.keys())
                if hits:why.append('EXPLICIT_ID_IS_IN_SAME_PUBLICATION_POOL')
                doi_hits=[rid for rid,r in rp.items() if q['doi'] and r['doi'] and q['doi']==r['doi']]
                if doi_hits:why.append('EXACT_DOI_IS_IN_SAME_PUBLICATION_POOL')
                title_hits=[]
                for title in title_variants(b):
                    for rid in by_title.get(title,[]):
                        if len(title.split())>=5 and q['authors'] & rp[rid]['authors']:
                            title_hits.append(rid)
                if title_hits:why.append('EXACT_TITLE_AND_AUTHOR_IN_SAME_POOL')
                if why:
                    no_match_flags.append(dict(publication_id=pid,citation_key=key,status=status,
                        matched_arxiv_id='',reasons=';'.join(why),
                        bib_title=b.get('title') or '',candidate_ids=';'.join(sorted(set(hits+doi_hits+title_hits))),
                        note='Potential false no_match; verify cited identifier/title before changing label'))
            else:raise ValueError('Invalid status '+status)
        if i%100==0:print(f'Audited {i}/500 auto publications',flush=True)
    a.out.mkdir(parents=True,exist_ok=False)
    def save(name,data):
        fields=['publication_id','citation_key','status','matched_arxiv_id','reasons','bib_title',
                'ref_title','title_jaccard','bib_year','ref_year','candidate_ids','note']
        with (a.out/name).open('w',encoding='utf-8-sig',newline='') as f:
            w=csv.DictWriter(f,fieldnames=fields,extrasaction='ignore');w.writeheader();w.writerows(data)
    save('existing_matched_flags.csv',matched_flags)
    save('existing_nomatch_flags.csv',no_match_flags)
    report=dict(scope='All 500 selected auto publications',source=str(a.run),statuses=dict(stats),
                flagged_matched=len(matched_flags),flagged_no_match=len(no_match_flags),
                matched_reasons=dict(collections.Counter(t for r in matched_flags for t in r['reasons'].split(';'))),
                no_match_reasons=dict(collections.Counter(t for r in no_match_flags for t in r['reasons'].split(';'))),
                limitation='Read-only metadata contradiction detector; not a precision estimate or a full independent validation.')
    (a.out/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
    print(json.dumps(report,ensure_ascii=False,indent=2))

if __name__=='__main__':
    try:main()
    except (ValueError,ImportError,OSError,KeyError) as exc:sys.exit('BLOCKED: '+str(exc))
