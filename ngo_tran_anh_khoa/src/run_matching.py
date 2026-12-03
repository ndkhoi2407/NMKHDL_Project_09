"""Individual reference-matching run; incomplete manual annotations stay unknown."""
import csv
import json
import random
from collections import Counter, defaultdict
from pathlib import Path

import joblib
import numpy as np
from rapidfuzz.fuzz import ratio
from sklearn.linear_model import LogisticRegression
from build_corpus import ROOT, OUT, refs, bib_entries, write_table
from m3_preprocessing import normalize_title, normalize_authors

SEED = 2608
FEATURES = ["title_ratio","title_token_jaccard","author_jaccard","year_equal"]
def csv_read(path):
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))

def save(name, rows):
    with (OUT/name).open("w",encoding="utf-8-sig",newline="") as handle:
        writer=csv.DictWriter(handle,fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)

def prepare(title,authors,year):
    title=normalize_title(title)
    return title,set(title.split()),set(normalize_authors(authors)),str(year or "")[:4]

def overlap(a,b):
    return len(a & b)/max(1,len(a | b))

def vector(a,b):
    return [ratio(a[0],b[0])/100 if a[0] and b[0] else 0,overlap(a[1],b[1]),overlap(a[2],b[2]),int(bool(a[3]) and a[3]==b[3])]

