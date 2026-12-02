# Milestone 3 — Reference matching

Nguyễn Tiến Thành · 24127121 · Group 09. Assigned publications: **2607.03694–2607.08693**.

This directory contains the M3 implementation, review tools, tests and the verified evaluation summary below. Raw labels, model weights, prediction files and generated datasets remain excluded. Existing M1/M2 code and other members' work are unchanged.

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

## Milestone 3 — Reference matching and evaluation

### Objective and assigned corpus

For every BibTeX citation in a publication, rank the arXiv IDs in that same publication's crawled reference pool and identify the correct reference, or record `no_match` if no candidate matches. The assigned range is `2607.03694–2607.08693` (5,000 publications). Candidate matching is publication-scoped; a label never points to a candidate from another publication.

### Data cleaning and preprocessing

The matcher normalizes Unicode (including compatibility forms), case and whitespace, and handles common LaTeX spellings for text features. DOI and arXiv identifiers are normalized separately. Original BibTeX text is retained. Missing titles, authors, years or candidate pools remain missing evidence; the pipeline does not invent values from citation keys.

### Manual labelling

The final local run selected 25 citation entries from each of five manual publications. It contains 124 valid manual labels and one `unknown` entry, which is excluded from all metrics.

| arXiv ID | Selected entries | Matched | No match | Unknown | Valid labelled entries |
| --- | ---: | ---: | ---: | ---: | ---: |
| `2607.04244` | 25 | 19 | 6 | 0 | 25 |
| `2607.05102` | 25 | 23 | 2 | 0 | 25 |
| `2607.05197` | 25 | 19 | 5 | 1 | 24 |
| `2607.05779` | 25 | 14 | 11 | 0 | 25 |
| `2607.06639` | 25 | 21 | 4 | 0 | 25 |
| **Total** | **125** | **96** | **28** | **1** | **124** |

### Automatic labelling and labelling statistics

Automatic labels use each publication's own reference pool and preserve `source=auto`, including rows that were later confirmed by people. The final labels record these methods:

| Automatic-source rule/provenance | Entries | Matched | No match |
| --- | ---: | ---: | ---: |
| Unique identifier or conservative title/author match; top-score margin ≥ 0.08 | 7,622 | 7,622 | 0 |
| Strong title, author and year agreement; margin ≥ 0.06 | 6 | 6 | 0 |
| `traditional-v4` title/author/year refinement | 298 | 298 | 0 |
| Evidence-gated `joint_metadata_reject`: no cited arXiv ID or DOI agreement, ≥ 5 title tokens, author and year present, all candidate titles present, no plausible author/year overlap, title Jaccard < 0.20 and sequence similarity < 0.48 | 21,414 | 0 | 21,414 |
| Verified empty candidate pools | 9,747 | 0 | 9,747 |
| `SILVER_AUTOMATED_UNVALIDATED` proposals | 1,197 | 111 | 1,086 |
| User-confirmed decisions after full review | 11,536 | 369 | 11,167 |
| User-confirmed final batch decisions (785 similar-title `no_match`; 60 arXiv-ID cases) | 845 | 20 | 825 |
| Other human-reviewed automatic-pool decisions | 50 | 42 | 8 |
| Independent human review within the automatic pool | 125 | 5 | 120 |
| **Total automatic-source entries** | **52,840** | **8,473** | **44,367** |

The traditional matcher also rejects conflicting or multiple cited identifiers and abstains on ambiguous/missing evidence. Exact identifiers must agree with available metadata; the title/author/year paths require a clear top-candidate margin. No-match is relative to the persisted same-publication arXiv candidate pool, not a claim that a citation has no match anywhere. The final apply report cautions that the 785 similar-title batch no-match decisions were not independently checked one by one. Rows confirmed by people still have `source=auto` in the artifacts and are reported in the automatic pool; they are not relabelled as manual. Automatic results should not be read as independent human-accuracy estimates.

The final Gate B report passes with 5/5 manual publications complete and 500/500 automatic publications complete. All BibTeX entries in each selected automatic publication have a label. The automatic pool is 500 / (5,000 − 5) = **10.0100%** of publications outside the manual pool.

