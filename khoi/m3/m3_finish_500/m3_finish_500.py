#!/usr/bin/env python3
"""M3 final 845 confirmed decisions -> a new 500/500 auto run.

Uses the same project src/m3.py validator; never edits data or source run.
The 785 no_match decisions are USER-CONFIRMED BATCH judgments, not
independently-verified reference truth. No Gate B conditions are changed.

Python 3.10+ standard library only.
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

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / 'src'))

LABEL_FIELDS = [
    'publication_id', 'citation_key', 'matched_arxiv_id', 'status',
    'source', 'reviewer', 'confidence', 'notes',
]
DECISION_FIELDS = [
    'publication_id', 'citation_key', 'review_status', 'review_id',
    'reviewer', 'review_notes', 'decision_group', 'provenance',
]


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read_csv(path):
    with path.open('r', encoding='utf-8-sig', newline='') as f:
        return list(csv.DictReader(f))


def write_csv_atomic(path, rows):
    tmp = path.with_suffix(path.suffix + '.pending')
    require(not tmp.exists(), f'Temporary file exists; inspect first: {tmp}')
    with tmp.open('w', encoding='utf-8-sig', newline='') as f:
        writer = csv.DictWriter(f, LABEL_FIELDS, extrasaction='ignore')
        writer.writeheader()
        writer.writerows(rows)
    tmp.replace(path)


def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def run(args):
    import m3

    source = (ROOT / args.run).resolve()
    dest = (ROOT / args.dest).resolve()
    data = (ROOT / args.data).resolve()
    decisions_path = (ROOT / args.decisions).resolve()

    require(source.is_dir(), f'Missing v7 source run: {source}')
    require(data.is_dir(), f'Missing corpus data: {data}')
    require(decisions_path.is_file(), f'Missing 845 decisions CSV: {decisions_path}')
    require(not dest.exists(), f'Destination exists: {dest}; use a NEW --dest name, do not delete old runs')
    require(dest != source and source not in dest.parents and dest not in source.parents,
            'Unsafe path: destination must be separate from source run')
    require(dest != data and data not in dest.parents and dest not in data.parents,
            'Unsafe path: destination cannot be inside data corpus')
    require(source != data and source not in data.parents, 'Source/data path overlap')

    entries = read_csv(decisions_path)
    require(len(entries) == 845, f'Expected 845 decisions, found {len(entries)}')
    require(entries and set(DECISION_FIELDS).issubset(entries[0]), 'Decision CSV columns missing')
    decisions = {}
    categories = Counter()
    statuses = Counter()
    for item in entries:
        key = (item['publication_id'], item['citation_key'])
        require(key not in decisions, f'Duplicate decision {key}')
        status = item['review_status'].strip().lower()
        rid = item['review_id'].strip()
        note = item['review_notes'].strip()
        reviewer = item['reviewer'].strip()
        require(status in ('matched', 'no_match'), f'Unexpected status {key} {status}')
        require(bool(rid) == (status == 'matched'), f'Matched ID presence mismatch: {key}')
        require(reviewer == '24127121', f'Unexpected reviewer for {key}: {reviewer}')
        require(len(note) >= 12, f'Missing review note {key}')
        if status == 'matched':
            rid = m3.arxiv(rid)
        decisions[key] = dict(status=status, rid=rid, note=note, reviewer=reviewer,
                              decision_group=item['decision_group'])
        categories[item['decision_group']] += 1
        statuses[status] += 1

    require(statuses == {'matched': 20, 'no_match': 825}, f'Unexpected decisions statuses: {dict(statuses)}')
    require(categories == {'ARXIV_60_USER_CONFIRMED': 60,
                           'SIMILAR_TITLE_785_USER_CONFIRMED': 785},
            f'Unexpected decision groups: {dict(categories)}')

    corpus = m3.Corpus(data)
    sel = m3.read_json(source / 'selection.json')
    require(len(sel['auto']) == 500, f'Expected 500 auto publications, got {len(sel["auto"])}')
    m3.verify_selection(corpus, sel)

    all_unknown = set()
    original_hashes = {}
    modified_pubs = defaultdict(dict)
    auto_complete_before = 0
    for pid in sel['auto']:
        path = source / 'auto_parts' / f'{pid}.csv'
        require(path.is_file(), f'Missing auto CSV: {path}')
        original_hashes[pid] = digest(path)
        rows = read_csv(path)
        require(rows, f'Empty auto CSV: {pid}')
        require(len({r['citation_key'] for r in rows}) == len(rows), f'Duplicate keys in {pid}')
        n_unknown = 0
        for row in rows:
            require(row['publication_id'] == pid and row['source'] == 'auto',
                    f'Invalid existing row: {pid}/{row["citation_key"]}')
            require(row['status'] in ('matched', 'no_match', 'unknown'),
                    f'Invalid existing status: {pid}/{row["citation_key"]}')
            if row['status'] == 'unknown':
                all_unknown.add((pid, row['citation_key']))
                n_unknown += 1
        if n_unknown == 0:
            auto_complete_before += 1

    require(all_unknown == set(decisions),
            f'845 decisions do not match current unknown keys: '
            f'missing_decisions={len(all_unknown - set(decisions))}, '
            f'extra_decisions={len(set(decisions) - all_unknown)}. '
            'Ensure source is output/m3-user-confirmed-v7.')
    require(auto_complete_before == 264,
            f'Expected 264/500 complete before apply, found {auto_complete_before}; do not blindly reapply')

    for (pid, key), item in decisions.items():
        modified_pubs[pid][key] = item

    # Validate every selected matched ID against the CURRENT, same-publication
    # candidate pool, not just a stale exported CSV.
    for pid, rows in modified_pubs.items():
        matched = [(key, item['rid']) for key, item in rows.items() if item['status'] == 'matched']
        if matched:
            _, _, refs = corpus.load(pid)
            for key, rid in matched:
                require(rid in refs, f'Matched candidate not in CURRENT pool: {pid}/{key} -> {rid}')

    summary = {
        'source': str(source),
        'destination': str(dest),
        'dry_run': not args.apply,
        'decision_counts': dict(statuses),
        'decision_groups': dict(categories),
        'new_labels': len(decisions),
        'auto_complete_before': auto_complete_before,
        'auto_complete_expected': 500,
        'unknown_auto_before': len(all_unknown),
        'unknown_auto_expected': 0,
        'source_decisions_sha256': digest(decisions_path),
        'note': ('The 785 similar-title no_match labels are user-approved batch decisions, '
                 'NOT independently validated per citation; Gate B validates quota/completeness only.'),
    }

    print(json.dumps(summary, ensure_ascii=False, indent=2), flush=True)
    if not args.apply:
        print('DRY RUN OK. Add --apply to create a new run.')
        return

    source_selection_hash = digest(source / 'selection.json')
    source_manual_hash = digest(source / 'manual_labels.csv')
    dest.parent.mkdir(parents=True, exist_ok=True)
    require(digest(source / 'selection.json') == source_selection_hash and
            digest(source / 'manual_labels.csv') == source_manual_hash,
            'Selection/manual labels changed before copy')
    shutil.copytree(source, dest)
    try:
        for pid, changes in modified_pubs.items():
            require(digest(source / 'auto_parts' / f'{pid}.csv') == original_hashes[pid],
                    f'Source changed during apply: {pid}')
            path = dest / 'auto_parts' / f'{pid}.csv'
            rows = read_csv(path)
            done = set()
            for row in rows:
                key = row['citation_key']
                if key not in changes:
                    continue
                item = changes[key]
                require(row['status'] == 'unknown', f'Destination row was not unknown: {pid}/{key}')
                row.update(status=item['status'], matched_arxiv_id=item['rid'], source='auto',
                           reviewer=item['reviewer'], confidence='', notes=item['note'])
                done.add(key)
            require(done == set(changes), f'Missing citation keys in {pid}')
            write_csv_atomic(path, rows)

        require(digest(source / 'manual_labels.csv') == source_manual_hash and
                digest(dest / 'manual_labels.csv') == source_manual_hash,
                'Manual CSV changed unexpectedly')
        require(digest(source / 'selection.json') == source_selection_hash and
                digest(dest / 'selection.json') == source_selection_hash,
                'Selection changed unexpectedly')
        require(all(digest(source / 'auto_parts' / f'{pid}.csv') == original_hashes[pid]
                    for pid in sel['auto']), 'Source auto CSV changed during apply')

        qa = m3.quotas(corpus, sel, m3.label_map(corpus, dest, sel))
        m3.require(len(qa['auto_complete']) == 500 and qa['passed'],
                   f'Expected true Gate B and auto 500/500, got {len(qa["auto_complete"])}/500 '
                   f'passed={qa["passed"]}; investigate instead of bypassing gate')
        m3.save_json(dest / 'label_qa.json', qa)
        summary.update(dry_run=False, result={
            'auto_complete': len(qa['auto_complete']),
            'auto_required': qa['auto_required'],
            'manual_complete': len(qa['manual_complete']),
            'unresolved_total': qa['unresolved_entries'],
            'gate_B_passed': qa['passed'],
        })
        m3.save_json(dest / 'M3_FINAL_845_APPLY_REPORT.json', summary)
    except Exception:
        shutil.rmtree(dest)
        raise

    print('SUCCESS: 500/500 auto. Gate B passed by the existing project validator.', flush=True)
    print(json.dumps(summary['result'], ensure_ascii=False, indent=2), flush=True)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--run', default='output/m3-user-confirmed-v7',
                   help='Source run, must still contain exactly the 845 unknown auto entries')
    p.add_argument('--dest', default='output/m3-final-500-v8',
                   help='New run output (must not exist yet)')
    p.add_argument('--data', default='data')
    p.add_argument('--decisions', default='m3_finish_500/M3_FINAL_845_DECISIONS.csv')
    p.add_argument('--apply', action='store_true', help='Actually create new run; otherwise dry-run')
    args = p.parse_args()
    try:
        run(args)
    except (ValueError, OSError, KeyError, ImportError) as exc:
        print(f'BLOCKED: {exc}', file=sys.stderr)
        raise SystemExit(2)


if __name__ == '__main__':
    main()
