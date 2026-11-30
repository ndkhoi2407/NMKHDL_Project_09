import csv
from pathlib import Path

from m3_data import load_bibtex_entries

PROJECT_ROOT = Path(__file__).resolve().parent.parent
OUTPUT_DIR = PROJECT_ROOT / "m3_dataset_output"
OUTPUT_FILE = OUTPUT_DIR / "manual_label_inspection.csv"

PUBLICATIONS = [
    "2608.24110",
    "2608.24688",
    "2608.25020",
    "2608.26002",
    "2608.27758",
]

FIELDS = [
    "publication_id",
    "citation_key",
    "title",
    "author",
    "year",
    "doi",
    "url",
]

rows = []

for publication_id in PUBLICATIONS:
    entries = load_bibtex_entries(publication_id)

    print(f"\n{publication_id}: {len(entries)} BibTeX entries")

    for entry in entries:
        rows.append({
            "publication_id": publication_id,
            "citation_key": entry.get("citation_key", entry.get("key", "")),
            "title": entry.get("title", ""),
            "author": entry.get("author", ""),
            "year": entry.get("year", ""),
            "doi": entry.get("doi", ""),
            "url": entry.get("url", ""),
        })

OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

with OUTPUT_FILE.open("w", encoding="utf-8-sig", newline="") as f:
    writer = csv.DictWriter(f, fieldnames=FIELDS)
    writer.writeheader()
    writer.writerows(rows)

print("=" * 50)
print("LABEL INSPECTION DATA")
print("=" * 50)
print("Publications:", len(PUBLICATIONS))
print("Total BibTeX entries extracted:", len(rows))
print("Output:", OUTPUT_FILE)
print("Inspection extraction complete.")
