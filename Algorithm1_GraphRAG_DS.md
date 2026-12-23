# Supplementary File S1 — Algorithm 1: GraphRAG-DS Protocol

**Manuscript:** GraphRAG-DS: An Evidence-Aware, Human-Governed Protocol for Versioned Knowledge Graph Memory in Long-Horizon Agents  
**Status:** Research scaffold for protocol reproducibility. Not production-grade.

---

## Algorithm 1 — GraphRAG-DS Session Cycle

**Input**  
- Source batch \(S_t\) (records with stable IDs, URIs, retrieval timestamps, content checksums)  
- Current protocol state \(\textit{State}_{t-1} = (G_{t-1}, H_{t-1}, R_{t-1}, q_{t-1}, \nu_{t-1}, h_{t-1})\)  
- Configuration: thresholds \(\tau_{\textit{match}}, \tau_{\textit{low}}\), alignment weight \(\lambda\), risk weights \((\alpha,\beta,\gamma,\delta)\), embedding model snapshot, reviewer identity  

**Output**  
- Updated state \(\textit{State}_t\) (or unchanged graph on reject / stale)  
- Audit record \(a_t\)  
- Drift metrics \(d_t\) (structural, semantic, cumulative)

---

### Phase A — Source registration and evidence-linked extraction

1. **Register sources**  
   For each \(s \in S_t\):  
   - Verify stable source identifier, URI/repository ID, retrieval timestamp, content checksum.  
   - Append to source registry \(q_t\).  
   - Reject any source lacking a stable identifier or checksum.

2. **Extract candidate facts**  
   Run the configured extractor on each registered source.  
   Produce candidates of the form  
   \(f_i = (s_i, r_i, o_i, p_i, c_i)\)  
   where \(p_i\) is a non-empty evidence pointer (source span + checksum) and \(c_i\) is extractor confidence.  
   Quarantine any fact with empty evidence; do not admit it to the proposal.

### Phase B — Entity resolution and candidate alignment

3. **Align candidates to existing nodes**  
   For each candidate entity \(e\):  
   - Compute \(\textit{score}(e,v) = \lambda \cdot n(e,v) + (1-\lambda)\cdot\cos(\textit{emb}(e),\textit{emb}(v))\) against existing nodes \(v \in V_{t-1}\).  
   - If \(\textit{score} \ge \tau_{\textit{match}}\) and types are compatible → link to existing node.  
   - If \(\tau_{\textit{low}} \le \textit{score} < \tau_{\textit{match}}\) → mark for human review.  
   - If \(\textit{score} < \tau_{\textit{low}}\) → treat as a new distinct node.  
   Record alignment scores and type-compatibility decisions.

### Phase C — Typed delta construction and validation

4. **Build typed delta** \(\Delta_t = (V_t^+, E_t^+, V_t^-, E_t^-)\)  
   - Each addition / removal carries: unique operation ID, provenance pointers, session ID, reason (especially for deletions).  
   - Bind \(\Delta_t\) to base version \(\nu_{t-1}\) and base content hash \(h_{t-1}\).

5. **Validate delta (pre-review gate)**  
   Check:  
   - Identifier uniqueness inside the proposal.  
   - Edge endpoints exist after the proposed additions/removals.  
   - Type compatibility of nodes and relations.  
   - Provenance completeness for every operation.  
   - Domain / schema constraints.  
   - Documented reason for every deletion.  
   On any failure: block the proposal, write a validation-error audit event, and abort the session cycle for this batch.

### Phase D — Human review

6. **Present proposal**  
   For each operation show: evidence spans, source checksum, extractor confidence, alignment score, detected contradictions, optional risk triage score  
   \(\textit{risk}_i = \alpha(1-c_i) + \beta(1-e_i) + \gamma a_i + \delta x_i\).

7. **Capture decision**  
   Reviewer selects **approve**, **edit**, or **reject** and supplies a free-text rationale.  
   - **Reject** → write audit event; leave \(G\) and \(\nu\) unchanged; end cycle.  
   - **Edit** → produce a revised delta \(\Delta_t'\); re-run Phase C validation; if valid, continue with \(\Delta_t'\).  
   - **Approve** → proceed to commit.

### Phase E — Version-bound atomic commit

8. **Stale-version check (optimistic concurrency)**  
   Re-read current \(\nu\) and \(h\).  
   If they differ from the bound base values → mark proposal **stale**; require rebase + fresh review; do not apply.

9. **Atomic apply**  
   Inside a single transaction:  
   - Apply validated operations to obtain \(G_t\).  
   - Re-check graph invariants (no dangling edges, type constraints, etc.).  
   - Compute new content hash \(h_t = \textit{Hash}(G_t)\).  
   - Increment version \(\nu_t = \nu_{t-1}+1\).  
   - Append immutable audit record \(a_t\) containing: proposal hash, base hash, resulting hash, reviewer ID (pseudonymised if required), decision, rationale, timestamp, software version, source evidence IDs.  
   - Commit transaction.  
   On invariant failure → roll back; write failure audit event.

### Phase F — Drift measurement and archival

10. **Compute drift relative to declared reference graph \(G_{\textit{ref}}\)**  
    - Structural (normalised symmetric-difference proxy; label clearly if exact GED is used instead):  
      \(\textit{StructuralDrift} = \dfrac{|V_t\,\triangle\,V_{\textit{ref}}| + |E_t\,\triangle\,E_{\textit{ref}}|}{|V_t \cup V_{\textit{ref}}| + |E_t \cup E_{\textit{ref}}|}\)  
    - Semantic (mean 1 − cosine over explicitly aligned pairs \(M_t\); report missing if \(M_t=\emptyset\)):  
      \(\textit{SemanticDrift} = \dfrac{1}{|M_t|}\sum_{(u,v)\in M_t}(1-\cos(\textit{emb}(u),\textit{emb}(v)))\)  
    - Cumulative summary:  
      \(\textit{CumulativeDrift} = w_s\cdot\textit{StructuralDrift} + w_e\cdot(\textit{SemanticDrift}/2)\)

11. **Archive**  
    Persist: code version / commit, configuration snapshot, source manifest (IDs, URIs, checksums), run logs, generated metric tables, and the audit record.

---

## Complexity notes (reference implementation)

- Entity alignment: \(O(|C|\cdot|V|)\) naïve pairwise; production deployments should index embeddings.  
- Symmetric-difference structural proxy: linear in the sizes of the two graphs after alignment.  
- Exact GED is NP-hard; the reference code deliberately uses the cheaper proxy and labels it as such.

## Safety / governance invariants enforced by the algorithm

1. No fact without evidence pointer enters the canonical graph.  
2. No commit occurs without an explicit human decision.  
3. A reviewed delta is never applied to a graph whose version/hash has changed since the proposal was bound.  
4. Every commit produces an immutable, queryable audit record.  
5. Drift metrics are always reported against a declared reference and fixed embedding snapshot.
