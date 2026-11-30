from pathlib import Path
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
INPUT = ROOT / "m3_dataset_output" / "manual_labels_expansion_batch01.csv"
OUTPUT = ROOT / "m3_dataset_output" / "manual_labels_working_batch01_200.csv"

df = pd.read_csv(INPUT, dtype=str).fillna("")

# Randomly select 200 rows reproducibly.
batch = df.sample(n=min(200, len(df)), random_state=42).copy()

# Keep labeling columns blank.
batch["label"] = ""
batch["notes"] = ""

batch.to_csv(OUTPUT, index=False, encoding="utf-8-sig")

print("Working batch created.")
print("Rows:", len(batch))
print("Publications represented:", batch["publication_id"].nunique())
print("File:", OUTPUT)