| Label source | Publications | Valid labelled entries | Matched | No match | Unknown |
| --- | ---: | ---: | ---: | ---: | ---: |
| Manual | 5 | 124 | 96 | 28 | 1 |
| Automatic | 500 | 52,840 | 8,473 | 44,367 | 0 |
| **Total** | **505** | **52,964** | **8,569** | **44,395** | **1** |

Counts are distinct `(publication_id, citation_key)` rows. No duplicate rows occur within either final label source, and the manual and automatic publication pools do not overlap. The one unknown manual row is shown separately and is not included in the 52,964 valid labelled entries. Requirements met: at least five manual publications, at least 20 valid entries per manual publication, at least 100 manual entries overall, and automatic labels for at least 10% of the non-manual publications.

### Label format, features and data modelling

Each label is keyed by `(publication_id, citation_key)` and stores `matched_arxiv_id`, `status`, `source`, `reviewer`, `confidence` and `notes`. `matched` points to a candidate in that publication's pool. `no_match` means no candidate in the crawled pool matches; it does not assert that the work does not exist on arXiv. `unknown` is unresolved and excluded from evaluation.

Text normalization handles Unicode, case, whitespace and common LaTeX forms for features while preserving source text. Pairwise binary classification models the entry-by-reference matrix; the model ranks candidates and emits the top five with stable ID tie-breaking. Features are:

| Feature | Meaning and reason for use |
| --- | --- |
| Title sequence similarity / token Jaccard | Measures near-identical titles and word overlap. |
| Author token Jaccard | Uses author-name overlap as supporting evidence. |
| Year proximity | Allows differences between preprint and publication years. |
| DOI exact / arXiv exact | Gives strong evidence when identifiers are present. |
| Venue Jaccard | Adds publication-context evidence. |
| Title / author / year presence | Distinguishes missing metadata from an observed disagreement. |

`src/m3_matching.py` implements the traditional matcher and ambiguity gates. `src/m3.py` implements the heuristic ranking baseline and L2 logistic regression using streamed weighted SGD; class weights are calculated from training pairs only. There is no pretrained model or LLM. The recorded `metrics.json` contains both baseline and logistic results; they are equal on the reported validation and test partitions. Missing metadata and common author names limit the available signals. Since automatic labels share signals with the matcher, automatic MRR measures agreement with silver labels, not independent accuracy.

### Train/validation/test split

Splits are by publication, so no publication appears in more than one partition. The single-member split assigns one manual and one automatic publication to validation and test; all other selected publications are used for training.

| Split | Manual publications | Automatic publications | Manual arXiv ID | Automatic arXiv ID |
| --- | ---: | ---: | --- | --- |
| Train | 3 | 498 | `2607.05102`, `2607.05197`, `2607.05779` | Remaining 498 selected automatic IDs |
| Validation | 1 | 1 | `2607.04244` | `2607.05147` |
| Test | 1 | 1 | `2607.06639` | `2607.04709` |

### MRR@5 evaluation metric

For each valid labelled entry, reciprocal rank is `1/rank` when its matched arXiv ID occurs in the first five predictions, otherwise zero. `no_match` contributes zero by the project evaluation convention. `unknown` is omitted. MRR@5 is the sum of reciprocal ranks divided by the number of evaluated entries. Combined scores are weighted over all entries, not averaged across the two source scores.

### Experimental results

The results below are from the held-out test publications. They were recomputed from the final `predictions.jsonl` and `prediction_provenance.jsonl` and match the stored `metrics.json` to full precision. The held-out test arXiv IDs are `2607.06639` (manual) and `2607.04709` (automatic).

| Test set | Publications | Entries | Matched | No match | MRR@5 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Manual Test | 1 | 25 | 21 | 4 | 0.8400 |
| Automatic Test | 1 | 52 | 16 | 36 | 0.3077 |
| **Combined Test** | **2** | **77** | **37** | **40** | **0.4805** |

The rank distribution makes the result auditable. `RR=0` includes `no_match` entries and any matched entry absent from the top five.

