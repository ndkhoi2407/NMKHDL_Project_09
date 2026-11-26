#!/usr/bin/env python3
"""M3 exhaustive *local candidate pool* audit, not external arXiv search.

Reads the portable evidence ZIP with BibTeX for unknown citations and all
per-publication reference pools. Does NOT mutate any project data or label runs.
Strict evidence rules generate reproducible, explicitly non-gold SILVER
proposals. Every other citation stays needs_human_review.
"""
from __future__ import annotations
import argparse, collections, csv, json, re, unicodedata
from pathlib import Path
from urllib.parse import unquote
from zipfile import ZipFile
try:
    from rapidfuzz import fuzz
    def ratio(a,b): return fuzz.ratio(a,b)/100.0
except ImportError:
    from difflib import SequenceMatcher
    def ratio(a,b): return SequenceMatcher(None,a,b,autojunk=False).ratio()

GREEK = dict(zip('αβγδεζηθικλμνξοπρστυφχψω',
                'alpha beta gamma delta epsilon zeta eta theta iota kappa lambda mu nu xi omicron pi rho sigma tau upsilon phi chi psi omega'.split()))
TEX_GREEK = re.compile(r'\\(alpha|beta|gamma|delta|epsilon|zeta|eta|theta|iota|kappa|lambda|mu|nu|xi|omicron|pi|rho|sigma|tau|upsilon|phi|chi|psi|omega)\b')
TEX_FONT = re.compile(r'\\(?:textit|textbf|emph|mathrm|textsuperscript|textrm|em|bf|it|rm|mathcal|mathbb)\b')
NOISE = set('the and with from into to for that this their they were are was has have on in of at by via using based a an its new study survey paper analysis method methods approach approaches towards toward revisiting novel efficient learning modeling model models results practical'.split())
BAD_TITLES = {'', 'int', 'comput', 'proc', 'article', 'online', 'report', 'unpublished', 'arxiv', 'preprint', 'et al', 'journal', 'in press', 'nature', 'conference', 'thesis'}
ID_RE=re.compile(r'(?i)(?:arxiv\s*:\s*|arxiv\.org/(?:abs|pdf)/|10\.48550/arxiv\.)([a-z][a-z0-9.-]*/\d{7}|\d{4}[.\-]\d{4,5})(?:v\d+)?')
ID_FULL=re.compile(r'(?i)(?:\b)(?:arxiv\s*:\s*|arxiv\.org/(?:abs|pdf)/|10\.48550/arxiv\.)([a-z][a-z0-9.-]*/\d{7}|\d{4}[.\-]\d{4,5})(?:v\d+)?')


def canonical_id(s):
    s=str(s or '').strip().casefold()
    s=re.sub(r'^arxiv\s*:\s*','',s)
    s=re.sub(r'v\d+$','',s)
    s=re.sub(r'^(\d{4})[-.](\d{4,5})$',r'\1.\2',s)
    return s


def title_norm(s):
    s=unicodedata.normalize('NFKC',str(s or ''))
    s=TEX_GREEK.sub(lambda m:' '+m.group(1)+' ',s)
    s=''.join(' '+GREEK[c]+' ' if c in GREEK else c for c in s.casefold())
    s=re.sub(r'\\["\'`^~=.]\s*\{?([A-Za-z])\}?',r'\1',s)
    s=TEX_FONT.sub(' ',s)
    s=unicodedata.normalize('NFKD',s)
    s=''.join(c for c in s if not unicodedata.combining(c))
    s=re.sub(r'\\[a-zA-Z]+',' ',s)
    return ' '.join(re.findall(r'[a-z0-9]+',s.casefold()))


def signature(s):
    t=set(title_norm(s).split())
    return t, {w for w in t if w not in NOISE and len(w)>2}


def author_tokens(names):
    if not names:return set()
    if isinstance(names,str):names=[names]
    res=set()
    for name in names:
        s=str(name).strip()
        words=title_norm(s).split()
        if not words or len(words)>6:continue # often a shifted title; not an author
        if any(x.isdigit() for x in words):continue
        key=title_norm(s.split(',')[0]).split() if ',' in s else words
        if not key:continue
        last=key[-1]
        if last not in NOISE and len(last)>=3 and last not in {'collaboration','etal','other','others'}:
            res.add(last)
    return res


