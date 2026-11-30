"""Schema-contract-gated, offline six-table Parquet export and validation."""
from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import sys

from m3 import (Corpus, PRED_FIELDS, arxiv, check_labels, digest, label_fingerprint,
                ranked, read_json, require, save_json)

TABLES = ['papers', 'references', 'elements', 'hierarchy', 'bibtex', 'predictions']


def arrow():
    import pyarrow as pa
    import pyarrow.parquet as pq
    return pa, pq


def prediction_schema():
    pa, _ = arrow()
    return pa.schema([pa.field('arxiv_id', pa.string(), nullable=False),
                      pa.field('partition', pa.dictionary(pa.int8(), pa.string()), nullable=False),
                      pa.field('citation_key', pa.string(), nullable=False)] +
                     [pa.field(n, pa.string()) for n in PRED_FIELDS[3:]])


def contract_schema(fields):
    pa, _ = arrow()
    types = {'string': pa.string(), 'int32': pa.int32(), 'int64': pa.int64(),
             'float64': pa.float64(), 'bool': pa.bool_(), 'list[string]': pa.list_(pa.string()),
             'dictionary[int32,string]': pa.dictionary(pa.int32(), pa.string())}
    require(bool(fields), 'Official table column list must not be empty')
    require(len({f['name'] for f in fields}) == len(fields), 'Duplicate contract columns')
    require(all(f['type'] in types and isinstance(f['nullable'], bool) and f.get('source') for f in fields),
            'Contract requires primitive type, explicit nullable and source for each column')
    return pa.schema([pa.field(f['name'], types[f['type']], nullable=f['nullable']) for f in fields])


def load_contract(path):
    require(path is not None and path.is_file(),
            'GATE A: supply --contract with verified official M1/M2 names/types/nullability/mapping; see M3_GUIDE_VI.md')
    contract = read_json(path)
    require(contract.get('official_schema_source') and contract.get('verified_by'),
            'Contract must identify official schema source and verifier')
    require(set(contract['tables']) == set(TABLES[:-1]), 'Contract must contain exactly five M1/M2 tables')
    for fields in contract['tables'].values():
        contract_schema(fields)
    return contract


def iter_jsonl(path):
    with path.open(encoding='utf8') as f:
        for number, line in enumerate(f, 1):
            require(len(line) < 16 * 1024**2, f'Oversized JSONL row {path}:{number}')
            if line.strip():
                yield json.loads(line)


def source_rows(corpus, table, run):
    if table == 'predictions':
        yield from iter_jsonl(run / 'predictions.jsonl')
        return
    for pid in corpus.ids:
        if table == 'papers':
            yield dict(read_json(corpus.folder(pid) / 'metadata.json'), citing_arxiv_id=pid)
        elif table == 'references':
            _, _, refs = corpus.load(pid)
            for rid, r in sorted(refs.items()):
                yield dict(r, citing_arxiv_id=pid, reference_arxiv_id=rid)
        else:
            parsed, _, _ = corpus.load(pid)
            yield from parsed[table]


def project(row, fields):
    # No inferred missing columns or invented values; optional absent source is null
    # only when the human-verified contract explicitly permits absence.
    out = {}
    for field in fields:
        source = field['source']
        require(source in row or (field['nullable'] and field.get('allow_missing', False)),
                f'Contract source absent: {source}')
        out[field['name']] = row.get(source)
    return out


def check_table(table, schema):
    require(table.schema.equals(schema), f'Exact schema mismatch: {table.schema} != {schema}')
    for field in schema:
        require(field.nullable or table[field.name].null_count == 0, f'Null in required column: {field.name}')


