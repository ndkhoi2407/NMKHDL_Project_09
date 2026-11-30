from pathlib import Path
import pandas as pd
import numpy as np

OUT = Path("m3_dataset_output")
LABEL_FILE = OUT / "pilot_labeled_dataset.csv"
RANK_FILE = OUT / "pilot_ranking_by_citation.csv"

def norm_id(value):
    """Normalize numeric-looking arXiv IDs to avoid trailing-zero float loss."""
    if pd.isna(value):
        return ""
    s = str(value).strip()
    if not s:
        return ""
    if "." in s:
        left, right = s.split(".", 1)
        right = right.rstrip("0")
        return left + "." + right if right else left
    return s

def norm_text(value):
    if pd.isna(value):
        return ""
    return str(value).strip()

labels = pd.read_csv(LABEL_FILE, dtype=str)
ranking = pd.read_csv(RANK_FILE, dtype=str)

key_cols = ["publication_id", "citation_key", "candidate_arxiv_id"]

for df in (labels, ranking):
    df["publication_id_norm"] = df["publication_id"].map(norm_id)
    df["citation_key_norm"] = df["citation_key"].map(norm_text)
    df["candidate_arxiv_id_norm"] = df["candidate_arxiv_id"].map(norm_id)

labels["label"] = pd.to_numeric(labels["label"], errors="coerce")

# Only use labeled pair keys and guard against conflicting labels.
label_keys = labels[
    labels["label"].isin([0, 1])
].copy()

label_key_cols = [
    "publication_id_norm",
    "citation_key_norm",
    "candidate_arxiv_id_norm",
]

conflicts = (
    label_key_cols
    and label_keys.groupby(label_key_cols)["label"].nunique()
)

conflict_keys = conflicts[conflicts > 1]
if len(conflict_keys):
    raise ValueError(
        "Conflicting labels found for identical normalized pair keys. "
        "Evaluation stopped."
    )

label_map = (
    label_keys.groupby(label_key_cols, as_index=False)["label"]
    .first()
)

# Remove duplicated ranking pairs before evaluation.
ranking = ranking.drop_duplicates(
    subset=label_key_cols,
    keep="first"
).copy()

ranking["baseline_score"] = pd.to_numeric(
    ranking["baseline_score"], errors="coerce"
)

ranking = ranking.merge(
    label_map,
    on=label_key_cols,
    how="left",
    validate="one_to_one"
)

ranking["is_positive"] = ranking["label"].fillna(0).astype(int)

# Rank candidates within each citation query.
query_cols = ["publication_id_norm", "citation_key_norm"]

ranking = ranking.sort_values(
    query_cols + ["baseline_score", "candidate_arxiv_id_norm"],
    ascending=[True, True, False, True],
    na_position="last"
).copy()

ranking["rank"] = ranking.groupby(query_cols).cumcount() + 1

# Evaluation is based on labeled Positive query keys.
positive_queries = label_keys[label_keys["label"] == 1][
    query_cols
].drop_duplicates()

positive_queries["positive_query"] = 1

query_eval = (
    ranking.groupby(query_cols)
    .agg(
        candidate_count=("candidate_arxiv_id_norm", "nunique"),
        positive_count=("is_positive", "sum"),
        first_positive_rank=("rank", lambda x: np.nan),
    )
    .reset_index()
)

# Calculate first Positive rank per query.
first_pos = (
    ranking[ranking["is_positive"] == 1]
    .groupby(query_cols)["rank"]
    .min()
    .reset_index(name="first_positive_rank")
)

query_eval = query_eval.drop(columns=["first_positive_rank"]).merge(
    first_pos, on=query_cols, how="left"
)

query_eval = query_eval.merge(
    positive_queries, on=query_cols, how="inner"
)

query_eval["RR"] = query_eval["first_positive_rank"].apply(
    lambda x: 1 / x if pd.notna(x) else 0
)

query_eval["Hit@5"] = (
    query_eval["first_positive_rank"].le(5).fillna(False).astype(int)
)

query_eval["Recall@5"] = query_eval.apply(
    lambda row: (
        min(row["positive_count"], 5) / row["positive_count"]
        if row["positive_count"] > 0 and
        pd.notna(row["first_positive_rank"]) and
        row["first_positive_rank"] <= 5
        else 0
    ),
    axis=1
)

query_eval["ranking_eligible"] = query_eval["candidate_count"] > 1

# Keep all Positive queries in audit; calculate ranking metrics on eligible ones.
eligible = query_eval[query_eval["ranking_eligible"]].copy()

summary = pd.DataFrame([{
    "positive_queries_total": len(query_eval),
    "positive_queries_found": int(query_eval["first_positive_rank"].notna().sum()),
    "single_candidate_queries": int((query_eval["candidate_count"] == 1).sum()),
    "ranking_eligible_queries": len(eligible),
    "MRR": eligible["RR"].mean() if len(eligible) else np.nan,
    "Hit@5": eligible["Hit@5"].mean() if len(eligible) else np.nan,
    "Recall@5": eligible["Recall@5"].mean() if len(eligible) else np.nan,
}])

# Output new files; preserve previous results.
ranking.to_csv(OUT / "pilot_ranking_repaired.csv", index=False)
query_eval.to_csv(OUT / "pilot_query_evaluation_repaired.csv", index=False)
summary.to_csv(OUT / "pilot_metrics_repaired.csv", index=False)

print("=== PILOT EVALUATION REPAIR ===")
print("Positive query keys in labels:", len(positive_queries))
print("Positive queries found in ranking:", int(query_eval["first_positive_rank"].notna().sum()))
print("Single-candidate queries:", int((query_eval["candidate_count"] == 1).sum()))
print("Ranking-eligible queries:", len(eligible))
print("\n=== METRICS (multi-candidate queries only) ===")
print(summary.to_string(index=False))
print("\n=== QUERY AUDIT ===")
print(query_eval.to_string(index=False))
print("\nNew files:")
print("pilot_ranking_repaired.csv")
print("pilot_query_evaluation_repaired.csv")
print("pilot_metrics_repaired.csv")
