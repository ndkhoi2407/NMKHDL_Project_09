import csv
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
INPUT_FILE = PROJECT_ROOT / "m3_dataset_output" / "source_audit.csv"
OUTPUT_FILE = PROJECT_ROOT / "m3_dataset_output" / "manual_label_candidates.csv"

MIN_BIBTEX = 20

candidates = []

with INPUT_FILE.open("r", encoding="utf-8-sig", newline="") as f:
    reader = csv.DictReader(f)

    for row in reader:
        if row["category"] != "has_both":
            continue

        bibtex_count = int(row["bibtex_count"])

        if bibtex_count >= MIN_BIBTEX:
            candidates.append({
                "publication_id": row["publication_id"],
                "bibtex_count": bibtex_count,
            })

candidates.sort(
    key=lambda x: (-x["bibtex_count"], x["publication_id"])
)

with OUTPUT_FILE.open("w", encoding="utf-8-sig", newline="") as f:
    writer = csv.DictWriter(
        f,
        fieldnames=["publication_id", "bibtex_count"]
    )
    writer.writeheader()
    writer.writerows(candidates)

print("=" * 50)
print("MANUAL LABEL CANDIDATE PREPARATION")
print("=" * 50)
print("Minimum BibTeX per publication:", MIN_BIBTEX)
print("Eligible publications:", len(candidates))
print("Output:", OUTPUT_FILE)

print("\nTop 20 candidates:")

for candidate in candidates[:20]:
    print(
        candidate["publication_id"],
        "-",
        candidate["bibtex_count"],
        "BibTeX"
    )

print("\nCandidate preparation complete.")