def validate_source_schema(corpus, run, contract_path, batch_rows=25000):
    """Validate all five source tables through real Parquet roundtrips; no Gate B."""
    from datetime import date
    import time
    pa, pq = arrow()
    require(batch_rows > 0, 'batch_rows must be positive')
    require(not run.resolve().is_relative_to(corpus.root.resolve()), 'QA must be outside corpus')
    contract = load_contract(contract_path)
    schemas = {n: contract_schema(f) for n,f in contract['tables'].items()}
    buffers = {n: [] for n in schemas}
    stats = {n: dict(rows=0, parquet_batches=0, nulls=Counter(), missing_sources=Counter()) for n in schemas}
    inputs, empty_keys, started = {}, [], time.monotonic()
    status_hash = digest(corpus.root/'references_status.json')
    def flush(name):
        rows = buffers[name]
        if not rows:
            return
        table = pa.Table.from_pylist(rows, schema=schemas[name])
        check_table(table, schemas[name])
        sink = pa.BufferOutputStream()
        pq.write_table(table, sink, compression='zstd', use_dictionary=True)
        restored = pq.read_table(pa.BufferReader(sink.getvalue()))
        check_table(restored, schemas[name])
        require(table.equals(restored), f'Parquet values changed: {name}')
        stats[name]['rows'] += len(rows)
        stats[name]['parquet_batches'] += 1
        stats[name]['nulls'].update({f.name:table[f.name].null_count for f in schemas[name]})
        rows.clear()
    for i,pid in enumerate(corpus.ids,1):
        before = corpus.fingerprint(pid)
        parsed,bib,refs = corpus.load(pid)
        metadata = read_json(corpus.folder(pid)/'metadata.json')
        # Date validation does not transform or invent values.
        for value in [metadata.get('submission_date')] + (metadata.get('revised_dates') or []):
            if value is not None:
                date.fromisoformat(value)
        sources = dict(papers=[dict(metadata,citing_arxiv_id=pid)],
            references=(dict(r,citing_arxiv_id=pid,reference_arxiv_id=rid) for rid,r in refs.items()),
            elements=parsed['elements'],hierarchy=parsed['hierarchy'],bibtex=bib)
        for name,rows in sources.items():
            fields = contract['tables'][name]
            for row in rows:
                stats[name]['missing_sources'].update(f['name'] for f in fields if f['source'] not in row)
                projected = project(row,fields)
                if name=='bibtex' and projected['citation_key']=='':
                    empty_keys.append(dict(publication_id=pid,citation_key=''))
                buffers[name].append(projected)
                if len(buffers[name])>=batch_rows:
                    flush(name)
        require(corpus.fingerprint(pid)==before,f'Source changed during QA: {pid}')
        inputs[pid] = before
        if i%250==0:
            print(f'Schema QA {i}/{len(corpus.ids)}; {time.monotonic()-started:.1f}s',flush=True)
    for name in buffers:
        flush(name)
    require(digest(corpus.root/'references_status.json')==status_hash,'Reference status changed')
    require(prediction_schema().names==PRED_FIELDS,'Predictions column order mismatch')
    report = dict(passed=True, mode='five-source-tables-parquet-roundtrip-no-predictions',
        publications=len(corpus.ids),contract_sha256=digest(contract_path),tables=stats,
        schemas={n:str(s) for n,s in schemas.items()},prediction_schema=str(prediction_schema()),
        prediction_data_validated=False,empty_citation_keys=empty_keys,source_hashes=inputs,
        references_status_sha256=status_hash,elapsed_seconds=time.monotonic()-started)
    save_json(run/'schema_qa.json',report)
    print(json.dumps({n:s['rows'] for n,s in stats.items()},indent=2))
    return report


def write_shards(rows, folder, schema, shard_rows=25000):
    pa, pq = arrow()
    require(shard_rows > 0, 'shard_rows must be positive')
    folder.mkdir(parents=True, exist_ok=True)
    require(not list(folder.iterdir()), f'Incomplete table exists: {folder}; use new export destination')
    buffer, files = [], []
    def flush():
        table = pa.Table.from_pylist(buffer, schema=schema)
        check_table(table, schema)
        file = folder / f'part-{len(files):05d}.parquet'
        pq.write_table(table, file, compression='zstd', use_dictionary=True)
        files.append(dict(file=file.name, rows=len(buffer), sha256=digest(file)))
        buffer.clear()
    for row in rows:
        require(list(row) == schema.names, 'Column order/names differ from contract')
        buffer.append(row)
        if len(buffer) >= shard_rows:
            flush()
    if buffer or not files:
        flush()
    return files


