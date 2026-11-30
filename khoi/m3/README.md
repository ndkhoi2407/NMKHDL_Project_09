# Milestone 3 — Reference matching

Nguyễn Tiến Thành · 24127121 · Group 09. Assigned publications: **2607.03694–2607.08693**.

This directory contains the M3 implementation, review tools and tests. Poster files, labels, model weights, metrics, datasets and other generated results are intentionally excluded at the author's request. Existing M1/M2 code and other members' work are unchanged.

## Environment and offline checks

Run from `nguyen_tien_thanh/milestone3` after cloning the group repository:

```powershell
python -m venv .venv
.venv/Scripts/Activate.ps1
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v
python -m compileall -q src scripts tests m3_full_audit m3_one_shot m3_finish_500
```

Python 3.11+ is required; this submission is checked with Python 3.14. Core matching, logistic regression, review UI and tests use the standard library. PyArrow and datasets enable Parquet/schema tests and export. `python-pptx` remains in the existing optional dependency declaration but poster source/artifacts are outside this submission. `rapidfuzz` is optional for the historical full-pool audit; that tool falls back to `difflib`. The fixture tests synthesize their inputs locally and do not require the real corpus or network.

## Inputs and reproducibility boundary

The pipeline consumes the existing M1/M2 **processed corpus**, not raw TeX or the small report summaries:

```text
data/
  discovery.json
  references_status.json
  2607-03694/ ... 2607-08693/
    metadata.json
    references.json
    parsed.json
```

`parsed.json` contains `arxiv_id`, `versions`, `elements`, `hierarchy`, and unified `bibtex`. `references.json` stores candidates keyed by cited arXiv ID (the loader also accepts explicit `arxiv_id`). `references_status.json` records crawl status. Preserve the original JSON bytes when resuming a run: selection manifests fingerprint all three per-publication files. The prior M1/M2 pipeline is available in [../src](../src); M3 has no Python import dependency on it, so it is not duplicated here.

Use an absolute `--data` path to an existing corpus, or regenerate inputs with that M1/M2 pipeline. A clean clone can run the tests immediately after dependency installation; it cannot reproduce historical numerical results without the original corpus, selected pools and reviewed labels, which are intentionally not included. Human decisions must not be synthesized to fill this gap.

