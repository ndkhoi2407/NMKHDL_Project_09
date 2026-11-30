"""
Supplemental M3 recovery runner for the 1,394 IDs listed in missing_1394_ids.csv.
Uses M1 references and BibTeX from m2_final + m2_recovery_1150.
Streams BibTeX into SQLite and stages pairs to avoid excessive RAM.
"""
from pathlib import Path
import csv, json, sqlite3, sys, hashlib

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
OUT_DIR = ROOT / "m3_dataset_output"
MISSING_FILE = OUT_DIR / "missing_1394_ids.csv"
M2_FILES = [ROOT / "m2_final" / "bibtex.jsonl",
             ROOT / "m2_recovery_1150" / "bibtex.jsonl"]
RANKING = OUT_DIR / "full_range_ranking_recovery.csv"
STATUS = OUT_DIR / "full_range_status_recovery.csv"
DB_FILE = OUT_DIR / "m3_recovery_temp.sqlite"

sys.path.insert(0, str(ROOT / "src"))
from m3_features import compute_pair_features, baseline_score

def normalize_id(value):
    s = str(value or "").strip().lower().replace("https://arxiv.org/abs/", "").replace("http://arxiv.org/abs/", "")
    s = s.replace("arxiv:", "")
    return s.replace("-", ".")

def folder_id(pid):
    return pid.replace(".", "-")

def load_refs(pid):
    path = DATA_DIR / folder_id(pid) / "references.json"
    if not path.exists():
        return None
    try:
        obj = json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception:
        return None
    if not isinstance(obj, dict) or not obj:
        return {}
    refs = {}
    for k, v in obj.items():
        nk = normalize_id(k)
        if nk and isinstance(v, dict):
            refs[nk] = v
    return refs

def get_bib_id(entry):
    # tolerate schema variations seen in JSONL
    for k in ("publication_id", "arxiv_id", "paper_id", "id"):
        if entry.get(k):
            return normalize_id(entry[k])
    return None

def get_bib_entries(entry):
    # M2 rows may contain one bibtex record or a list of records.
    for k in ("bibtex_entries", "entries", "bibtex"):
        v = entry.get(k)
        if isinstance(v, list):
            return v
        if isinstance(v, dict):
            return [v]
    # Some JSONL schemas use one row per BibTeX entry.
    if any(k in entry for k in ("citation_key", "title", "bibtex")):
        return [entry]
    return []

