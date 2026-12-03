# M3 — Reference matching for 2608.24007–2608.29006

## Final held-out evaluation

| Evaluation | Method | Labelled entries | Metric |
|---|---|---:|---:|
| Exploratory pilot | Hand-weighted baseline | 15 eligible positive queries | MRR 1.0000 |
| Manual test · 2608.24688 | Class-balanced Logistic Regression | 20 | MRR@5 0.4000 |
| Automatic test · 2608.24014 | Same fitted model | 24 | MRR@5 0.0000 |
| Combined test | Same fitted model | 44 | **MRR@5 0.18182** |

After the original 580-entry result (MRR@5 0.02586) was published, the automatic test paper was changed to limit total labelled test entries to fewer than 100. Among the original automatic training papers with 1–79 entries, the lowest arXiv ID was chosen before rescoring. The former test paper returned to training; validation and the manual test paper stayed fixed. The two test scores describe different paper mixes and cannot establish a model improvement.

Five manual papers supplied 20 reviewed entries each (23 matches, 77 no-matches). Seed 2608 selected 500 additional papers from those with at most 10,000 existing candidate pairs. All 31,712 entries of these papers received weak labels. The automatic pool covers 10.01% of the 4,995 papers outside the manual pool. Each of validation and test contains one manual and one automatic paper. The other 501 papers form the training pool.

Each entry is compared only to references belonging to its own publication. Labels identify a single correct reference or a no-match. No-match entries contribute zero to MRR@5, as do correct references missing from the top five. The sum of reciprocal ranks was 8 for manual test and 0 for automatic test, giving 8/44 overall. All 24 automatic test entries received weak no-match labels. Validation MRR@5 was 0.11858 over 253 entries. Pilot MRR uses only positive queries with multiple candidates and has a different denominator.

## Features and training

Class-balanced logistic regression trained on 626,256 within-paper candidate pairs, including 6,998 positives. At prediction time the model ranks candidates by decision score. The four inputs below are computed from normalized citation and reference metadata.

| Feature | Why it helps | Training mean, positive / negative |
|---|---|---:|
| Character similarity of titles | Tolerates spelling and formatting differences | 0.999 / 0.367 |
| Jaccard overlap of title tokens | Recognizes words shared across reordered titles | 0.997 / 0.053 |
| Jaccard overlap of authors | Adds identity evidence independent of title wording | 0.074 / 0.001 |
| Equal year | Rewards agreement between publication and reference years | 0.628 / 0.097 |

The automatic matcher combines the two title features with weights 0.65 and 0.35, requires a score of at least 0.90 and a 0.04 lead for multiple candidates. This reuse of title information partly explains the separation on weak labels. Automatic scores describe agreement with the heuristic.

## Run and validate

Install Python 3.14 and the dependencies below. From this member directory, point M3_WORKSPACE at the existing milestone3 working folder. It contains data/<paper>/references.json, m2_final/bibtex.jsonl, the two baseline inputs in m3_release (pilot_labeled_dataset.csv and full_range_status_5000.csv), and the confirmed submission/manual_review.csv. Its parent holds the M1 paper metadata and consolidated M2 elements and hierarchy JSONL. Preserve string identifiers and trailing zeroes. The reviewed CSV is an input to reproducing the final supervised run.

~~~powershell
python -m pip install -r src/requirements-m3.txt
$env:M3_WORKSPACE = 'D:\Project\arxiv-milestone1\milestone3'
python src/build_corpus.py
python src/run_matching.py
python src/validate_submission.py
~~~

