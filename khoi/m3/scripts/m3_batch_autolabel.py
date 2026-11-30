"""Evidence-gated, offline M3 auto-labeling (no Codex required).

Use preview -> human review of a fixed sample -> apply into a NEW run.
Never rewrites original run, M1/M2 corpus, or confirmed labels.

Place this file in repository/scripts/m3_batch_autolabel.py.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import csv
from difflib import SequenceMatcher
import hashlib
import json
from pathlib import Path
import random
import shutil
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
import m3
from m3_matching import Matcher, cited_ids, prepared, title_variants, wilson_lower
from m3_nomatch import verify_empty_pool

VERSION = "evidence-gated-v1"
PROPOSAL_FIELDS = [
    "publication_id", "citation_key", "rule", "proposed_status", "proposed_id",
    "score", "best_id", "best_title", "candidate_count", "bib_title", "bib_authors",
    "bib_year", "bib_doi", "explicit_arxiv_ids", "reason"
]
SAMPLE_FIELDS = PROPOSAL_FIELDS + ["truth_status", "truth_id", "reviewer", "review_notes"]


def digest(path):
    return m3.digest(Path(path))


def load_csv(path):
    with Path(path).open("r", encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def write_csv_new(path, fields, rows):
    path = Path(path)
    m3.require(not path.exists(), f"Refusing overwrite: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def save_json_new(path, obj):
    path = Path(path)
    m3.require(not path.exists(), f"Refusing overwrite: {path}")
    m3.save_json(path, obj)


def sampleset_key(row):
    return (row["publication_id"], row["citation_key"])


def lexical_evidence(b, refs):
    """Test all available refs, not just the best weighted-score candidate."""
    variants = title_variants(b)
    best_jac, best_seq = 0.0, 0.0
    q = prepared(b)
    author_year_plausible = False
    all_titles = True
    has_doi_match = False
    for r in refs.values():
        p = prepared(r)
        if not p["title"]:
            all_titles = False
        if q["doi"] and p["doi"] and q["doi"] == p["doi"]:
            has_doi_match = True
        if q["authors"] & p["authors"] and (
            q["year"] is None or p["year"] is None or abs(q["year"] - p["year"]) <= 3
        ):
            author_year_plausible = True
        for variant in variants:
            if not variant or not p["title"]:
                continue
            ta, tb = set(variant.split()), p["tokens"]
            jac = len(ta & tb) / len(ta | tb) if (ta | tb) else 0.0
            if jac > best_jac:
                best_jac = jac
            # Compute sequence score for every candidate, unlike Matcher ranking's shortcut.
            if jac >= .08:
                seq = SequenceMatcher(None, variant, p["title"], autojunk=False).ratio()
                if seq > best_seq:
                    best_seq = seq
    return dict(max_title_jaccard=best_jac, max_title_sequence=best_seq,
                author_year_plausible=author_year_plausible,
                all_candidate_titles=all_titles, doi_candidate_match=has_doi_match)


def propose(b, refs, matcher, empty_verified=False):
    """Return (rule, status, ID, score, diagnostic): no weak decisions are forced."""
    d = matcher.decide(b)
    if d["status"] == "matched":
        return "matcher_v4_matched", "matched", d["matched_arxiv_id"], d["score"], d["reason"]
    if not refs:
        if empty_verified:
            return "verified_empty_pool", "no_match", "", 0.0, "verified m x 0 candidate matrix"
        return "abstain", "unknown", "", 0.0, "empty pool NOT verified"

    ids = cited_ids(b)
    q = prepared(b)
    if len(ids) > 1:
        return "abstain", "unknown", "", d["score"], "multiple conflicting cited identifiers"
    if ids and ids.intersection(refs):
        return "abstain", "unknown", "", d["score"], "cited ID present but matcher vetoed match"

    # Additional conservative match: long unique exact title, with independent author/year checks.
    if not ids and len(q["tokens"]) >= 7:
        same = [rid for rid, r in matcher.prepared.items() if r["title"] == q["title"]]
        if len(same) == 1:
            rid = same[0]
            p = matcher.prepared[rid]
            overlap_authors = bool(q["authors"] and p["authors"] and q["authors"] & p["authors"])
            year_ok = q["year"] is None or p["year"] is None or abs(q["year"]-p["year"]) <= 2
            if year_ok and overlap_authors and not (q["doi"] and p["doi"] and q["doi"] != p["doi"]):
                return "unique_exact_title", "matched", rid, 1.0, "unique title>=7 tokens; author overlap; year compatible"

    # A strong reject must have evidence against *all* candidates, and no DOI agreement.
    # Rules are still proposals; independent validation is required before automatic application.
    ev = lexical_evidence(b, refs)
    if ev["doi_candidate_match"]:
        return "abstain", "unknown", "", d["score"], "DOI matches a candidate; investigate"
    if ids and not ids.intersection(refs) and ev["max_title_jaccard"] < .70 and ev["max_title_sequence"] < .80:
        return "cited_id_outside_pool", "no_match", "", d["score"], "single explicit cited arXiv ID absent; no plausible title/DOI candidate"

    if (not ids and len(q["tokens"]) >= 5 and bool(q["authors"]) and q["year"] is not None
            and ev["all_candidate_titles"] and not ev["author_year_plausible"]
            and ev["max_title_jaccard"] < .20 and ev["max_title_sequence"] < .48):
        return "joint_metadata_reject", "no_match", "", d["score"], "all candidate titles dissimilar; author/year no plausible overlap"

    return "abstain", "unknown", "", d["score"], d["reason"]


def source_hashes(run, selection):
    names = ["selection.json", "manual_labels.csv"] + [f"auto_parts/{pid}.csv" for pid in selection["auto"]]
    return {n: digest(run / n) for n in names}


def check_hashes(run, expected):
    for name, sha in expected.items():
        m3.require(digest(run / name) == sha, f"Source changed since preview: {name}; create a fresh preview")


def select_sample(proposals, seed, n_per_rule, max_per_pub):
    """Choose a fixed, predetermined stratified audit sample, across publications."""
    rng = random.Random(seed)
    groups = defaultdict(list)
    for r in proposals:
        groups[r["rule"]].append(r)
    rows, per_pub = [], Counter()
    # All proposed rules and an abstention sample for discovery of missed matches.
    for rule in sorted(groups):
        pool = sorted(groups[rule], key=lambda r: (r["publication_id"], r["citation_key"]))
        rng.shuffle(pool)
        selected = 0
        for row in pool:
            if selected >= n_per_rule:
                break
            if per_pub[row["publication_id"]] >= max_per_pub:
                continue
            rows.append({**row, "truth_status":"", "truth_id":"", "reviewer":"", "review_notes":""})
            per_pub[row["publication_id"]] += 1
            selected += 1
    rows.sort(key=lambda r: (r["rule"], r["publication_id"], r["citation_key"]))
    return rows


def preview(corpus, run, out, sample_per_rule=60, sample_per_publication=3):
    run, out = run.resolve(), out.resolve()
    m3.require(not out.exists(), "Preview directory exists: choose a NEW --out; no overwrite")
    m3.require(not out.is_relative_to(run) and not out.is_relative_to(corpus.root.resolve()), "Preview must be outside run/corpus")
    selection = m3.read_json(run / "selection.json")
    m3.verify_selection(corpus, selection)
    grouped = m3.label_map(corpus, run, selection)
    before = m3.quotas(corpus, selection, grouped)
    manifest = source_hashes(run, selection)
    rows, counts = [], Counter()
    for index, pid in enumerate(selection["auto"], 1):
        _, bib, refs = corpus.load(pid)
        matcher = Matcher(refs)
        verified = False
        if not refs:
            try:
                verify_empty_pool(corpus, pid)
                verified = True
            except (ValueError, OSError, KeyError, TypeError):
                pass
        m3.require(corpus.status.get(pid,{}).get("status") == "ok", f"Unreliable reference status for {pid}")
        for b in bib:
            current = grouped[pid].get(b["citation_key"])
            m3.require(current is not None, f"Missing label CSV entry: {pid}/{b['citation_key']}")
            if current["status"] != "unknown":
                continue
            rule, status, rid, score, explanation = propose(b, refs, matcher, verified)
            best = matcher.decide(b)["top"]
            top_id = best.get("id", "")
            rows.append(dict(publication_id=pid, citation_key=b["citation_key"], rule=rule,
                proposed_status=status, proposed_id=rid, score=f"{score:.6f}",
                best_id=top_id, best_title=refs[top_id].get("title", "") if top_id else "",
                candidate_count=len(refs), bib_title=b.get("title") or "",
                bib_authors="; ".join([str(x) for x in (b.get("authors") or [])]) if not isinstance(b.get("authors"),str) else b.get("authors"),
                bib_year=b.get("year") or "", bib_doi=b.get("doi") or "",
                explicit_arxiv_ids=";".join(sorted(cited_ids(b))), reason=explanation))
            counts[rule] += 1
        if index % 50 == 0:
            print(f"Preview {index}/{len(selection['auto'])}", flush=True)
    check_hashes(run, manifest)  # fail if reviewer changed labels during preview
    out.mkdir(parents=True)
    write_csv_new(out / "proposals.csv", PROPOSAL_FIELDS, rows)
    sample = select_sample(rows, selection.get("seed",9), sample_per_rule, sample_per_publication)
    write_csv_new(out / "review_sample.csv", SAMPLE_FIELDS, sample)
    # Immutable template prevents deleting difficult sampled rows to cherry-pick precision.
    write_csv_new(out / "review_template.csv", SAMPLE_FIELDS, sample)
    save_json_new(out / "protocol.json", dict(version=VERSION, source_run=str(run),
        hashes=manifest, review_template_sha256=digest(out/"review_template.csv"),
        proposal_sha256=digest(out/"proposals.csv"),
        source_code={"batch":digest(Path(__file__)),"m3":digest(Path(m3.__file__)),
                     "matching":digest(ROOT/"src/m3_matching.py"),
                     "nomatch":digest(ROOT/"src/m3_nomatch.py")},
        thresholds="Fixed in m3_batch_autolabel.py before any new review; no fitting on review labels"))
    report = dict(status="PREVIEW ONLY", version=VERSION, source_run=str(run),
                  before=dict(auto_complete=len(before["auto_complete"]),
                              unresolved=before["unresolved_entries"], manual_confirmed=before["entries_per_member"]),
                  unknown_analyzed=len(rows), proposals=dict(counts), review_sample_size=len(sample),
                  sample_by_rule=dict(Counter(r["rule"] for r in sample)),
                  note="No labels changed. Human review is required for independent validation; no guarantee of 500/500.")
    save_json_new(out / "preview_report.json", report)
    print(json.dumps(report, indent=2, ensure_ascii=False))


def validated_samples(corpus, out, proposals):
    sample = load_csv(out / "review_sample.csv")
    template = load_csv(out / "review_template.csv")
    m3.require(len(sample)==len(template) and
               {sampleset_key(r) for r in sample}=={sampleset_key(r) for r in template},
               "Reviewed sample is incomplete/changed; do not omit difficult entries")
    templated={sampleset_key(r):r for r in template}
    by_key = {sampleset_key(row): row for row in proposals}
    m3.require(len(by_key)==len(proposals), "Duplicate proposal rows")
    m3.require(len({sampleset_key(s) for s in sample})==len(sample), "Duplicate review entries")
    review = {}
    per_rule = defaultdict(list)
    for row in sample:
        key = sampleset_key(row)
        m3.require(key in by_key, f"Unrecognized review sample row: {key}")
        proposal = by_key[key]
        m3.require(all(row[field] == proposal[field] == templated[key][field]
                       for field in PROPOSAL_FIELDS), f"Proposal evidence modified: {key}")
        status = row["truth_status"].strip().lower()
        m3.require(status in ("", "matched", "no_match"), f"Bad truth_status {key}")
        if status:
            m3.require(row["reviewer"].strip(), f"Reviewer name required: {key}")
            _, bib, refs = corpus.load(key[0])
            rid = row["truth_id"].strip()
            if status == "matched":
                m3.require(bool(rid) and m3.arxiv(rid) in refs, f"Reviewed matched ID outside pool: {key}")
                rid = m3.arxiv(rid)
            else:
                m3.require(not rid, f"no_match truth_id must be blank: {key}")
            review[key] = (status, rid, row["reviewer"].strip())
        per_rule[row["rule"]].append(row)
    gates = {}
    for rule, group in per_rule.items():
        proposed = [r for r in group if r["proposed_status"] != "unknown"]
        done = [r for r in proposed if sampleset_key(r) in review]
        correct = sum((review[sampleset_key(r)][0] == r["proposed_status"] and
                       (r["proposed_status"] == "no_match" or review[sampleset_key(r)][1] == r["proposed_id"]))
                      for r in done)
        unique_pubs = len({r["publication_id"] for r in done})
        wilson = wilson_lower(correct, len(done))
        # A rule's full preselected sample must be reviewed; no cherry-picking.
        passed = len(proposed) >= 40 and len(done) == len(proposed) and unique_pubs >= 20 and wilson >= .90
        gates[rule] = dict(sampled=len(proposed), reviewed=len(done), correct=correct,
                           wrong=len(done)-correct, publications=unique_pubs,
                           precision=(correct/len(done) if done else None),
                           wilson95_lower=wilson, enabled=passed,
                           limitation="Stratified sample; rule-specific precision only, not population-wide accuracy")
    return review, gates



def evaluate(corpus, run, out):
    """Show independent rule validation and potential coverage; no label modifications."""
    run, out = run.resolve(), out.resolve()
    protocol = m3.read_json(out / "protocol.json")
    m3.require(protocol["version"] == VERSION and protocol["source_run"] == str(run), "Preview/run mismatch")
    check_hashes(run, protocol["hashes"])
    m3.require(digest(out/"proposals.csv") == protocol["proposal_sha256"], "Proposals changed")
    m3.require(digest(out/"review_template.csv") == protocol["review_template_sha256"], "Fixed sample changed")
    proposals = load_csv(out/"proposals.csv")
    review, gates = validated_samples(corpus, out, proposals)
    accepted={rule for rule,g in gates.items() if g["enabled"]}
    counts=Counter(r["rule"] for r in proposals if r["rule"] in accepted and r["proposed_status"]!="unknown")
    report=dict(accepted_rules=sorted(accepted), reviews_done=len(review),
                total_sample=len(load_csv(out/"review_sample.csv")),
                rules=gates, auto_silver_eligible=dict(counts),
                note="Preview diagnostic only; rule gates require complete sampled labels, >=40 cases across >=20 publications and Wilson95 lower >=0.90")
    m3.save_json(out/"evaluation.json",report)
    print(json.dumps(report,indent=2,ensure_ascii=False))
    return report


def apply(corpus, run, out, dest):
    run, out, dest = run.resolve(), out.resolve(), dest.resolve()
    m3.require(out.is_dir() and not dest.exists(), "Preview missing or destination exists (new run required)")
    m3.require(not dest.is_relative_to(run) and not dest.is_relative_to(corpus.root.resolve()), "Destination inside protected source")
    protocol = m3.read_json(out/"protocol.json")
    m3.require(protocol["version"] == VERSION and protocol["source_run"] == str(run), "Preview/run mismatch")
    check_hashes(run, protocol["hashes"])
    m3.require(digest(out/"proposals.csv") == protocol["proposal_sha256"], "Proposals tampered")
    m3.require(digest(out/"review_template.csv") == protocol["review_template_sha256"], "Fixed audit sample altered")
    m3.require(digest(Path(__file__)) == protocol["source_code"]["batch"] and
        digest(Path(m3.__file__)) == protocol["source_code"]["m3"] and
        digest(ROOT/"src/m3_matching.py") == protocol["source_code"]["matching"] and
        digest(ROOT/"src/m3_nomatch.py") == protocol["source_code"]["nomatch"], "Code changed since preview")
    selection = m3.read_json(run/"selection.json")
    m3.verify_selection(corpus,selection)
    proposals = load_csv(out/"proposals.csv")
    review, gates = validated_samples(corpus,out,proposals)
    accepted = {rule for rule, g in gates.items() if g["enabled"]}
    changes = defaultdict(dict)
    applied, manual = Counter(), 0
    for r in proposals:
        key = sampleset_key(r)
        pid, cite = key
        if key in review:
            s, rid, reviewer = review[key]
            changes[pid][cite] = dict(status=s, matched_arxiv_id=rid, reviewer=reviewer,
                  notes="human independent review (auto publication; source=auto)")
            manual += 1
        elif r["rule"] in accepted and r["proposed_status"] != "unknown":
            changes[pid][cite] = dict(status=r["proposed_status"],matched_arxiv_id=r["proposed_id"], reviewer="",
                  notes=f"auto_silver:{VERSION}; rule={r['rule']}; independently validated sample")
            applied[r["rule"]] += 1
    m3.require(bool(changes), "No verified reviews / validated proposals. Fill review_sample.csv before --apply")
    # Source run is never mutated: copy into a separate, new run first.
    shutil.copytree(run,dest)
    check_hashes(run, protocol["hashes"])  # do not accept concurrent source changes
    for pid, edits in changes.items():
        path=dest/"auto_parts"/(pid+".csv")
        data=load_csv(path)
        for row in data:
            if row["citation_key"] not in edits:
                continue
            m3.require(row["status"] == "unknown", f"Confirmed row cannot change: {pid}/{row['citation_key']}")
            row.update(edits[row["citation_key"]])
        tmp=path.with_suffix(".csv.new")
        write_csv_new(tmp,m3.LABEL_FIELDS,data)
        tmp.replace(path)
    # Protect 124 manual, 500 selections and ALL preexisting auto confirmed labels.
    check_hashes(dest, {k:v for k,v in protocol["hashes"].items() if not k.startswith("auto_parts/")})
    for pid in selection["auto"]:
        old={r["citation_key"]:r for r in load_csv(run/"auto_parts"/(pid+".csv"))}
        new={r["citation_key"]:r for r in load_csv(dest/"auto_parts"/(pid+".csv"))}
        m3.require(old.keys()==new.keys(), f"Entry identities changed: {pid}")
        for key,row in old.items():
            if row["status"] != "unknown":
                m3.require(row==new[key], f"Previously confirmed row changed: {pid}/{key}")
    grouped=m3.label_map(corpus,dest,selection)
    qa=m3.quotas(corpus,selection,grouped)
    m3.save_json(dest/"label_qa.json",qa)
    report=dict(source=str(run),destination=str(dest),human_reviewed_applied=manual,
        silver_applied=dict(applied),gates=gates,
        manual_confirmed=qa["entries_per_member"],auto_complete=len(qa["auto_complete"]),
        auto_required=qa["auto_required"],unresolved=qa["unresolved_entries"],passed=qa["passed"],
        limitation="Heuristic silver labels remain imperfect; avoid claiming gold-label quality")
    m3.save_json(dest/"batch_autolabel_report.json",report)
    print(json.dumps(report,indent=2,ensure_ascii=False))
    print("New run:",dest)
    print("Gate B:","PASSED" if qa["passed"] else "BLOCKED -- review more / develop independent validated rules")


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("command",choices=["preview","evaluate","apply"])
    ap.add_argument("--data",type=Path,default=ROOT/"data")
    ap.add_argument("--run",type=Path,default=ROOT/"output/m3-review")
    ap.add_argument("--out",type=Path,required=True,help="New preview directory containing proposals & review sample")
    ap.add_argument("--dest",type=Path,help="NEW run directory for apply only")
    ap.add_argument("--sample-per-rule",type=int,default=60)
    ap.add_argument("--sample-per-publication",type=int,default=3)
    ap.add_argument("--prefix", default="2607")
    ap.add_argument("--start", type=int, default=3694)
    ap.add_argument("--end", type=int, default=8693)
    args=ap.parse_args()
    m3.require(args.sample_per_rule>=40 and args.sample_per_publication>=1,"Sample sizes must be >=40 per rule and >=1 per publication")
    corpus=m3.Corpus(
    args.data,
    prefix=args.prefix,
    start=args.start,
    end=args.end,
)
    if args.command=="preview":
        m3.require(args.dest is None,"--dest is for apply only")
        preview(corpus,args.run,args.out,args.sample_per_rule,args.sample_per_publication)
    elif args.command=="evaluate":
        m3.require(args.dest is None,"--dest is for apply only")
        evaluate(corpus,args.run,args.out)
    else:
        m3.require(args.dest is not None,"--dest required for apply")
        apply(corpus,args.run,args.out,args.dest)


if __name__=="__main__":
    try:
        main()
    except (ValueError,OSError,KeyError,TypeError) as exc:
        print("BLOCKED:",exc,file=sys.stderr)
        sys.exit(2)
