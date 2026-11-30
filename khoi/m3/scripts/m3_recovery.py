"""Read-only matching diagnostics in a new cloned run; never auto-apply proposals.

Per-publication checkpoints bind source labels, corpus and matcher code. Resume
with the same command. Review changes require a new destination, not stale reuse.
"""
import argparse
import csv
import io
from collections import Counter
import json
from pathlib import Path
import shutil
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
import m3
from m3_matching import Matcher, VERSION, cited_ids, prepared, title_variants
from m3_nomatch import verify_empty_pool


def atomic_json(path, value):
    temp = path.with_suffix('.tmp')
    m3.save_json(temp, value)
    temp.replace(path)


def snapshot(root):
    return {p.relative_to(root).as_posix(): m3.digest(p) for p in sorted(root.rglob('*')) if p.is_file()}


def write_diagnostic_csv(path, fields, rows):
    stream = io.StringIO(newline='')
    writer = csv.DictWriter(stream, fieldnames=fields)
    writer.writeheader()
    writer.writerows(rows)
    payload = stream.getvalue().encode('utf-8-sig')
    if path.exists():
        m3.require(path.read_bytes() == payload, f'Diagnostic edited: {path}; use a new destination')
        return
    temp = path.with_suffix('.csv.tmp')
    temp.write_bytes(payload)
    temp.replace(path)