The run writes the fitted model, split assignments, labels, per-entry evaluation, predictions and metrics in submission/. Validation checks all six schemas, row counts, split membership, candidate ownership and labelled query coverage, then recomputes MRR@5 from Parquet. The predictions table has 32,202 rows. The six-table dataset is hosted on [Hugging Face](https://huggingface.co/datasets/ntakhoa24127061/24127061).

## Historical baseline and pilot



## 1. Overview

Milestone 3 (M3) focuses on feature engineering and baseline ranking for the arXiv reference matching task. The objective is to extract features from candidate publication-reference pairs and use a baseline scoring method to rank potential matches.

The assigned range for this milestone consists of 5,000 arXiv IDs:

- Start ID: `2608.24007`
- End ID: `2608.29006`
- Total assigned IDs: 5,000

The feature engineering and ranking pipeline was applied to publications with available source data within the assigned range. A coverage audit was also conducted across all 5,000 assigned IDs to identify source availability and processing coverage.

## 2. Feature Engineering

Features were extracted from publication metadata and bibliographic references collected during the previous milestones (M1 and M2).

The feature engineering process includes:

- Title similarity and exact title matching.
- Token-based title similarity.
- Author similarity and author overlap.
- Publication year comparison.
- DOI matching.
- Title-related suspicious or inconsistency indicators.

These features were used to represent candidate reference pairs and support the baseline ranking process.

## 3. Baseline Scoring

A rule-based baseline scoring method was implemented to rank candidate references.

The scoring method incorporates:

- Exact title matching.
- Title similarity.
- Token Jaccard similarity.
- Author Jaccard similarity.
- Publication year matching or year difference.
- DOI exact matching.
- Penalties for suspicious title conditions.

The baseline provides an initial ranking method for evaluating candidate reference matching without requiring a trained machine learning model.

## 4. Full-Range Feature Dataset Generation

Feature generation was conducted over the assigned range using the available M1 reference data and M2 bibliographic data.

The resulting feature dataset contains:

- Publications with feature data: 3,606.
- Total feature pairs: 11,676,070.
- Feature dataset: `features.csv`.

A full-range ranking output was also generated from the available feature pairs.

The generated feature dataset and ranking outputs were retained as part of the dataset release.

## 5. Coverage Audit

A coverage audit was conducted across all 5,000 assigned arXiv IDs to identify publications with available source data and those that could not be processed due to missing source information.

| Coverage status | Count | Percentage |
|---|---:|---:|
| Ranked from existing features | 3,606 | 72.12% |
| Missing M2 BibTeX | 627 | 12.54% |
| Missing M1 references | 596 | 11.92% |
| Missing both sources | 171 | 3.42% |
| Total | 5,000 | 100% |

The audit confirms that the assigned range was examined, while feature generation and ranking were available for publications with sufficient source data.

The remaining IDs were classified according to their source availability rather than treated as successfully ranked publications.

## 6. Pilot Labeling and Evaluation

A small pilot labeled dataset was prepared for exploratory evaluation of the baseline ranking method.

The pilot labeled dataset contains:

- Total labeled pairs: 100.
- Negative samples: 83.
- Positive samples: 17.

A repaired training candidate dataset containing 85 rows was also prepared, consisting of 68 negative samples and 17 positive samples.

The pilot query evaluation included 17 positive queries. The evaluation results were:

| Metric | Result |
|---|---:|
| MRR | 1.00 |
| Hit@5 | 1.00 |
| Recall@5 | 1.00 |

The pilot labeling and evaluation were conducted to provide an initial assessment of the baseline ranking method. The 100 labeled pairs represent a small pilot subset and are not the overall processing scope of M3.

The evaluation results are exploratory and should not be interpreted as evidence of general performance across all 5,000 assigned IDs or the entire dataset.

## 7. Dataset Release

The M3 dataset release includes feature data, ranking outputs, coverage status, pilot labeling and evaluation files, audit information, and supporting documentation.

The full dataset release is hosted on Hugging Face:

[arXiv Reference Matching Dataset - Hugging Face](https://huggingface.co/datasets/ntakhoa24127061/24127061)

The GitHub repository contains the M3 source code, selected pilot data and evaluation outputs, and milestone documentation.

Large generated CSV files, including the full feature dataset and ranking output, are hosted on Hugging Face rather than duplicated in GitHub.

## 8. Limitations

- The baseline is a rule-based scoring method and does not represent a trained machine learning ranking model.
- The pilot labeled dataset is limited in size.
- Pilot evaluation metrics are exploratory and may not generalize to the full assigned range.
- Feature generation and ranking depend on the availability of M1 and M2 source data.
- Some publications in the assigned range could not be ranked due to missing source data.

## 9. Source Code and Data Organization

M3 source files are stored in the existing `src/` directory alongside the source code for M1 and M2.

Selected pilot data and evaluation outputs are stored in `m3_data/`.

The full dataset release is available through the Hugging Face dataset repository linked above.
