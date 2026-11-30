"""Build a feature dataset across publications for M3."""

from __future__ import annotations

import csv
from collections import defaultdict
from pathlib import Path

from m3_data import iter_bibtex_entries, load_m1_references
from m3_features import generate_pair_features
from m3_preprocessing import normalize_arxiv_id


PROJECT_ROOT = Path(__file__).resolve().parent.parent
OUTPUT_DIR = PROJECT_ROOT / "m3_dataset_output"
OUTPUT_FILE = OUTPUT_DIR / "features.csv"


def main():
    print("=" * 60)
    print("M3 FEATURE DATASET GENERATION")
    print("=" * 60)

    grouped_bibtex = defaultdict(list)

    for record in iter_bibtex_entries():
        publication_id = normalize_arxiv_id(record.get("arxiv_id"))

        if publication_id:
            grouped_bibtex[publication_id].append(record)

    print("Publications found in M2:", len(grouped_bibtex))

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    total_pairs = 0
    processed = 0
    skipped = 0

    feature_columns = [
        "publication_id",
        "citation_key",
        "candidate_arxiv_id",
        "title_exact",
        "title_similarity",
        "title_token_jaccard",
        "title_length_ratio",
        "author_overlap",
        "author_jaccard",
        "year_difference",
        "year_exact",
        "doi_exact",
        "bib_title_suspicious",
        "ref_title_suspicious",
        "baseline_score",
    ]

    with OUTPUT_FILE.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=feature_columns)
        writer.writeheader()

        for publication_id, bibtex_entries in grouped_bibtex.items():
            references = load_m1_references(publication_id)

            if not references or not bibtex_entries:
                skipped += 1
                continue

            publication = {
                "arxiv_id": publication_id,
                "bibtex": bibtex_entries,
                "references": references,
            }

            pairs = generate_pair_features(publication)

            for pair in pairs:
                pair["publication_id"] = publication_id

            writer.writerows(pairs)

            total_pairs += len(pairs)
            processed += 1

            print(
                f"[{processed}] {publication_id}: "
                f"{len(bibtex_entries)} BibTeX, "
                f"{len(references)} references, "
                f"{len(pairs)} pairs"
            )

    print("\n" + "=" * 60)
    print("DATASET GENERATION SUMMARY")
    print("=" * 60)
    print("Publications processed:", processed)
    print("Publications skipped:", skipped)
    print("Total feature pairs:", total_pairs)
    print("Output:", OUTPUT_FILE)
    print("Feature dataset generation complete.")


if __name__ == "__main__":
    main()