def run(source, dest, data):
    source, dest, data = source.resolve(), dest.resolve(), data.resolve()
    m3.require(not dest.is_relative_to(source) and not dest.is_relative_to(data)
               and not source.is_relative_to(dest), 'Unsafe destination')
    corpus = m3.Corpus(
    data,
    prefix=args.prefix,
    start=args.start,
    end=args.end,
)
    selection = m3.read_json(source / 'selection.json')
    m3.verify_selection(corpus, selection)
    source_files = snapshot(source)
    signature = dict(source=str(source), files=source_files, matcher=VERSION,
                     code={name: m3.digest(ROOT / name) for name in
                           ('src/m3.py', 'src/m3_matching.py', 'src/m3_nomatch.py', 'scripts/m3_recovery.py')})
    evidence = dest / 'recovery_evidence'
    manifest = evidence / 'checkpoint_manifest.json'
    if not dest.exists():
        shutil.copytree(source, dest)
        evidence.mkdir()
        atomic_json(manifest, signature)
    m3.require(manifest.exists() and m3.read_json(manifest) == signature,
               'Source/code changed or clone incomplete: use a new destination')
    # Do not silently overwrite decisions made by a reviewer after this snapshot.
    for name in ['selection.json', 'manual_labels.csv'] + [f'auto_parts/{p}.csv' for p in selection['auto']]:
        m3.require(m3.digest(dest / name) == source_files[name], f'Recovery labels changed: {name}; use a new destination')
    parts = evidence / 'parts'
    parts.mkdir(exist_ok=True)
    all_rows, per_pub, statuses = [], [], Counter()
    provenance = Counter()
    for number, pid in enumerate(selection['auto'], 1):
        labels = list(m3.read_csv(source / 'auto_parts' / f'{pid}.csv'))
        counts = Counter(r['status'] for r in labels)
        statuses.update(counts)
        provenance.update(r.get('reviewer', '') for r in labels if r['status'] != 'unknown')
        part = parts / f'{pid}.json'
        if part.exists():
            rows = m3.read_json(part)['rows']
        else:
            _, bib, refs = corpus.load(pid)
            by_key = {b['citation_key']: b for b in bib}
            m3.require(set(by_key) == {r['citation_key'] for r in labels}, f'Incomplete label keys: {pid}')
            matcher = Matcher(refs)
            empty_verified = False
            if not refs:
                try:
                    empty_verified = verify_empty_pool(corpus, pid)['verified']
                except (ValueError, KeyError, OSError):
                    pass
            rows = []
            for label in labels:
                if label['status'] != 'unknown':
                    continue
                b = by_key[label['citation_key']]
                q = prepared(b)
                d = matcher.decide(b)
                top = d['top']
                p = matcher.prepared.get(top.get('id'), {})
                ids = cited_ids(b)
                flags = []
                if not refs:
                    flags.append('verified_empty_pool' if empty_verified else 'unverified_empty_pool')
                if not q['title'] or not q['authors'] or q['year'] is None:
                    flags.append('missing_query_metadata')
                if refs and any(not r['title'] or not r['authors'] or r['year'] is None for r in matcher.prepared.values()):
                    flags.append('incomplete_candidate_metadata')
                if top and top['title_jaccard'] < .2:
                    flags.append('title_mismatch')
                if q['authors'] and p.get('authors') and not q['authors'] & p['authors']:
                    flags.append('top_author_mismatch')
                if q['doi'] and p.get('doi') and q['doi'] != p['doi']:
                    flags.append('top_doi_mismatch')
                if ids and not ids.intersection(refs):
                    flags.append('explicit_id_outside_pool')
                if len(title_variants(b)) > 1:
                    flags.append('possible_shifted_title')
                routes = []
                if ids: routes.append('arxiv_id')
                if q['doi']: routes.append('doi')
                if q['title'] and q['authors'] and q['year']: routes.append('title_author_year')
                rows.append(dict(publication_id=pid, citation_key=label['citation_key'],
                    publication_unknown=counts['unknown'], reason=d['reason'], flags=';'.join(flags),
                    verification_routes=';'.join(routes), candidate_count=len(refs),
                    proposal_status=d['status'], proposal_id=d['matched_arxiv_id'], applied=False,
                    bib_title=b.get('title'), bib_authors=json.dumps(b.get('authors'), ensure_ascii=False),
                    bib_year=b.get('year'), bib_doi=b.get('doi'), explicit_ids=';'.join(sorted(ids)),
                    top_id=top.get('id', ''), score=d['score'], margin=d['margin'],
                    top_title_jaccard=top.get('title_jaccard'), top_author_overlap=top.get('author_overlap'),
                    top_year_delta=top.get('year_delta'),
                    top_candidates=json.dumps(d['candidates'], ensure_ascii=False),
                    bib_evidence=json.dumps(b, ensure_ascii=False),
                    top_reference=json.dumps(refs.get(top.get('id'), {}), ensure_ascii=False)))
            atomic_json(part, dict(publication_id=pid, rows=rows))
        all_rows.extend(rows)
        per_pub.append(dict(publication_id=pid, matched=counts['matched'], no_match=counts['no_match'],
                            unknown=counts['unknown'], total=len(labels)))
        if number % 50 == 0:
            print(f'Checkpoint {number}/500; unknown={len(all_rows)}', flush=True)
    all_rows.sort(key=lambda r: (r['publication_unknown'], r['publication_id'], -r['score'], r['citation_key']))
    per_pub.sort(key=lambda r: (r['unknown'] == 0, r['unknown'], r['publication_id']))
    write_diagnostic_csv(evidence / 'triage.csv', list(all_rows[0]) if all_rows else ['publication_id'], all_rows)
    write_diagnostic_csv(evidence / 'publication_priority.csv', list(per_pub[0]), per_pub)
    manual = Counter(r['status'] for r in m3.read_csv(dest / 'manual_labels.csv'))
    report = dict(matcher=VERSION, auto=dict(statuses), manual=dict(manual), combined=dict(statuses + manual),
        auto_complete=sum(r['unknown'] == 0 and r['total'] > 0 for r in per_pub),
        auto_incomplete=sum(r['unknown'] > 0 for r in per_pub),
        reasons=dict(Counter(r['reason'] for r in all_rows)),
        overlapping_flags=dict(Counter(f for r in all_rows for f in r['flags'].split(';') if f)),
        verification_routes=dict(Counter(f for r in all_rows for f in r['verification_routes'].split(';') if f)),
        proposed_matches=sum(r['proposal_status'] == 'matched' for r in all_rows),
        new_labels_applied=0, existing_reviewer_counts=dict(provenance),
        limitation='Diagnostics only. New rules have no independent validation. Preserve unknown and all existing labels.')
    m3.require(snapshot(source) == source_files, 'Source changed during diagnostics')
    atomic_json(evidence / 'report.json', report)
    atomic_json(evidence / 'preservation.json', dict(source_files_verified=len(source_files),
        label_files_identical=2+len(selection['auto']), source_unchanged=True,
        corpus_selected_fingerprints_verified=True))
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, default=ROOT / 'output/m3-batch-provisional')
    parser.add_argument('--dest', type=Path, default=ROOT / 'output/m3-batch-recovery-v3')
    parser.add_argument('--data', type=Path, default=ROOT / 'data')
    parser.add_argument("--prefix", default="2607")
    parser.add_argument("--start", type=int, default=3694)
    parser.add_argument("--end", type=int, default=8693)
    args = parser.parse_args()
    run(args.source, args.dest, args.data)