def author_words_all(b):
    names=b.get('authors') or []
    s=' '.join(str(x) for x in names) if isinstance(names,list) else str(names)
    return set(title_norm(s).split())


def candidate_titles(b):
    primary=title_norm(b.get('title'))
    out=[]
    if primary and len(primary)>3:out.append(('title',primary))
    authors=b.get('authors') or []
    if isinstance(authors,str):authors=[authors]
    # M2 often shifted title into one authors element; allow it as an alternate
    # especially when the primary is short, a journal name, or page numbers.
    for a in authors:
        t=title_norm(a)
        words=t.split()
        if len(words)>=5 and len(words)<=32 and len(t)>=26 and sum(len(x)>2 for x in words)>=4:
            out.append(('authors_title_shift',t))
    if not out:out=[('missing','')]
    return list(dict(((kind,s),(kind,s)) for kind,s in out).values())


def doi_norm(x):
    s=unquote(str(x or '')).strip('{} ').casefold()
    s=re.sub(r'^(?:doi:|https?://(?:dx\.)?doi\.org/)\s*','',s)
    return s if re.fullmatch(r'10\.\d{4,9}/\S+',s) else ''


def cited_ids(b):
    ids=set()
    for field in ['title','authors','url','eprint','doi','note','journal']:
        val=b.get(field) or ''
        if isinstance(val,list):val=' '.join(map(str,val))
        txt=unquote(str(val))
        for x in ID_FULL.findall(txt): ids.add(canonical_id(x))
        if field=='eprint' and re.fullmatch(r'(?:\d{4}[.-]\d{4,5}|[a-z][a-z0-9.-]*/\d{7})(?:v\d+)?',txt,re.I):ids.add(canonical_id(txt))
    return ids


def yr(x):
    s=str(x or '')
    return int(s) if s.isdigit() and 1800<=int(s)<=2100 else None


def ref_prep(ref):
    title=title_norm(ref.get('title'))
    all_t, key=signature(title)
    return dict(title=title,tokens=all_t,key=key,authors=author_tokens(ref.get('authors')),
                year=yr(ref.get('year')),doi=doi_norm(ref.get('doi')))


