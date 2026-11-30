"""Create an expanded manual-label batch from existing M3 features."""

import csv
import random
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
INPUT_FILE = PROJECT_ROOT / "m3_dataset_output" / "features.csv"
OUTPUT_FILE = PROJECT_ROOT / "m3_dataset_output" / "manual_labels_expansion_batch01.csv"

PILOT_PUBLICATIONS = {
    "2608.24110",
    "2608.24688",
    "2608.25020",
    "2608.26002",
    "2608.27758",
}

PUBLICATION_SAMPLE_SIZE = 100
SAMPLE_SIZE = 20
TOP_SIZE = 5
BOTTOM_SIZE = 5
RANDOM_SIZE = 10
SEED = 42

random.seed(SEED)

# Pass 1: identify publications available in the feature dataset.
publications = set()

print("Pass 1/2: collecting publication IDs...")

with INPUT_FILE.open("r", encoding="utf-8-sig", newline="") as f:
    reader = csv.DictReader(f)
    for row in reader:
        pub = (row.get("publication_id") or "").strip()
        if pub and pub not in PILOT_PUBLICATIONS:
            publications.add(pub)

publications = sorted(publications)

if not publications:
    raise RuntimeError("No eligible publications found.")

# Select publications spread across the available sorted list.
count = min(PUBLICATION_SAMPLE_SIZE, len(publications))

if count == 1:
    selected_publications = [publications[len(publications) // 2]]
else:
    indices = [
        round(i * (len(publications) - 1) / (count - 1))
        for i in range(count)
    ]
    selected_publications = [publications[i] for i in indices]

selected_set = set(selected_publications)
grouped = {pub: [] for pub in selected_publications}

print(f"Selected {len(selected_set)} publications.")
print("Pass 2/2: collecting candidate rows...")

with INPUT_FILE.open("r", encoding="utf-8-sig", newline="") as f:
    reader = csv.DictReader(f)
    fieldnames = reader.fieldnames

    for row in reader:
        pub = (row.get("publication_id") or "").strip()
        if pub in selected_set:
            try:
                row["_score"] = float(row.get("baseline_score") or 0)
            except (TypeError, ValueError):
                row["_score"] = 0.0
            grouped[pub].append(row)

selected_rows = []

for pub in selected_publications:
    rows = grouped[pub]

    # Deduplicate candidates within a publication.
    unique = {}
    for row in rows:
        key = (
            (row.get("citation_key") or "").strip(),
            (row.get("candidate_arxiv_id") or "").strip(),
        )
        if key not in unique:
            unique[key] = row

    rows = list(unique.values())
    rows.sort(key=lambda r: r["_score"], reverse=True)

    top = rows[:TOP_SIZE]
    bottom_pool = rows[TOP_SIZE:]
    bottom = bottom_pool[-BOTTOM_SIZE:] if bottom_pool else []

    excluded = {
        (
            (r.get("citation_key") or "").strip(),
            (r.get("candidate_arxiv_id") or "").strip(),
        )
        for r in top + bottom
    }

    random_pool = [
        r for r in rows
        if (
            (r.get("citation_key") or "").strip(),
            (r.get("candidate_arxiv_id") or "").strip(),
        ) not in excluded
    ]

    random_sample = random.sample(
        random_pool,
        min(RANDOM_SIZE, len(random_pool)),
    )

    sample = top + bottom + random_sample

    if len(sample) < SAMPLE_SIZE:
        sample_keys = {
            (
                (r.get("citation_key") or "").strip(),
                (r.get("candidate_arxiv_id") or "").strip(),
            )
            for r in sample
        }

        extras = [
            r for r in rows
            if (
                (r.get("citation_key") or "").strip(),
                (r.get("candidate_arxiv_id") or "").strip(),
            ) not in sample_keys
        ]

        sample.extend(extras[:SAMPLE_SIZE - len(sample)])

    sample = sample[:SAMPLE_SIZE]

    for row in sample:
        row.pop("_score", None)
        row["label"] = ""
        row["notes"] = ""

    selected_rows.extend(sample)

    print(f"{pub}: {len(rows)} unique pairs -> {len(sample)} sampled")

if selected_rows:
    output_fields = list(fieldnames or [])

    for extra in ("label", "notes"):
        if extra not in output_fields:
            output_fields.append(extra)

    OUTPUT_FILE.parent.mkdir(parents=True, exist_ok=True)

    with OUTPUT_FILE.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=output_fields,
            extrasaction="ignore",
        )
        writer.writeheader()
        writer.writerows(selected_rows)

print("=" * 60)
print("EXPANSION LABEL BATCH 01")
print("=" * 60)
print("Publications selected:", len(selected_publications))
print("Pairs selected:", len(selected_rows))
print("Output:", OUTPUT_FILE)
print("Random seed:", SEED)
