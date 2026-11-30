from collections import Counter
from pathlib import Path

from m3_data import iter_bibtex_entries, load_m1_references
from m3_preprocessing import normalize_arxiv_id

START = 24007
END = 29006

PROJECT_ROOT = Path(__file__).resolve().parent.parent
OUTPUT_DIR = PROJECT_ROOT / "m3_dataset_output"

expected_ids = {
    normalize_arxiv_id(f"2608.{number}")
    for number in range(START, END + 1)
}

bibtex_counts = Counter()

print("Scanning M2 BibTeX data...")

for record in iter_bibtex_entries():
    publication_id = normalize_arxiv_id(record.get("arxiv_id"))

    if publication_id in expected_ids:
        bibtex_counts[publication_id] += 1

print("Checking M1 references...")

m1_ids = set()

for publication_id in expected_ids:
    references = load_m1_references(publication_id)

    if references:
        m1_ids.add(publication_id)

categories = {
    "has_both": [],
    "no_bibtex": [],
    "no_m1_references": [],
    "no_both": [],
}

for publication_id in sorted(expected_ids):
    has_bibtex = bibtex_counts[publication_id] > 0
    has_m1 = publication_id in m1_ids

    if has_bibtex and has_m1:
        categories["has_both"].append(publication_id)
    elif not has_bibtex and not has_m1:
        categories["no_both"].append(publication_id)
    elif not has_bibtex:
        categories["no_bibtex"].append(publication_id)
    else:
        categories["no_m1_references"].append(publication_id)

print("=" * 60)
print("M1 / M2 SOURCE AUDIT")
print("=" * 60)
print("Assigned IDs:", len(expected_ids))
print("IDs with M2 BibTeX:", sum(1 for x in expected_ids if bibtex_counts[x] > 0))
print("IDs with M1 references:", len(m1_ids))
print("IDs with both sources:", len(categories["has_both"]))
print("IDs without M2 BibTeX:", len(categories["no_bibtex"]))
print("IDs without M1 references:", len(categories["no_m1_references"]))
print("IDs without both sources:", len(categories["no_both"]))

OUTPUT_FILE = OUTPUT_DIR / "source_audit.csv"

with OUTPUT_FILE.open("w", encoding="utf-8-sig", newline="") as f:
    import csv

    writer = csv.writer(f)
    writer.writerow(["publication_id", "bibtex_count", "has_m1_references", "category"])

    for publication_id in sorted(expected_ids):
        has_bibtex = bibtex_counts[publication_id] > 0
        has_m1 = publication_id in m1_ids

        if has_bibtex and has_m1:
            category = "has_both"
        elif not has_bibtex and not has_m1:
            category = "no_both"
        elif not has_bibtex:
            category = "no_bibtex"
        else:
            category = "no_m1_references"

        writer.writerow([
            publication_id,
            bibtex_counts[publication_id],
            has_m1,
            category
        ])

print("Audit file:", OUTPUT_FILE)
print("Source audit complete.")
