#!/usr/bin/env python3
"""M3 targeted review: BibTeX-embedded arXiv identifiers and 1-gap publications.

SCAN creates review proposals, never labels. APPLY clones the source run, applying
only reviewer-approved decisions. Python 3.10+ standard library + project src/m3.py.
"""
from __future__ import annotations
import argparse
from collections import Counter
import csv
import hashlib
import io
import json
from pathlib import Path
import re
import shutil
import sys
import unicodedata
from zipfile import ZipFile

HERE = Path(__file__).resolve().parent
for directory in (HERE / 'src', HERE.parent / 'src', Path.cwd() / 'src'):
    if (directory / 'm3.py').exists():
        sys.path.insert(0, str(directory))
        break
try:
    import m3
except ImportError:
    m3 = None

ID_RE = re.compile(r'(?i)(?:arxiv\s*:\s*|arxiv\.org/(?:abs|pdf)/|10\.48550/arxiv\.)([a-z][a-z0-9.-]*/\d{7}|\d{4}[.\-]\d{4,5})(?:v\d+)?')
FIELDS = ['publication_id', 'citation_key', 'category', 'suggested_status', 'suggested_id',
          'embedded_ids', 'candidate_count', 'bib_title', 'bib_authors', 'bib_year',
          'candidate_title', 'candidate_authors', 'candidate_year', 'all_candidates',
          'evidence', 'source_auto_sha256', 'source_parsed_sha256', 'source_references_sha256',
          'review_status', 'review_id', 'reviewer', 'review_notes']
LABEL_FIELDS = ['publication_id','citation_key','matched_arxiv_id','status','source','reviewer','confidence','notes']


