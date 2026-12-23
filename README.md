# Supplementary File S2 — GraphRAG-DS Reference Implementation & Unit Tests

## Contents

| File | Description |
|------|-------------|
| `graphrag_ds.py` | Core protocol engine (state, delta, validation, human decisions, atomic commit, drift) |
| `test_graphrag_ds.py` | Unit tests covering approval, rejection, stale-version protection, edit path, drift edge cases, evidence gate |
| `README.md` | This file |

## Requirements

- Python 3.9+
- Standard library only (no third-party packages required for the reference scaffold)

## Quick start

```bash
# Run unit tests
python test_graphrag_ds.py
# or
python -m pytest test_graphrag_ds.py -v
```

## Design notes

- **Backend independence**: Graph content lives in memory; version metadata and audit log use SQLite (file or `:memory:`).
- **No hard-coded LLM / embedding model**: Callers inject candidate facts and optional embeddings.
- **Optimistic concurrency**: A proposal stores `base_version` + `base_hash`; commit aborts if the live graph has moved on.
- **Evidence gate**: Facts lacking a non-empty provenance checksum are never admitted to a delta.
- **Drift**: Structural metric is a normalised symmetric-difference *proxy* (not exact GED). Semantic drift returns `None` when no valid aligned pairs exist.

## Not included (by design)

- Authentication / authorisation
- Encryption at rest or in transit
- Multi-tenant isolation
- Production connection pooling or HA
- LLM extraction prompts or embedding providers

These must be supplied by the deploying research workflow and reported in the manuscript’s “Software and computational requirements” table.
