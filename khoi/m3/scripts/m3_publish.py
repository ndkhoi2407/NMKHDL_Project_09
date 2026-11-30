"""USER-RUN ONLY: explicit public Hugging Face publication and streaming verification."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from m3 import digest, require
from m3_export import TABLES


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--folder', type=Path, default=Path('hf_dataset'))
    ap.add_argument('--repo', required=True, help='Your HF username/dataset-name')
    ap.add_argument('--confirm-public-upload', action='store_true')
    ap.add_argument('--verify-only', action='store_true')
    a = ap.parse_args()
    require(a.verify_only or a.confirm_public_upload, 'Remote writes require --confirm-public-upload')
    qa = json.loads((a.folder / 'qa.json').read_text(encoding='utf8'))
    require(qa['datasets_offline_verified'], 'Run local six-config QA with --with-datasets first')
    require(digest(a.folder / 'manifest.json') == qa['manifest_sha256'] and
            digest(a.folder / 'README.md') == qa['readme_sha256'], 'Artifacts changed since local QA')
    manifest = json.loads((a.folder / 'manifest.json').read_text(encoding='utf8'))
    for name, shards in manifest['tables'].items():
        require({p.name for p in (a.folder / 'data' / name).glob('*.parquet')} == {s['file'] for s in shards}, 'Shard list changed')
        for shard in shards:
            require(digest(a.folder / 'data' / name / shard['file']) == shard['sha256'], 'Shard changed since QA')
    from huggingface_hub import HfApi, login
    if not a.verify_only:
        # Secure library prompt; never accept token on the command line or print it.
        login()
        api = HfApi()
        api.create_repo(repo_id=a.repo, repo_type='dataset', private=False, exist_ok=True)
        require(not api.repo_info(a.repo, repo_type='dataset').private, 'Existing repo is private; make it public yourself')
        api.upload_folder(repo_id=a.repo, repo_type='dataset', folder_path=str(a.folder),
                          allow_patterns=['README.md', 'data/*/*.parquet'])
    from datasets import load_dataset
    for name in TABLES:
        ds = load_dataset(a.repo, name=name, split='train', streaming=True, token=False)
        row = next(iter(ds), None)
        require(row is not None or qa['rows'][name] == 0, f'Public config empty: {name}')
        print(f'Public streaming sample OK: {name}')
    print(f'https://huggingface.co/datasets/{a.repo}')


if __name__ == '__main__':
    main()
