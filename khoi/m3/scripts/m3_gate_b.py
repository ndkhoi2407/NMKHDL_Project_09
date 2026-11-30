"""Reproducible offline GATE B experiment; refuses to overwrite any run."""
import argparse
from collections import Counter
import json
from pathlib import Path
import shutil
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
import m3
from m3_matching import Matcher, VERSION, no_match_gate, wilson_lower


def metrics(rows):
    known = [r for r in rows if r['truth_status'] != 'unknown']
    proposed = [r for r in known if r['status'] == 'matched']
    correct = sum(r['truth_status'] == 'matched' and r['matched_arxiv_id'] == r['truth_id'] for r in proposed)
    positives = sum(r['truth_status'] == 'matched' for r in known)
    negatives = sum(r['truth_status'] == 'no_match' for r in known)
    nm = [r for r in known if r['status'] == 'no_match']
    nc = sum(r['truth_status'] == 'no_match' for r in nm)
    return dict(entries=len(known), true_matches=positives, true_no_matches=negatives,
                proposed_matches=len(proposed), correct_matches=correct, false_matches=len(proposed)-correct,
                precision=correct/len(proposed) if proposed else None,
                recall=correct/positives if positives else None,
                precision_wilson95_lower=wilson_lower(correct, len(proposed)),
                proposed_no_matches=len(nm), no_match_precision=nc/len(nm) if nm else None,
                no_match_recall=nc/negatives if negatives else None,
                abstentions=sum(r['status'] == 'unknown' for r in known))


