# M3 - Feature Engineering and Reference Matching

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
