#!/usr/bin/env python3
"""Apply M3 evidence-classified auto silver and explicitly user-reviewed labels.

IMPORTANT: Output remains PROVISIONAL unless externally validated. Never alters
original run/corpus, never changes Gate B, never promotes unknown as no_match.

Run from the project directory containing src/m3.py on Python 3.10+.
"""
from __future__ import annotations
import argparse,collections,csv,json,shutil,sys
from pathlib import Path

FIELDS=['publication_id','citation_key','matched_arxiv_id','status','source','reviewer','confidence','notes']


def load_audit(path):
    with Path(path).open(encoding='utf-8-sig',newline='') as f:
        reader=csv.DictReader(f)
        needed={'publication_id','citation_key','suggested_status','suggested_id','rule',
                'classification_confidence','already_user_approved','manual_status','manual_id',
                'manual_reviewer','manual_notes','audit_reason'}
        if not needed.issubset(reader.fieldnames or []):
            raise ValueError('Missing audit CSV columns: '+','.join(sorted(needed-set(reader.fieldnames or []))))
        rows=list(reader)
    keys=[(r['publication_id'],r['citation_key']) for r in rows]
    if len(rows)!=13628 or len(set(keys))!=13628:
        raise ValueError(f'Expected 13,628 unique original evidence rows; got {len(rows)} rows / {len(set(keys))} unique')
    return rows


def apply_manual_subset(rows, subset_path):
    """Merge reviewer edits from a small priority CSV without touching main audit."""
    bykey={(r['publication_id'],r['citation_key']):r for r in rows}
    with Path(subset_path).open(encoding='utf-8-sig',newline='') as f:
        sub=list(csv.DictReader(f))
    seen=set();num=0
    for item in sub:
        key=(item.get('publication_id',''),item.get('citation_key',''))
        if key in seen:raise ValueError('Duplicate override: '+str(key))
        seen.add(key)
        if key not in bykey:raise ValueError('Override not in original audit: '+str(key))
        original=bykey[key]
        # Overrides affect only the explicit manual decision fields. Other
        # analysis/evidence stays immutable and is never copied from subset.
        edits={k:(item.get(k) or '').strip() for k in
               ('manual_status','manual_id','manual_reviewer','manual_notes')}
        if edits['manual_status'] in ('','unknown'):continue
        if original['manual_status'] in ('matched','no_match') and \
           original['manual_status']!=edits['manual_status']:
            raise ValueError('Cannot change previously confirmed label: '+str(key))
        original.update(edits);num+=1
    return num


def choose_changes(rows, include_silver):
    changes={};stats=collections.Counter()
    for r in rows:
        pid,key=r['publication_id'],r['citation_key']
        ms=r['manual_status'].strip().lower()
        if ms and ms not in ('matched','no_match','unknown'):
            raise ValueError(f'{pid}/{key}: invalid manual_status={ms!r}')
        if ms in ('matched','no_match'):
            reviewer=r['manual_reviewer'].strip()
            notes=r['manual_notes'].strip()
            if not reviewer or len(notes)<20:
                raise ValueError(f'{pid}/{key}: manual approval requires reviewer and >=20-char notes')
            rid=r['manual_id'].strip()
            if (ms=='matched') != bool(rid):raise ValueError(f'{pid}/{key}: manual_id/status mismatch')
            changes[pid,key]=dict(status=ms,rid=rid,reviewer=reviewer,
                                   notes='USER_REVIEW_APPROVED: '+notes,kind='reviewed')
            stats['reviewed_'+ms]+=1
        elif ms=='unknown':
            stats['explicit_manual_skip']+=1
        elif include_silver and r['suggested_status'] in ('matched','no_match') \
             and r['classification_confidence']=='high' and r['already_user_approved']=='no':
            status=r['suggested_status'];rid=r['suggested_id'].strip()
            if (status=='matched') != bool(rid):raise ValueError(f'{pid}/{key}: suggested ID/status mismatch')
            note='SILVER_AUTOMATED_UNVALIDATED: '+r['rule']+'; '+r['audit_reason']
            if r.get('cross_arxiv_id'):
                note+='; cross_ref='+r['cross_arxiv_id']
            changes[pid,key]=dict(status=status,rid=rid,reviewer='',notes=note,kind='silver')
            stats['silver_'+status]+=1
        else:
            stats['unresolved_or_not_approved']+=1
    return changes,stats


