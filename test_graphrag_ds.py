"""
Unit tests for GraphRAG-DS reference implementation (Supplementary File S2).

Run:
    python -m pytest test_graphrag_ds.py -v
or
    python test_graphrag_ds.py
"""

from __future__ import annotations

import unittest
from graphrag_ds import (
    GraphRAGDS,
    CandidateFact,
    Provenance,
    Decision,
    Graph,
    Node,
    Edge,
    Delta,
    DeltaOp,
)


def _prov(src: str = "doc-1", span: str = "0:42", checksum: str = "abc123") -> Provenance:
    return Provenance(source_id=src, span=span, checksum=checksum)


class TestGraphRAGDS(unittest.TestCase):

    def setUp(self):
        self.engine = GraphRAGDS(":memory:")
        self.engine.register_source("doc-1", "https://example.org/doc-1", "2026-01-01T00:00:00Z", "abc123")

    def tearDown(self):
        self.engine.close()

    # ----- basic hashing / versioning -----
    def test_empty_graph_hash_stable(self):
        h1 = self.engine.graph.content_hash()
        h2 = self.engine.graph.content_hash()
        self.assertEqual(h1, h2)
        self.assertEqual(self.engine.version, 0)

    # ----- validation blocks incomplete proposals -----
    def test_validation_rejects_missing_provenance(self):
        delta = Delta(
            base_version=0,
            base_hash=self.engine.hash,
            session_id="s1",
            ops=[
                DeltaOp(
                    op_id="op1",
                    kind="add_node",
                    payload={"id": "n1", "entity_type": "Person", "label": "Alice"},
                    provenance=[],  # missing
                    reason="test",
                    session_id="s1",
                )
            ],
        )
        delta.proposal_hash = delta.compute_proposal_hash()
        errors = self.engine.validate_delta(delta)
        self.assertTrue(any("provenance" in e for e in errors))

    def test_validation_rejects_dangling_edge(self):
        delta = Delta(
            base_version=0,
            base_hash=self.engine.hash,
            session_id="s1",
            ops=[
                DeltaOp(
                    op_id="op1",
                    kind="add_edge",
                    payload={"id": "e1", "source": "missing", "relation": "KNOWS", "target": "also-missing"},
                    provenance=[_prov()],
                    reason="test",
                    session_id="s1",
                )
            ],
        )
        delta.proposal_hash = delta.compute_proposal_hash()
        errors = self.engine.validate_delta(delta)
        self.assertTrue(any("unknown" in e for e in errors))

    # ----- approve path -----
    def test_approve_commits_and_increments_version(self):
        candidates = [
            CandidateFact(
                subject="Alice",
                relation="WORKS_AT",
                object="Acme Corp",
                provenance=_prov(),
                confidence=0.92,
                subject_type="Person",
                object_type="Organisation",
            )
        ]
        delta = self.engine.build_delta_from_candidates(candidates, session_id="s1")
        self.assertTrue(len(delta.ops) >= 2)  # at least two nodes + one edge
        errors = self.engine.validate_delta(delta)
        self.assertEqual(errors, [])

        audit = self.engine.apply_decision(
            delta, Decision.APPROVE, rationale="looks correct", reviewer_id="rev-1"
        )
        self.assertEqual(audit.decision, "approve")
        self.assertEqual(self.engine.version, 1)
        self.assertIsNotNone(audit.resulting_hash)
        self.assertEqual(len(self.engine.graph.nodes), 2)
        self.assertEqual(len(self.engine.graph.edges), 1)

    # ----- reject path -----
    def test_reject_leaves_graph_unchanged(self):
        candidates = [
            CandidateFact(
                subject="Bob",
                relation="LIVES_IN",
                object="Paris",
                provenance=_prov(),
                confidence=0.7,
            )
        ]
        delta = self.engine.build_delta_from_candidates(candidates, session_id="s2")
        audit = self.engine.apply_decision(
            delta, Decision.REJECT, rationale="insufficient evidence", reviewer_id="rev-1"
        )
        self.assertEqual(audit.decision, "reject")
        self.assertEqual(self.engine.version, 0)
        self.assertEqual(len(self.engine.graph.nodes), 0)
        self.assertIsNone(audit.resulting_version)

    # ----- stale-version protection -----
    def test_stale_proposal_is_rejected(self):
        # First commit
        c1 = [CandidateFact("Alice", "KNOWS", "Bob", _prov(), 0.9)]
        d1 = self.engine.build_delta_from_candidates(c1, "s1")
        self.engine.apply_decision(d1, Decision.APPROVE, "ok", "rev-1")
        self.assertEqual(self.engine.version, 1)

        # Build a second proposal against the *old* base (simulate concurrent review)
        # We craft it manually with stale base_version/hash
        stale = Delta(
            base_version=0,          # outdated
            base_hash=d1.base_hash,  # outdated
            session_id="s2",
            ops=d1.ops,              # reuse ops just for the test
        )
        stale.proposal_hash = stale.compute_proposal_hash()

        audit = self.engine.apply_decision(
            stale, Decision.APPROVE, "should be stale", "rev-2"
        )
        self.assertEqual(audit.decision, "stale")
        self.assertEqual(self.engine.version, 1)  # unchanged

    # ----- edit path -----
    def test_edit_then_approve(self):
        candidates = [
            CandidateFact("Carol", "MEMBER_OF", "TeamX", _prov(), 0.8)
        ]
        original = self.engine.build_delta_from_candidates(candidates, "s3")
        # Simulate reviewer editing: change a label
        edited_ops = []
        for op in original.ops:
            if op.kind == "add_node" and op.payload.get("label") == "Carol":
                new_payload = dict(op.payload)
                new_payload["label"] = "Carol Smith"
                edited_ops.append(
                    DeltaOp(
                        op_id=op.op_id,
                        kind=op.kind,
                        payload=new_payload,
                        provenance=op.provenance,
                        reason="reviewer corrected label",
                        session_id=op.session_id,
                    )
                )
            else:
                edited_ops.append(op)
        edited = Delta(
            base_version=original.base_version,
            base_hash=original.base_hash,
            ops=edited_ops,
            session_id=original.session_id,
        )
        edited.proposal_hash = edited.compute_proposal_hash()

        audit = self.engine.apply_decision(
            original,
            Decision.EDIT,
            rationale="corrected name",
            reviewer_id="rev-1",
            edited_delta=edited,
        )
        self.assertEqual(audit.decision, "approve")
        self.assertEqual(self.engine.version, 1)
        labels = {n.label for n in self.engine.graph.nodes.values()}
        self.assertIn("Carol Smith", labels)

    # ----- drift metrics -----
    def test_structural_drift_identical_is_zero(self):
        ref = self.engine.graph.copy()
        self.assertAlmostEqual(self.engine.structural_drift(ref), 0.0)

    def test_structural_drift_after_commit(self):
        ref = self.engine.graph.copy()  # empty reference
        c = [CandidateFact("X", "REL", "Y", _prov(), 0.95)]
        d = self.engine.build_delta_from_candidates(c, "s4")
        self.engine.apply_decision(d, Decision.APPROVE, "ok", "rev-1")
        drift = self.engine.structural_drift(ref)
        self.assertGreater(drift, 0.0)
        self.assertLessEqual(drift, 1.0)

    def test_semantic_drift_missing_pairs_returns_none(self):
        ref = Graph()
        result = self.engine.semantic_drift(ref, aligned_pairs=[])
        self.assertIsNone(result)

    def test_semantic_drift_with_embeddings(self):
        # Seed a node with embedding
        self.engine.graph.nodes["n1"] = Node(
            id="n1", entity_type="Person", label="Alice",
            embedding=[1.0, 0.0, 0.0],
        )
        ref = Graph()
        ref.nodes["r1"] = Node(
            id="r1", entity_type="Person", label="Alice",
            embedding=[0.0, 1.0, 0.0],  # orthogonal → cosine 0 → distance 1
        )
        sd = self.engine.semantic_drift(ref, [("n1", "r1")])
        self.assertIsNotNone(sd)
        self.assertAlmostEqual(sd, 1.0, places=5)

    def test_cumulative_drift_keys(self):
        ref = self.engine.graph.copy()
        out = self.engine.cumulative_drift(ref, [])
        self.assertIn("structural", out)
        self.assertIn("semantic", out)
        self.assertIn("cumulative", out)
        self.assertIsNone(out["semantic"])  # no pairs
        self.assertIsNone(out["cumulative"])

    # ----- evidence gate -----
    def test_candidates_without_evidence_are_skipped(self):
        bad = CandidateFact(
            subject="Ghost",
            relation="APPEARS_IN",
            object="Nowhere",
            provenance=Provenance(source_id="", span="", checksum=""),  # empty
            confidence=0.99,
        )
        delta = self.engine.build_delta_from_candidates([bad], "s5")
        self.assertEqual(len(delta.ops), 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
