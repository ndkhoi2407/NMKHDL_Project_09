import csv
from collections import Counter
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
INPUT_FILE = PROJECT_ROOT / "m3_dataset_output" / "features.csv"
OUTPUT_FILE = PROJECT_ROOT / "m3_dataset_output" / "my_range_summary.csv"

START = 24007
END = 29006

counts = Counter()

print("Scanning feature dataset...")

with INPUT_FILE.open("r", encoding="utf-8-sig", newline="") as f:
    reader = csv.DictReader(f)

    for row in reader:
        publication_id = row.get("publication_id", "").strip()

        if publication_id.startswith("2608."):
            try:
                number = int(publication_id.split(".")[1])

                if START <= number <= END:
                    counts[publication_id] += 1
            except (ValueError, IndexError):
                continue

matched_ids = sorted(counts, key=lambda x: int(x.split(".")[1]))

with OUTPUT_FILE.open("w", encoding="utf-8-sig", newline="") as f:
    writer = csv.writer(f)
    writer.writerow(["publication_id", "feature_pairs"])

    for publication_id in matched_ids:
        writer.writerow([publication_id, counts[publication_id]])

print("=" * 50)
print("RANGE CHECK SUMMARY")
print("=" * 50)
print("Assigned range: 2608.24007 - 2608.29006")
print("Publications with feature data:", len(counts))
print("Total feature pairs in assigned range:", sum(counts.values()))
print("Output:", OUTPUT_FILE)
print("Range check complete.")
