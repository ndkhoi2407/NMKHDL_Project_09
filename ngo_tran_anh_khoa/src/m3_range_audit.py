import csv
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
INPUT_FILE = PROJECT_ROOT / "m3_dataset_output" / "my_range_summary.csv"

START = 24007
END = 29006

found = set()

with INPUT_FILE.open("r", encoding="utf-8-sig", newline="") as f:
    reader = csv.DictReader(f)

    for row in reader:
        publication_id = row["publication_id"].strip()

        try:
            number = int(publication_id.split(".")[1])
            if START <= number <= END:
                found.add(number)
        except (ValueError, IndexError):
            continue

expected = set(range(START, END + 1))
missing = sorted(expected - found)

print("=" * 50)
print("ID RANGE AUDIT")
print("=" * 50)
print("Expected IDs:", len(expected))
print("IDs with feature data:", len(found))
print("IDs missing from feature dataset:", len(missing))

if found:
    print("Smallest ID found:", f"2608.{min(found)}")
    print("Largest ID found:", f"2608.{max(found)}")

if missing:
    print("\nFirst 30 missing IDs:")
    for number in missing[:30]:
        print(f"2608.{number}")

print("\nAudit complete.")