| Test set | Rank 1 | Rank 2 | Rank 3 | Rank 4 | Rank 5 | RR = 0 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Manual | 21 | 0 | 0 | 0 | 0 | 4 |
| Automatic | 16 | 0 | 0 | 0 | 0 | 36 |
| **Combined** | **37** | **0** | **0** | **0** | **0** | **40** |

Validation metrics and an in-sample train diagnostic are also shown below. Train figures are in-sample diagnostics; only validation and test are held-out evaluation. The train values were recalculated from the top-five predictions, excluding the one unknown manual entry.

| Split | Label source | Publications | Evaluated entries | MRR@5 |
| --- | --- | ---: | ---: | ---: |
| Train (in-sample) | Manual | 3 | 74 | 0.7500 |
| Train (in-sample) | Automatic | 498 | 52,677 | 0.1573 |
| Train (in-sample) | Combined | 501 | 52,751 | 0.1581 |
| Validation | Manual | 1 | 25 | 0.7600 |
| Validation | Automatic | 1 | 111 | 0.8559 |
| Validation | Combined | 2 | 136 | 0.8382 |
| Test | Manual | 1 | 25 | 0.8400 |
| Test | Automatic | 1 | 52 | 0.3077 |
| Test | Combined | 2 | 77 | 0.4805 |

### Result analysis

Every matched item in the test split is ranked first; the 40 zero-reciprocal-rank items are all `no_match` labels. The automatic score is lower because its held-out publication has 36 no-match entries among 52, while all MRR values on the automatic pool are agreement against heuristic silver labels. The combined score is `(21 + 16) / 77 = 0.4805`; each of the 37 matched entries is ranked first, so these are the exact unrounded reciprocal-rank totals.

### Reproduction instructions

From `nguyen_tien_thanh/milestone3`, use the original processed corpus and a fresh output directory. Complete the manual review step before training; `check-labels` enforces the manual and automatic quotas. `predict` writes top-five predictions and `metrics.json`/`metrics.md`.

```powershell
$DATA = 'C:/path/to/processed/data'
$RUN = 'output/m3-reproduction'
python src/m3.py audit --data $DATA --output $RUN
python src/m3.py prepare --data $DATA --output $RUN --members 1 --seed 9
python src/m3.py auto --data $DATA --output $RUN
python scripts/m3_review_ui.py --data $DATA --run $RUN
# Complete and review the manual labels and automatic label parts, then:
python src/m3.py check-labels --data $DATA --output $RUN
python src/m3.py train --data $DATA --output $RUN
python src/m3.py predict --data $DATA --output $RUN
python src/m3_schema.py --output "$RUN/schema_contract.json"
python src/m3_export.py validate-sources --data $DATA --run $RUN --contract "$RUN/schema_contract.json"
python src/m3_export.py export --data $DATA --run $RUN --dest hf_dataset --contract "$RUN/schema_contract.json"
python src/m3_export.py validate --data $DATA --run $RUN --dest hf_dataset --contract "$RUN/schema_contract.json" --with-datasets
```

Historical labels, the selected pools, model weights and prediction files are excluded from this source-only repository. A clean clone therefore needs the original corpus and reviewed label artifacts to reproduce these exact numerical results; the commands above reproduce the pipeline, not the omitted human decisions.

### Top-five predictions and dataset export

`predictions.jsonl` contains 52,965 rows across the 505 selected publications, with the nine prediction fields (`arxiv_id`, `partition`, `citation_key`, `groundtruth_arxiv_id`, and `cand_1`–`cand_5`). `prediction_provenance.jsonl` keeps label status and source separately. The local six-table export was verified offline: 5,000 papers, 84,944 references, 2,408,228 elements, 2,958,347 hierarchy rows, 510,849 BibTeX rows and 52,965 prediction rows. The export uses a Hugging Face `train` split for each table; `predictions.partition` carries the modeling split. Public availability of a Hugging Face dataset is not verified, so this README does not link to a public dataset.

The final-run figures were checked against local `metrics.json`, `predictions.jsonl`, `prediction_provenance.jsonl`, `manual_labels.csv`, `auto_parts/*.csv`, `label_qa.json`, `M3_FINAL_845_APPLY_REPORT.json` and the local export QA report. These generated run artifacts are not included in this source-only repository.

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