def main():
    OUT.mkdir(exist_ok=True)
    pilot=csv_read(ROOT/"m3_release/pilot_labeled_dataset.csv")
    manual=sorted({r["publication_id"] for r in pilot})
    positive={(r["publication_id"],r["citation_key"]):r["candidate_arxiv_id"] for r in pilot if r["label"]=="1"}
    status=csv_read(ROOT/"m3_release/full_range_status_5000.csv")
    eligible=sorted(r["publication_id"] for r in status if r["publication_id"] not in manual and 0<int(r["feature_pairs"])<=10000)
    rng=random.Random(SEED)
    auto=rng.sample(eligible,500)
    selected=set(manual+auto)
    split={p:"train" for p in selected}
    for group in [manual,auto]:
        valid,test=rng.sample(sorted(group),2)
        split[valid],split[test]="valid","test"
    bib=defaultdict(dict)
    for r in bib_entries():
        p,k=r["arxiv_id"],r["citation_key"]
        if p in selected:
            if k in bib[p]:
                raise ValueError(f"Duplicate citation key {p} {k}")
            bib[p][k]=r
    # Keep the original validation and manual holdouts; select by size and ID only.
    old_test = next(p for p in auto if split[p] == "test")
    eligible_test = [p for p in auto if split[p] == "train" and 60 <= len(bib[p]) <= 130]
    new_test = min(eligible_test, key=lambda p: (abs(len(bib[p]) - 95), p))
    split[old_test], split[new_test] = "train", "test"
    review_file=OUT/"manual_review.csv"
    review=csv_read(review_file) if review_file.exists() else []
    reviewed={}
    for r in review:
        key=(r["arxiv_id"],r["citation_key"])
        if key in reviewed or key[0] not in manual or key[1] not in bib[key[0]]:
            raise ValueError(f"Invalid review key {key}")
        reviewed[key]=r
    review_rows=[]
    labels=[]
    cases=[]
    train_x=[]
    train_y=[]
    evidence=[]
    for p in sorted(selected):
        candidates=sorted(refs(p),key=lambda r:r["ref_arxiv_id"])
        ids=[r["ref_arxiv_id"] for r in candidates]
        if len(ids)!=len(set(ids)) or not ids or not bib[p]:
            raise ValueError(f"Invalid candidate pool {p}")
        # Older pilot CSVs lost trailing zeroes when IDs were inferred as floats.
        for r in pilot:
            q=(p,r["citation_key"])
            if r["publication_id"]==p and r["label"]=="1" and positive[q] not in ids:
                hits=[v["ref_arxiv_id"] for v in candidates if v["ref_arxiv_id"].rstrip("0")==positive[q].rstrip("0") and normalize_title(v["ref_title"])==normalize_title(r["ref_title"])]
                if len(hits)!=1:
                    raise ValueError(f"Ambiguous historical label {q}")
                positive[q]=hits[0]
        ref_vectors=[prepare(r["ref_title"],r["ref_authors"],r["ref_submission_date"]) for r in candidates]
        review_keys=[k for pid,k in positive if pid==p]
        if p in manual:
            review_keys+=sorted(set(bib[p])-set(review_keys))[:max(0,20-len(review_keys))]
            assert len(set(review_keys))>=20
            evidence.extend(candidates)
        for key,b in bib[p].items():
            q=(p,key)
            item=prepare(b.get("title"),b.get("authors"),b.get("year"))
            x=np.asarray([vector(item,v) for v in ref_vectors],dtype=np.float32)
            scores=.65*x[:,0]+.35*x[:,1]
            order=np.argsort(-scores,kind="stable")
            i=order[0]
            suggested=ids[i] if scores[i]>=.90 and (len(order)==1 or scores[i]-scores[order[1]]>=.04) else ""
            truth=""
            state="unreviewed"
            if p in auto:
                truth=suggested
                state="auto_match" if truth else "auto_none"
            elif key in review_keys or q in reviewed:
                old=reviewed.get(q,{})
                state=old.get("decision","pilot_positive" if q in positive else "pending")
                truth=old.get("groundtruth_arxiv_id",positive.get(q,""))
                if state not in ("match","none","pending","pilot_positive") or (state=="pilot_positive" and positive.get(q)!=truth):
                    raise ValueError(f"Invalid decision {q}")
                if (state in ("match","pilot_positive") and truth not in ids) or (state in ("none","pending") and truth):
                    raise ValueError(f"Invalid reference {q}")
                review_rows.append(dict(arxiv_id=p,citation_key=key,decision=state,groundtruth_arxiv_id=truth,
                    bib_title=b.get("title"),bib_authors="; ".join(b.get("authors") or []),bib_year=b.get("year"),
                    suggested_id=ids[i],suggested_title=candidates[i]["ref_title"]))
            known=state not in ("pending","unreviewed")
            if known:
                labels.append(dict(arxiv_id=p,citation_key=key,partition=split[p],source=state,groundtruth_arxiv_id=truth))
                if split[p]=="train":
                    train_x.append(x)
                    train_y.extend(int(r==truth) for r in ids)
            cases.append((p,key,ids,x,truth,known))
    if not review_file.exists():
        save("manual_review.csv",review_rows)
    save("manual_reference_pool.csv",evidence)
    save("labels.csv",labels)
    save("splits.csv",[dict(arxiv_id=p,partition=split[p],source="manual" if p in manual else "automatic") for p in sorted(selected)])
    x=np.concatenate(train_x)
    y=np.asarray(train_y)
    model=LogisticRegression(class_weight="balanced",random_state=SEED,max_iter=300).fit(x,y)
    joblib.dump(model,OUT/"logistic_regression.joblib")
    save("feature_analysis.csv",[dict(feature=f,positive_mean=x[y==1,i].mean(),negative_mean=x[y==0,i].mean(),coefficient=model.coef_[0,i]) for i,f in enumerate(FEATURES)])
    pred=[]
    evaluations=[]
    for p,k,ids,x,truth,known in cases:
        ix=np.argsort(-(x@model.coef_[0]),kind="stable")[:5]
        top=[ids[i] for i in ix]
        row=dict(arxiv_id=p,partition=split[p],citation_key=k,groundtruth_arxiv_id=truth or None)
        row.update({f"cand_{i+1}":v for i,v in enumerate(top+[None]*(5-len(top)))})
        pred.append(row)
        if known and split[p]!="train":
            evaluations.append(dict(arxiv_id=p,citation_key=k,partition=split[p],source="manual" if p in manual else "automatic",
                truth=truth,rr5=1/(top.index(truth)+1) if truth in top else 0))
    write_table("predictions",pred)
    save("evaluation.csv",evaluations)
    metrics={}
    for part in ("valid","test"):
        for source in ("all","manual","automatic"):
            rows=[r["rr5"] for r in evaluations if r["partition"]==part and (source=="all" or r["source"]==source)]
            metrics[f"{part}_{source}"]={"queries":len(rows),"mrr_at_5":sum(rows)/len(rows) if rows else None}
    counts=Counter(r["arxiv_id"] for r in review_rows if r["decision"]!="pending")
    result=dict(seed=SEED,manual_review_complete=all(counts[p]>=20 for p in manual),manual_confirmed=dict(counts),
                pending=sum(r["decision"]=="pending" for r in review_rows),auto_publications=len(auto),
                auto_entries=sum(r["source"].startswith("auto") for r in labels),training_pairs=len(y),training_positives=int(y.sum()),
                prediction_rows=len(pred),metrics=metrics)
    (OUT/"metrics.json").write_text(json.dumps(result,indent=2))
    print(json.dumps(result,indent=2))
if __name__=="__main__":
    main()
