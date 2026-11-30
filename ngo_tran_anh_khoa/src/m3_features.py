"""Feature engineering and heuristic baseline for M3."""

from __future__ import annotations

import json
from typing import Any

from rapidfuzz import fuzz

from m3_data import load_publication
from m3_preprocessing import (
    normalize_authors,
    normalize_doi,
    normalize_title,
    title_is_suspicious,
    title_length_ratio,
    title_token_set,
)


def safe_year(value: Any) -> int | None:
    """Parse a year conservatively."""
    if value is None:
        return None

    try:
        year = int(str(value).strip()[:4])
        if 1000 <= year <= 2100:
            return year
    except (ValueError, TypeError):
        pass

    return None


def author_similarity(authors_a: Any, authors_b: Any) -> dict[str, float | int]:
    """Compute author set overlap and similarity."""
    set_a = set(normalize_authors(authors_a))
    set_b = set(normalize_authors(authors_b))

    intersection = set_a & set_b
    union = set_a | set_b

    jaccard = len(intersection) / len(union) if union else 0.0

    return {
        "author_overlap": len(intersection),
        "author_jaccard": jaccard,
    }


def compute_pair_features(
    bib: dict[str, Any],
    ref_id: str,
    ref: dict[str, Any],
) -> dict[str, Any]:
    """Compute matching features for a BibTeX-reference pair."""

    bib_title = bib.get("title") or ""
    ref_title = ref.get("title") or ""

    norm_bib_title = normalize_title(bib_title)
    norm_ref_title = normalize_title(ref_title)

    title_exact = bool(
        norm_bib_title
        and norm_ref_title
        and norm_bib_title == norm_ref_title
    )

    title_similarity = (
        fuzz.ratio(norm_bib_title, norm_ref_title) / 100.0
        if norm_bib_title and norm_ref_title
        else 0.0
    )

    title_token_jaccard = 0.0
    tokens_a = title_token_set(bib_title)
    tokens_b = title_token_set(ref_title)

    token_union = tokens_a | tokens_b
    if token_union:
        title_token_jaccard = len(tokens_a & tokens_b) / len(token_union)

    authors = author_similarity(
        bib.get("authors"),
        ref.get("authors"),
    )

    bib_year = safe_year(bib.get("year"))
    ref_year = safe_year(ref.get("year"))

    year_difference = (
        abs(bib_year - ref_year)
        if bib_year is not None and ref_year is not None
        else None
    )

    year_exact = (
        int(bib_year == ref_year)
        if bib_year is not None and ref_year is not None
        else None
    )

    bib_doi = normalize_doi(bib.get("doi"))
    ref_doi = normalize_doi(ref.get("doi"))

    doi_exact = (
        int(bib_doi == ref_doi)
        if bib_doi and ref_doi
        else None
    )

    return {
        "citation_key": bib.get("citation_key"),
        "candidate_arxiv_id": ref_id,
        "title_exact": int(title_exact),
        "title_similarity": title_similarity,
        "title_token_jaccard": title_token_jaccard,
        "title_length_ratio": title_length_ratio(
            bib_title,
            ref_title,
        ),
        "author_overlap": authors["author_overlap"],
        "author_jaccard": authors["author_jaccard"],
        "year_difference": year_difference,
        "year_exact": year_exact,
        "doi_exact": doi_exact,
        "bib_title_suspicious": int(
            title_is_suspicious(bib_title)
        ),
        "ref_title_suspicious": int(
            title_is_suspicious(ref_title)
        ),
    }


def baseline_score(features: dict[str, Any]) -> float:
    """Transparent heuristic score for exploratory ranking.

    This score is a baseline only and is not a trained model.
    """
    score = 0.0

    score += 5.0 * features["title_exact"]
    score += 2.0 * features["title_similarity"]
    score += 1.0 * features["title_token_jaccard"]
    score += 0.5 * features["author_jaccard"]

    if features["year_exact"] == 1:
        score += 0.5
    elif features["year_difference"] is not None:
        difference = features["year_difference"]
        if difference <= 1:
            score += 0.25

    if features["doi_exact"] == 1:
        score += 3.0

    if features["bib_title_suspicious"]:
        score -= 1.0

    if features["ref_title_suspicious"]:
        score -= 1.0

    return score


def generate_pair_features(
    publication: dict[str, Any],
) -> list[dict[str, Any]]:
    """Generate pairwise features for one publication."""
    results = []

    for bib in publication["bibtex"]:
        for ref_id, ref in publication["references"].items():
            features = compute_pair_features(
                bib,
                ref_id,
                ref,
            )

            features["baseline_score"] = baseline_score(features)
            results.append(features)

    return results


if __name__ == "__main__":
    sample_id = "2608.24010"
    publication = load_publication(sample_id)
    pairs = generate_pair_features(publication)

    pairs.sort(
        key=lambda item: item["baseline_score"],
        reverse=True,
    )

    print("=" * 60)
    print("M3 FEATURE ENGINEERING SMOKE TEST")
    print("=" * 60)
    print("Publication:", sample_id)
    print("Generated pairs:", len(pairs))

    print("\nTop 10 baseline matches:")
    for index, pair in enumerate(pairs[:10], start=1):
        print(f"\nRank {index}")
        print(json.dumps(pair, ensure_ascii=False, indent=2))

    print("\nFeature generation successful.")
