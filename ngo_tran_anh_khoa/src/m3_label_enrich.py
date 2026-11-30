import sys
sys.path.insert(0, "src")

import csv
from m3_data import load_m1_references, load_bibtex_entries

INPUT_FILE = "m3_dataset_output/manual_labels.csv"
OUTPUT_FILE = "m3_dataset_output/manual_labels_review.csv"

with open(INPUT_FILE, encoding="utf-8-sig", newline="") as f:
    rows = list(csv.DictReader(f))

pub_cache = {}

for row in rows:
    pub_id = row["publication_id"]

    if pub_id not in pub_cache:
        pub_cache[pub_id] = {
            "bib": load_bibtex_entries(pub_id),
            "refs": load_m1_references(pub_id),
        }

    data = pub_cache[pub_id]

    bib_entry = next(
        (entry for entry in data["bib"]
         if entry.get("citation_key") == row["citation_key"]),
        {}
    )

    ref_entry = data["refs"].get(row["candidate_arxiv_id"], {})

    row["bib_title"] = bib_entry.get("title", "")
    row["bib_authors"] = "; ".join(bib_entry.get("authors", []))
    row["bib_year"] = bib_entry.get("year", "")
    row["bib_doi"] = bib_entry.get("doi", "")

    row["ref_title"] = ref_entry.get("title", "")
    row["ref_authors"] = "; ".join(ref_entry.get("authors", []))
    row["ref_year"] = ref_entry.get("year", "")
    row["ref_arxiv_id"] = row["candidate_arxiv_id"]

fieldnames = list(rows[0].keys())

with open(OUTPUT_FILE, "w", encoding="utf-8-sig", newline="") as f:
    writer = csv.DictWriter(f, fieldnames=fieldnames)
    writer.writeheader()
    writer.writerows(rows)

print("Enriched file created:", OUTPUT_FILE)
print("Total pairs:", len(rows))
print("Total publications:", len(pub_cache))