def run(a):
    source, dest = a.source.resolve(), a.dest.resolve()
    m3.require(not dest.exists(), 'Destination exists: choose a new --dest (source labels are protected)')
    m3.require(not dest.is_relative_to(a.data.resolve()) and not dest.is_relative_to(source), 'Destination must be outside corpus/source run')
    corpus = m3.Corpus(
    a.data,
    prefix=a.prefix,
    start=a.start,
    end=a.end,
)
    selection = m3.read_json(source / 'selection.json')
    m3.verify_selection(corpus, selection)
    labels = m3.label_map(corpus, source, selection)
    before = m3.quotas(corpus, selection, labels)
    # Fix publication splits exactly as downstream training would, before evaluation.
    splits = m3.split_publications(selection, dict(before, auto_complete=selection['auto']))
    original_hashes = {str(p.relative_to(source)): m3.digest(p) for p in source.rglob('*') if p.is_file()}
    dest.mkdir(parents=True)
    for name in ('manual_labels.csv', 'manual_labels-backup.csv', 'manual_entries.csv', 'manual_candidates.csv', 'audit.json', 'audit.md', 'migration.json'):
        if (source / name).exists():
            shutil.copy2(source / name, dest / name)
    # Archive all old automatic decisions, including machine-only decisions being recomputed.
    shutil.copytree(source / 'auto_parts', dest / 'source_auto_parts')
    m3.save_json(dest / 'source_selection.json', selection)
    m3.save_json(dest / 'protocol.json', dict(version=VERSION, manual_splits={p:splits[p] for p in selection['manual']},
        rules='Fixed before evaluation; no tuning on valid/test; all-124 aggregate is descriptive, not independent test',
        no_match='Explicit absent arXiv ID AND all candidate titles present AND max token Jaccard<0.2; enabled only with train n>=30 and Wilson95 lower>=0.9',
        scores='Ranking scores are not calibrated probabilities; train-only rule reliability reported separately'))
    manual = []
    for pid in selection['manual']:
        _, bib, refs = corpus.load(pid)
        matcher = Matcher(refs)
        for b in bib:
            truth = labels[pid][b['citation_key']]
            d = matcher.decide(b)
            d.update(publication_id=pid, citation_key=b['citation_key'], partition=splits[pid],
                     truth_status=truth['status'], truth_id=truth['matched_arxiv_id'])
            manual.append(d)
    gate = no_match_gate([d for d in manual if d['partition'] == 'train' and d['truth_status'] != 'unknown'])
    for d in manual:
        if gate['enabled'] and d['no_match_proposal']:
            d.update(status='no_match', reason='validated_explicit_absent_id')
    evaluation = {part: metrics([d for d in manual if part == 'all' or d['partition'] == part]) for part in ('train', 'valid', 'test', 'all')}
    reliability = {}
    for reason in sorted({d['reason'] for d in manual if d['status'] == 'matched'}):
        reliability[reason] = metrics([d for d in manual if d['partition'] == 'train' and d['reason'] == reason])
    m3.save_json(dest / 'manual_evaluation.json', dict(metrics=evaluation, no_match_gate=gate, train_rule_reliability=reliability, entries=manual))
    print('Manual evaluation:', json.dumps(evaluation), flush=True)
    print('No-match validation:', json.dumps(gate), flush=True)
    audit = m3.read_json(source / 'audit.json')
    eligible = {r['publication_id'] for r in audit['publications'] if r['publication_id'] not in selection['manual']
                and r['bibtex'] > 0 and r['references'] > 0 and r['reference_status'] == 'ok'}
    summaries, original_diagnostics, all_reasons = [], [], Counter()
    review_fields = ['publication_id', 'citation_key', 'reason', 'best_id', 'score', 'margin', 'title_jaccard', 'author_overlap', 'year_delta']
    import csv
    with (dest / 'review_queue_all.csv').open('w', encoding='utf-8-sig', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=review_fields)
        writer.writeheader()
        for i, pid in enumerate(corpus.ids, 1):
            if pid in selection['manual']:
                continue
            _, bib, refs = corpus.load(pid)
            matcher = Matcher(refs)
            rows, reasons, old_reasons = [], Counter(), Counter()
            for b in bib:
                d = matcher.decide(b, allow_no_match=gate['enabled'])
                old = labels.get(pid, {}).get(b['citation_key'])
                if old and old['status'] == 'unknown':
                    old_reasons[d['reason']] += 1
                row = dict(publication_id=pid, citation_key=b['citation_key'], matched_arxiv_id=d['matched_arxiv_id'],
                           status=d['status'], source='auto', reviewer='', confidence='',
                           notes=f"{VERSION}; {d['reason']}; ranking_score={d['score']:.6f}; not a probability")
                # Never alter a human-confirmed automatic row either.
                if old and old['reviewer'] and old['status'] != 'unknown':
                    row = dict(old)
                rows.append(row)
                if row['status'] == 'unknown':
                    reasons[d['reason']] += 1
                    t = d['top']
                    writer.writerow(dict(publication_id=pid, citation_key=b['citation_key'], reason=d['reason'],
                        best_id=t.get('id', ''), score=d['score'], margin=d['margin'],
                        title_jaccard=t.get('title_jaccard', ''), author_overlap=t.get('author_overlap', ''), year_delta=t.get('year_delta', '')))
            m3.write_csv(dest / 'pool_parts' / (pid + '.csv'), m3.LABEL_FIELDS, rows)
            counts = Counter(r['status'] for r in rows)
            summaries.append(dict(publication_id=pid, eligible=pid in eligible, bibtex=len(bib), references=len(refs),
                matched=counts['matched'], no_match=counts['no_match'], unknown=counts['unknown'], reasons=dict(reasons),
                complete=bool(bib) and not counts['unknown']))
            all_reasons.update(reasons)
            if pid in selection['auto']:
                original_diagnostics.append(dict(publication_id=pid, original_unknown=sum(old_reasons.values()),
                    original_unknown_diagnosis=dict(old_reasons), new_unknown=counts['unknown'], new_reasons=dict(reasons)))
            if i % 100 == 0:
                print(f'Scan {i}/{len(corpus.ids)}; complete eligible={sum(r["complete"] and r["eligible"] for r in summaries)}', flush=True)
    # Select by measured remaining review effort, but keep the full 4,995 denominator.
    choices = sorted((r for r in summaries if r['eligible']), key=lambda r: (not r['complete'], r['unknown'], -r['matched'], r['publication_id']))
    quota = m3.auto_quota(len(corpus.ids), len(selection['manual']), selection['members'])
    m3.require(len(choices) >= quota, 'Not enough eligible publications; denominator must not shrink')
    selected = [r['publication_id'] for r in choices[:quota]]
    new_selection = dict(selection, auto=selected, auto_required=quota)
    new_selection['fingerprints'] = {pid: corpus.fingerprint(pid) for pid in selection['manual'] + selected}
    m3.save_json(dest / 'selection.json', new_selection)
    (dest / 'auto_parts').mkdir()
    for pid in selected:
        shutil.copy2(dest / 'pool_parts' / (pid + '.csv'), dest / 'auto_parts' / (pid + '.csv'))
    after = m3.quotas(corpus, new_selection, m3.label_map(corpus, dest, new_selection))
    same_pool = dict(selection)
    # Compute same-pool result from generated parts without changing the selected run.
    same_grouped = dict(labels)
    for pid in selection['auto']:
        same_grouped[pid] = {r['citation_key']:r for r in m3.read_csv(dest / 'pool_parts' / (pid+'.csv'))}
    same_qa = m3.quotas(corpus, same_pool, same_grouped)
    m3.save_json(dest / 'original_pool_diagnostics.json', original_diagnostics)
    m3.write_csv(dest / 'publication_summary.csv', ['publication_id','eligible','bibtex','references','matched','no_match','unknown','complete'],
                 ({k:v for k,v in r.items() if k != 'reasons'} for r in summaries))
    m3.save_json(dest / 'pool_diagnostics.json', summaries)
    with (dest / 'review_queue_all.csv').open(encoding='utf-8-sig', newline='') as f:
        m3.write_csv(dest / 'review_queue.csv', review_fields, (r for r in csv.DictReader(f) if r['publication_id'] in set(selected)))
    m3.require(all(m3.digest(source / name) == h for name, h in original_hashes.items()), 'Source run changed during experiment')
    m3.require(m3.digest(dest / 'manual_labels.csv') == original_hashes['manual_labels.csv'], 'Manual copy changed')
    m3.save_json(dest / 'provenance.json', dict(source=str(source), source_sha256=original_hashes,
        code_sha256={str(p.relative_to(ROOT)):m3.digest(p) for p in (ROOT/'src/m3.py', ROOT/'src/m3_matching.py', Path(__file__))},
        manual_byte_identical=True, original_auto_archive='source_auto_parts', denominator=selection['total']-len(selection['manual'])))
    m3.save_json(dest / 'experiment_report.json', dict(before=before, same_pool=same_qa, after=after,
        eligible_publications=len(eligible), scanned_nonmanual=len(summaries), complete_eligible=sum(r['complete'] for r in choices),
        missing_publications=max(0, quota-len(after['auto_complete'])), all_unknown_reasons=dict(all_reasons),
        manual_metrics=evaluation, no_match_gate=gate, source_unchanged=True,
        selection_bias='Selected for completeness/review effort; not a representative quality evaluation sample'))
    try:
        m3.check_labels(corpus, dest)
    except ValueError as exc:
        if after['passed'] or not str(exc).startswith('GATE B:'):
            raise
    print(json.dumps(dict(run=str(dest), auto_complete=len(after['auto_complete']), auto_required=quota,
                          unresolved=after['unresolved_entries'], passed=after['passed']), indent=2), flush=True)


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--source', type=Path, default=ROOT / 'output/m3-review')
    p.add_argument('--dest', type=Path, required=True)
    p.add_argument('--data', type=Path, default=ROOT / 'data')
    p.add_argument("--prefix", default="2607")
    p.add_argument("--start", type=int, default=3694)
    p.add_argument("--end", type=int, default=8693)
    run(p.parse_args())
