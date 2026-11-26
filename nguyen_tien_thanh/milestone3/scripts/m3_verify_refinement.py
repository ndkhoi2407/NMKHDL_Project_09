"""Verify byte and row preservation against an existing refinement backup."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))
import m3


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--backup',type=Path,required=True)
    p.add_argument('--output',type=Path,default=ROOT/'output/m3-review')
    a = p.parse_args()
    protected = m3.read_json(a.backup/'protected_before.json')
    after = {}
    def hash_record(item):
        name,record = item
        path = Path(name)
        current = dict(bytes=path.stat().st_size,sha256=m3.digest(path))
        m3.require(current==record,f'Protected source changed: {name}')
        return name,current
    # Bounded concurrent reads reduce latency on Windows with many small files.
    with ThreadPoolExecutor(max_workers=8) as pool:
        for i,(name,current) in enumerate(pool.map(hash_record,protected.items()),1):
            after[name] = current
            if i%2500==0:
                print(f'Protected hashes {i}/{len(protected)}',flush=True)
    m3.save_json(a.output/'refinement_v4/protected_after.json',after)
    manifest = m3.read_json(a.backup/'backup_manifest.json')['sha256']
    changes = []
    for name,sha in manifest.items():
        if m3.digest(a.output/name)!=sha:
            changes.append(name.replace('\\','/'))
    allowed = {'auto_refine_report.json','label_qa.json'}
    m3.require(all(n in allowed or n.startswith('auto_parts/') for n in changes),'Unexpected run file change')
    preserved, promoted = Counter(),0
    selection = m3.read_json(a.output/'selection.json')
    for name in ['manual_labels.csv']+['auto_parts/'+pid+'.csv' for pid in selection['auto']]:
        old,new = list(m3.read_csv(a.backup/name)),list(m3.read_csv(a.output/name))
        m3.require(len(old)==len(new),'Row count changed')
        for x,y in zip(old,new):
            m3.require((x['publication_id'],x['citation_key'])==(y['publication_id'],y['citation_key']),'Row identity changed')
            if x['status']!='unknown' or name=='manual_labels.csv':
                m3.require(x==y,'Confirmed/manual row changed')
                preserved[x['source']+'/'+x['status']] += 1
            elif x!=y:
                m3.require(y['status']=='matched','Unexpected status change')
                promoted += 1
    report = dict(protected_files_verified=len(after),protected_bytes=sum(r['bytes'] for r in after.values()),
        protection_scope='All pre-scan JSON/JSONL recursively in data; all files in m3-ready. Raw TeX/PDF/archive content hashes not included.',
        before_manifest_sha256=m3.digest(a.backup/'protected_before.json'),after_manifest_sha256=m3.digest(a.output/'refinement_v4/protected_after.json'),
        preserved_rows=dict(preserved),promoted_rows=promoted,changed_original_run_files=changes,
        manual_sha256=m3.digest(a.output/'manual_labels.csv'),selection_sha256=m3.digest(a.output/'selection.json'))
    m3.save_json(a.output/'refinement_v4/preservation.json',report)
    print({k:v for k,v in report.items() if k!='changed_original_run_files'},flush=True)


if __name__=='__main__':
    main()