def read_targets():
    if not MISSING_FILE.exists():
        raise FileNotFoundError(f"Missing input: {MISSING_FILE}")
    targets = set()
    with MISSING_FILE.open("r", encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            for key in ("publication_id", "arxiv_id", "id"):
                if row.get(key):
                    targets.add(normalize_id(row[key]))
                    break
    if not targets:
        # fallback: first column of a simple CSV
        with MISSING_FILE.open("r", encoding="utf-8-sig", newline="") as f:
            for row in csv.reader(f):
                if row and row[0].strip().lower() not in ("id", "publication_id", "arxiv_id"):
                    targets.add(normalize_id(row[0]))
    return targets

def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    targets = read_targets()
    db = sqlite3.connect(DB_FILE)
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA synchronous=NORMAL")
    db.execute("DROP TABLE IF EXISTS bib")
    db.execute("DROP TABLE IF EXISTS pairs")
    db.execute("CREATE TABLE bib (pid TEXT, payload TEXT, bibkey TEXT UNIQUE)")
    db.execute("""CREATE TABLE pairs (
        pid TEXT, score REAL, citation_key TEXT, candidate_arxiv_id TEXT,
        title_exact TEXT, title_similarity REAL, title_token_jaccard REAL,
        title_length_ratio REAL, author_overlap REAL, author_jaccard REAL,
        year_difference REAL, year_exact TEXT, doi_exact TEXT,
        bib_title_suspicious TEXT, ref_title_suspicious TEXT,
        payload TEXT)""")
    # Stream both M2 files; only retain records for the target set in SQLite.
    for m2file in M2_FILES:
        if not m2file.exists():
            print(f"WARNING: M2 file not found: {m2file}")
            continue
        with m2file.open("r", encoding="utf-8-sig") as f:
            for line in f:
                if not line.strip():
                    continue
                try:
                    row = json.loads(line)
                except Exception:
                    continue
                if not isinstance(row, dict):
                    continue
                pid = get_bib_id(row)
                if pid not in targets:
                    continue
                entries = get_bib_entries(row)
                if entries:
                    for entry in entries:
                        if isinstance(entry, dict):
                            payload = json.dumps(entry, ensure_ascii=False, sort_keys=True)
                            ident = "|".join(str(entry.get(k, "") or "").strip().lower() for k in ("citation_key", "title", "doi"))
                            if not ident.strip("|"):
                                ident = payload
                            bibkey = pid + "|" + hashlib.sha256(ident.encode("utf-8")).hexdigest()
                            db.execute("INSERT OR IGNORE INTO bib VALUES (?,?,?)", (pid, payload, bibkey))
                elif pid:
                    payload = json.dumps(row, ensure_ascii=False, sort_keys=True)
                    ident = "|".join(str(row.get(k, "") or "").strip().lower() for k in ("citation_key", "title", "doi"))
                    if not ident.strip("|"):
                        ident = payload
                    bibkey = pid + "|" + hashlib.sha256(ident.encode("utf-8")).hexdigest()
                    db.execute("INSERT OR IGNORE INTO bib VALUES (?,?,?)", (pid, payload, bibkey))
        db.commit()

    # IDs with usable source records; retrieve bib rows by target, process one target at a time.
    bib_ids = {r[0] for r in db.execute("SELECT DISTINCT pid FROM bib")}
    statuses = []
    total_pairs = 0
    rank_fields = ["publication_id","rank","baseline_score","citation_key","candidate_arxiv_id",
                   "title_exact","title_similarity","title_token_jaccard","title_length_ratio",
                   "author_overlap","author_jaccard","year_difference","year_exact","doi_exact",
                   "bib_title_suspicious","ref_title_suspicious"]
    with RANKING.open("w", encoding="utf-8", newline="") as rf, STATUS.open("w", encoding="utf-8", newline="") as sf:
        rw = csv.DictWriter(rf, fieldnames=rank_fields); rw.writeheader()
        sw = csv.DictWriter(sf, fieldnames=["publication_id","status","references_count","bibtex_count","pairs_count"]); sw.writeheader()
        for pid in sorted(targets):
            refs = load_refs(pid)
            ref_count = len(refs) if refs else 0
            bib_rows = [json.loads(x[0]) for x in db.execute("SELECT payload FROM bib WHERE pid=?", (pid,))]
            bib_count = len(bib_rows)
            if refs is None:
                status = "missing_m1_references"
            elif not refs and not bib_rows:
                status = "missing_both_sources"
            elif not refs:
                status = "missing_m1_references"
            elif not bib_rows:
                status = "missing_m2_bibtex"
            else:
                status = "sources_present_no_pairs"
            pairs_count = 0
            if refs and bib_rows:
                for bib in bib_rows:
                    # handle schema rows that are wrapped in nested BibTeX fields
                    candidates = bib.get("entries") or bib.get("bibtex_entries")
                    if isinstance(candidates, list):
                        bib_entries = candidates
                    else:
                        bib_entries = [bib]
                    for bentry in bib_entries:
                        if not isinstance(bentry, dict):
                            continue
                        for ref_id, ref in refs.items():
                            features = compute_pair_features(bentry, ref_id, ref)
                            score = baseline_score(features)
                            payload = dict(features)
                            db.execute("""INSERT INTO pairs VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                                (pid, score, str(features.get("citation_key","")),
                                 str(features.get("candidate_arxiv_id",ref_id)),
                                 str(features.get("title_exact","")), features.get("title_similarity",0),
                                 features.get("title_token_jaccard",0), features.get("title_length_ratio",0),
                                 features.get("author_overlap",0), features.get("author_jaccard",0),
                                 features.get("year_difference"), str(features.get("year_exact","")),
                                 str(features.get("doi_exact","")), str(features.get("bib_title_suspicious","")),
                                 str(features.get("ref_title_suspicious","")), json.dumps(payload,ensure_ascii=False)))
                            pairs_count += 1
                db.commit()
                if pairs_count:
                    status = "recovered_pairs"
            # Export this publication's pairs sorted by score descending.
            if pairs_count:
                rows = db.execute("""SELECT score,citation_key,candidate_arxiv_id,title_exact,
                    title_similarity,title_token_jaccard,title_length_ratio,author_overlap,
                    author_jaccard,year_difference,year_exact,doi_exact,bib_title_suspicious,
                    ref_title_suspicious FROM pairs WHERE pid=? ORDER BY score DESC""", (pid,))
                for rank, row in enumerate(rows, 1):
                    rw.writerow(dict(zip(rank_fields, [pid,rank,*row])))
                total_pairs += pairs_count
            sw.writerow({"publication_id":pid,"status":status,"references_count":ref_count,
                         "bibtex_count":bib_count,"pairs_count":pairs_count})
            print(f"{pid}: {status}; refs={ref_count}; bib={bib_count}; pairs={pairs_count}")
        rf.flush(); sf.flush()
    db.close()
    print(f"\nDone. IDs={len(targets)}; pairs={total_pairs}")
    print(f"Ranking: {RANKING}")
    print(f"Status:  {STATUS}")

if __name__ == "__main__":
    main()
