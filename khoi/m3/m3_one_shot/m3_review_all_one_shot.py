#!/usr/bin/env python3
"""M3 500-auto: one-shot exhaustive diagnostics, one consolidated review CSV,
and a separate evidence-preserving apply step. Python 3.10+, stdlib only.

Scan NEVER changes labels. Apply reads ONLY user-confirmed review_status,
refuses stale source runs, verifies candidate membership, creates a NEW run.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import csv
import hashlib
import json
from pathlib import Path
import shutil
import sys
from zipfile import ZipFile

HERE = Path(__file__).resolve().parent
LABEL_FIELDS = ['publication_id','citation_key','matched_arxiv_id','status','source','reviewer','confidence','notes']
SOURCE_NAME = 'm3-unresolved-evidence-20261121.zip'
AUDIT_NAME = 'm3_MANUAL_ALL_12381_WITH_HINTS.csv'
REVIEW_NAME = 'M3_REVIEW_ALL_12381.csv'


def fail(s): raise ValueError(s)


def read_json(path):
    with Path(path).open(encoding='utf-8-sig') as f:return json.load(f)


def write_json(path, value):
    Path(path).write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')


def read_csv(path):
    with Path(path).open(encoding='utf-8-sig',newline='') as f:
        reader=csv.DictReader(f)
        return list(reader)


def write_csv(path, rows, fields):
    with Path(path).open('w',encoding='utf-8-sig',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=fields,extrasaction='ignore',lineterminator='\n')
        writer.writeheader();writer.writerows(rows)


def sha(path):
    h=hashlib.sha256()
    with Path(path).open('rb') as f:
        for chunk in iter(lambda:f.read(1024*1024),b''):h.update(chunk)
    return h.hexdigest()


def selection_matches(a,b):
    return a == b


def normalize_id(val):
    import re
    v=str(val or '').strip().lower()
    v=re.sub(r'^arxiv:\s*','',v)
    v=re.sub(r'v\d+$','',v)
    v=re.sub(r'^(\d{4})-(\d{4,5})$',r'\1.\2',v)
    return v


def get_run_state(run):
    sel_path=run/'selection.json'
    selection=read_json(sel_path)
    auto=selection['auto']
    if len(auto)!=500 or len(set(auto))!=500:
        fail(f'Expected exactly 500 distinct auto publications, found {len(auto)}')
    hashes={'selection.json':sha(sel_path)}
    manual=run/'manual_labels.csv'
    if not manual.is_file():fail('Missing manual_labels.csv')
    hashes['manual_labels.csv']=sha(manual)
    stats=Counter();unknown={};old_map={};per_pub={}
    for i,pid in enumerate(auto,1):
        path=run/'auto_parts'/f'{pid}.csv'
        if not path.is_file():fail(f'Missing {path}')
        hashes[f'auto_parts/{pid}.csv']=sha(path)
        rows=read_csv(path)
        if not rows:fail(f'Empty labels: {pid}')
        keys=[r['citation_key'] for r in rows]
        if len(keys)!=len(set(keys)):fail(f'Duplicate citation_keys: {pid}')
        n=0
        for r in rows:
            if r['publication_id']!=pid or r['source']!='auto':fail(f'Bad label row in {pid}')
            if r['status'] not in ('matched','no_match','unknown'):fail(f'Invalid status: {pid}/{r["citation_key"]}')
            stats[r['status']]+=1
            if r['status']=='unknown':
                key=(pid,r['citation_key']);unknown[key]=r;n+=1
            else:old_map[(pid,r['citation_key'])]=r
        per_pub[pid]={'total':len(rows),'unknown':n}
    return selection,hashes,stats,unknown,old_map,per_pub


def load_evidence(evidence_zip, required):
    with ZipFile(evidence_zip) as z:
        if z.testzip() is not None:fail('Evidence ZIP CRC failure')
        archived_sel=json.loads(z.read('selection.json'))
        entries={}
        for b in z.read('unknown_entries.jsonl').splitlines():
            if not b.strip():continue
            r=json.loads(b)
            key=(r['publication_id'],r['citation_key'])
            if key in entries:fail('Duplicate evidence key '+str(key))
            entries[key]=r
        if not required.issubset(entries):
            fail(f'{len(required-entries.keys())} unknown entries not present in evidence ZIP; export a fresh evidence ZIP')
        pools={}
        for pid in {k[0] for k in required}:
            n=f'references/{pid}.json'
            if n not in z.namelist():fail(f'Missing candidate pool {n}')
            raw=json.loads(z.read(n))
            pool={}
            for k,ref in raw.items():
                rid=normalize_id(ref.get('arxiv_id') or k)
                if rid in pool and pool[rid]!=ref:fail(f'Conflicting refs {pid}/{rid}')
                pool[rid]=ref
            pools[pid]=pool
    return archived_sel,entries,pools


def normalize_text(x):
    import re,unicodedata
    s=unicodedata.normalize('NFKC',str(x or '')).lower()
    return ' '.join(re.findall(r'[\w]+',s))


def safe_text(x,limit=30000):
    s=str(x if x is not None else '')[:limit]
    # Avoid spreadsheet formula execution from arbitrary BibTeX string fields.
    if s.lstrip().startswith(('=','+','-','@')):return "'"+s
    return s


def issue_diagnosis(old,evidence,pool):
    b=evidence['bibtex']
    authors=b.get('authors') or []
    if isinstance(authors,str):authors=[authors]
    title=normalize_text(b.get('title'))
    explicit=[normalize_id(s) for s in str(old.get('explicit_ids') or '').split(';') if s.strip()]
    flags=[]
    if len(explicit)>1:flags.append('MULTIPLE_ARXIV_IDS')
    if len(explicit)==1:
        flags.append('ARXIV_ID_IN_POOL' if explicit[0] in pool else 'ARXIV_ID_OUTSIDE_POOL')
    if not title:flags.append('NO_BIB_TITLE')
    elif len(title.split())<=2:flags.append('TITLE_TOO_SHORT')
    shifted=[s for s in authors if len(normalize_text(s).split())>=6 and len(str(s))>=35]
    if shifted:flags.append('POSSIBLE_TITLE_IN_AUTHORS')
    year=b.get('year')
    try:yr=int(year)
    except (ValueError,TypeError):yr=None
    if yr is None or not (1800<=yr<=2100):flags.append('INVALID_OR_MISSING_YEAR')
    if not authors:flags.append('NO_BIB_AUTHORS')
    if str(old.get('bib_doi') or '').strip() and not any(ref.get('doi') for ref in pool.values()):
        flags.append('DOI_IN_BIB_BUT_POOL_LACKS_DOI')
    if any(not ref.get('title') or not ref.get('authors') for ref in pool.values()):
        flags.append('CANDIDATE_METADATA_INCOMPLETE')
    if not pool:flags.append('CANDIDATE_POOL_EMPTY')
    jac=float(old.get('max_title_jaccard') or 0)
    if jac>=.75:flags.append('STRONG_TITLE_SIMILARITY')
    elif jac>=.4:flags.append('MEDIUM_TITLE_SIMILARITY')
    else:flags.append('LOW_TITLE_SIMILARITY')
    if str(old.get('any_author_year_agreement') or '').lower()=='yes':flags.append('SOME_AUTHOR_YEAR_OVERLAP')
    hint=old.get('manual_hint') or ''
    groups={
      'CHECK_MULTIPLE_IDENTIFIERS':'ID_CONFLICT',
      'CHECK_ARXIV_ID_AND_POOL':'ARXIV_ID_REVIEW',
      'PARSER_OR_SHORT_TITLE_VERIFY':'PARSER_OR_MISSING_METADATA',
      'POSSIBLE_MATCH_VERIFY_TITLE_AUTHOR_YEAR':'POSSIBLE_MATCH',
      'CHECK_SIMILAR_TITLE':'SIMILAR_TITLE',
      'SAME_AUTHOR_YEAR_DIFFERENT_TITLE_VERIFY':'AUTHOR_YEAR_TITLE_CONFLICT',
      'LIKELY_NO_MATCH_VERIFY_ALL_POOL':'POSSIBLE_NO_MATCH',
    }
    group=groups.get(hint,'OTHER')
    if 'MULTIPLE_ARXIV_IDS' in flags:group='ID_CONFLICT'
    elif 'ARXIV_ID_IN_POOL' in flags or 'ARXIV_ID_OUTSIDE_POOL' in flags:group='ARXIV_ID_REVIEW'
    elif 'NO_BIB_TITLE' in flags or 'TITLE_TOO_SHORT' in flags or 'POSSIBLE_TITLE_IN_AUTHORS' in flags:
        group='PARSER_OR_MISSING_METADATA'
    draft='';draft_id=''
    if group=='POSSIBLE_NO_MATCH':draft='no_match'
    elif group in ('POSSIBLE_MATCH','SIMILAR_TITLE') and str(old.get('best_author_overlap'))=='yes' and jac>=.65:
        draft='matched';draft_id=old.get('best_candidate_id') or ''
        if normalize_id(draft_id) not in pool: draft='';draft_id=''
    if group=='ARXIV_ID_REVIEW' and len(explicit)==1 and explicit[0] not in pool:
        # ID absence is evidence only about this local pool, not all arXiv.
        draft='no_match';draft_id=''
    if group=='ID_CONFLICT':draft='';draft_id=''
    actions={
       'ID_CONFLICT':'Compare all arXiv IDs and exact DOI; resolve conflicting IDs before deciding.',
       'ARXIV_ID_REVIEW':'Check embedded arXiv ID, candidate membership, title, authors and year.',
       'PARSER_OR_MISSING_METADATA':'Inspect BibTeX raw authors/title and original reference; recover shifted title.',
       'POSSIBLE_MATCH':'Check candidate ID against full title, author names, year and identifiers.',
       'SIMILAR_TITLE':'Verify whether similar-title candidate is truly the same work.',
       'AUTHOR_YEAR_TITLE_CONFLICT':'Same author/year does not imply same article; compare original title.',
       'POSSIBLE_NO_MATCH':'Review ALL same-publication candidates; only then confirm no_match.',
       'OTHER':'Examine BibTeX and entire local candidate pool.'
    }
    return group,flags,draft,draft_id,actions[group]


def candidate_details(old,pool):
    try: top=json.loads(old.get('top_candidates') or '[]')
    except (ValueError,TypeError):top=[]
    details=[]
    for item in top[:5]:
        rid=normalize_id(item.get('id'))
        ref=pool.get(rid,{})
        author=ref.get('authors') or []
        if isinstance(author,list):author='; '.join(map(str,author))
        details.append(f"{rid} [title={ref.get('title') or item.get('title') or ''}; authors={author}; year={ref.get('year','')}; doi={ref.get('doi','')}; jac={item.get('jac','')}; sim={item.get('seq','')}]")
    return safe_text(' || '.join(details),28000)


def scan(args):
    run=Path(args.run).resolve();out=Path(args.out).resolve()
    audit=Path(args.audit or HERE/AUDIT_NAME).resolve()
    ez=Path(args.evidence or HERE/SOURCE_NAME).resolve()
    if not run.is_dir() or not audit.is_file() or not ez.is_file():fail('Run/audit/evidence not found; see README')
    if out.exists():fail(f'Output exists; select NEW directory: {out}')
    if run==out or run in out.parents or out in run.parents:fail('Scan output must be outside source run')
    if (Path.cwd()/'data').resolve()==out or (Path.cwd()/'data').resolve() in out.parents:fail('Scan output must NOT be inside corpus data')
    sel,hashes,stats,unknown,old,per_pub=get_run_state(run)
    archived_sel,entries,pools=load_evidence(ez,set(unknown))
    if not selection_matches(sel,archived_sel):fail('Current selection differs from evidence ZIP; do not use stale evidence')
    prior={}
    for item in read_csv(audit):
        key=(item.get('publication_id'),item.get('citation_key'))
        if key in prior:fail('Duplicate audit entry '+str(key))
        prior[key]=item
    if not set(unknown).issubset(prior):fail('Some current unknown entries missing from precomputed audit')
    rows=[];groups=Counter();flags_ctr=Counter();suggest_ctr=Counter()
    issue_by_pub=defaultdict(Counter)
    for idx,(pid,key) in enumerate(sorted(unknown,key=lambda x:(per_pub[x[0]]['unknown'],x[0],x[1])),1):
        item=prior[pid,key];e=entries[pid,key];pool=pools[pid]
        if e['publication_id']!=pid or e['citation_key']!=key:fail(f'Evidence mismatch {pid}/{key}')
        group,flags,draft,draft_id,action=issue_diagnosis(item,e,pool)
        groups[group]+=1;flags_ctr.update(flags);issue_by_pub[pid][group]+=1
        if draft:suggest_ctr[draft]+=1
        preview=item.get('top_candidates') or '[]'
        row=dict(priority=idx,publication_id=pid,citation_key=key,
                 remaining_in_publication=per_pub[pid]['unknown'],issue_group=group,error_flags=';'.join(flags),
                 review_hint=item.get('manual_hint',''),
                 proposed_status=draft,proposed_id=draft_id,
                 approval_state='NOT_VERIFIED',needs_check=action,
                 bib_title=safe_text(e['bibtex'].get('title','')),
                 bib_authors=safe_text('; '.join(map(str,e['bibtex'].get('authors') or [])) if isinstance(e['bibtex'].get('authors'),list) else e['bibtex'].get('authors') or ''),
                 bib_year=e['bibtex'].get('year') or '',bib_doi=safe_text(e['bibtex'].get('doi')),
                 bib_journal=safe_text(e['bibtex'].get('journal')),
                 bib_url=safe_text(e['bibtex'].get('url')),
                 explicit_arxiv_ids=item.get('explicit_ids',''),
                 candidate_count=len(pool),
                 best_candidate_id=item.get('best_candidate_id',''),
                 best_candidate_title=safe_text(item.get('best_candidate_title')),
                 best_candidate_authors=safe_text(item.get('best_candidate_authors')),
                 best_candidate_year=item.get('best_candidate_year',''),
                 title_jaccard=item.get('max_title_jaccard',''),
                 title_similarity=item.get('max_title_text_similarity',''),
                 author_year_agree=item.get('any_author_year_agreement',''),
                 top_five_candidates=candidate_details(item,pool),
                 previous_audit_reason=safe_text(item.get('audit_reason','')),
                 review_status='',review_id='',reviewer='',review_notes='')
        rows.append(row)
        if idx%3000==0:print(f'  scanned {idx}/{len(unknown)}',flush=True)
    # Detect evidence review opportunities while preserving one master CSV.
    pubs=[]
    for pid in sel['auto']:
        p=per_pub[pid]
        pubs.append(dict(publication_id=pid,total=p['total'],unknown=p['unknown'],
                         complete_now='yes' if p['unknown']==0 else 'no',
                         problems='; '.join(f'{k}:{v}' for k,v in issue_by_pub[pid].most_common()),
                         next_action='no review needed' if p['unknown']==0 else 'verify all remaining rows'))
    pubs.sort(key=lambda x:(x['unknown']==0,x['unknown'],x['publication_id']))
    manual_stats=Counter(r['status'] for r in read_csv(run/'manual_labels.csv'))
    report={'source_run':str(run),'review_file':REVIEW_NAME,'auto_total_publications':len(sel['auto']),
            'auto_complete_before':sum(p['unknown']==0 for p in per_pub.values()),
            'auto_incomplete_before':sum(p['unknown']>0 for p in per_pub.values()),
            'auto_label_status_counts':dict(stats),'manual_status_counts':dict(manual_stats),
            'auto_unknown_scanned':len(rows),'issue_groups':dict(groups),
            'overlapping_error_flags':dict(flags_ctr),'unverified_proposal_counts':dict(suggest_ctr),
            'verified_new_labels':0,
            'note':'ALL proposed_status values are heuristics, NOT approved truth; review_status intentionally blank. No labels are changed by scan.',
            'metadata_scope':'Crawled same-publication arXiv candidate pools; not arXiv-wide verification'}
    manifest={'run':str(run),'run_sha256':hashes,'audit_sha256':sha(audit),'evidence_sha256':sha(ez),
              'expected_review_keys_sha256':hashlib.sha256('\n'.join(f'{r["publication_id"]}\t{r["citation_key"]}' for r in rows).encode()).hexdigest(),
              'expected_unknown':len(rows)}
    out.mkdir(parents=True)
    write_csv(out/REVIEW_NAME,rows,list(rows[0]) if rows else [])
    write_csv(out/'PUBLICATION_PROGRESS.csv',pubs,list(pubs[0]))
    write_json(out/'report.json',report)
    write_json(out/'source_manifest.json',manifest)
    write_csv(out/'ISSUE_GROUPS.csv',[dict(issue_group=k,rows=v) for k,v in groups.most_common()],['issue_group','rows'])
    print(json.dumps({'output':str(out),'unknown_processed':len(rows),'complete_before':report['auto_complete_before'],
                      'incomplete':report['auto_incomplete_before'],'issue_groups':dict(groups),
                      'review_csv':str(out/REVIEW_NAME),'labels_changed':0},ensure_ascii=False,indent=2))


def apply(args):
    run=Path(args.run).resolve();review_dir=Path(args.review_dir).resolve();dest=Path(args.dest).resolve()
    if not run.exists() or not review_dir.exists():fail('Missing run or review directory')
    if dest.exists():fail('Destination already exists; use a NEW dest directory')
    if dest==run or run in dest.parents or dest in run.parents:fail('Destination must be separate from source run')
    if dest==review_dir or review_dir in dest.parents or dest in review_dir.parents:fail('Destination must be separate from review files')
    data=Path(args.data).resolve()
    if dest==data or data in dest.parents:fail('Destination must NOT be inside corpus data')
    manifest=read_json(review_dir/'source_manifest.json')
    if manifest['run']!=str(run):fail('Source run differs from scan manifest; re-scan')
    sel,hashes,stats,unknown,other,per_pub=get_run_state(run)
    if hashes!=manifest['run_sha256']:fail('Run files changed since scan; re-scan or use correct run')
    rows=read_csv(review_dir/REVIEW_NAME)
    if len(rows)!=manifest['expected_unknown']:fail('Review rows count changed')
    keys=[(r['publication_id'],r['citation_key']) for r in rows]
    if len(set(keys))!=len(keys) or set(keys)!=set(unknown):fail('Review rows/keys changed')
    reviewed={};count=Counter();bad=[]
    for r in rows:
        pid,key=r['publication_id'],r['citation_key']
        state=(r.get('review_status') or '').strip().lower()
        if state in ('','unknown'):continue
        if state not in ('matched','no_match'):bad.append((pid,key,'Invalid review_status'));continue
        rid=normalize_id(r.get('review_id'))
        reviewer=(r.get('reviewer') or '').strip()
        note=(r.get('review_notes') or '').strip()
        if not reviewer or len(note)<12:bad.append((pid,key,'Require reviewer and >=12-character specific evidence note'));continue
        if (state=='matched')!=bool(rid):bad.append((pid,key,'review_id must be set only for matched'));continue
        reviewed[(pid,key)]={'status':state,'rid':rid,'reviewer':reviewer,'notes':note};count[state]+=1
    if bad:fail('Invalid reviewed rows (first 5): '+str(bad[:5])+'; total='+str(len(bad)))
    # Verify candidate membership from the frozen evidence ZIP AND current raw corpus on apply.
    evidence=Path(args.evidence or HERE/SOURCE_NAME)
    if not evidence.is_file() or sha(evidence)!=manifest['evidence_sha256']:
        fail('Evidence ZIP missing or changed')
    zipped_sel,entries,pools=load_evidence(evidence,set(reviewed))
    if zipped_sel!=sel:fail('Selected publications changed')
    for (pid,key),v in reviewed.items():
        if v['status']=='matched' and v['rid'] not in pools[pid]:
            fail(f'REJECT matched ID outside same-publication pool: {pid}/{key}: {v["rid"]}')
    summary={'source':str(run),'destination':str(dest),'dry_run':not args.apply,
             'confirmed_matched':count['matched'],'confirmed_no_match':count['no_match'],
             'total_changes':len(reviewed),'still_unknown':len(unknown)-len(reviewed),
             'note':'Only review_status set by human is applied; unreviewed proposals remain unknown.'}
    if not args.apply:
        print(json.dumps(summary,ensure_ascii=False,indent=2));return
    if not reviewed:fail('No reviewed decisions in CSV; nothing to apply')
    sys.path.insert(0,str(Path.cwd()/'src'))
    import m3
    # Verify existing selected files match original fingerprints before any mutation.
    corpus=m3.Corpus(Path(args.data))
    m3.verify_selection(corpus,sel)
    # Verify membership against current corpus for each modified publication.
    for pid in {k[0] for k in reviewed}:
        _,_,refs=corpus.load(pid)
        for (p,key),v in reviewed.items():
            if p==pid and v['status']=='matched' and v['rid'] not in refs:
                fail(f'Review matched ID not in CURRENT corpus: {pid}/{key}/{v["rid"]}')
    dest.parent.mkdir(parents=True,exist_ok=True)
    shutil.copytree(run,dest)
    try:
        bypub=defaultdict(dict)
        for (pid,key),v in reviewed.items():bypub[pid][key]=v
        for pid,changes in bypub.items():
            path=dest/'auto_parts'/f'{pid}.csv'
            labels=read_csv(path)
            for row in labels:
                item=changes.get(row['citation_key'])
                if not item:continue
                if row['status']!='unknown':fail(f'Race: original status not unknown {pid}/{row["citation_key"]}')
                row.update(status=item['status'],matched_arxiv_id=item['rid'],source='auto',
                           reviewer=item['reviewer'],confidence='',notes='HUMAN_VERIFIED_AFTER_FULL_REVIEW: '+item['notes'])
            tmp=path.with_suffix('.csv.tmp')
            write_csv(tmp,labels,LABEL_FIELDS)
            tmp.replace(path)
        qa=m3.quotas(corpus,sel,m3.label_map(corpus,dest,sel))
        m3.save_json(dest/'label_qa.json',qa)
        summary['result']={'auto_complete':len(qa['auto_complete']),
                           'manual_complete':len(qa['manual_complete']),
                           'unresolved_total':qa['unresolved_entries'],
                           'gate_B_passed':qa['passed']}
        write_json(dest/'M3_ONESHOT_APPLY_REPORT.json',summary)
    except Exception:
        shutil.rmtree(dest)
        raise
    print(json.dumps(summary,ensure_ascii=False,indent=2))


def main():
    p=argparse.ArgumentParser(description=__doc__)
    sub=p.add_subparsers(dest='command',required=True)
    s=sub.add_parser('scan',help='ONE command: scan all current unknowns, write unified review CSV and issue reports')
    s.add_argument('--run',required=True);s.add_argument('--out',required=True)
    s.add_argument('--audit',default=None);s.add_argument('--evidence',default=None)
    a=sub.add_parser('apply',help='DRY RUN by default; --apply writes only reviewed rows into NEW run')
    a.add_argument('--run',required=True);a.add_argument('--review-dir',required=True);a.add_argument('--dest',required=True)
    a.add_argument('--data',default='data');a.add_argument('--evidence',default=None);a.add_argument('--apply',action='store_true')
    args=p.parse_args()
    try:
        if args.command=='scan':scan(args)
        else:apply(args)
    except (ValueError,OSError,KeyError,ImportError,TypeError) as e:
        sys.exit('BLOCKED: '+str(e))


if __name__=='__main__':main()
