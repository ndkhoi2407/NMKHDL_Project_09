import csv
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
INPUT_FILE = PROJECT_ROOT / "m3_dataset_output" / "manual_label_candidates.csv"
OUTPUT_FILE = PROJECT_ROOT / "m3_dataset_output" / "manual_label_shortlist.csv"

MIN_BIBTEX = 20
MAX_BIBTEX = 100

shortlist = []

with INPUT_FILE.open("r", encoding="utf-8-sig", newline="") as f:
    reader = csv.DictReader(f)

    for row in reader:
        count = int(row["bibtex_count"])

        if MIN_BIBTEX <= count <= MAX_BIBTEX:
            shortlist.append({
                "publication_id": row["publication_id"],
                "bibtex_count": count,
            })

shortlist.sort(
    key=lambda x: (-x["bibtex_count"], x["publication_id"])
)

with OUTPUT_FILE.open("w", encoding="utf-8-sig", newline="") as f:
    writer = csv.DictWriter(
        f,
        fieldnames=["publication_id", "bibtex_count"]
    )
    writer.writeheader()
    writer.writerows(shortlist)

print("=" * 50)
print("MANUAL LABEL SHORTLIST")
print("=" * 50)
print("BibTeX range:", MIN_BIBTEX, "-", MAX_BIBTEX)
print("Eligible publications:", len(shortlist))
print("Output:", OUTPUT_FILE)

print("\nTop 30 shortlisted publications:")

for item in shortlist[:30]:
    print(item["publication_id"], "-", item["bibtex_count"], "BibTeX")

print("\nShortlist generation complete.")