def safe_dest(source,dest,data):
    source,dest,data=map(lambda p:Path(p).resolve(),(source,dest,data))
    if not source.is_dir():raise ValueError('Source run does not exist: '+str(source))
    if dest.exists() or dest==source or source in dest.parents or dest in source.parents or dest==data or data in dest.parents:
        raise ValueError('Destination must be a NEW independent directory; never overwrite source or data')
    return source,dest,data


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--run',required=True,type=Path)
    p.add_argument('--csv',required=True,type=Path)
    p.add_argument('--dest',required=True,type=Path)
    p.add_argument('--data',type=Path,default=Path('data'))
    p.add_argument('--reviewed-subset',type=Path,help='Optional small manual-review CSV; only manual fields are merged')
    p.add_argument('--include-silver',action='store_true',help='Include HIGH-EVIDENCE machine-proposed matches/no-matches, tagged SILVER only')
    p.add_argument('--apply',action='store_true',help='Clone source into new run and write labels; otherwise DRY RUN')
    a=p.parse_args()
    source,dest,data=safe_dest(a.run,a.dest,a.data)
    sys.path.insert(0,str(Path.cwd()/'src'))
    import m3
    rows=load_audit(a.csv)
    merged=apply_manual_subset(rows,a.reviewed_subset) if a.reviewed_subset else 0
    edits,stats=choose_changes(rows,a.include_silver)
    selection=m3.read_json(source/'selection.json')
    m3.verify_selection(m3.Corpus(data),selection)
    allowed=set(selection['auto'])
    bypub=collections.defaultdict(dict)
    for (pid,key),v in edits.items():
        if pid not in allowed:raise ValueError('Publication outside auto selection: '+pid)
        bypub[pid][key]=v
    # Preflight all changes against actual source CSV and current candidate pool.
    to_write=collections.defaultdict(dict);skip=collections.Counter()
    for pid,changes in bypub.items():
        old=list(m3.read_csv(source/'auto_parts'/f'{pid}.csv'))
        existing={r['citation_key']:r for r in old}
        if len(existing)!=len(old):raise ValueError('Duplicate source labels: '+pid)
        for key,v in changes.items():
            before=existing.get(key)
            if not before:raise ValueError('Missing citation '+pid+'/'+key)
            if before['status']!='unknown':
                if before['status']==v['status'] and (before.get('matched_arxiv_id') or '')==v['rid']:
                    skip['already_same_'+v['status']]+=1
                    continue
                raise ValueError('Conflicting existing decision: '+pid+'/'+key)
            to_write[pid][key]=v
        if to_write[pid]:
            _,bib,refs=m3.Corpus(data).load(pid)
            if {r['citation_key'] for r in old}!={b['citation_key'] for b in bib}:
                raise ValueError('Source label row mismatch with data: '+pid)
            for key,v in to_write[pid].items():
                if v['status']=='matched' and v['rid'] not in refs:
                    raise ValueError('Matched ID outside current reference pool: '+pid+'/'+key+' -> '+v['rid'])
    newcount=sum(len(p) for p in to_write.values())
    summary={'source':str(source),'dest':str(dest),'dry_run':not a.apply,
             'selected_changes':dict(stats),'subset_manual_merged':merged,'already_applied':dict(skip),
             'new_to_apply':newcount,'publications_modified':sum(bool(x) for x in to_write.values()),
             'scope':'Same-publication arXiv candidate pools, not arXiv-wide verification',
             'warning':'Machine-generated SILVER labels are not independent gold ground truth. Uncertain entries are preserved.'}
    if not a.apply:
        print(json.dumps(summary,ensure_ascii=False,indent=2))
        return
    dest.parent.mkdir(parents=True,exist_ok=True)
    shutil.copytree(source,dest)
    try:
        for name in ('recovery_evidence','recovery_evidence_from_source','recovery_evidence_archived_from_source'):
            p=dest/name
            if p.exists():p.rename(dest/(name+'_historical_do_not_use'))
        for pid,changes in to_write.items():
            if not changes:continue
            path=dest/'auto_parts'/f'{pid}.csv'
            records=list(m3.read_csv(path))
            for rec in records:
                update=changes.get(rec['citation_key'])
                if not update:continue
                rec.update(status=update['status'],matched_arxiv_id=update['rid'],
                           source='auto',reviewer=update['reviewer'],confidence='',notes=update['notes'])
            temp=path.with_suffix('.csv.tmp')
            if temp.exists():raise ValueError('Leftover temp file: '+str(temp))
            with temp.open('w',encoding='utf-8-sig',newline='') as f:
                w=csv.DictWriter(f,fieldnames=FIELDS)
                w.writeheader();w.writerows(records)
            temp.replace(path)
        corpus=m3.Corpus(data)
        report=m3.quotas(corpus,selection,m3.label_map(corpus,dest,selection))
        m3.save_json(dest/'label_qa.json',report)
        summary['result']={'auto_complete':len(report['auto_complete']),
                           'manual_complete':len(report['manual_complete']),
                           'auto_required':report['auto_required'],
                           'unresolved_entries':report['unresolved_entries'],
                           'gate_B_passed':report['passed']}
        (dest/'M3_FULL_AUDIT_APPLY_LOG.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf8')
    except Exception:
        shutil.rmtree(dest)
        raise
    print(json.dumps(summary,ensure_ascii=False,indent=2))

if __name__=='__main__':
    try:main()
    except (OSError,KeyError,TypeError,ValueError,ImportError) as exc:
        sys.exit('BLOCKED: '+str(exc))
