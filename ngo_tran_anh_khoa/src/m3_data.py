"""Data loading utilities for the M3 reference matching pipeline."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterator

from m3_preprocessing import normalize_arxiv_id


PROJECT_ROOT = Path(__file__).resolve().parent.parent
M1_DATA_DIR = PROJECT_ROOT / "data"
M2_DIR = PROJECT_ROOT / "m2_final"
BIBTEX_FILE = M2_DIR / "bibtex.jsonl"


def arxiv_id_to_folder(arxiv_id: str) -> str:
    """Convert normalized arXiv ID to the M1 folder convention."""
    normalized = normalize_arxiv_id(arxiv_id)
    return normalized.replace(".", "-")


def load_m1_references(arxiv_id: str) -> dict[str, dict[str, Any]]:
    """Load M1 references for one publication.

    Returns a dictionary keyed by normalized arXiv IDs.
    Invalid or empty reference files return an empty dictionary.
    """
    folder_name = arxiv_id_to_folder(arxiv_id)
    path = M1_DATA_DIR / folder_name / "references.json"

    if not path.exists():
        return {}

    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}

    if not isinstance(data, dict):
        return {}

    normalized = {}

    for ref_id, metadata in data.items():
        ref_id_normalized = normalize_arxiv_id(ref_id)

        if not ref_id_normalized:
            continue

        if not isinstance(metadata, dict):
            metadata = {}

        normalized[ref_id_normalized] = metadata

    return normalized


def iter_bibtex_entries() -> Iterator[dict[str, Any]]:
    """Stream all BibTeX records from the M2 output."""
    if not BIBTEX_FILE.exists():
        raise FileNotFoundError(f"Missing BibTeX file: {BIBTEX_FILE}")

    with BIBTEX_FILE.open("r", encoding="utf-8") as f:
        for line_number, line in enumerate(f, start=1):
            line = line.strip()

            if not line:
                continue

            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                print(f"Warning: invalid JSON at line {line_number}")
                continue

            if isinstance(record, dict):
                yield record


def load_bibtex_entries(arxiv_id: str) -> list[dict[str, Any]]:
    """Load BibTeX records for one publication by streaming the M2 file."""
    target_id = normalize_arxiv_id(arxiv_id)
    entries = []

    for record in iter_bibtex_entries():
        record_id = normalize_arxiv_id(record.get("arxiv_id"))

        if record_id == target_id:
            entries.append(record)

    return entries


def load_publication(arxiv_id: str) -> dict[str, Any]:
    """Load BibTeX entries and M1 references for one publication."""
    normalized_id = normalize_arxiv_id(arxiv_id)

    return {
        "arxiv_id": normalized_id,
        "bibtex": load_bibtex_entries(normalized_id),
        "references": load_m1_references(normalized_id),
    }


def publication_summary(arxiv_id: str) -> dict[str, int | str]:
    """Return the basic matching-space dimensions for one publication."""
    publication = load_publication(arxiv_id)

    return {
        "arxiv_id": publication["arxiv_id"],
        "bibtex_entries": len(publication["bibtex"]),
        "m1_references": len(publication["references"]),
        "candidate_pairs": (
            len(publication["bibtex"]) * len(publication["references"])
        ),
    }


if __name__ == "__main__":
    sample_id = "2608.24010"

    publication = load_publication(sample_id)

    print("=" * 60)
    print("M3 DATA LOADER SMOKE TEST")
    print("=" * 60)
    print("arXiv ID:", publication["arxiv_id"])
    print("BibTeX entries:", len(publication["bibtex"]))
    print("M1 references:", len(publication["references"]))
    print(
        "Candidate pairs:",
        len(publication["bibtex"]) * len(publication["references"]),
    )

    print("\nBibTeX sample:")
    if publication["bibtex"]:
        print(json.dumps(publication["bibtex"][0], ensure_ascii=False, indent=2))
    else:
        print("No BibTeX entries")

    print("\nReference sample:")
    if publication["references"]:
        first_ref_id, first_ref = next(iter(publication["references"].items()))
        print("Reference ID:", first_ref_id)
        print(json.dumps(first_ref, ensure_ascii=False, indent=2))
    else:
        print("No M1 references")
