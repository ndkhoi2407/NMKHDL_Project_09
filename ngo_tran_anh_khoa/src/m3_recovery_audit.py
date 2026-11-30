"""Audit M1/M2 source availability for the 1,394 missing M3 publications.
Streaming, read-only; does not modify existing M1/M2/M3 data or large outputs.
"""
from __future__ import annotations
import csv, json, re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / 'm3_dataset_output'
MISSING_FILE = OUT / 'missing_1394_ids.csv'
M2_FILE = ROOT / 'm2_final' / 'bibtex.jsonl'
DATA_DIR = ROOT / 'data'
AUDIT_FILE = OUT / 'missing_sources_audit.csv'


def norm_id(value):
    if value is None: return ''
    s = str(value).strip()
    s = re.sub(r'^(?:https?://)?(?:www\.)?arxiv\.org/(?:abs|pdf)/', '', s, flags=re.I)
    s = re.sub(r'\.pdf$', '', s, flags=re.I).strip()
    m = re.match(r'^(\d{4})[-.](\d{4,5})(?:v\d+)?$', s)
    return f'{m.group(1)}.{m.group(2)}' if m else s


def main():
    if not MISSING_FILE.exists(): raise FileNotFoundError(MISSING_FILE)
    targets = set()
    with MISSING_FILE.open('r', encoding='utf-8-sig', newline='') as f:
        for row in csv.DictReader(f):
            targets.add(norm_id(row.get('publication_id')))
    targets.discard('')
    print(f'Target IDs: {len(targets)}')

    m1_ok = set()
    for pid in targets:
        folder = DATA_DIR / pid.replace('.', '-')
        ref_path = folder / 'references.json'
        if ref_path.exists():
            try:
                data = json.loads(ref_path.read_text(encoding='utf-8'))
                if isinstance(data, dict) and data:
                    m1_ok.add(pid)
            except Exception:
                pass
    print(f'M1 references present and nonempty: {len(m1_ok)}')

    m2_ok = set()
    if not M2_FILE.exists(): raise FileNotFoundError(M2_FILE)
    print('Streaming m2_final/bibtex.jsonl once to find target IDs...')
    with M2_FILE.open('r', encoding='utf-8') as f:
        for line in f:
            line=line.strip()
            if not line: continue
            try: record=json.loads(line)
            except Exception: continue
            pid=norm_id(record.get('arxiv_id'))
            if pid in targets: m2_ok.add(pid)
    print(f'M2 BibTeX records found for target publications: {len(m2_ok)}')

    rows=[]
    for pid in sorted(targets):
        has_m1=pid in m1_ok
        has_m2=pid in m2_ok
        status=('both_sources_present' if has_m1 and has_m2 else
                'missing_m1' if not has_m1 and has_m2 else
                'missing_m2' if has_m1 and not has_m2 else 'missing_both')
        rows.append({'publication_id':pid,'m1_references_present':int(has_m1),
                     'm2_bibtex_present':int(has_m2),'recovery_status':status})
    with AUDIT_FILE.open('w', encoding='utf-8-sig', newline='') as f:
        w=csv.DictWriter(f, fieldnames=list(rows[0]) if rows else ['publication_id','m1_references_present','m2_bibtex_present','recovery_status'])
        w.writeheader(); w.writerows(rows)
    from collections import Counter
    counts=Counter(r['recovery_status'] for r in rows)
    print('\nAudit summary:')
    for k,v in sorted(counts.items()): print(f'{k}: {v}')
    print(f'\nOutput: {AUDIT_FILE}')

if __name__=='__main__': main()