def digest(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as file:
        for block in iter(lambda: file.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def norm(value):
    value = unicodedata.normalize('NFKD', str(value or ''))
    value = re.sub(r'\\[\"\x27`^~=.][{]?([A-Za-z])[}]?', r'\1', value)
    value = re.sub(r'\\(?:emph|textbf|textit|mathrm)\b', '', value)
    value = ''.join(ch for ch in value.casefold() if not unicodedata.combining(ch))
    return ' '.join(re.sub(r'[^\w\s]', ' ', value).split())


def canonical(value):
    value = str(value or '').strip().lower()
    value = re.sub(r'^arxiv:\s*', '', value)
    value = re.sub(r'v\d+$', '', value)
    value = re.sub(r'^(\d{4})-(\d{4,5})$',r'\1.\2',value)
    return value


def ids_from_embedded(bib):
    authors = bib.get('authors') or []
    text = str(bib.get('title') or '') + ' ' + (' '.join(map(str, authors)) if isinstance(authors,list) else str(authors))
    return sorted({canonical(v) for v in ID_RE.findall(text)})


def normalize_refs(refs):
    result = {}
    for key, record in refs.items():
        ident = canonical(record.get('arxiv_id') or key)
        if ident in result and result[ident] != record:
            raise ValueError('Duplicate conflicting reference: '+ident)
        result[ident] = record
    return result


def author_evidence(bib, cand):
    authors = cand.get('authors') or []
    if isinstance(authors, str): authors = [authors]
    from_bib = norm(str(bib.get('title') or '') + ' ' + ' '.join(map(str, bib.get('authors') or [])))
    tokens = set(from_bib.split())
    for author in authors:
        words = norm(str(author)).split()
        if len(words) > 1 and len(words[-1]) >= 4 and words[-1] in tokens:
            return True
    return False


def make_rows(items, refs_by_pid, one_gap_pids, sha_by_pid):
    result = {}
    for item in items:
        pid, key = item['publication_id'], item['citation_key']
        b = item['bibtex']; refs = refs_by_pid[pid]
        ids = ids_from_embedded(b)
        one_gap = pid in one_gap_pids
        if not ids and not one_gap: continue
        matched = [rid for rid in ids if rid in refs]
        category, status, target = 'ONE_GAP_REVIEW', '', ''
        ev = 'Publication has only 1 unknown; inspect ALL candidates before no_match.' if one_gap else ''
        cand = refs.get(matched[0], {}) if len(ids)==1 and len(matched)==1 else {}
        if ids:
            if len(ids) > 1:
                category='MULTIPLE_EMBEDDED_IDS'; ev='Multiple arXiv IDs embedded in BibTeX; do not infer one target.'
            elif len(matched)==1:
                cand_title = norm(cand.get('title'))
                full_title_in_bib = len(cand_title.split()) >= 5 and cand_title in norm(b.get('title'))
                author_ok = author_evidence(b, cand)
                if full_title_in_bib and author_ok:
                    category='STRONG_EMBEDDED_ID_TITLE_AUTHOR'
                    ev='Explicit embedded arXiv ID exists in same-publication pool; full candidate title appears inside BibTeX title; candidate author surname found in raw citation. Proposal only; not independent truth.'
                else:
                    category='EMBEDDED_ID_IN_POOL_REVIEW'
                    ev='Explicit embedded arXiv ID in pool; title/author not both supported; inspect raw citation and reference.'
                status='matched';target=matched[0]
            else:
                category='EMBEDDED_ID_OUTSIDE_POOL_REVIEW'
                ev='Explicit embedded arXiv ID absent from pool; verify no other candidate matches before no_match.'
        # For 1-gap, retain the full reference pool to make absence review feasible.
        full = json.dumps([{'id':rid,'title':r.get('title'), 'authors':r.get('authors'), 'year':r.get('year')}
                           for rid,r in sorted(refs.items())], ensure_ascii=False) if one_gap else ''
        meta = sha_by_pid.get(pid,{})
        row = dict(publication_id=pid,citation_key=key,category=category,
                   suggested_status=status,suggested_id=target,
                   embedded_ids=';'.join(ids),candidate_count=len(refs),
                   bib_title=b.get('title') or '',bib_authors='; '.join(map(str,b.get('authors') or [])),
                   bib_year=b.get('year') or '',candidate_title=cand.get('title') or '',
                   candidate_authors='; '.join(map(str,cand.get('authors') or [])),
                   candidate_year=cand.get('year') or '',all_candidates=full,evidence=ev,
                   source_auto_sha256=meta.get('auto',''),source_parsed_sha256=meta.get('parsed',''),
                   source_references_sha256=meta.get('references',''),
                   review_status='',review_id=target,reviewer='',review_notes='')
        if (pid,key) in result: raise ValueError('Duplicate key')
        result[(pid,key)] = row
    return sorted(result.values(),key=lambda r: (r['category']!='STRONG_EMBEDDED_ID_TITLE_AUTHOR',
              r['publication_id'],r['citation_key']))


def save_rows(rows, out):
    out = Path(out)
    if out.exists(): raise ValueError(f'Refusing overwrite: {out}')
    out.parent.mkdir(parents=True,exist_ok=True)
    with out.open('w',newline='',encoding='utf-8-sig') as file:
        writer=csv.DictWriter(file,fieldnames=FIELDS,lineterminator='\n')
        writer.writeheader();writer.writerows(rows)
    counts = Counter(row['category'] for row in rows)
    print(json.dumps({'rows':len(rows),'categories':dict(counts),
      'one_gap_rows':sum(bool(r['all_candidates']) for r in rows),
      'reviewed_rows':0,'output':str(out)},indent=2))


def scan_zip(source, out):
    with ZipFile(source) as z:
        items=[json.loads(l) for l in z.read('unknown_entries.jsonl').splitlines() if l.strip()]
        refp = {}
        for name in z.namelist():
            if name.startswith('references/') and name.endswith('.json'):
                refp[Path(name).stem]=normalize_refs(json.loads(z.read(name)))
        counts=Counter(it['publication_id'] for it in items)
        rows=make_rows(items, refp, {pid for pid,c in counts.items() if c==1}, {})
        save_rows(rows,out)


def scan_run(data, run, out):
    if m3 is None: raise ValueError('Cannot import src/m3.py. Place this script in project root.')
    data,run=Path(data),Path(run)
    corpus=m3.Corpus(data)
    selection=m3.read_json(run/'selection.json')
    m3.verify_selection(corpus,selection)
    by_pid={};refs_by_pid={}; sha={};counts=Counter()
    for pid in selection['auto']:
        auto=run/'auto_parts'/(pid+'.csv')
        rows=list(m3.read_csv(auto))
        unknown=[r for r in rows if r['status']=='unknown']
        if not unknown:continue
        _,bib,refs=corpus.load(pid)
        keys={b['citation_key']:b for b in bib}
        assert len(keys)==len(bib)
        sha[pid]={'auto':digest(auto),'parsed':digest(corpus.folder(pid)/'parsed.json'),
                  'references':digest(corpus.folder(pid)/'references.json')}
        refs_by_pid[pid]=refs
        counts[pid]=len(unknown)
        for row in unknown:
            by_pid[(pid,row['citation_key'])]={'publication_id':pid,'citation_key':row['citation_key'],
                  'bibtex':keys[row['citation_key']]}
    result=make_rows(by_pid.values(),refs_by_pid,{pid for pid,n in counts.items() if n==1},sha)
    save_rows(result,out)


def load_rows(path):
    with Path(path).open('r',newline='',encoding='utf-8-sig') as file:
        reader=csv.DictReader(file)
        if not set(FIELDS).issubset(reader.fieldnames or []):raise ValueError('Missing required columns')
        return list(reader)


def write_labels(path, rows):
    temp=path.with_suffix('.csv.temp')
    if temp.exists(): raise ValueError('Leftover temporary file '+str(temp))
    try:
        with temp.open('w',newline='',encoding='utf-8-sig') as f:
            writer=csv.DictWriter(f,fieldnames=LABEL_FIELDS)
            writer.writeheader();writer.writerows(rows)
        temp.replace(path)
    finally:
        if temp.exists():temp.unlink()


def apply_review(reviewed, source, dest, data):
    if m3 is None:raise ValueError('Cannot import src/m3.py. Place this script in project root.')
    source,dest,data=map(lambda p:Path(p).resolve(),(source,dest,data))
    if dest.exists() or dest==source or source in dest.parents or dest in source.parents or data==dest or data in dest.parents:
        raise ValueError('Choose a NEW destination directory, separate from source and data')
    corpus=m3.Corpus(data)
    selection=m3.read_json(source/'selection.json')
    m3.verify_selection(corpus,selection)
    allowed=set(selection['auto'])
    records=load_rows(reviewed); edits={}; seen=set()
    for row in records:
        key=(row['publication_id'],row['citation_key'])
        if key in seen:raise ValueError('Duplicate review row '+str(key))
        seen.add(key)
        status=row['review_status'].strip().lower()
        if status in ('','skip','unknown'):continue
        if status not in ('matched','no_match'):raise ValueError('Invalid status: '+status)
        pid, citation=key
        if pid not in allowed:raise ValueError('Publication not in auto: '+pid)
        reviewer=row['reviewer'].strip();notes=row['review_notes'].strip()
        if not reviewer or len(notes)<15:raise ValueError('Missing reviewer or meaningful evidence notes for '+str(key))
        rid=canonical(row['review_id'])
        if status=='matched' and not rid:raise ValueError('Missing review_id '+str(key))
        if status=='no_match' and rid:raise ValueError('no_match must not carry ID '+str(key))
        auto=source/'auto_parts'/(pid+'.csv')
        if not row['source_auto_sha256']:raise ValueError('File was generated by scan-zip; re-run scan on current source for hash binding')
        if digest(auto)!=row['source_auto_sha256']:raise ValueError('Auto CSV changed since scan: '+pid)
        if digest(corpus.folder(pid)/'parsed.json')!=row['source_parsed_sha256'] or digest(corpus.folder(pid)/'references.json')!=row['source_references_sha256']:
            raise ValueError('Data changed since scan: '+pid)
        _,bib,refs=corpus.load(pid)
        if citation not in {b['citation_key'] for b in bib}:raise ValueError('Unknown citation: '+str(key))
        if status=='matched' and rid not in refs:raise ValueError('Matched ID outside same-publication candidate pool: '+str(key))
        # Only a reviewed decision counts; never turn suggested_status into truth implicitly.
        edits[key]=(status,rid,reviewer,notes)
    if not edits:
        print('No reviewed decisions; source unchanged.')
        return
    by_pid={}
    for (pid,key),decision in edits.items():by_pid.setdefault(pid,{})[key]=decision
    for pid,updates in by_pid.items():
        rows=list(m3.read_csv(source/'auto_parts'/(pid+'.csv')))
        current={r['citation_key']:r for r in rows}
        for key in updates:
            if key not in current or current[key]['status']!='unknown':raise ValueError('Expected unknown source label: '+str((pid,key)))
    dest.parent.mkdir(parents=True,exist_ok=True)
    shutil.copytree(source,dest)
    try:
        # The cloned recovery_evidence/ checkpoint belongs to the previous run.
        # Archive it instead of presenting stale diagnostics or blocking future rescans.
        previous = dest / 'recovery_evidence'
        if previous.exists():
            archived = dest / 'recovery_evidence_from_source'
            if archived.exists():
                raise ValueError('Old recovery evidence archive already exists: '+str(archived))
            previous.rename(archived)
        for pid,updates in by_pid.items():
            p=dest/'auto_parts'/(pid+'.csv')
            rows=list(m3.read_csv(p))
            for r in rows:
                if r['citation_key'] in updates:
                    status,rid,reviewer,notes=updates[r['citation_key']]
                    r.update(status=status, matched_arxiv_id=rid, reviewer=reviewer, confidence='',
                             notes='Human-reviewed decision; '+notes)
            write_labels(p,rows)
        log={'source_run':str(source),'review_csv':str(Path(reviewed).resolve()),'applied':len(edits),
             'statuses':dict(Counter(d[0] for d in edits.values())),
             'warning':'Human review provenance requires independent verification; this script only enforces structural checks.'}
        (dest/'m3_embedded_id_review_log.json').write_text(json.dumps(log,ensure_ascii=False,indent=2),encoding='utf8')
        print(json.dumps({'destination':str(dest),**log},ensure_ascii=False,indent=2))
    except Exception:
        # Never leave a seemingly complete, half-written new run.
        shutil.rmtree(dest)
        raise


def main():
    p=argparse.ArgumentParser(description=__doc__)
    cmd=p.add_subparsers(dest='action',required=True)
    z=cmd.add_parser('scan-zip',help='Analyze old evidence ZIP for preview; not valid for apply')
    z.add_argument('--zip',required=True);z.add_argument('--out',required=True)
    s=cmd.add_parser('scan',help='Generate evidence with hashes bound to current run')
    s.add_argument('--run',required=True);s.add_argument('--data',default='data');s.add_argument('--out',required=True)
    a=cmd.add_parser('apply',help='Clone run and apply ONLY explicitly reviewed rows')
    a.add_argument('--run',required=True);a.add_argument('--data',default='data');a.add_argument('--reviewed',required=True);a.add_argument('--dest',required=True)
    args=p.parse_args()
    try:
        if args.action=='scan-zip':scan_zip(args.zip,args.out)
        elif args.action=='scan':scan_run(args.data,args.run,args.out)
        elif args.action=='apply':apply_review(args.reviewed,args.run,args.dest,args.data)
    except (ValueError,OSError,KeyError,TypeError,AssertionError,UnicodeError,ImportError) as e:
        p.exit(2,'BLOCKED: '+str(e)+'\n')

if __name__=='__main__':main()
