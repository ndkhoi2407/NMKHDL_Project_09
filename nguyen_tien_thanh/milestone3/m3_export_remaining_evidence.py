#!/usr/bin/env python3
"""Export unresolved M3 auto-label evidence to a compact ZIP (READ ONLY).

This does not modify original corpus files, label CSVs, or model outputs.
Uses only Python's standard library; supports Python 3.10+.
"""
from __future__ import annotations
import argparse
from collections import Counter
import csv
from datetime import datetime, timezone
import io
import json
from pathlib import Path
import sys
from zipfile import ZipFile, ZIP_DEFLATED


def read_json(path: Path):
    with path.open('r', encoding='utf-8-sig') as f:
        return json.load(f)


def read_csv(path: Path):
    with path.open('r', encoding='utf-8-sig', newline='') as f:
        return list(csv.DictReader(f))


def bytes_json(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(',', ':')).encode('utf-8')


def csv_bytes(rows, fields):
    stream = io.StringIO(newline='')
    writer = csv.DictWriter(stream, fieldnames=fields, extrasaction='ignore', lineterminator='\n')
    writer.writeheader()
    writer.writerows(rows)
    return ('\ufeff' + stream.getvalue()).encode('utf-8')


def make_export(data: Path, run: Path, preview: Path, out: Path):
    data, run, preview, out = map(lambda p: p.resolve(), (data, run, preview, out))
    if not data.is_dir() or not run.is_dir():
        raise ValueError('Cannot find --data or --run directory')
    if out.exists():
        raise ValueError(f'Output already exists: {out}. Use a new filename to avoid overwriting.')
    if not (run / 'selection.json').is_file():
        raise ValueError('Missing selection.json in run')
    selection = read_json(run / 'selection.json')
    auto = selection['auto']
    if len(set(auto)) != len(auto):
        raise ValueError('Duplicate publications in selection.auto')
    pfile = preview / 'proposals.csv'
    proposals = read_csv(pfile) if pfile.exists() else []
    by_key = {(r['publication_id'], r['citation_key']):r for r in proposals}
    if len(by_key) != len(proposals):
        raise ValueError('Duplicate keys in preview proposals.csv')
    out.parent.mkdir(parents=True, exist_ok=True)
    complete = 0
    unknown = 0
    reasons = Counter()
    cols = ['publication_id','bibtex_total','matched','no_match','unknown','complete']
    per_pub=[]
    with ZipFile(out, 'w', compression=ZIP_DEFLATED, compresslevel=6, allowZip64=True) as z:
        handle = io.BytesIO()
        for number,pid in enumerate(auto,1):
            auto_file = run/'auto_parts'/f'{pid}.csv'
            if not auto_file.is_file():
                raise ValueError(f'Missing auto_parts file for {pid}')
            labels = read_csv(auto_file)
            label_map = {}
            for row in labels:
                if row.get('publication_id') != pid or row.get('citation_key') in label_map:
                    raise ValueError(f'Duplicate or mismatched label row in {auto_file}')
                label_map[row['citation_key']]=row
            missing = [row for row in labels if row['status']=='unknown']
            for row in labels:
                if row['status'] not in ('matched', 'no_match','unknown'):
                    raise ValueError(f'Invalid label status in {auto_file}')
            per_pub.append({'publication_id':pid,'bibtex_total':len(labels),
                'matched':sum(x['status']=='matched' for x in labels),
                'no_match':sum(x['status']=='no_match' for x in labels),
                'unknown':len(missing),
                'complete':str(bool(labels) and not missing).lower()})
            if not missing:
                complete += int(bool(labels))
                if number%50==0: print(f'Processed {number}/{len(auto)} (no remaining in this publication)', flush=True)
                continue
            folder = data / pid.replace('.','-')
            parsed_file=folder/'parsed.json'
            refs_file=folder/'references.json'
            if not parsed_file.is_file() or not refs_file.is_file():
                raise ValueError(f'Missing parsed or references for {pid}: {folder}')
            parsed=read_json(parsed_file)
            bib=parsed.get('bibtex', [])
            if not isinstance(bib,list):
                raise ValueError(f'M2 bibtex is not a list for {pid}')
            bib_map={r['citation_key']:r for r in bib}
            if len(bib_map)!=len(bib) or set(bib_map)!=set(label_map):
                raise ValueError(f'BibTeX and label keys differ in {pid}')
            refs=read_json(refs_file)
            if not isinstance(refs,dict):
                raise ValueError(f'Invalid references.json for {pid}')
            z.writestr(f'references/{pid}.json', bytes_json(refs))
            for row in missing:
                key=row['citation_key']
                proposal=by_key.get((pid,key),{})
                reason=proposal.get('reason') or row.get('notes') or 'not_in_preview'
                reasons[reason] += 1
                item={'publication_id':pid, 'citation_key':key,
                    'bibtex':bib_map[key], 'original_label':row,
                    'preview_proposal':proposal}
                handle.write(bytes_json(item)+b'\n')
                unknown+=1
            if number%25==0:
                print(f'Processed {number}/{len(auto)} publications | unknown exported={unknown}', flush=True)
        z.writestr('unknown_entries.jsonl', handle.getvalue())
        z.writestr('selection.json', bytes_json(selection))
        manual = read_csv(run/'manual_labels.csv') if (run/'manual_labels.csv').exists() else []
        manual_unknown=sum(r.get('status')=='unknown' for r in manual)
        summary = {
            'type':'UNVERIFIED INPUT EVIDENCE -- NOT GOLD LABELS',
            'created_at_utc':datetime.now(timezone.utc).isoformat(),
            'source_data':str(data), 'source_run':str(run), 'source_preview':str(preview),
            'auto_selected':len(auto),'auto_complete':complete,
            'auto_incomplete':len(auto)-complete,
            'auto_unknown_exported':unknown,
            'manual_unknown':manual_unknown,
            'unresolved_combined':unknown+manual_unknown,
            'unknown_reasons':dict(reasons.most_common()),
            'files':'unknown_entries.jsonl; references/{pid}.json for incomplete publications; publication_gaps.csv',
            'important':'Automated proposals, including batch-approved labels, are not independent verification. Preserve uncertainty and do not auto-fill unknown as no_match.'
        }
        z.writestr('summary.json', json.dumps(summary,ensure_ascii=False,indent=2).encode('utf-8'))
        z.writestr('publication_gaps.csv',csv_bytes(per_pub,cols))
    print(json.dumps({k:summary[k] for k in ('auto_selected','auto_complete','auto_incomplete','auto_unknown_exported','manual_unknown','unresolved_combined')},ensure_ascii=False,indent=2))
    print(f'CREATED ZIP: {out} ({out.stat().st_size:,} bytes)',flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--data',type=Path,default=Path('data'))
    p.add_argument('--run',type=Path,default=Path('output/m3-batch-provisional'))
    p.add_argument('--preview',type=Path,default=Path('output/m3-batch-preview-v1'))
    p.add_argument('--out',type=Path,default=Path('output/m3-unresolved-evidence-v1.zip'))
    a=p.parse_args()
    try:
        make_export(a.data,a.run,a.preview,a.out)
    except (OSError,ValueError,KeyError,TypeError,csv.Error,json.JSONDecodeError) as e:
        p.exit(2,f'ERROR: {e}\n')