def check_entry(e, refs):
    b=e['bibtex']; ids=cited_ids(b)
    b_year=yr(b.get('year')); b_doi=doi_norm(b.get('doi')); b_auth=author_tokens(b.get('authors'))
    all_b_author_words=author_words_all(b)
    raw_blob=title_norm(str(b.get('title') or '')+' '+' '.join(map(str,b.get('authors') or [])))
    titles=candidate_titles(b)
    good_titles=[(k,s,*signature(s)) for k,s in titles if len(s.split())>=4]
    max_tokens=max((len(x[3]) for x in good_titles),default=0)
    seen=[]; valid_refs={}
    for rid,r in refs.items():
        rr=ref_prep(r); valid_refs[rid]=rr
        best=(0.0,0.0,'',0.0)
        for k,s,tokens,key in good_titles:
            jac=len(key & rr['key'])/len(key | rr['key']) if key and rr['key'] else 0.0
            # Fuzzy phrase matching as secondary audit check (not sole match proof).
            seq=ratio(s,rr['title']) if s and rr['title'] else 0.0
            if (jac,seq)>best[:2]:best=(jac,seq,k,len(key))
        jac,seq,kind,keys=best
        auth=b_auth & rr['authors']
        # Embedded author surname is weaker than properly parsed author metadata.
        embedded_auth={s for s in rr['authors'] if s in all_b_author_words and len(s)>=4}
        dy=abs(b_year-rr['year']) if b_year is not None and rr['year'] is not None else None
        doi_hit=bool(b_doi and rr['doi'] and b_doi==rr['doi'])
        rid_hit=rid in ids
        title_part=bool(len(rr['title'].split())>=5 and rr['title'] in raw_blob)
        seen.append(dict(rid=rid,jac=jac,seq=seq,kind=kind,title_keys=keys,auth=bool(auth),auth_count=len(auth),
                         embedded_auth=bool(embedded_auth), embedded_count=len(embedded_auth),year_delta=dy,
                         doi_hit=doi_hit,rid_hit=rid_hit,title_part=title_part))
    seen.sort(key=lambda p:(-max(p['jac'],p['seq']*.54),-p['seq'],-p['auth_count'],p['rid']))
    best=seen[0] if seen else {}
    byid={r['rid']:r for r in seen}
    id_hits=[r for r in seen if r['rid_hit']]
    doi_hits=[r for r in seen if r['doi_hit']]
    score_best=max((r['jac'] for r in seen),default=0)
    seq_best=max((r['seq'] for r in seen),default=0)
    auth_close=any((r['auth'] or r['embedded_count']>=2) and r['year_delta'] is not None and r['year_delta']<=3 for r in seen)
    plausible=any((r['jac']>=.35 and r['seq']>=.52) or
                  (r['seq']>=.80 and r['title_keys']>=4) or
                  (r['auth'] and r['year_delta'] is not None and r['year_delta']<=3 and r['jac']>=.15)
                  for r in seen)
    match=[]
    # Explicit identifier: still require corroboration, as embedded IDs sometimes
    # refer to other works inside the same malformed citation.
    if len(ids)==1 and len(id_hits)==1 and len(doi_hits)<=1:
        cand=id_hits[0]
        doi_conflict=b_doi and valid_refs[cand['rid']]['doi'] and b_doi!=valid_refs[cand['rid']]['doi']
        title_corrob=(cand['jac']>=.75 and cand['seq']>=.65) or cand['title_part']
        author_corrob=cand['auth'] or cand['embedded_auth']
        year_compatible=cand['year_delta'] is None or cand['year_delta']<=3
        if not doi_conflict and title_corrob and author_corrob and year_compatible:
            match.append(('match_explicit_id_with_title_author',cand))
        elif not doi_conflict and cand['title_part'] and author_corrob and cand['year_delta'] is None:
            match.append(('match_embedded_id_full_title_and_author',cand))
    if len(doi_hits)==1 and (not ids or doi_hits[0]['rid'] in ids):
        cand=doi_hits[0]
        if (cand['jac']>=.65 and cand['seq']>=.63 and (cand['auth'] or cand['embedded_auth'])) or \
           (cand['jac']>=.90 and cand['seq']>=.90 and (cand['year_delta'] is None or cand['year_delta']<=3)):
            match.append(('match_doi_title_consistent',cand))
    # Exact unique title + authors + year, not title-only.
    for cand in seen:
        if cand['jac']<.96 or cand['seq']<.92 or cand['title_keys']<4:continue
        if not (cand['auth'] or cand['embedded_auth']):continue
        if cand['year_delta'] is not None and cand['year_delta']>3:continue
        if ids and len(ids)==1 and cand['rid'] not in ids:continue
        if b_doi and valid_refs[cand['rid']]['doi'] and b_doi!=valid_refs[cand['rid']]['doi']:continue
        competitors=[x for x in seen if x['rid']!=cand['rid'] and x['jac']>=.87 and x['seq']>=.88]
        if competitors:continue
        match.append(('match_unique_exact_title_author_year',cand))
        break
    if match:
        rule,cand=match[0]
        status='matched';target=cand['rid']; confidence='high'; reason=rule
    else:
        # Detect empty pool robustly from evidence (not expected in this ZIP).
        # For automatic negative inference, do NOT trust a title recovered
        # from malformed authors fields; leave those to reviewer even if the
        # recovered string appears unrelated to every candidate.
        primary=title_norm(b.get('title'))
        _,primary_keys=signature(primary)
        strong_query=bool(len(primary.split())>=5 and len(primary_keys)>=4 and
                          (b_year is not None or b_doi))
        author_defined=len(b_auth)>=1
        unambiguous_outside=len(ids)==1 and not id_hits and not doi_hits
        outside_supported=(not plausible and score_best<.32 and not auth_close)
        if not seen and strong_query:
            status='no_match';target='';confidence='high';reason='no_match_empty_candidate_pool'
        elif unambiguous_outside and outside_supported:
            status='no_match';target='';confidence='high';reason='no_match_explicit_id_absent_full_pool'
        elif strong_query and author_defined and not ids and not doi_hits and len(seen)>=1 and score_best<.13 and seq_best<.59 and not auth_close:
            # Tight dissimilarity over ALL references; high-confidence rule-based
            # exclusion, still NOT independently verified ground truth.
            status='no_match';target='';confidence='high';reason='no_match_full_pool_title_author_year_exclusion'
        else:
            status='unknown';target='';confidence='review';reason='insufficient_evidence_or_possible_candidate'
    best_title=refs.get(best.get('rid'),{}).get('title','') if best else ''
    best_authors=refs.get(best.get('rid'),{}).get('authors',[]) if best else []
    best_year=refs.get(best.get('rid'),{}).get('year','') if best else ''
    return dict(publication_id=e['publication_id'],citation_key=e['citation_key'],
                suggested_status=status,suggested_id=target,rule=reason,classification_confidence=confidence,
                already_user_approved='no',source_original_status=e.get('original_label',{}).get('status',''),
                candidate_count=len(refs),explicit_ids=';'.join(sorted(ids)),bib_title=b.get('title') or '',
                bib_authors='; '.join(map(str,b.get('authors') or [])),bib_year=b.get('year') or '',bib_doi=b.get('doi') or '',
                title_variant_sources=';'.join(k for k,s in titles if s),
                max_title_jaccard=round(score_best,4),max_title_text_similarity=round(seq_best,4),
                any_author_year_agreement='yes' if auth_close else 'no',plausible_candidate='yes' if plausible else 'no',
                best_candidate_id=best.get('rid',''),best_candidate_title=best_title,
                best_candidate_authors='; '.join(best_authors) if isinstance(best_authors,list) else str(best_authors),
                best_candidate_year=best_year,
                best_title_jaccard=round(best.get('jac',0),4),best_title_text_similarity=round(best.get('seq',0),4),
                best_author_overlap='yes' if best.get('auth') else 'no',best_year_delta=best.get('year_delta',''),
                top_candidates=json.dumps([dict(id=r['rid'],title=refs[r['rid']].get('title'),year=refs[r['rid']].get('year'),
                                                jac=round(r['jac'],3),seq=round(r['seq'],3),author_overlap=r['auth'],
                                                year_delta=r['year_delta']) for r in seen[:5]],ensure_ascii=False),
                audit_reason=(f'Checked {len(refs)} same-publication candidates; '
                              f'best title jac={score_best:.3f}, max text similarity={seq_best:.3f}, '
                              f'author+year overlap={auth_close}; explicit IDs={sorted(ids)}; '
                              f'not an external arXiv-wide verification'),
                manual_status='',manual_id='',manual_reviewer='',manual_notes='')



