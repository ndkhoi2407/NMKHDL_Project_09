#!/usr/bin/env python3
"""Gom du lieu ung vien M3 de kiem chung review_sample.csv, chi doc du lieu.

Dat script o thu muc goc project, hoac goi bang duong dan tuyet doi.
Python 3.10+; khong can thu vien ngoai.
"""
import argparse
import csv
import hashlib
import io
import json
from pathlib import Path
import sys
import zipfile

RULES = {"abstain", "cited_id_outside_pool", "joint_metadata_reject", "unique_exact_title"}


def sha256(content):
    return hashlib.sha256(content).hexdigest()


def main():
    p = argparse.ArgumentParser(description="Gom CSV va references.json theo publication de gui kiem chung M3")
    p.add_argument('--data', type=Path, default=Path('data'), help='Thu muc corpus M3')
    p.add_argument('--csv', type=Path, default=Path('output/m3-batch-preview-v1/review_sample.csv'))
    p.add_argument('--out', type=Path, default=Path('output/m3-review-evidence.zip'))
    p.add_argument('--only-pending', action='store_true', help='Chi lay nhung dong chua duoc review')
    args = p.parse_args()

    corpus = args.data.resolve()
    source = args.csv.resolve()
    dest = args.out.resolve()
    if not source.is_file():
        p.error(f'Khong tim thay review_sample.csv: {source}')
    if not corpus.is_dir():
        p.error(f'Khong tim thay thu muc data: {corpus}')
    if dest.exists():
        p.error(f'File dau ra da ton tai; doi --out hoac sao luu truoc: {dest}')

    raw_csv = source.read_bytes()
    try:
        decoded = raw_csv.decode('utf-8-sig')
        reader = csv.DictReader(io.StringIO(decoded, newline=''))
        rows = list(reader)
    except (UnicodeError, csv.Error) as exc:
        p.error(f'Khong doc duoc CSV: {exc}')
    required = {'publication_id', 'citation_key', 'rule', 'bib_title', 'best_id', 'truth_status'}
    if not reader.fieldnames or not required.issubset(set(reader.fieldnames)):
        p.error(f'CSV thieu cot: {sorted(required - set(reader.fieldnames or []))}')
    if not rows:
        p.error('CSV khong co dong nao')
    keys = [(r['publication_id'], r['citation_key']) for r in rows]
    if len(keys) != len(set(keys)):
        p.error('Co cap publication_id/citation_key bi trung')
    selected = [r for r in rows if r.get('rule') in RULES and (not args.only_pending or not r.get('truth_status', '').strip())]
    pids = sorted({r['publication_id'].strip() for r in selected})
    if not pids or any(not pid or '/' in pid or '\\' in pid or '..' in pid for pid in pids):
        p.error('publication_id khong hop le')

    # The M3 corpus may use a nested directory layout.  Use the exact same
    # path resolver as the already-working `src/m3.py`, not data/<pid>.
    repo_roots = [Path.cwd().resolve(), Path(__file__).resolve().parent]
    repo = next((r for r in repo_roots if (r / 'src' / 'm3.py').is_file()), None)
    if repo is None:
        p.error('Khong thay src/m3.py. Hay cd vao thu muc goc report_repo_24127121 truoc khi chay.')
    sys.path.insert(0, str(repo / 'src'))
    try:
        import m3
        dataset = m3.Corpus(corpus)
        pool_paths = {pid: Path(dataset.folder(pid)) / 'references.json' for pid in pids}
    except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError) as exc:
        p.error(f'Khong the lay duong dan corpus bang src/m3.py: {exc}')

    print(f'Dang dung m3.Corpus.folder() tu {repo / "src" / "m3.py"}', flush=True)
    first = pids[0]
    print(f'Vi du: {first} -> {pool_paths[first]}', flush=True)
    missing = [str(path) for path in pool_paths.values() if not path.is_file()]
    if missing:
        print('Khong tim thay references.json cho cac publication:', file=sys.stderr)
        for x in missing[:25]:
            print('  ' + x, file=sys.stderr)
        print('Kiem tra --data hoac thu muc M3; chuong trinh chua tao ZIP.', file=sys.stderr)
        return 2

    manifest = {
        'description': 'Read-only evidence bundle for M3 independent label validation',
        'source_csv_sha256': sha256(raw_csv),
        'total_csv_rows': len(rows),
        'selected_rows': len(selected),
        'selected_publications': len(pids),
        'selection': 'pending only' if args.only_pending else 'all review rows',
        'files': {},
    }
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        with zipfile.ZipFile(dest, mode='x', compression=zipfile.ZIP_DEFLATED, compresslevel=6) as z:
            z.writestr('review_sample.csv', raw_csv)
            for i, pid in enumerate(pids, start=1):
                path = pool_paths[pid]
                b = path.read_bytes()
                try:
                    json.loads(b.decode('utf-8-sig'))
                except (UnicodeError, json.JSONDecodeError) as exc:
                    raise ValueError(f'JSON khong hop le {path}: {exc}') from exc
                rel = f'candidate_pools/{pid}/references.json'
                z.writestr(rel, b)
                manifest['files'][rel] = {'size_bytes': len(b), 'sha256': sha256(b)}
                if i % 25 == 0 or i == len(pids):
                    print(f'Da gom {i}/{len(pids)} publications', flush=True)
            z.writestr('manifest.json', json.dumps(manifest, ensure_ascii=False, indent=2))
    except Exception:
        if dest.exists():
            dest.unlink()
        raise
    print(f'HOAN THANH: {dest}')
    print(f'CSV: {len(rows)} dong | da gom: {len(selected)} dong, {len(pids)} publications')
    print(f'Kich thuoc ZIP: {dest.stat().st_size:,} bytes')
    print('Khong thay doi file CSV, references.json, nhan hoac run goc.')
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (OSError, ValueError, zipfile.BadZipFile) as exc:
        print(f'LOI: {exc}', file=sys.stderr)
        sys.exit(2)
