"""Offline M3 matching. Original corpus is read-only; run `python src/m3.py --help`."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import csv
from difflib import SequenceMatcher
from functools import lru_cache
import hashlib
import heapq
import json
import math
from pathlib import Path
import random
import re
import sys
import unicodedata

ROOT = Path(__file__).resolve().parents[1]
LABEL_FIELDS = ['publication_id', 'citation_key', 'matched_arxiv_id', 'status',
                'source', 'reviewer', 'confidence', 'notes']
PRED_FIELDS = ['arxiv_id', 'partition', 'citation_key', 'groundtruth_arxiv_id'] + [f'cand_{i}' for i in range(1, 6)]
FEATURES = ['title_sequence', 'title_jaccard', 'author_token_jaccard', 'year_proximity',
            'doi_exact', 'arxiv_exact', 'venue_jaccard', 'title_present', 'authors_present', 'year_present']
ID_PATTERN = r'(?:\d{4}[.-]\d{4,5}|[a-zA-Z][a-zA-Z0-9.-]*/\d{7})(?:v\d+)?'


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read_json(path):
    # Actual corpus is publication-sharded (largest observed ~25 MB), not a 1 GB blob.
    require(path.stat().st_size <= 64 * 1024**2, f'{path}: exceeds 64 MiB; split input first')
    with path.open(encoding='utf-8-sig') as f:
        return json.load(f)


def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def save_json(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + '.tmp')
    temp.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding='utf8')
    temp.replace(path)


def fresh(path):
    require(not path.exists(), f'Refusing overwrite: {path}; choose a new output/run directory')
    path.parent.mkdir(parents=True, exist_ok=True)


def write_csv(path, fields, rows):
    fresh(path)
    with path.open('w', encoding='utf-8-sig', newline='') as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)


def read_csv(path):
    with path.open(encoding='utf-8-sig', newline='') as f:
        yield from csv.DictReader(f)


def arxiv(value):
    value = str(value or '').strip()
    value = re.sub(r'^https?://(?:www\.)?arxiv\.org/(?:abs|pdf)/|^arxiv:\s*', '', value, flags=re.I)
    value = re.sub(r'\.pdf$', '', value)
    require(bool(re.fullmatch(ID_PATTERN, value)), f'Invalid arXiv ID: {value!r}')
    value = re.sub(r'v\d+$', '', value)
    return re.sub(r'^(\d{4})-', r'\1.', value).lower()


@lru_cache(maxsize=32768)
def norm(value):
    value = str(value or '')
    value = re.sub(r'\\[\"\x27`^~=.]\s*\{?([A-Za-z])\}?', r'\1', value)
    value = re.sub(r'\\(?:textit|textbf|emph|textrm|mathrm|text|url)\b', '', value)
    value = re.sub(r'\\([A-Za-z]+)', r' \1 ', value)
    value = unicodedata.normalize('NFKD', value).casefold()
    return ' '.join(re.sub(r'[^\w\s]', ' ', ''.join(c for c in value if not unicodedata.combining(c))).split())


def doi(value):
    from m3_matching import normalized_doi
    return normalized_doi(value)


def overlap(a, b):
    a, b = set(a.split()), set(b.split())
    return len(a & b) / len(a | b) if a and b else 0.0


def features(b, r):
    bt, rt = norm(b.get('title')), norm(r.get('title'))
    ba = norm(' '.join(b.get('authors') or []))
    ra = norm(' '.join(r.get('authors') or []))
    by, ry = b.get('year'), r.get('year')
    by = int(by) if str(by).isdigit() else None
    ry = int(ry) if str(ry).isdigit() else None
    bd, rd = doi(b.get('doi')), doi(r.get('doi'))
    # bibtex.arxiv_id is the CITING paper; never use it as the cited ID feature.
    from m3_matching import cited_ids
    ids = cited_ids(b)
    return [SequenceMatcher(None, bt, rt, autojunk=False).ratio() if bt and rt else 0,
            overlap(bt, rt), overlap(ba, ra), 1 / (1 + abs(by - ry)) if by and ry else 0,
            float(bool(bd and rd and bd == rd)), float(r['arxiv_id'] in ids),
            overlap(norm(b.get('journal')), norm(r.get('venue'))),
            float(bool(bt and rt)), float(bool(ba and ra)), float(bool(by and ry))]


def baseline(x):
    return max(x[4], x[5], .65 * x[0] + .2 * x[1] + .1 * x[2] + .05 * x[3])


class Corpus:
    def __init__(self, root, prefix='2608', start=19007, end=24006):
        self.root = Path(root)
        require(start <= end, 'Invalid ID interval')
        self.ids = [f'{prefix}.{i:05d}' for i in range(start, end + 1)]
        self.id_set = set(self.ids)
        self.status = read_json(self.root / 'references_status.json')

    def folder(self, pid):
        require(pid in self.id_set, f'Citing publication outside scope: {pid}')
        return self.root / pid.replace('.', '-')

    def load(self, pid):
        folder = self.folder(pid)
        parsed = read_json(folder / 'parsed.json')
        require(parsed['arxiv_id'] == pid, f'parsed ID mismatch: {pid}')
        require(all(k in parsed for k in ('elements', 'hierarchy', 'bibtex', 'versions')), 'M2 schema missing')
        bib = parsed['bibtex']
        require(all(b['arxiv_id'] == pid and isinstance(b.get('citation_key'), str) for b in bib), f'Invalid BibTeX join: {pid}')
        require(len({b['citation_key'] for b in bib}) == len(bib), f'Duplicate unified citation_key: {pid}')
        refs = {}
        raw = read_json(folder / 'references.json')
        require(isinstance(raw, dict), f'Reference schema mismatch: {pid}')
        for key, row in raw.items():
            rid = row.get('arxiv_id')
            if rid is None and 'arxiv_id' not in row and re.fullmatch(ID_PATTERN, key):
                rid = key  # documented historical dictionary-key format
            if not rid:
                continue
            rid = arxiv(rid)
            rr = dict(row, arxiv_id=rid)
            require(rid not in refs or refs[rid] == rr, f'Conflicting duplicate reference ID: {pid}/{rid}')
            refs[rid] = rr
        return parsed, bib, refs

    def fingerprint(self, pid):
        return {n: digest(self.folder(pid) / n) for n in ('metadata.json', 'parsed.json', 'references.json')}


def audit(corpus, output):
    fresh(output / 'audit.json')
    rows, counts, errors = [], Counter(), []
    for i, pid in enumerate(corpus.ids, 1):
        try:
            parsed, bib, refs = corpus.load(pid)
            metadata = read_json(corpus.folder(pid) / 'metadata.json')
            require(metadata.get('title') and metadata.get('authors'), f'Missing metadata title/authors: {pid}')
            elements = parsed['elements']
            eids = {e['element_id'] for e in elements}
            require(len(eids) == len(elements), f'Duplicate element ID: {pid}')
            require(all(e['arxiv_id'] == pid for e in elements), f'Element join: {pid}')
            require(all(e['arxiv_id'] == pid and e['element_id'] in eids and e['parent_id'] in eids for e in parsed['hierarchy']), f'Hierarchy join: {pid}')
            states = Counter(v['status'] for v in parsed['versions'].values())
            counts.update({'publications_loaded': 1, 'bibtex': len(bib), 'references': len(refs),
                           'elements': len(elements), 'hierarchy': len(parsed['hierarchy']),
                           'empty_bibtex_publications': not bib, 'empty_reference_publications': not refs,
                           'empty_citation_keys': sum(b['citation_key'] == '' for b in bib),
                           'empty_versions': states['empty'], 'failed_versions': states['failed']})
            status = corpus.status.get(pid, {}).get('status', 'missing')
            counts[f'reference_status_{status}'] += 1
            rows.append(dict(publication_id=pid, bibtex=len(bib), references=len(refs),
                             reference_status=status, manual_eligible=len(bib) >= 20 and status == 'ok' and bool(refs)))
        except (OSError, ValueError, KeyError, TypeError) as exc:
            errors.append({'publication_id': pid, 'error': str(exc)})
        if i % 500 == 0:
            print(f'Audit {i}/{len(corpus.ids)}', flush=True)
    discovery = read_json(corpus.root / 'discovery.json')
    discovered = [arxiv(p['id']) for p in discovery['papers']]
    duplicates = [p for p, n in Counter(discovered).items() if n > 1]
    missing = sorted(corpus.id_set - set(discovered))
    unexpected = sorted(set(discovered) - corpus.id_set)
    files = [p for p in (corpus.root / 'tables').glob('*') if p.is_file()]
    downloads = read_json(corpus.root / 'download_status.json') if (corpus.root / 'download_status.json').exists() else {}
    result = dict(scope='real local corpus; read only; NOT Colab benchmark', expected_ids=len(corpus.ids),
                  counts=dict(counts), errors=errors, missing_discovery=missing, unexpected_discovery=unexpected,
                  duplicate_discovery=duplicates, publications=rows,
                  input_exports=[dict(path=str(p), bytes=p.stat().st_size) for p in files],
                  download_status_counts=dict(Counter(v.get('status', 'missing') for v in downloads.values())),
                  failed_download_versions=[k for k, v in downloads.items() if v.get('status') == 'error'],
                  blockers=['Official exact M1/M2 table schema contract absent; final export gated',
                            'Real manual labels required; no training/evaluation performed by audit'])
    save_json(output / 'audit.json', result)
    (output / 'audit.md').write_text('# M3 read-only audit\n\n' + json.dumps(dict(counts), indent=2) +
        f'\n\nInput/schema errors: {len(errors)}. See audit.json for every publication.\n' +
        '\n'.join('- ' + x for x in result['blockers']), encoding='utf8')
    require(not errors and not missing and not unexpected and not duplicates, 'Audit structural checks failed; see audit.json')
    return result


def auto_quota(total, manual, members):
    require(members >= 1 and 0 <= manual <= total, 'Invalid group/pool size')
    return max((total - manual + 9) // 10, 2 * members)


def prepare(corpus, output, members, seed, manual_ids=None, auto_ids=None):
    report = read_json(output / 'audit.json')
    require(not report['errors'] and report['expected_ids'] == len(corpus.ids), 'Run successful audit first')
    fresh(output / 'selection.json')
    eligible = sorted(r['publication_id'] for r in report['publications'] if r['manual_eligible'])
    rng = random.Random(seed)
    rng.shuffle(eligible)
    require(len(eligible) >= 5 * members, 'Insufficient eligible manual publications')
    manual = manual_ids if manual_ids is not None else eligible[:5 * members]
    require(len(manual) == 5 * members and len(set(manual)) == len(manual)
            and set(manual) <= set(eligible), 'Manual pool must contain 5 eligible publications per member')
    owner = {p: f'member_{i // 5 + 1}' for i, p in enumerate(manual)}
    # Denominator includes ALL actual publications, including unavailable/empty ones.
    quota = auto_quota(len(corpus.ids), len(manual), members)
    remaining = sorted(r['publication_id'] for r in report['publications']
                       if r['publication_id'] not in manual and r['bibtex'] > 0 and r['reference_status'] == 'ok')
    rng.shuffle(remaining)
    require(len(remaining) >= quota, 'Insufficient non-empty auto pool; denominator must not shrink')
    auto = auto_ids if auto_ids is not None else remaining[:quota]
    require(len(auto) == quota and len(set(auto)) == len(auto) and set(auto) <= set(remaining),
            'Auto pool must contain the required distinct eligible publications outside manual')
    selection = dict(seed=seed, members=members, total=len(corpus.ids), manual=manual, auto=auto,
                     owners=owner, auto_required=quota, fingerprints={})
    labels, entries, candidates = [], [], []
    for pid in manual + auto:
        selection['fingerprints'][pid] = corpus.fingerprint(pid)
        if pid not in manual:
            continue
        _, bib, refs = corpus.load(pid)
        for b in bib:
            labels.append(dict(publication_id=pid, citation_key=b['citation_key'], matched_arxiv_id='',
                               status='unknown', source='manual', reviewer=owner[pid], confidence='', notes=''))
            entries.append(dict(publication_id=pid, citation_key=b['citation_key'], title=b['title'],
                                authors='; '.join(b.get('authors') or []), year=b.get('year'),
                                doi=b.get('doi'), journal=b.get('journal'), url=b.get('url')))
        for rid, r in sorted(refs.items()):
            candidates.append(dict(publication_id=pid, candidate_arxiv_id=rid, title=r.get('title'),
                                   authors='; '.join(r.get('authors') or []), year=r.get('year')))
    write_csv(output / 'manual_labels.csv', LABEL_FIELDS, labels)
    write_csv(output / 'manual_entries.csv', ['publication_id', 'citation_key', 'title', 'authors', 'year', 'doi', 'journal', 'url'], entries)
    write_csv(output / 'manual_candidates.csv', ['publication_id', 'candidate_arxiv_id', 'title', 'authors', 'year'], candidates)
    save_json(output / 'selection.json', selection)
    print(f'Manual: {len(manual)} publications, {len(labels)} pending entries; auto required: {quota}')


def verify_selection(corpus, selection):
    require(selection['total'] == len(corpus.ids), 'Scope changed')
    for pool in ('manual', 'auto'):
        require(len(selection[pool]) == len(set(selection[pool])), f'Duplicate {pool} publication')
        require(set(selection[pool]) <= corpus.id_set, f'{pool} publication outside corpus')
    require(not set(selection['manual']) & set(selection['auto']), 'Overlapping pools')
    require(set(selection['manual'] + selection['auto']) <= set(selection['fingerprints']),
            'Selected publication fingerprint missing')
    require(set(selection['owners']) == set(selection['manual']), 'Manual ownership coverage mismatch')
    for pid, hashes in selection['fingerprints'].items():
        require(corpus.fingerprint(pid) == hashes, f'Corpus changed: {pid}; start a new run')


def ranked(b, refs, model=None):
    def rows():
        for rid, r in refs.items():
            x = features(b, r)
            score = baseline(x) if model is None else probability(model, x)
            yield (score, rid)
    # Stable lexical ID tie break; no labels used in scoring.
    return heapq.nsmallest(5, rows(), key=lambda x: (-x[0], x[1]))


def auto_label(b, refs):
    from m3_matching import Matcher, VERSION
    decision = Matcher(refs).decide(b)
    return (decision['matched_arxiv_id'], decision['status'], '',
            f"{VERSION}; {decision['reason']}; ranking_score={decision['score']:.6f}; not a probability")


def auto_labels(corpus, output):
    selection = read_json(output / 'selection.json')
    verify_selection(corpus, selection)
    for i, pid in enumerate(selection['auto'], 1):
        target = output / 'auto_parts' / (pid + '.csv')
        if target.exists():
            continue  # preserve reviewed rows; corpus hash verified above
        _, bib, refs = corpus.load(pid)
        rows = []
        for b in bib:
            rid, status, confidence, note = auto_label(b, refs)
            rows.append(dict(publication_id=pid, citation_key=b['citation_key'], matched_arxiv_id=rid,
                             status=status, source='auto', reviewer='', confidence=confidence, notes=note))
        # Atomic per-publication checkpoint, never expose an incomplete CSV as complete.
        temp = target.with_suffix('.tmp')
        require(not temp.exists(), f'Interrupted write: inspect/rename {temp} before resuming')
        write_csv(temp, LABEL_FIELDS, rows)
        temp.replace(target)
        if i % 10 == 0:
            print(f'Auto {i}/{len(selection["auto"])}', flush=True)
    print('Auto proposal files ready; unknown entries do NOT count toward completion')


def review_context(corpus, output, pid):
    selection = read_json(output / 'selection.json')
    require(pid in selection['manual'] + selection['auto'], 'Choose a selected publication')
    _, bib, refs = corpus.load(pid)
    fields = ['citation_key', 'title', 'authors', 'year', 'doi', 'journal', 'url']
    write_csv(output / 'review' / (pid + '-entries.csv'), fields,
              ({k: '; '.join(b.get(k) or []) if k == 'authors' else b.get(k) for k in fields} for b in bib))
    write_csv(output / 'review' / (pid + '-candidates.csv'), ['arxiv_id', 'title', 'authors', 'year'],
              (dict(arxiv_id=rid, title=r.get('title'), authors='; '.join(r.get('authors') or []), year=r.get('year'))
               for rid, r in sorted(refs.items())))


def label_map(corpus, output, selection):
    grouped = defaultdict(dict)
    paths = [output / 'manual_labels.csv'] + [output / 'auto_parts' / (p + '.csv') for p in selection['auto']]
    for path in paths:
        if not path.exists():
            continue
        for row in read_csv(path):
            require(set(LABEL_FIELDS).issubset(row), f'Label columns missing: {path}')
            pid, key = row['publication_id'], row['citation_key']
            require(pid in selection['manual'] + selection['auto'], f'Unselected label: {pid}')
            source = 'manual' if pid in selection['manual'] else 'auto'
            require(row['source'] == source, f'Incorrect label source: {pid}')
            if source == 'manual':
                require(row['reviewer'] == selection['owners'][pid], f'Reviewer ownership mismatch: {pid}')
            require(key not in grouped[pid], f'Duplicate label: {pid}/{key}')
            grouped[pid][key] = row
    for pid, labels in grouped.items():
        _, bib, refs = corpus.load(pid)
        keys = {b['citation_key'] for b in bib}
        for key, row in labels.items():
            require(key in keys, f'Unknown citation_key: {pid}/{key}')
            require(row['status'] in ('matched', 'no_match', 'unknown'), 'Invalid label status')
            rid = row['matched_arxiv_id']
            if row['status'] == 'matched':
                require(rid and arxiv(rid) in refs, f'Match outside same-publication pool: {pid}/{key}')
                row['matched_arxiv_id'] = arxiv(rid)
            else:
                require(not rid, f'{row["status"]} must have null matched_arxiv_id')
    return grouped


def quotas(corpus, selection, grouped):
    complete_manual, complete_auto, per_member = [], [], Counter()
    unknown = 0
    for source in ('manual', 'auto'):
        for pid in selection[source]:
            _, bib, _ = corpus.load(pid)
            labels = grouped.get(pid, {})
            done = sum(r['status'] != 'unknown' for r in labels.values())
            unknown += len(bib) - done
            if source == 'manual' and done >= 20:
                complete_manual.append(pid)
                per_member[selection['owners'][pid]] += done
            if source == 'auto' and len(bib) > 0 and done == len(bib):
                complete_auto.append(pid)
    k = selection['members']
    owner_pubs = Counter(selection['owners'][p] for p in complete_manual)
    manual_ok = all(owner_pubs[f'member_{i}'] >= 5 and per_member[f'member_{i}'] >= 100 for i in range(1, k + 1))
    required = auto_quota(selection['total'], len(selection['manual']), k)
    return dict(manual_complete=complete_manual, auto_complete=complete_auto, auto_required=required,
                entries_per_member=dict(per_member), unresolved_entries=unknown,
                passed=manual_ok and len(complete_auto) >= required)


def check_labels(corpus, output):
    selection = read_json(output / 'selection.json')
    verify_selection(corpus, selection)
    grouped = label_map(corpus, output, selection)
    report = quotas(corpus, selection, grouped)
    save_json(output / 'label_qa.json', report)
    print(json.dumps({k: v for k, v in report.items() if k not in ('manual_complete', 'auto_complete')}, indent=2))
    require(report['passed'], 'GATE B: manual/auto quotas not complete; inspect label_qa.json')
    return selection, grouped, report


def split_publications(selection, report):
    rng = random.Random(selection['seed'])
    result = {}
    for member in range(1, selection['members'] + 1):
        pool = sorted(p for p in report['manual_complete'] if selection['owners'][p] == f'member_{member}')
        require(len(pool) >= 5, 'Manual member quota missing')
        rng.shuffle(pool)
        result.update({p: 'test' if i == 0 else 'valid' if i == 1 else 'train' for i, p in enumerate(pool)})
    pool = sorted(report['auto_complete'])
    rng.shuffle(pool)
    k = selection['members']
    require(len(pool) >= 2 * k, 'Auto split quota missing')
    result.update({p: 'test' if i < k else 'valid' if i < 2 * k else 'train' for i, p in enumerate(pool)})
    return result


def pairs(bib, refs, labels):
    for b in bib:
        row = labels.get(b['citation_key'])
        if row is None or row['status'] == 'unknown':
            continue
        for rid, r in sorted(refs.items()):
            yield features(b, r), int(row['status'] == 'matched' and row['matched_arxiv_id'] == rid)


def probability(model, x):
    z = model['bias'] + sum(w * v for w, v in zip(model['weights'], x))
    return 1 / (1 + math.exp(-max(-35, min(35, z))))


def fit_stream(factory, epochs=8, checkpoint=None, initial=None):
    # Logistic regression, fixed [0,1] feature ranges; no corpus-wide fitted transforms.
    counts, sums = Counter(), {0: [0.0] * len(FEATURES), 1: [0.0] * len(FEATURES)}
    for x, y in factory():
        counts[y] += 1
        sums[y] = [s + v for s, v in zip(sums[y], x)]
    require(counts[0] and counts[1], 'Training requires both positive and negative candidate pairs')
    model = initial or dict(weights=[0.0] * len(FEATURES), bias=0.0, features=FEATURES,
                 algorithm='L2 logistic regression, streaming weighted SGD', epochs=epochs,
                 train_pair_counts=dict(counts), l2=.0001)
    model['train_feature_means'] = {str(y): dict(zip(FEATURES, [v / counts[y] for v in sums[y]])) for y in (0, 1)}
    weights = {y: sum(counts.values()) / (2 * counts[y]) for y in (0, 1)}
    for epoch in range(model.get('completed_epochs', 0), epochs):
        rate = .05 / (1 + epoch)
        grad, bias, n = [0.0] * len(FEATURES), 0.0, 0
        def update():
            for j in range(len(grad)):
                model['weights'][j] -= rate * (grad[j] / n + model['l2'] * model['weights'][j])
            model['bias'] -= rate * bias / n
        for x, y in factory():
            error = (probability(model, x) - y) * weights[y]
            grad = [g + error * v for g, v in zip(grad, x)]
            bias += error
            n += 1
            if n == 256:
                update()
                grad, bias, n = [0.0] * len(FEATURES), 0.0, 0
        if n:
            update()
        model['completed_epochs'] = epoch + 1
        if checkpoint:
            checkpoint(model)
        print(f'Train epoch {epoch + 1}/{epochs}', flush=True)
    return model


def reciprocal_rank(truth, candidates):
    require(len(candidates) == len(set(candidates)), 'Duplicate ranked candidates')
    return 1 / (candidates[:5].index(truth) + 1) if truth and truth in candidates[:5] else 0.0


def label_fingerprint(grouped):
    return hashlib.sha256(json.dumps(grouped, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def train(corpus, output):
    selection, grouped, qa = check_labels(corpus, output)
    fresh(output / 'model.json')
    splits = split_publications(selection, qa)
    def factory():
        for pid in sorted(splits):
            if splits[pid] == 'train':
                _, bib, refs = corpus.load(pid)
                yield from pairs(bib, refs, grouped[pid])
    checkpoint_path = output / 'training_checkpoint.json'
    fingerprint = label_fingerprint(grouped)
    initial = read_json(checkpoint_path) if checkpoint_path.exists() else None
    if initial:
        require(initial['label_sha256'] == fingerprint and initial['splits'] == splits, 'Checkpoint labels/splits changed')
    def checkpoint(model):
        model.update(label_sha256=fingerprint, splits=splits)
        save_json(checkpoint_path, model)
    model = fit_stream(factory, checkpoint=checkpoint, initial=initial)
    model['label_sha256'] = label_fingerprint(grouped)
    model['splits'] = splits
    save_json(output / 'model.json', model)


def predict(corpus, output):
    selection, grouped, _ = check_labels(corpus, output)
    model = read_json(output / 'model.json')
    require(model['label_sha256'] == label_fingerprint(grouped), 'Labels changed after training; use new run')
    fresh(output / 'predictions.jsonl')
    metrics = defaultdict(lambda: dict(entries=0, no_match=0, rr_sum=0.0))
    errors = []
    with (output / 'predictions.jsonl').open('w', encoding='utf8') as f, (output / 'prediction_provenance.jsonl').open('x', encoding='utf8') as provenance:
        for pid, partition in sorted(model['splits'].items()):
            _, bib, refs = corpus.load(pid)
            for b in bib:
                label = grouped.get(pid, {}).get(b['citation_key'], {})
                status = label.get('status', 'unknown')
                truth = label.get('matched_arxiv_id') or None
                candidates = [rid for _, rid in ranked(b, refs, model)]
                row = dict(arxiv_id=pid, partition=partition, citation_key=b['citation_key'], groundtruth_arxiv_id=truth)
                row.update({f'cand_{i+1}': candidates[i] if i < len(candidates) else None for i in range(5)})
                f.write(json.dumps(row, ensure_ascii=False) + '\n')
                provenance.write(json.dumps(dict(arxiv_id=pid, citation_key=b['citation_key'], label_status=status,
                                                 source=label.get('source'))) + '\n')
                if partition in ('valid', 'test') and status != 'unknown':
                    for name, ranks in [('logistic', candidates), ('baseline', [rid for _, rid in ranked(b, refs)])]:
                        rr = reciprocal_rank(truth, ranks)
                        for source in ('all', label['source']):
                            m = metrics[f'{partition}/{name}/{source}']
                            m['entries'] += 1
                            m['no_match'] += status == 'no_match'
                            m['rr_sum'] += rr
                        if name == 'logistic' and rr == 0 and len(errors) < 200:
                            errors.append(dict(publication_id=pid, citation_key=b['citation_key'], partition=partition,
                                               status=status, truth=truth, candidates=ranks))
    for m in metrics.values():
        m['mrr_at_5'] = m.pop('rr_sum') / m['entries']
    result = dict(provenance='Measured from local reviewed labels; auto labels are heuristic silver labels',
                  metrics=dict(metrics), features=dict(zip(FEATURES, model['weights'])), errors=errors,
                  model_sha256=digest(output / 'model.json'))
    save_json(output / 'metrics.json', result)
    (output / 'metrics.md').write_text('# Measured M3 evaluation\n\n' +
        '\n'.join(f'- {key}: MRR@5={m["mrr_at_5"]:.6f}; entries={m["entries"]}; no_match={m["no_match"]}' for key, m in metrics.items()) +
        '\n\nNo-match entries contribute zero. Unknown entries excluded. Auto labels are silver, not independent human truth.\n', encoding='utf8')


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('command', choices=['audit', 'prepare', 'auto', 'review', 'check-labels', 'train', 'predict'])
    ap.add_argument('--data', type=Path, default=ROOT / 'data')
    ap.add_argument('--output', type=Path, default=ROOT / 'output/m3-ready')
    ap.add_argument('--prefix', default='2608')
    ap.add_argument('--start', type=int, default=19007)
    ap.add_argument('--end', type=int, default=24006)
    ap.add_argument('--members', type=int, default=1)
    ap.add_argument('--seed', type=int, default=9)
    ap.add_argument('--publication', help='Selected base arXiv ID for review context CSVs')
    args = ap.parse_args()
    require(not args.output.resolve().is_relative_to(args.data.resolve()), 'Output must be outside original corpus')
    corpus = Corpus(args.data, args.prefix, args.start, args.end)
    actions = {'audit': lambda: audit(corpus, args.output),
               'prepare': lambda: prepare(corpus, args.output, args.members, args.seed),
               'auto': lambda: auto_labels(corpus, args.output),
               'review': lambda: review_context(corpus, args.output, args.publication),
               'check-labels': lambda: check_labels(corpus, args.output),
               'train': lambda: train(corpus, args.output), 'predict': lambda: predict(corpus, args.output)}
    actions[args.command]()


if __name__ == '__main__':
    try:
        main()
    except (ValueError, OSError, KeyError, ImportError) as exc:
        print(f'BLOCKED: {exc}', file=sys.stderr)
        sys.exit(2)
