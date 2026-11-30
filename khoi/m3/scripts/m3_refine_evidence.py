"""Offline fixed-pool refinement with immutable evidence and resumable commits."""
import argparse
from collections import Counter
import csv
import hashlib
import io
import json
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
import m3
from m3_matching import Matcher, VERSION, cited_ids, prepared, title_variants, wilson_lower


def encoded_rows(rows):
    buf = io.StringIO(newline='')
    writer = csv.DictWriter(buf, fieldnames=m3.LABEL_FIELDS)
    writer.writeheader()
    writer.writerows(rows)
    return buf.getvalue().encode('utf-8-sig')


def commit_part(path, cp):
    current = m3.digest(path)
    if current == cp['after_sha256']:
        return
    m3.require(current == cp['before_sha256'], f'Labels changed since checkpoint: {path}')
    payload = encoded_rows(cp['rows'])
    m3.require(hashlib.sha256(payload).hexdigest() == cp['after_sha256'], 'Corrupt checkpoint')
    temp = path.with_suffix('.csv.refining')
    if temp.exists():
        m3.require(temp.read_bytes() == payload, f'Inspect interrupted staging file: {temp}')
    else:
        temp.write_bytes(payload)
    m3.require(m3.digest(path) == current, 'Concurrent reviewer change')
    temp.replace(path)


def metrics(rows, cutoff=0):
    known = [r for r in rows if r['truth_status'] != 'unknown']
    proposed = [r for r in known if r['status'] == 'matched' and r['score'] >= cutoff]
    correct = sum(r['truth_status'] == 'matched' and r['truth_id'] == r['matched_arxiv_id'] for r in proposed)
    positives = sum(r['truth_status'] == 'matched' for r in known)
    confusion = Counter(r['truth_status']+'->'+(r['status'] if r['score']>=cutoff else 'unknown') for r in known)
    return dict(entries=len(known), true_matches=positives, proposed_matches=len(proposed),
        correct_matches=correct, false_matches=len(proposed)-correct, missed_true_matches=positives-correct,
        precision=correct/len(proposed) if proposed else None, recall=correct/positives if positives else None,
        coverage=len(proposed)/len(known) if known else 0, wilson95_lower=wilson_lower(correct,len(proposed)), confusion=dict(confusion))


def flags(b, refs, d):
    q, t, ids = prepared(b), d['top'], cited_ids(b)
    doi_hit = any(q['doi'] and q['doi'] == prepared(r)['doi'] for r in refs.values())
    return dict(missing_identifier=not ids and not q['doi'],
        identifier_without_candidate=bool((ids and not ids.intersection(refs)) or (q['doi'] and not doi_hit)),
        low_title_similarity=bool(t) and (t['title_jaccard']<.85 or t['title_sequence']<.94),
        similar_title_author_year_conflict=bool(t) and t['title_jaccard']>=.85 and
            ((bool(q['authors']) and bool(prepared(refs[t['id']])['authors']) and t['author_overlap']==0)
             or (t['year_delta'] is not None and t['year_delta']>3)),
        close_top_scores=len(refs)>1 and d['margin']<.06, empty_candidates=not refs,
        explicit_arxiv_outside_pool=bool(ids) and not ids.intersection(refs),
        missing_citation_metadata=not q['title'] or not q['authors'] or q['year'] is None,
        suspected_parser_shift=len(title_variants(b))>1,
        identifier_conflict=d['reason'] in ('conflicting_identifiers','identifier_metadata_conflict'))


def table_counts(counts, total):
    return {k: dict(count=v, percent=100*v/total if total else 0) for k,v in sorted(counts.items())}