def global_ref_index(refs_by_pid):
    # Cross-publication reference metadata may resolve the cited paper ID even
    # when that ID is absent from the CURRENT citing publication's pool.
    records={}; appearances=collections.defaultdict(set)
    for pid,pool in refs_by_pid.items():
        for rid,r in pool.items():
            records[rid]=r
            appearances[rid].add(pid)
    prepared={}; postings=collections.defaultdict(set)
    for rid,r in records.items():
        title=title_norm(r.get('title'))
        toks,keys=signature(title)
        if len(toks)<4 or len(keys)<3:continue
        prepared[rid]=dict(title=title,keys=keys,authors=author_tokens(r.get('authors')),
                           year=yr(r.get('year')))
        for tok in keys:postings[tok].add(rid)
    return prepared,postings,appearances,records


def global_cross_check(e,local_refs,index):
    records,postings,appearances,raw_refs=index
    b=e['bibtex'];auth=author_tokens(b.get('authors'));author_words=author_words_all(b)
    b_year=yr(b.get('year')); ids=cited_ids(b)
    if len(ids)>1:return None # A single citation cannot be assigned two competing IDs.
    hits=[]
    for kind,t in candidate_titles(b):
        words,keys=signature(t)
        if len(words)<4 or len(keys)<3:continue
        lookup=collections.Counter()
        for tok in keys:
            for rid in postings.get(tok,()):lookup[rid]+=1
        for rid,common in lookup.items():
            r=records[rid]
            if common<max(2,int(.82*min(len(keys),len(r['keys'])))):continue
            jac=len(keys&r['keys'])/len(keys|r['keys'])
            if jac<.90:continue
            seq=ratio(t,r['title'])
            if seq<.91:continue
            au=bool(auth&r['authors']) or any(a in author_words and len(a)>=4 for a in r['authors'])
            dy=abs(b_year-r['year']) if b_year is not None and r['year'] is not None else None
            if not au or (dy is not None and dy>3):continue
            if ids and rid not in ids:continue
            hits.append((jac,seq,rid,kind,dy))
    if not hits:return None
    hits.sort(reverse=True)
    best=hits[0]
    # Small margin or duplicates mean a same-title ambiguity: abstain.
    competing={x[2] for x in hits if x[0]>=best[0]-.07 and x[1]>=best[1]-.07}
    if len(competing)!=1:return None
    rid=best[2]
    relation='matched' if rid in local_refs else 'no_match'
    return dict(suggested_status=relation,suggested_id=rid if relation=='matched' else '',
                rule='cross_corpus_unique_title_author_year_ID_'+('inside_pool' if relation=='matched' else 'outside_pool'),
                classification_confidence='high',cross_arxiv_id=rid,
                cross_title=raw_refs[rid].get('title',''),cross_source_publications=';'.join(sorted(appearances[rid])),
                cross_title_jaccard=round(best[0],4),cross_title_similarity=round(best[1],4))

