"""Apply verified empty-pool no_match; validate nonempty rejection separately."""
import argparse
from collections import Counter
import csv
import hashlib
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))
import m3
from m3_matching import Matcher
from m3_nomatch import verify_empty_pool, reject_proposal, reject_metrics
from m3_refine_evidence import commit_part, encoded_rows


def run(corpus, output, backup):
    started = time.monotonic()
    m3.require(not output.resolve().is_relative_to(corpus.root.resolve()),'Output inside corpus')
    m3.require(backup.resolve()!=output.resolve() and not backup.resolve().is_relative_to(output.resolve()),'Backup inside run')
    manifest = {k.replace('\\','/'):v for k,v in m3.read_json(backup/'backup_manifest.json')['sha256'].items()}
    for name in ('manual_labels.csv','selection.json'):
        m3.require(m3.digest(backup/name)==manifest[name] and m3.digest(output/name)==manifest[name],f'Protected labels changed: {name}')
    selection = m3.read_json(output/'selection.json')
    m3.verify_selection(corpus,selection)
    before_labels = m3.label_map(corpus,backup,selection)
    before = m3.quotas(corpus,selection,before_labels)
    m3.label_map(corpus,output,selection)
    dest = output/'nomatch_evidence'
    signature = dict(backup=str(backup.resolve()),selection=manifest['selection.json'],manual=manifest['manual_labels.csv'],
        references_status=m3.digest(corpus.root/'references_status.json'),
        code={p.name:m3.digest(p) for p in (Path(__file__),ROOT/'src/m3_nomatch.py',ROOT/'src/m3_matching.py')})
    if (dest/'protocol.json').exists():
        m3.require(m3.read_json(dest/'protocol.json')==signature,'No-match checkpoint inputs/code changed')
    else:
        m3.save_json(dest/'protocol.json',signature)
    # Fixed publication split for rule development/validation, without training.
    splits = m3.split_publications(selection,dict(manual_complete=selection['manual'],auto_complete=selection['auto']))
    manual = []
    for pid in selection['manual']:
        _,bib,refs = corpus.load(pid)
        for b in bib:
            truth = before_labels[pid][b['citation_key']]
            manual.append(dict(publication_id=pid,citation_key=b['citation_key'],partition=splits[pid],
                truth_status=truth['status'],reject_proposal=reject_proposal(b,refs)))
    metrics = {part:reject_metrics([r for r in manual if part=='all' or r['partition']==part]) for part in ('train','valid','test','all')}
    # Inherited minimum precision-evidence standard, fixed before evaluation.
    enabled = all(metrics[p]['proposed']>=30 and metrics[p]['wilson95_precision_lower']>=.9 and metrics[p]['false_no_match']==0 for p in ('train','valid'))
    evaluation = dict(metrics=metrics,enabled=enabled,entries=manual,
        policy='At least 30 proposals and Wilson95 precision lower >=0.9 with zero false-no-match in BOTH development and validation publications; test not used to enable.',
        limitation='Existing manual labels were examined previously; not a new independent sample. Request a new stratified human review sample before claiming generalization.')
    m3.save_json(dest/'false_no_match_validation.json',evaluation)
    empty_evidence,queue,promoted,counts = [],[],Counter(),Counter()
    for i,pid in enumerate(selection['auto'],1):
        path = output/'auto_parts'/(pid+'.csv')
        old_path = backup/'auto_parts'/(pid+'.csv')
        m3.require(m3.digest(old_path)==manifest['auto_parts/'+pid+'.csv'],'Backup auto file changed')
        _,bib,refs = corpus.load(pid)
        originals = list(m3.read_csv(old_path))
        m3.require(len(originals)==len(bib) and {r['citation_key'] for r in originals}=={b['citation_key'] for b in bib},'Incomplete labels')
        verification = None
        if not refs:
            try:
                verification = verify_empty_pool(corpus,pid)
            except (ValueError,OSError,KeyError,TypeError) as exc:
                verification = dict(publication_id=pid,verified=False,reason=str(exc),matrix_shape=[len(bib),0])
            empty_evidence.append(verification)
        cp_path = dest/'parts'/(pid+'.json')
        if cp_path.exists():
            cp = m3.read_json(cp_path)
            m3.require(cp['empty_verification']==verification,'Empty-pool evidence changed since checkpoint')
        else:
            m3.require(m3.digest(path)==manifest['auto_parts/'+pid+'.csv'],'Auto labels changed since backup')
            lookup = {b['citation_key']:b for b in bib}
            rows = []
            for original in originals:
                row,b = dict(original),lookup[original['citation_key']]
                reason = ''
                if original['status']=='unknown':
                    if verification and verification['verified']:
                        reason = 'verified_empty_candidate_pool'
                    elif refs and enabled and reject_proposal(b,refs):
                        reason = 'validated_identifier_and_metadata_exclusion'
                if reason:
                    row.update(status='no_match',matched_arxiv_id='',confidence='',notes=reason+'; scope=crawled_same_publication_arxiv_pool')
                rows.append(row)
            cp = dict(before_sha256=m3.digest(path),after_sha256=hashlib.sha256(encoded_rows(rows)).hexdigest() if rows!=originals else m3.digest(path),rows=rows,empty_verification=verification)
            m3.save_json(cp_path,cp)
        commit_part(path,cp)
        matcher = Matcher(refs)
        labels = {r['citation_key']:r for r in cp['rows']}
        for old,row in zip(originals,cp['rows']):
            if old['status']!='unknown':
                m3.require(old==row,'Confirmed label overwritten')
            elif row['status']=='no_match':
                promoted[row['notes'].split(';')[0]] += 1
            counts[row['status']] += 1
        for b in bib:
            if labels[b['citation_key']]['status']!='unknown':
                continue
            d = matcher.decide(b)
            proposal = reject_proposal(b,refs)
            queue.append(dict(publication_id=pid,citation_key=b['citation_key'],reason=d['reason'],
                reject_proposal=proposal,score=d['score'],margin=d['margin'],best_id=d['top'].get('id',''),
                review_needed='Independent human confirmation of absent identifier AND all candidate exclusions' if proposal else
                    'Check identifiers, title/author/year and parser fields; low similarity alone is insufficient'))
        if i%50==0:
            print(f'No-match {i}/{len(selection["auto"])}; promoted={sum(promoted.values())}; {time.monotonic()-started:.1f}s',flush=True)
    after = m3.quotas(corpus,selection,m3.label_map(corpus,output,selection))
    for name in ('manual_labels.csv','selection.json'):
        m3.require(m3.digest(output/name)==manifest[name],f'Protected file changed: {name}')
    m3.verify_selection(corpus,selection)
    m3.require(m3.digest(corpus.root/'references_status.json')==signature['references_status'],'Reference ledger changed')
    m3.save_json(dest/'empty_pools.json',dict(publications=empty_evidence,verified=sum(r['verified'] for r in empty_evidence),
        verified_entries=sum(r['matrix_shape'][0] for r in empty_evidence if r['verified']),
        semantics='m x 0 has m label rows and zero candidate pairs; no reference exists within this persisted candidate pool'))
    queue.sort(key=lambda r:(not r['reject_proposal'], 'conflict' not in r['reason'],r['reason']!='ambiguous_matches',-r['score']))
    temp = dest/'review_queue.csv.tmp'
    fields = ['publication_id','citation_key','reason','reject_proposal','score','margin','best_id','review_needed']
    with temp.open('w',encoding='utf-8-sig',newline='') as f:
        writer = csv.DictWriter(f,fieldnames=fields)
        writer.writeheader()
        writer.writerows(queue)
    temp.replace(dest/'review_queue.csv')
    # A NEW review sample outside the manual pool, with no invented truth.
    # Keep an existing human-edited sample byte-identical during resume.
    sample_path = dest/'independent_review_sample.csv'
    if not sample_path.exists():
        import random
        rng = random.Random(selection['seed'])
        strata = {}
        for row in queue:
            strata.setdefault(('reject_proposal' if row['reject_proposal'] else row['reason']),[]).append(row)
        sample = []
        per_pub = Counter()
        for reason,rows in sorted(strata.items()):
            rng.shuffle(rows)
            chosen = 0
            for row in rows:
                if chosen>=20:
                    break
                if per_pub[row['publication_id']]>=3:
                    continue
                sample.append(dict(row,review_status='unknown',review_reference_id='',reviewer='',review_notes=''))
                per_pub[row['publication_id']] += 1
                chosen += 1
        m3.write_csv(sample_path,fields+['review_status','review_reference_id','reviewer','review_notes'],sample)
    bc = Counter(r['status'] for pid in selection['auto'] for r in before_labels[pid].values())
    report = dict(before=before,after=after,before_statuses=dict(bc),after_statuses=dict(counts),promoted=dict(promoted),
        pending_entries=len(queue),nonempty_proposals=sum(r['reject_proposal'] for r in queue),
        nonempty_reject_enabled=enabled,manual_sha256=manifest['manual_labels.csv'],selection_sha256=manifest['selection.json'],
        confirmed_auto_preserved=sum(r['status']!='unknown' for pid in selection['auto'] for r in before_labels[pid].values()),
        elapsed_seconds=time.monotonic()-started)
    m3.save_json(dest/'before_after.json',report)
    print(dict(before=dict(bc),after=dict(counts),auto_complete=len(after['auto_complete']),passed=after['passed']),flush=True)
    return report


if __name__=='__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--data',type=Path,default=ROOT/'data')
    p.add_argument('--output',type=Path,default=ROOT/'output/m3-review')
    p.add_argument('--backup',type=Path,required=True)
    a = p.parse_args()
    try:
        run(m3.Corpus(a.data),a.output,a.backup)
    except (ValueError,OSError,KeyError) as exc:
        print(f'BLOCKED: {exc}',file=sys.stderr)
        sys.exit(2)
