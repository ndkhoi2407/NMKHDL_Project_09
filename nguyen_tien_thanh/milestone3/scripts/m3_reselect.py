"""Create a new run with smaller manual pool; leave the source run untouched."""
import argparse
import csv
import json
from pathlib import Path
import shutil
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from m3 import Corpus, prepare, read_json, require, save_json, label_map, quotas


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--source', type=Path, default=ROOT / 'output/m3-ready')
    p.add_argument('--dest', type=Path, default=ROOT / 'output/m3-review')
    p.add_argument('--data', type=Path, default=ROOT / 'data')
    a = p.parse_args()
    require(not a.dest.exists(), 'Destination exists; choose a new run to preserve labels')
    old = read_json(a.source / 'selection.json')
    require(old['members'] == 1, 'Reselection helper currently supports the individual one-member run')
    require(all(r['status'] == 'unknown' for r in csv.DictReader((a.source / 'manual_labels.csv').open(encoding='utf-8-sig'))),
            'Confirmed manual labels exist; stop and migrate them explicitly')
    audit = read_json(a.source / 'audit.json')
    exclude = set(old['auto']) | set(old['manual'])
    choices = [r for r in audit['publications'] if r['publication_id'] not in exclude
               and r['reference_status'] == 'ok' and 20 <= r['bibtex'] <= 35 and r['references'] >= 10]
    choices.sort(key=lambda r: (abs(r['bibtex'] - 25), -r['references'], r['publication_id']))
    require(len(choices) >= 5, 'Not enough compact manual publications')
    selected = [r['publication_id'] for r in choices[:5]]
    a.dest.mkdir(parents=True)
    shutil.copy2(a.source / 'audit.json', a.dest / 'audit.json')
    shutil.copy2(a.source / 'audit.md', a.dest / 'audit.md')
    corpus = Corpus(a.data)
    prepare(corpus, a.dest, 1, old['seed'], manual_ids=selected, auto_ids=old['auto'])
    (a.dest / 'auto_parts').mkdir()
    for pid in old['auto']:
        shutil.copy2(a.source / 'auto_parts' / (pid + '.csv'), a.dest / 'auto_parts' / (pid + '.csv'))
    selection = read_json(a.dest / 'selection.json')
    qa = quotas(corpus, selection, label_map(corpus, a.dest, selection))
    save_json(a.dest / 'label_qa.json', qa)
    save_json(a.dest / 'migration.json', dict(source=str(a.source), preserved_auto_files=len(old['auto']),
                                             old_manual=old['manual'], new_manual=selected,
                                             old_manual_all_unknown=True))
    print(json.dumps(dict(new_manual=selected, manual_entries=sum(r['bibtex'] for r in choices[:5]),
                          preserved_auto_files=len(old['auto']), auto_complete=len(qa['auto_complete']),
                          unresolved=qa['unresolved_entries']), indent=2))


if __name__ == '__main__':
    try:
        main()
    except (ValueError, OSError, KeyError) as exc:
        print(f'BLOCKED: {exc}', file=sys.stderr)
        sys.exit(2)
