"""Create a stratified pilot sample for manual labeling."""

import csv
import random
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
INPUT_FILE = PROJECT_ROOT / "m3_dataset_output" / "features.csv"
OUTPUT_FILE = PROJECT_ROOT / "m3_dataset_output" / "manual_labels.csv"

PUBLICATIONS = [
    "2608.24110",
    "2608.24688",
    "2608.25020",
    "2608.26002",
    "2608.27758",
]

SAMPLE_SIZE = 20
TOP_SIZE = 5
BOTTOM_SIZE = 5
RANDOM_SIZE = 10
SEED = 42

random.seed(SEED)

grouped = {pub: [] for pub in PUBLICATIONS}

with INPUT_FILE.open("r", encoding="utf-8-sig", newline="") as f:
    reader = csv.DictReader(f)

    for row in reader:
        pub = row.get("publication_id")

        if pub in grouped:
            row["_score"] = float(row.get("baseline_score") or 0)
            grouped[pub].append(row)

selected = []

for pub in PUBLICATIONS:
    rows = grouped[pub]
    rows.sort(key=lambda row: row["_score"], reverse=True)

    # Select top-scoring pairs.
    top = rows[:TOP_SIZE]

    # Select bottom-scoring pairs without overlapping the top group.
    remaining = rows[TOP_SIZE:]
    bottom = remaining[-BOTTOM_SIZE:] if remaining else []

    # Remove selected top and bottom pairs from the random pool.
    excluded_keys = {
        (
            row.get("publication_id", ""),
            row.get("citation_key", ""),
            row.get("candidate_arxiv_id", ""),
        )
        for row in top + bottom
    }

    random_pool = [
        row for row in rows
        if (
            row.get("publication_id", ""),
            row.get("citation_key", ""),
            row.get("candidate_arxiv_id", ""),
        ) not in excluded_keys
    ]

    random_sample = random.sample(
        random_pool,
        min(RANDOM_SIZE, len(random_pool)),
    )

    sample = top + bottom + random_sample

    # If fewer than 20 pairs were selected, fill from remaining pairs.
    if len(sample) < SAMPLE_SIZE:
        sample_keys = {
            (
                row.get("publication_id", ""),
                row.get("citation_key", ""),
                row.get("candidate_arxiv_id", ""),
            )
            for row in sample
        }

        extras = [
            row for row in rows
            if (
                row.get("publication_id", ""),
                row.get("citation_key", ""),
                row.get("candidate_arxiv_id", ""),
            ) not in sample_keys
        ]

        sample.extend(extras[:SAMPLE_SIZE - len(sample)])

    sample = sample[:SAMPLE_SIZE]

    for row in sample:
        row.pop("_score", None)
        row["label"] = ""
        row["notes"] = ""

    selected.extend(sample)

    print(
        f"{pub}: {len(rows)} available pairs, "
        f"{len(sample)} sampled"
    )

if selected:
    output_fields = list(selected[0].keys())

    OUTPUT_FILE.parent.mkdir(parents=True, exist_ok=True)

    with OUTPUT_FILE.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=output_fields)
        writer.writeheader()
        writer.writerows(selected)

print("=" * 60)
print("MANUAL LABEL SAMPLE")
print("=" * 60)
print("Total sampled:", len(selected))
print("Output:", OUTPUT_FILE)
print("Random seed:", SEED)