def run(source, output, approved_csv=None):
    output=Path(output);output.mkdir(parents=True,exist_ok=True)
    approved={}
    if approved_csv:
        with open(approved_csv,encoding='utf-8-sig',newline='') as f:
            for r in csv.DictReader(f):
                if r['review_status'] in ('matched','no_match'):
                    approved[(r['publication_id'],r['citation_key'])]=r
    with ZipFile(source) as z:
        meta=json.loads(z.read('summary.json'))
        refs={}
        for name in z.namelist():
            if name.startswith('references/') and name.endswith('.json'):
                pid=Path(name).stem
                pool={}
                for k,v in json.loads(z.read(name)).items():
                    key=canonical_id(v.get('arxiv_id') or k)
                    if key in pool and pool[key]!=v: raise ValueError('Conflicting duplicated reference '+str((pid,key)))
                    pool[key]=v
                refs[pid]=pool
        cross_index=global_ref_index(refs)
        entries=(json.loads(x) for x in z.read('unknown_entries.jsonl').splitlines() if x.strip())
        decisions=[];count=0
        for e in entries:
            pid=e['publication_id']; key=e['citation_key'];count+=1
            r=check_entry(e,refs[pid]);
            cross=global_cross_check(e,refs[pid],cross_index)
            r.update(cross_arxiv_id='',cross_title='',cross_source_publications='',cross_title_jaccard='',cross_title_similarity='')
            if cross and (r['suggested_status']=='unknown' or
                          (r['suggested_status']==cross['suggested_status'] and
                           (r['suggested_status']=='no_match' or r['suggested_id']==cross['suggested_id']))):
                r.update(cross)
            elif cross and r['suggested_status']!='unknown':
                # Two methods disagree: leave for manual adjudication instead of voting.
                r.update(suggested_status='unknown',suggested_id='',rule='conflicting_local_and_global_evidence',
                         classification_confidence='review',cross_arxiv_id=cross['cross_arxiv_id'])
            if (pid,key) in approved:
                a=approved[(pid,key)]
                r.update(suggested_status=a['review_status'],suggested_id=canonical_id(a['review_id']),
                         rule='previously_user_approved_from_50',classification_confidence='user_approved',
                         already_user_approved='yes',manual_status=a['review_status'],manual_id=canonical_id(a['review_id']),
                         manual_reviewer=a['reviewer'],manual_notes=a['review_notes'])
            decisions.append(r)
            if count%3000==0:print('Audited',count,flush=True)
        if count!=meta['auto_unknown_exported']:raise ValueError('Count mismatch with ZIP summary')
    if len(approved)!=50: raise ValueError(f'Expected 50 approved labels, got {len(approved)}')
    if sum(r['already_user_approved']=='yes' for r in decisions)!=50:raise ValueError('Approved keys missing in evidence')
    decisions.sort(key=lambda r:(r['already_user_approved']=='yes',r['suggested_status']!='matched',
                                  r['suggested_status']!='no_match',r['publication_id'],r['citation_key']))
    fields=list(decisions[0]);main=output/'m3_full_13628_audit.csv'
    with main.open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=fields,lineterminator='\n');w.writeheader();w.writerows(decisions)
    todo=[r for r in decisions if r['already_user_approved']=='no']
    from collections import Counter
    c=Counter(r['suggested_status'] for r in todo)
    rules=Counter(r['rule'] for r in todo)
    pubneed=Counter(r['publication_id'] for r in todo if r['suggested_status']=='unknown')
    old_unknown=Counter(r['publication_id'] for r in todo)
    complete_from_new=sum(pid not in pubneed for pid in old_unknown)
    todo.sort(key=lambda r:(pubneed[r['publication_id']],r['publication_id'],r['suggested_status']!='unknown',
                            -r['max_title_jaccard']))
    def csvsave(name,rows):
        with (output/name).open('w',encoding='utf-8-sig',newline='') as f:
            w=csv.DictWriter(f,fieldnames=fields,lineterminator='\n');w.writeheader();w.writerows(rows)
    csvsave('m3_unresolved_after_50_all_13578.csv',todo)
    csvsave('m3_high_evidence_auto_proposals.csv',[r for r in todo if r['suggested_status'] in ('matched','no_match')])
    csvsave('m3_NEED_MANUAL_REVIEW.csv',[r for r in todo if r['suggested_status']=='unknown'])
    pubrows=[]
    for pid in sorted(old_unknown):
        p=[r for r in todo if r['publication_id']==pid]
        cc=Counter(r['suggested_status'] for r in p)
        pubrows.append(dict(publication_id=pid,previous_unknown=len(p),strong_match=cc['matched'],
                            strong_no_match=cc['no_match'],manual_needed=cc['unknown'],
                            can_complete_by_high_evidence='yes' if cc['unknown']==0 else 'no'))
    pubrows.sort(key=lambda x:(x['manual_needed'],x['previous_unknown'],x['publication_id']))
    with (output/'m3_publications_priority.csv').open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(pubrows[0]),lineterminator='\n');w.writeheader();w.writerows(pubrows)
    report=dict(source_zip=str(source),scope='ALL UNKNOWN IN 445 AUTO PUBS (not rerun 55 existing auto-complete)',
                unknowns_before_50=13628,user_approved_50=50,remaining=13578,
                auto_suggestions=dict(c),rules=dict(rules),
                completed_before=55,estimated_after_50=65,projected_after_high_evidence=65+complete_from_new,
                candidate_checked=13628,
                limitations=['Only compares locally persisted per-publication arXiv candidate pools, not the whole arXiv.',
                             'Machine-assisted no_match and matched are not independently human-validated.',
                             'Rules are deliberately conservative, unresolved cases are NOT auto-filled.'],
                manual_remaining=c['unknown'])
    (output/'m3_full_audit_report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(report,ensure_ascii=False,indent=2))
    return report

if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('--zip',required=True)
    p.add_argument('--confirmed',required=True)
    p.add_argument('--out',required=True)
    a=p.parse_args()
    run(a.zip,a.out,a.confirmed)