def run(corpus, output, backup, apply=False):
    started = time.monotonic()
    output, backup = output.resolve(), backup.resolve()
    m3.require(backup != output and not backup.is_relative_to(output), 'Backup must be outside run')
    m3.require(not output.is_relative_to(corpus.root.resolve()), 'Output must be outside corpus')
    manifest = {k.replace('\\','/'):v for k,v in m3.read_json(backup/'backup_manifest.json')['sha256'].items()}
    for name, sha in manifest.items():
        m3.require(m3.digest(backup/name)==sha, f'Backup changed: {name}')
    for name in ('selection.json','manual_labels.csv'):
        m3.require(m3.digest(output/name)==manifest[name], f'Protected file changed: {name}')
    selection = m3.read_json(output/'selection.json')
    m3.verify_selection(corpus, selection)
    before_labels = m3.label_map(corpus, backup, selection)
    before = m3.quotas(corpus, selection, before_labels)
    m3.label_map(corpus, output, selection)
    evidence = output/('refinement_v4' if apply else 'refinement_v4_preview')
    signature = dict(version=VERSION, backup=str(backup), selection=manifest['selection.json'],
        code={p.name:m3.digest(p) for p in (ROOT/'src/m3_matching.py',ROOT/'src/m3.py',Path(__file__))})
    if (evidence/'protocol.json').exists():
        previous = m3.read_json(evidence/'protocol.json')
        m3.require(previous==signature or not list((evidence/'parts').glob('*.json')), 'Checkpoint code/inputs changed; use a new evidence version')
        m3.save_json(evidence/'protocol.json', signature)
    else:
        m3.save_json(evidence/'protocol.json', signature)
    manual = []
    for pid in selection['manual']:
        _, bib, refs = corpus.load(pid)
        matcher = Matcher(refs)
        for b in bib:
            truth = before_labels[pid][b['citation_key']]
            manual.append(dict(matcher.decide(b), publication_id=pid, citation_key=b['citation_key'],
                truth_status=truth['status'], truth_id=truth['matched_arxiv_id']))
    evaluation = dict(metrics=metrics(manual), score_cutoffs={str(c):metrics(manual,c) for c in (0,.8,.9,.95,1)},
        per_publication={p:metrics([d for d in manual if d['publication_id']==p]) for p in selection['manual']},
        limitation='Descriptive reuse of labels from only five selected publications; not independent validation. Scores are not probabilities. No threshold tuning in this run.', entries=manual)
    m3.save_json(evidence/'manual_evaluation.json', evaluation)
    reasons, groups, promotions, bc, ac = (Counter() for _ in range(5))
    queue, disagreements, publications = [], [], []
    for i,pid in enumerate(selection['auto'],1):
        target, cp_path = output/'auto_parts'/(pid+'.csv'), evidence/'parts'/(pid+'.json')
        if cp_path.exists():
            cp = m3.read_json(cp_path)
        else:
            m3.require(m3.digest(target)==manifest['auto_parts/'+pid+'.csv'], f'Auto labels changed: {pid}')
            _, bib, refs = corpus.load(pid)
            matcher = Matcher(refs)
            originals = list(m3.read_csv(backup/'auto_parts'/(pid+'.csv')))
            m3.require(len(originals)==len(bib) and {r['citation_key'] for r in originals}=={b['citation_key'] for b in bib}, f'Incomplete coverage: {pid}')
            lookup = {b['citation_key']:b for b in bib}
            rows, decisions = [], []
            for original in originals:
                b = lookup[original['citation_key']]
                d, row = matcher.decide(b), dict(original)
                if original['status']=='unknown' and d['status']=='matched':
                    m3.require(d['matched_arxiv_id'] in refs, 'Invalid proposed target')
                    row.update(status='matched', matched_arxiv_id=d['matched_arxiv_id'], confidence='',
                        notes=f"{VERSION}; {d['reason']}; score={d['score']:.6f}; not a probability")
                rows.append(row)
                decisions.append(dict(d, citation_key=b['citation_key'], original_status=original['status'],
                    original_id=original['matched_arxiv_id'], flags=flags(b,refs,d)))
            cp = dict(before_sha256=m3.digest(target),
                after_sha256=hashlib.sha256(encoded_rows(rows)).hexdigest() if rows!=originals else m3.digest(target), rows=rows, decisions=decisions)
            m3.save_json(cp_path,cp)  # Durable proposal before changing labels.
        if apply:
            commit_part(target,cp)
        for row,d in zip(cp['rows'],cp['decisions']):
            bc[d['original_status']] += 1
            ac[row['status']] += 1
            if d['original_status']=='unknown':
                reasons[d['reason']] += 1
                groups.update(k for k,v in d['flags'].items() if v)
                if row['status']=='matched':
                    promotions[d['reason']] += 1
            item = dict(publication_id=pid,citation_key=d['citation_key'],reason=d['reason'],score=d['score'],margin=d['margin'],
                top_candidates=json.dumps(d['candidates'],ensure_ascii=False),original_status=d['original_status'],original_id=d['original_id'])
            if row['status']=='unknown':
                queue.append(item)
            elif d['original_status']!='unknown' and (d['status'],d['matched_arxiv_id'])!=(row['status'],row['matched_arxiv_id']):
                disagreements.append(item)
        counts = Counter(r['status'] for r in cp['rows'])
        publications.append(dict(publication_id=pid,matched=counts['matched'],no_match=counts['no_match'],unknown=counts['unknown']))
        if i%25==0:
            print(f'Refine {i}/{len(selection["auto"])}; promoted={sum(promotions.values())}; elapsed={time.monotonic()-started:.1f}s',flush=True)
    queue.sort(key=lambda r:(0 if 'conflict' in r['reason'] else 1 if r['reason']=='ambiguous_matches' else 2,-r['score'],r['publication_id'],r['citation_key']))
    def derived_csv(name,rows,fields):
        temp = evidence/(name+'.tmp')
        with temp.open('w',encoding='utf-8-sig',newline='') as f:
            writer = csv.DictWriter(f,fieldnames=fields)
            writer.writeheader()
            writer.writerows(rows)
        temp.replace(evidence/name)
    fields = ['publication_id','citation_key','reason','score','margin','top_candidates','original_status','original_id']
    derived_csv('review_queue.csv',queue,fields)
    derived_csv('preserved_disagreements.csv',disagreements,fields)
    derived_csv('publication_summary.csv',sorted(publications,key=lambda r:(r['unknown'],r['publication_id'])),['publication_id','matched','no_match','unknown'])
    for name in ('selection.json','manual_labels.csv'):
        m3.require(m3.digest(output/name)==manifest[name],f'Protected file changed during run: {name}')
    after = m3.quotas(corpus,selection,m3.label_map(corpus,output,selection)) if apply else None
    if apply:
        m3.require(before['manual_complete']==after['manual_complete'] and before['entries_per_member']==after['entries_per_member'],'Manual quota changed')
    report = dict(applied=apply,version=VERSION,backup=str(backup),before=before,after=after,
        before_statuses=dict(bc),after_statuses=dict(ac),promoted=sum(promotions.values()),promotions=dict(promotions),
        diagnosis_exclusive=table_counts(reasons,bc['unknown']),diagnosis_overlapping=table_counts(groups,bc['unknown']),
        diagnosis_note='Exclusive reasons sum to original unknowns including promoted rows. Flags overlap. Explicit absent ID only proves absence from available candidates. Missing true reference without an identifier is unidentifiable. Parser flags are suspicions.',
        manual_evaluation=evaluation['metrics'],pending_entries=len(queue),pending_publications=sum(r['unknown']>0 for r in publications),
        preserved_disagreements=len(disagreements),no_match_enabled=False,elapsed_seconds=time.monotonic()-started)
    m3.save_json(evidence/'report.json',report)
    m3.save_json(output/('auto_refine_report.json' if apply else 'auto_refine_preview.json'),report)
    print(json.dumps({k:report[k] for k in ('before_statuses','after_statuses','promoted','pending_publications','manual_evaluation')},indent=2),flush=True)
    return report


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--data',type=Path,default=ROOT/'data')
    p.add_argument('--output',type=Path,default=ROOT/'output/m3-review')
    p.add_argument('--backup',type=Path,required=True,help='Full timestamped backup with backup_manifest.json')
    p.add_argument('--apply',action='store_true')
    a = p.parse_args()
    try:
        run(m3.Corpus(a.data),a.output,a.backup,a.apply)
    except (ValueError,OSError,KeyError) as exc:
        print(f'BLOCKED: {exc}',file=sys.stderr)
        sys.exit(2)


if __name__=='__main__':
    main()