def validate_predictions(corpus, run, rows):
    model = read_json(run / 'model.json')
    selection, grouped, _ = check_labels(corpus, run)
    require(model['label_sha256'] == label_fingerprint(grouped), 'Model label fingerprint stale')
    expected_splits = model['splits']
    previous, bib_keys, seen, refs = None, set(), set(), {}
    bib_map = {}
    seen_pubs = set()
    for row in rows:
        require(list(row) == PRED_FIELDS, 'Prediction columns/order mismatch')
        pid = row['arxiv_id']
        require(pid == arxiv(pid) and pid in expected_splits, 'Unselected or versioned citing ID')
        require(row['partition'] == expected_splits[pid], 'Split leakage/mismatch')
        if pid != previous:
            if previous is not None:
                require(seen == bib_keys, f'Incomplete predictions: {previous}')
            require(pid not in seen_pubs, 'Predictions must be grouped by publication')
            seen_pubs.add(pid)
            _, bib, refs = corpus.load(pid)
            bib_keys, seen = {b['citation_key'] for b in bib}, set()
            bib_map = {b['citation_key']: b for b in bib}
            previous = pid
        key = row['citation_key']
        require(key in bib_keys and key not in seen, 'Duplicate/unknown prediction entry')
        seen.add(key)
        truth = grouped.get(pid, {}).get(key, {}).get('matched_arxiv_id') or None
        require(row['groundtruth_arxiv_id'] == truth, 'Prediction groundtruth differs from labels')
        candidates = [row[f'cand_{i}'] for i in range(1, 6)]
        present = [c for c in candidates if c is not None]
        require(candidates == present + [None] * (5 - len(present)), 'Candidate null padding must be trailing')
        require(len(present) == min(5, len(refs)), 'Incorrect top-five candidate count')
        require(len(present) == len(set(present)) and all(c in refs for c in present), 'Duplicate/cross-publication candidate')
        require(present == [rid for _, rid in ranked(bib_map[key], refs, model)], 'Candidates are not model score ranked')
        yield row
    if previous is not None:
        require(seen == bib_keys, f'Incomplete predictions: {previous}')
    require(seen_pubs == set(expected_splits), 'Missing selected publication predictions')


def export(corpus, run, dest, contract_path, shard_rows):
    contract = load_contract(contract_path)
    require(not dest.resolve().is_relative_to(corpus.root.resolve()), 'Export must be outside corpus')
    # Validate predictions before writing any of the large M1/M2 tables.
    prediction_count = sum(1 for _ in validate_predictions(corpus, run, iter_jsonl(run / 'predictions.jsonl')))
    inputs = {pid: corpus.fingerprint(pid) for pid in corpus.ids}
    signature = dict(contract_sha256=digest(contract_path), predictions_sha256=digest(run / 'predictions.jsonl'),
                     model_sha256=digest(run / 'model.json'), inputs=inputs)
    manifest_path = dest / 'manifest.json'
    manifest = read_json(manifest_path) if manifest_path.exists() else dict(signature=signature, tables={})
    require(manifest['signature'] == signature, 'Export inputs changed; choose a new destination')
    for name in TABLES:
        if name in manifest['tables']:
            for f in manifest['tables'][name]:
                require(digest(dest / 'data' / name / f['file']) == f['sha256'], 'Shard hash changed')
            continue
        schema = prediction_schema() if name == 'predictions' else contract_schema(contract['tables'][name])
        rows = source_rows(corpus, name, run)
        if name != 'predictions':
            fields = contract['tables'][name]
            rows = (project(row, fields) for row in rows)
        manifest['tables'][name] = write_shards(rows, dest / 'data' / name, schema, shard_rows)
        save_json(manifest_path, manifest)
        print(f'Exported {name}: {sum(f["rows"] for f in manifest["tables"][name])}', flush=True)
    require(sum(f['rows'] for f in manifest['tables']['predictions']) == prediction_count, 'Prediction export count mismatch')
    yaml = '\n'.join(f'  - config_name: {n}\n    data_files:\n      - split: train\n        path: data/{n}/*.parquet' for n in TABLES)
    (dest / 'README.md').write_text('---\nconfigs:\n' + yaml + '\n---\n\n# Group 09 M3\n\n' +
        'Six relational tables. The HF split is `train` for every config; predictions.partition stores M3 train/valid/test.\n' +
        'Labels include human-reviewed and heuristic silver sources; null truth may mean no-match or unknown.\n' +
        'Provenance, label status, evaluation and official schema contract are retained locally with the source repository.\n' +
        f'\nCiting scope: {corpus.ids[0]} through {corpus.ids[-1]}. Reference IDs may lie outside this range.\n', encoding='utf8')
    save_json(dest / 'schema_contract.json', contract)