The dataset URL recorded in the local project is [SoComplicate123/group09-m3-2607](https://huggingface.co/datasets/SoComplicate123/group09-m3-2607). Public availability is not asserted by this source submission. To download its processed Parquet tables, if available:

```powershell
python -c "from huggingface_hub import snapshot_download; snapshot_download(repo_id='SoComplicate123/group09-m3-2607', repo_type='dataset', local_dir='hf_dataset')"
```

Those tables are the publication format, not a byte-identical replacement for the original JSON inputs or internal reviewed-label provenance. Do not point `--data` at the downloaded Parquet directory.

## Run a new pipeline

Choose a fresh output directory and an existing M1/M2 corpus. In PowerShell, check `$LASTEXITCODE` after each command; stop on any nonzero exit code.

```powershell
$DATA = 'C:/path/to/processed/data'
$RUN = 'output/m3-new'
python src/m3.py audit --data $DATA --output $RUN
python src/m3.py prepare --data $DATA --output $RUN --members 1 --seed 9
python src/m3.py auto --data $DATA --output $RUN
python scripts/m3_review_ui.py --data $DATA --run $RUN
```

Open the local URL printed by the review UI and review the labels; Ctrl+C stops the server. Alternatively edit `manual_labels.csv` and `auto_parts/*.csv` with their original keys intact. A random fresh manual selection may require more review work than the historical reselected pool. Use `scripts/m3_reselect.py --help` for explicit reselection before labeling.

Only proceed after reviewing enough entries and passing the quota gate:

```powershell
python src/m3.py check-labels --data $DATA --output $RUN
python src/m3.py train --data $DATA --output $RUN
python src/m3.py predict --data $DATA --output $RUN
python src/m3_schema.py --output "$RUN/schema_contract.json"
python src/m3_export.py validate-sources --data $DATA --run $RUN --contract "$RUN/schema_contract.json"
python src/m3_export.py export --data $DATA --run $RUN --dest hf_dataset --contract "$RUN/schema_contract.json"
python src/m3_export.py validate --data $DATA --run $RUN --dest hf_dataset --contract "$RUN/schema_contract.json" --with-datasets
```

Use a fresh dataset destination if `hf_dataset` already holds a download. Review the schema contract against the official statements before export. Commands reject incompatible fingerprints and existing outputs rather than silently replacing evidence. `check-labels` updates its derived QA report but preserves labels. Export/validation require the full corpus of 5,000 publications; the modeling stage uses only selected publications.

Public dataset publication is a separate, explicit action after local validation:

```powershell
python scripts/m3_publish.py --folder hf_dataset --repo YOUR_ACCOUNT/DATASET --verify-only
# To publish after reviewing the destination and authenticating securely:
python scripts/m3_publish.py --folder hf_dataset --repo YOUR_ACCOUNT/DATASET --confirm-public-upload
```

Never put access tokens in source, CLI arguments or committed environment files.

## Labels, features and evaluation

Each label is keyed by `(publication_id, citation_key)` and stores `matched_arxiv_id`, `status`, `source`, `reviewer`, `confidence`, and `notes`. A `matched` ID must belong to the same publication's candidate pool. `no_match` means no candidate in that pool matches; it does not mean the work does not exist on arXiv. `unknown` remains unlabeled and is excluded from evaluation. Automatic labels are silver labels, not independent human ground truth. Batch-approved decisions in historical review tools retain that provenance; validation checks structure and quotas, not semantic accuracy.

Text normalization handles Unicode, case, whitespace and common LaTeX forms for features while preserving source text. Pairwise binary classification models the entry-by-reference matrix; ranking selects the five highest-scoring candidates with stable ID tie-breaking. Features are:

| Feature | Rationale |
| --- | --- |
| Title sequence similarity / token Jaccard | Capture near-identical titles and word overlap |
| Author token Jaccard | Support title evidence with authorship overlap |
| Year proximity | Allow preprint/publication year differences |
| DOI exact / arXiv exact | Strong identifier agreement when present |
| Venue Jaccard | Supporting publication context |
| Title / author / year presence | Distinguish missing fields from disagreements |

`m3_matching.py` implements the traditional matching rules and ambiguity gates. `m3.py` implements a heuristic ranking baseline and L2 logistic regression using streamed weighted SGD. Class weights are computed from training pairs only; there is no pretrained model or LLM in this pipeline. Hyperparameters and feature definitions are explicit in source. Missing metadata and common author names limit these signals. Automatically generated labels share signals with the matcher, so report manual and automatic evaluation separately and do not treat silver-label agreement as independent accuracy.

For one member, split by publication: one manual and one auto publication each for validation and test, with all remaining selected publications for training. Versions of a publication stay together. MRR@5 assigns zero when the truth is absent from the top five, including `no_match`; unknown labels are excluded. Null padding fills missing candidates. Predictions have the nine official columns, while provenance is kept separately. Every Hugging Face config has split `train`; `predictions.partition` stores the modeling split.

## Source map

| Location | Purpose |
| --- | --- |
| `src/m3.py` | Corpus loading, audit, labeling, split, features, training, prediction, evaluation |
| `src/m3_matching.py` | BibTeX/reference matching and identifier normalization |
| `src/m3_nomatch.py` | Evidence gates for no-match decisions |
| `src/m3_schema.py`, `src/m3_export.py` | Schema contract, six-table Parquet export and validation |
| `scripts/m3_review_ui.py`, `scripts/m3_reselect.py` | Manual review and pool selection |
| Other `scripts/m3_*.py` | Automatic refinement, batch labeling, recovery, evidence QA and publication |
| `m3_full_audit/`, `m3_one_shot/`, `m3_finish_500/` | Historical review/apply tools, preserved as source only |
| Root evidence/rescue scripts | Review evidence extraction and embedded-ID inspection |
| `tests/` | Synthetic pipeline, schema, matcher, review, recovery and no-match regressions |

Historical review tools require their original external evidence, decision CSVs and source-run manifests. They are not a shortcut to regenerate human decisions. Their old default paths describe prior local runs; inspect `--help` and supply your actual inputs. Intermediate previews, backups, decision CSVs and evidence ZIPs are deliberately absent. There is no dedicated M3 notebook or M3 Jupyter Book page in the inspected workspace; runnable Python CLIs and this documentation are the submitted source.

## Submission requirements and exclusions

The [official M3 statement](https://hcmus-cs-ta.github.io/lab-book/intro-ds/statement/matching/) is the source of the labeling, splitting, evaluation, dataset and poster requirements. This commit supplies source, dependencies, label/feature documentation and executable checks. It intentionally does not include result artifacts, poster files, corpus data or credentials. Dataset hosting, group poster review/printing and Moodle submission remain separate requirements; this source upload alone does not claim those steps are complete.

Excluded: all `output/` runs, raw/processed data, labels/CSV/JSON results, models, QA artifacts, poster files and generator, old handoff reports, M1/M2 report pages, unrelated benchmark notebooks, `.venv`, `node_modules`, caches, build outputs, backups and ZIPs. No shared root configuration or other member directory is modified.
