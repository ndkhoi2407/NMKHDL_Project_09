"""Full M3 baseline pipeline for assigned arXiv range (single-run, source fallback).

1) Streams existing features.csv once and stages assigned IDs in temporary SQLite.
2) For IDs with no existing feature pairs, tries to regenerate pairs using M1
   references + M2 BibTeX (loaded in one pass, only assigned IDs retained).
3) Writes ranking and one status row for every assigned ID.
Existing project data, labels, and Pilot files are never overwritten.
"""
from __future__ import annotations
import csv, json, sqlite3, sys
from pathlib import Path
from collections import defaultdict

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
M2_FILE = ROOT / "m2_final" / "bibtex.jsonl"
OUT_DIR = ROOT / "m3_dataset_output"
FEATURES = OUT_DIR / "features.csv"
RANKING = OUT_DIR / "full_range_ranking_5000.csv"
STATUS = OUT_DIR / "full_range_status_5000.csv"
TEMP_DB = OUT_DIR / "m3_full_range_temp.sqlite"
START, END = 24007, 29006
PREFIX = "2608."

RANK_FIELDS = ["publication_id", "rank", "baseline_score", "citation_key", "candidate_arxiv_id", "title_exact", "title_similarity", "title_token_jaccard", "title_length_ratio", "author_overlap", "author_jaccard", "year_difference", "year_exact", "doi_exact", "bib_title_suspicious", "ref_title_suspicious"]
FEATURE_FIELDS = RANK_FIELDS[2:]


def load_refs(pid):
    from m3_preprocessing import normalize_arxiv_id
    folder = pid.replace(".", "-")
    p = DATA_DIR / folder / "references.json"
    if not p.exists(): return {}
    try: data = json.loads(p.read_text(encoding="utf-8"))
    except Exception: return {}
    if not isinstance(data, dict): return {}
    out = {}
    for rid, meta in data.items():
        rid = normalize_arxiv_id(rid)
        if rid:
            out[rid] = meta if isinstance(meta, dict) else {}
    return out


def main():
    if not FEATURES.exists():
        raise FileNotFoundError(f"Không tìm thấy {FEATURES}")
    if not M2_FILE.exists():
        raise FileNotFoundError(f"Không tìm thấy {M2_FILE}")
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    expected = [f"{PREFIX}{n}" for n in range(START, END + 1)]
    expected_set = set(expected)
    counts = {pid: 0 for pid in expected}
    statuses = {pid: "" for pid in expected}
    if TEMP_DB.exists(): TEMP_DB.unlink()
    conn = sqlite3.connect(TEMP_DB)
    conn.execute("PRAGMA journal_mode=OFF")
    conn.execute("PRAGMA synchronous=OFF")
    conn.execute("PRAGMA temp_store=FILE")
    conn.execute("CREATE TABLE pairs (publication_id TEXT, score REAL, row_json TEXT)")

    print("[1/4] Scanning features.csv once...")
    kept = 0
    with FEATURES.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            pid = (row.get("publication_id") or "").strip()
            if pid not in expected_set: continue
            try: score = float(row.get("baseline_score") or float("-inf"))
            except (ValueError, TypeError): score = float("-inf")
            conn.execute("INSERT INTO pairs VALUES (?,?,?)", (pid, score, json.dumps(row, ensure_ascii=False)))
            counts[pid] += 1; kept += 1
            if kept % 150000 == 0: conn.commit(); print(f"  staged {kept:,} pairs")
    conn.commit()
    print(f"Existing feature pairs staged: {kept:,}")

    missing_ids = [pid for pid in expected if counts[pid] == 0]
    print(f"[2/4] Missing feature pairs for {len(missing_ids):,} IDs; checking M1/M2 sources...")
    if missing_ids:
        from m3_preprocessing import normalize_arxiv_id
        from m3_features import generate_pair_features, baseline_score
        missing_set = set(missing_ids)
        bib_by_pid = defaultdict(list)
        with M2_FILE.open("r", encoding="utf-8") as f:
            for ln, line in enumerate(f, 1):
                if not line.strip(): continue
                try: rec = json.loads(line)
                except json.JSONDecodeError: continue
                pid = normalize_arxiv_id(rec.get("arxiv_id"))
                if pid in missing_set: bib_by_pid[pid].append(rec)
        generated = 0
        for i, pid in enumerate(missing_ids, 1):
            bibs = bib_by_pid.get(pid, [])
            refs = load_refs(pid)
            if not bibs and not refs: statuses[pid] = "missing_both_sources"
            elif not bibs: statuses[pid] = "missing_m2_bibtex"
            elif not refs: statuses[pid] = "missing_m1_references"
            else:
                pairs = generate_pair_features({"arxiv_id": pid, "bibtex": bibs, "references": refs})
                for pair in pairs:
                    pair["baseline_score"] = baseline_score(pair)
                    score = float(pair["baseline_score"])
                    conn.execute("INSERT INTO pairs VALUES (?,?,?)", (pid, score, json.dumps(pair, ensure_ascii=False)))
                    counts[pid] += 1; generated += 1
                statuses[pid] = "regenerated_from_m1_m2" if pairs else "sources_present_no_pairs"
            if i % 100 == 0: conn.commit(); print(f"  checked missing-source fallback {i:,}/{len(missing_ids):,}")
        conn.commit()
        print(f"Pairs regenerated: {generated:,}")

    print("[3/4] Writing ranking file...")
    with RANKING.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=RANK_FIELDS); writer.writeheader()
        for pid in expected:
            if not counts[pid]: continue
            rows = conn.execute("SELECT row_json FROM pairs WHERE publication_id=? ORDER BY score DESC", (pid,))
            for rank, (raw,) in enumerate(rows, 1):
                row = json.loads(raw)
                writer.writerow({k: (pid if k=="publication_id" else rank if k=="rank" else row.get(k, "")) for k in RANK_FIELDS})

    print("[4/4] Writing per-ID status...")
    with STATUS.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=["publication_id", "feature_pairs", "status"]); writer.writeheader()
        for pid in expected:
            if counts[pid] and not statuses[pid]: statuses[pid] = "ranked_from_existing_features"
            if counts[pid] and statuses[pid] == "regenerated_from_m1_m2": statuses[pid] = "ranked_regenerated_from_m1_m2"
            if counts[pid] and statuses[pid] == "sources_present_no_pairs": statuses[pid] = "sources_present_no_candidate_pairs"
            if not counts[pid] and not statuses[pid]: statuses[pid] = "no_features_and_unchecked"
            writer.writerow({"publication_id": pid, "feature_pairs": counts[pid], "status": statuses[pid] or "unknown"})
    conn.close()
    try: TEMP_DB.unlink()
    except OSError: print("Temporary DB remains:", TEMP_DB)
    ranked = sum(bool(v) for v in counts.values())
    print("\n=== M3 RANGE PIPELINE COMPLETE ===")
    print(f"IDs in scope: {len(expected):,}; IDs with ranked candidates: {ranked:,}; IDs without pairs: {len(expected)-ranked:,}")
    print("Ranking:", RANKING); print("Status:", STATUS)

if __name__ == "__main__": main()
