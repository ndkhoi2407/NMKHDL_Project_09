"""Preprocessing utilities for the M3 reference matching pipeline."""

from __future__ import annotations

import re
import unicodedata
from typing import Any


def normalize_arxiv_id(value: Any) -> str:
    """Normalize common arXiv ID formats to YYYY.NNNNN."""
    if value is None:
        return ""

    text = str(value).strip()

    text = re.sub(
        r"^(?:https?://)?(?:www\.)?arxiv\.org/(?:abs|pdf)/",
        "",
        text,
        flags=re.IGNORECASE,
    )

    text = re.sub(r"\.pdf$", "", text, flags=re.IGNORECASE)
    text = text.strip()

    match = re.match(r"^(\d{4})[-.](\d{4,5})(?:v\d+)?$", text)
    if match:
        return f"{match.group(1)}.{match.group(2)}"

    match = re.match(r"^(\d{4})\.(\d{4,5})(?:v\d+)?$", text)
    if match:
        return f"{match.group(1)}.{match.group(2)}"

    return text


def clean_latex(text: Any) -> str:
    """Apply lightweight LaTeX cleanup without attempting full LaTeX parsing."""
    if text is None:
        return ""

    text = str(text)

    # Common escaped characters
    replacements = {
        r"\&": "&",
        r"\%": "%",
        r"\$": "$",
        r"\#": "#",
        r"\_": "_",
        r"\{": "{",
        r"\}": "}",
        r"\textendash": "-",
        r"\textemdash": "-",
        r"\ldots": "...",
        r"\LaTeX": "LaTeX",
        r"\TeX": "TeX",
    }

    for old, new in replacements.items():
        text = text.replace(old, new)

    # Accent commands such as \\'{e}, \\"{o}, \`{a}, \~{n}
    text = re.sub(
        r"\\['\"`^~]\s*\{?([a-zA-Z])\}?",
        r"\1",
        text,
    )

    # Remaining simple commands
    text = re.sub(r"\\[a-zA-Z]+\*?", " ", text)

    # Remove braces used for grouping
    text = text.replace("{", " ").replace("}", " ")

    return text


def normalize_text(text: Any) -> str:
    """Normalize text for robust string matching."""
    if text is None:
        return ""

    text = clean_latex(text)
    text = unicodedata.normalize("NFKD", text)
    text = "".join(
        ch for ch in text
        if not unicodedata.combining(ch)
    )

    text = text.lower()
    text = text.replace("&", " and ")

    # Keep alphanumeric characters; replace punctuation with spaces
    text = re.sub(r"[^a-z0-9]+", " ", text)
    text = re.sub(r"\s+", " ", text)

    return text.strip()


def normalize_title(title: Any) -> str:
    """Normalize a publication title."""
    return normalize_text(title)


def tokenize_title(title: Any) -> list[str]:
    """Tokenize a normalized title."""
    normalized = normalize_title(title)
    if not normalized:
        return []

    return normalized.split()


def normalize_doi(doi: Any) -> str:
    """Normalize DOI strings."""
    if doi is None:
        return ""

    text = str(doi).strip().lower()

    text = re.sub(
        r"^(?:https?://)?(?:dx\.)?doi\.org/",
        "",
        text,
        flags=re.IGNORECASE,
    )

    text = re.sub(r"^doi:\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s+", "", text)

    return text.strip()


def normalize_authors(authors: Any) -> list[str]:
    """Normalize author names into a list of comparable strings."""
    if authors is None:
        return []

    if isinstance(authors, str):
        authors = [authors]

    if not isinstance(authors, (list, tuple)):
        return []

    normalized = []

    for author in authors:
        if author is None:
            continue

        name = normalize_text(author)

        if name:
            normalized.append(name)

    return normalized


def title_is_suspicious(title: Any, max_length: int = 500) -> bool:
    """Flag titles that are unusually long or structurally suspicious."""
    if title is None:
        return True

    text = str(title).strip()

    if not text:
        return True

    if len(text) > max_length:
        return True

    suspicious_patterns = [
        r"@\w+\s*\{",
        r"\bauthor\s*=",
        r"\babstract\s*=",
        r"\bjournal\s*=",
        r"\bdoi\s*=",
        r"\bvolume\s*=",
        r"\bpages\s*=",
        r"\bbooktitle\s*=",
    ]

    return any(
        re.search(pattern, text, flags=re.IGNORECASE)
        for pattern in suspicious_patterns
    )


def title_length_ratio(title_a: Any, title_b: Any) -> float:
    """Length ratio between normalized titles; 0 when either title is empty."""
    a = normalize_title(title_a)
    b = normalize_title(title_b)

    if not a or not b:
        return 0.0

    return min(len(a), len(b)) / max(len(a), len(b))


def title_token_set(title: Any) -> set[str]:
    """Return a set of title tokens."""
    return set(tokenize_title(title))


if __name__ == "__main__":
    examples = [
        "Neural Tangent Kernel: Convergence and Generalization in Neural Networks",
        r"L\'ena\"ic Chizat",
        "Reliable Conflictive Multi-View Learning",
    ]

    print("Preprocessing smoke test")
    for item in examples:
        print("Original:", item)
        print("Normalized:", normalize_text(item))
        print()

    print("arXiv ID:", normalize_arxiv_id("2608-24010"))
    print("DOI:", normalize_doi("https://doi.org/10.1000/ABC"))
    print(
        "Suspicious title:",
        title_is_suspicious("A normal title for a paper"),
    )
