# Supplementary File S3 — Benchmark Provenance & Outcomes Schema

**Purpose.** CSV schemas for recording source provenance, session runs, human-review decisions, graph-integrity checks, and (when empirical evaluation is performed) QA / drift outcomes.  
**Status.** Schema only. The accompanying `synthetic_fixture.json` exercises software behaviour; it is **not** empirical experimental evidence.

---

## 1. `sources.csv` — Source registry / provenance manifest

| Column | Type | Required | Description |
|--------|------|----------|-------------|
| source_id | string | yes | Stable unique identifier |
| uri | string | yes | URI, DOI, or repository path |
| retrieved_at | ISO-8601 datetime | yes | Retrieval timestamp (UTC) |
| checksum | string | yes | Content hash (e.g. SHA-256) |
| license | string | recommended | SPDX or short license label |
| notes | string | no | Free-text remarks |

---

## 2. `sessions.csv` — Session metadata

| Column | Type | Required | Description |
|--------|------|----------|-------------|
| session_id | string | yes | Unique session identifier |
| started_at | ISO-8601 datetime | yes | Session start |
| ended_at | ISO-8601 datetime | no | Session end |
| extractor_model | string | yes | Provider/model snapshot used for extraction |
| extractor_config | string | recommended | Prompt id / temperature / decoding settings (JSON or short hash) |
| embedding_model | string | recommended | Provider/name/version for alignment & semantic drift |
| software_version | string | yes | GraphRAG-DS / code commit |
| base_version | integer | yes | Graph version at session start |
| base_hash | string | yes | Graph content hash at session start |

---

## 3. `proposals.csv` — Typed delta proposals

| Column | Type | Required | Description |
|--------|------|----------|-------------|
| proposal_id | string | yes | Unique proposal / proposal_hash |
| session_id | string | yes | FK → sessions |
| n_add_nodes | integer | yes | Count of node additions |
| n_add_edges | integer | yes | Count of edge additions |
| n_remove_nodes | integer | yes | Count of node removals |
| n_remove_edges | integer | yes | Count of edge removals |
| validation_passed | boolean | yes | Pre-review validation result |
| validation_errors | string | no | Semicolon-separated error codes if failed |

---

## 4. `reviews.csv` — Human review decisions

| Column | Type | Required | Description |
|--------|------|----------|-------------|
| review_id | string | yes | Unique audit / review record id |
| proposal_id | string | yes | FK → proposals |
| reviewer_id | string | yes | Pseudonymised reviewer identifier |
| decision | enum | yes | `approve` \| `edit` \| `reject` \| `stale` |
| rationale | string | yes | Free-text justification |
| decided_at | ISO-8601 datetime | yes | Decision timestamp |
| edit_delta_id | string | no | If decision = edit, id of the revised proposal |
| decision_time_seconds | number | recommended | Wall-clock review time |

---

## 5. `commits.csv` — Versioned commits

| Column | Type | Required | Description |
|--------|------|----------|-------------|
| version | integer | yes | New version number after commit |
| content_hash | string | yes | Resulting graph hash |
| parent_hash | string | yes | Previous graph hash |
| proposal_id | string | yes | Proposal that was applied |
| review_id | string | yes | Review that authorised the commit |
| committed_at | ISO-8601 datetime | yes | Commit timestamp |
| software_version | string | yes | Code version at commit |

---

## 6. `graph_integrity.csv` — Per-version integrity checks

| Column | Type | Required | Description |
|--------|------|----------|-------------|
| version | integer | yes | Graph version checked |
| invalid_edge_rate | float | yes | Fraction of edges with missing endpoints |
| duplicate_node_rate | float | yes | Fraction of nodes sharing identical (type, label) after normalisation |
| orphan_node_count | integer | yes | Nodes with degree 0 (if domain expects connectivity) |
| invariant_violations | integer | yes | Count of schema / domain invariant failures |
| checked_at | ISO-8601 datetime | yes | Check timestamp |

---

## 7. `drift.csv` — Structural & semantic drift per session

| Column | Type | Required | Description |
|--------|------|----------|-------------|
| session_id | string | yes | FK → sessions |
| reference_version | integer / string | yes | Declared reference graph id or version |
| structural_drift | float | yes | Normalised symmetric-difference proxy (or exact GED if used — label clearly) |
| semantic_drift | float / null | yes | Mean (1 − cosine); null when no valid aligned pairs |
| cumulative_drift | float / null | yes | Weighted combination; null if semantic missing |
| n_aligned_pairs | integer | yes | Size of alignment set used for semantic drift |
| embedding_model | string | yes | Model snapshot used |
| measured_at | ISO-8601 datetime | yes | Measurement timestamp |

---

## 8. `qa_results.csv` — Question-answering evaluation (empirical phase only)

| Column | Type | Required | Description |
|--------|------|----------|-------------|
| run_id | string | yes | Unique evaluation run |
| condition | enum | yes | `session_isolated_rag` \| `graph_no_persist` \| `persist_no_review` \| `graphrag_ds` |
| query_id | string | yes | Query identifier from the fixed QA set |
| score | float | yes | Score according to pre-registered rubric |
| scorer | string | yes | Automatic / human / hybrid |
| latency_ms | number | recommended | End-to-end latency |
| token_usage | integer | recommended | Total tokens consumed |
| notes | string | no | Free-text |

> **Important.** Populate `qa_results.csv` only after a controlled multi-session evaluation on documented datasets. Do not invent or reuse numbers from earlier drafts unless they can be regenerated from archived raw data.

---

## 9. `ablation.csv` — Ablation study outcomes (empirical phase only)

| Column | Type | Required | Description |
|--------|------|----------|-------------|
| run_id | string | yes | Unique run |
| ablation | enum | yes | `no_provenance_gate` \| `no_stale_check` \| `no_entity_resolution` \| `no_human_review` \| `full` |
| metric_name | string | yes | e.g. `qa_accuracy`, `invalid_edge_rate` |
| metric_value | float | yes | Observed value |
| n_sessions | integer | yes | Number of sessions in the run |
| seed | integer | recommended | Random seed |

---

## Usage notes

1. All timestamps in UTC, ISO-8601.  
2. Foreign keys are logical; enforce them in your analysis scripts.  
3. Keep a companion `README` or data dictionary that records the exact embedding model, extractor snapshot, and threshold values used for each run.  
4. Deposit the filled CSVs together with the source checksums and code commit hash in a public repository before claiming empirical results.