def validate(corpus, run, dest, contract_path, with_datasets=False):
    _, pq = arrow()
    contract = load_contract(contract_path)
    manifest = read_json(dest / 'manifest.json')
    require(manifest['signature']['contract_sha256'] == digest(contract_path), 'Contract changed since export')
    require(manifest['signature']['model_sha256'] == digest(run / 'model.json'), 'Model changed since export')
    for pid, hashes in manifest['signature']['inputs'].items():
        require(corpus.fingerprint(pid) == hashes, f'Export source changed: {pid}')
    require(set(manifest['tables']) == set(TABLES), 'Six configs required')
    counts = {}
    for name in TABLES:
        schema = prediction_schema() if name == 'predictions' else contract_schema(contract['tables'][name])
        count = 0
        actual = sorted((dest / 'data' / name).glob('*.parquet'))
        expected = {f['file'] for f in manifest['tables'][name]}
        require({p.name for p in actual} == expected, 'Unexpected/missing shards')
        for item in manifest['tables'][name]:
            p = dest / 'data' / name / item['file']
            require(digest(p) == item['sha256'], 'Shard hash mismatch')
            pf = pq.ParquetFile(p)
            require(pf.schema_arrow.equals(schema), f'Schema mismatch: {name}')
            local_count = 0
            for batch in pf.iter_batches(batch_size=4096):
                check_table(batch, schema)
                local_count += batch.num_rows
            require(local_count == item['rows'], 'Manifest row count mismatch')
            count += local_count
        counts[name] = count
    def prediction_rows():
        for p in sorted((dest / 'data/predictions').glob('*.parquet')):
            for b in pq.ParquetFile(p).iter_batches(batch_size=4096):
                yield from b.to_pylist()
    require(sum(1 for _ in validate_predictions(corpus, run, prediction_rows())) == counts['predictions'], 'Prediction QA failed')
    if with_datasets:
        import os
        os.environ['HF_HUB_OFFLINE'] = '1'
        os.environ['HF_DATASETS_OFFLINE'] = '1'
        from datasets import load_dataset
        for name in TABLES:
            ds = load_dataset(str(dest.resolve()), name=name, split='train', streaming=True)
            require(sum(1 for _ in ds) == counts[name], f'datasets local config mismatch: {name}')
    save_json(dest / 'qa.json', dict(rows=counts, datasets_offline_verified=with_datasets,
                                   manifest_sha256=digest(dest / 'manifest.json'),
                                   readme_sha256=digest(dest / 'README.md')))
    print(json.dumps(counts, indent=2))


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('command', choices=['export', 'validate', 'validate-sources'])
    ap.add_argument('--data', type=Path, default=Path('data'))
    ap.add_argument('--run', type=Path, default=Path('output/m3-ready'))
    ap.add_argument('--dest', type=Path, default=Path('hf_dataset'))
    ap.add_argument('--contract', type=Path)
    ap.add_argument('--shard-rows', type=int, default=25000)
    ap.add_argument('--with-datasets', action='store_true')
    a = ap.parse_args()
    corpus = Corpus(a.data)
    if a.command == 'validate-sources':
        validate_source_schema(corpus, a.run, a.contract, a.shard_rows)
    elif a.command == 'export':
        export(corpus, a.run, a.dest, a.contract, a.shard_rows)
    else:
        validate(corpus, a.run, a.dest, a.contract, a.with_datasets)


if __name__ == '__main__':
    try:
        main()
    except (ValueError, OSError, KeyError, ImportError) as exc:
        print(f'BLOCKED: {exc}', file=sys.stderr)
        sys.exit(2)
