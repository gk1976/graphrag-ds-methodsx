"""
GraphRAG-DS Reference Implementation (Supplementary File S2)
============================================================
Research scaffold for the protocol described in:
  "GraphRAG-DS: An Evidence-Aware, Human-Governed Protocol for
   Versioned Knowledge Graph Memory in Long-Horizon Agents"

This module implements:
  - Typed knowledge-graph state with content hashing
  - Evidence-linked candidate facts
  - Entity alignment (lexical + optional embedding cosine)
  - Typed delta construction and validation
  - Human review decisions (approve / edit / reject)
  - Optimistic concurrency (stale-version protection)
  - Atomic commit with audit log
  - Structural (symmetric-difference) and semantic drift utilities

NOT production-ready: no authentication, encryption, multi-tenancy,
or high-availability features.  Credentials must be supplied via
environment variables / secrets manager — never hard-coded.

Python >= 3.9
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------

class Decision(str, Enum):
    APPROVE = "approve"
    EDIT = "edit"
    REJECT = "reject"


@dataclass(frozen=True)
class Provenance:
    source_id: str
    span: str          # character offsets or paragraph id
    checksum: str      # content checksum of the source document


@dataclass
class Node:
    id: str
    entity_type: str
    label: str
    provenance: List[Provenance] = field(default_factory=list)
    embedding: Optional[List[float]] = None  # optional, for semantic drift


@dataclass
class Edge:
    id: str
    source: str          # node id
    relation: str
    target: str          # node id
    provenance: List[Provenance] = field(default_factory=list)


@dataclass
class Graph:
    nodes: Dict[str, Node] = field(default_factory=dict)
    edges: Dict[str, Edge] = field(default_factory=dict)

    def content_hash(self) -> str:
        """Deterministic content hash of the graph."""
        payload = {
            "nodes": sorted(
                [{"id": n.id, "type": n.entity_type, "label": n.label}
                 for n in self.nodes.values()],
                key=lambda x: x["id"],
            ),
            "edges": sorted(
                [{"id": e.id, "src": e.source, "rel": e.relation, "tgt": e.target}
                 for e in self.edges.values()],
                key=lambda x: x["id"],
            ),
        }
        raw = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def copy(self) -> "Graph":
        g = Graph()
        g.nodes = {k: Node(**asdict(v)) for k, v in self.nodes.items()}
        g.edges = {k: Edge(**asdict(v)) for k, v in self.edges.items()}
        return g


@dataclass
class CandidateFact:
    subject: str
    relation: str
    object: str
    provenance: Provenance
    confidence: float
    subject_type: str = "Entity"
    object_type: str = "Entity"
    subject_embedding: Optional[List[float]] = None
    object_embedding: Optional[List[float]] = None


@dataclass
class DeltaOp:
    op_id: str
    kind: str            # "add_node" | "add_edge" | "remove_node" | "remove_edge"
    payload: Dict[str, Any]
    provenance: List[Provenance]
    reason: str
    session_id: str


@dataclass
class Delta:
    base_version: int
    base_hash: str
    ops: List[DeltaOp]
    session_id: str
    proposal_hash: str = ""

    def compute_proposal_hash(self) -> str:
        raw = json.dumps(
            {
                "base_version": self.base_version,
                "base_hash": self.base_hash,
                "ops": [asdict(o) for o in self.ops],
                "session_id": self.session_id,
            },
            sort_keys=True,
            default=str,
        )
        return hashlib.sha256(raw.encode()).hexdigest()


@dataclass
class AuditRecord:
    record_id: str
    timestamp: str
    session_id: str
    base_version: int
    base_hash: str
    resulting_version: Optional[int]
    resulting_hash: Optional[str]
    proposal_hash: str
    decision: str
    rationale: str
    reviewer_id: str
    software_version: str
    source_evidence_ids: List[str]


# ---------------------------------------------------------------------------
# Alignment utilities
# ---------------------------------------------------------------------------

def normalised_string_similarity(a: str, b: str) -> float:
    """Simple character-level Jaccard on lower-cased token sets."""
    ta = set(a.lower().split())
    tb = set(b.lower().split())
    if not ta and not tb:
        return 1.0
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


def cosine_similarity(u: List[float], v: List[float]) -> float:
    if len(u) != len(v) or not u:
        return 0.0
    dot = sum(x * y for x, y in zip(u, v))
    nu = sum(x * x for x in u) ** 0.5
    nv = sum(y * y for y in v) ** 0.5
    if nu == 0 or nv == 0:
        return 0.0
    return dot / (nu * nv)


def alignment_score(
    label_a: str,
    label_b: str,
    emb_a: Optional[List[float]],
    emb_b: Optional[List[float]],
    lam: float = 0.5,
) -> float:
    n = normalised_string_similarity(label_a, label_b)
    if emb_a is not None and emb_b is not None:
        c = cosine_similarity(emb_a, emb_b)
        return lam * n + (1 - lam) * c
    return n


# ---------------------------------------------------------------------------
# Core protocol engine
# ---------------------------------------------------------------------------

class GraphRAGDS:
    """In-memory + SQLite-backed reference engine for the GraphRAG-DS protocol."""

    SOFTWARE_VERSION = "0.1.0-reference"

    def __init__(self, db_path: str | Path = ":memory:"):
        self.db_path = str(db_path)
        self.conn = sqlite3.connect(self.db_path)
        self.conn.row_factory = sqlite3.Row
        self._init_schema()
        self.graph = Graph()
        self.version = 0
        self.hash = self.graph.content_hash()
        self._persist_version(0, self.hash, None)

    # ----- schema -----
    def _init_schema(self) -> None:
        cur = self.conn.cursor()
        cur.executescript(
            """
            CREATE TABLE IF NOT EXISTS versions (
                version     INTEGER PRIMARY KEY,
                content_hash TEXT NOT NULL,
                parent_hash  TEXT,
                timestamp    TEXT NOT NULL,
                audit_id     TEXT
            );
            CREATE TABLE IF NOT EXISTS audit_log (
                record_id            TEXT PRIMARY KEY,
                timestamp            TEXT NOT NULL,
                session_id           TEXT,
                base_version         INTEGER,
                base_hash            TEXT,
                resulting_version    INTEGER,
                resulting_hash       TEXT,
                proposal_hash        TEXT,
                decision             TEXT,
                rationale            TEXT,
                reviewer_id          TEXT,
                software_version     TEXT,
                source_evidence_ids  TEXT
            );
            CREATE TABLE IF NOT EXISTS sources (
                source_id   TEXT PRIMARY KEY,
                uri         TEXT,
                retrieved_at TEXT,
                checksum    TEXT NOT NULL
            );
            """
        )
        self.conn.commit()

    def _persist_version(self, version: int, content_hash: str, audit_id: Optional[str]) -> None:
        parent = None
        if version > 0:
            row = self.conn.execute(
                "SELECT content_hash FROM versions WHERE version = ?", (version - 1,)
            ).fetchone()
            parent = row["content_hash"] if row else None
        self.conn.execute(
            "INSERT OR REPLACE INTO versions (version, content_hash, parent_hash, timestamp, audit_id) "
            "VALUES (?, ?, ?, ?, ?)",
            (version, content_hash, parent, _now(), audit_id),
        )
        self.conn.commit()

    # ----- source registry -----
    def register_source(self, source_id: str, uri: str, retrieved_at: str, checksum: str) -> None:
        if not source_id or not checksum:
            raise ValueError("source_id and checksum are mandatory")
        self.conn.execute(
            "INSERT OR REPLACE INTO sources (source_id, uri, retrieved_at, checksum) VALUES (?,?,?,?)",
            (source_id, uri, retrieved_at, checksum),
        )
        self.conn.commit()

    # ----- entity resolution helper -----
    def resolve_entity(
        self,
        label: str,
        entity_type: str,
        embedding: Optional[List[float]] = None,
        tau_match: float = 0.85,
        tau_low: float = 0.55,
        lam: float = 0.5,
    ) -> Tuple[Optional[str], float, str]:
        """
        Returns (matched_node_id | None, score, action)
        action ∈ {"link", "review", "new"}
        """
        best_id, best_score = None, -1.0
        for nid, node in self.graph.nodes.items():
            if node.entity_type != entity_type:
                continue
            sc = alignment_score(label, node.label, embedding, node.embedding, lam)
            if sc > best_score:
                best_score, best_id = sc, nid
        if best_score >= tau_match:
            return best_id, best_score, "link"
        if best_score >= tau_low:
            return best_id, best_score, "review"
        return None, best_score if best_score >= 0 else 0.0, "new"

    # ----- delta construction -----
    def build_delta_from_candidates(
        self,
        candidates: List[CandidateFact],
        session_id: str,
        tau_match: float = 0.85,
        tau_low: float = 0.55,
    ) -> Delta:
        ops: List[DeltaOp] = []
        seen_nodes: Dict[str, str] = {}  # label+type -> node_id (within this batch)

        for fact in candidates:
            if not fact.provenance or not fact.provenance.checksum:
                continue  # quarantine: no evidence

            # subject
            subj_key = f"{fact.subject}|{fact.subject_type}"
            if subj_key not in seen_nodes:
                nid, score, action = self.resolve_entity(
                    fact.subject, fact.subject_type, fact.subject_embedding, tau_match, tau_low
                )
                if action == "link" and nid:
                    seen_nodes[subj_key] = nid
                else:
                    new_id = str(uuid.uuid4())
                    seen_nodes[subj_key] = new_id
                    ops.append(
                        DeltaOp(
                            op_id=str(uuid.uuid4()),
                            kind="add_node",
                            payload={
                                "id": new_id,
                                "entity_type": fact.subject_type,
                                "label": fact.subject,
                                "embedding": fact.subject_embedding,
                                "alignment_score": score,
                                "alignment_action": action,
                            },
                            provenance=[fact.provenance],
                            reason="extracted subject",
                            session_id=session_id,
                        )
                    )
            subj_id = seen_nodes[subj_key]

            # object
            obj_key = f"{fact.object}|{fact.object_type}"
            if obj_key not in seen_nodes:
                nid, score, action = self.resolve_entity(
                    fact.object, fact.object_type, fact.object_embedding, tau_match, tau_low
                )
                if action == "link" and nid:
                    seen_nodes[obj_key] = nid
                else:
                    new_id = str(uuid.uuid4())
                    seen_nodes[obj_key] = new_id
                    ops.append(
                        DeltaOp(
                            op_id=str(uuid.uuid4()),
                            kind="add_node",
                            payload={
                                "id": new_id,
                                "entity_type": fact.object_type,
                                "label": fact.object,
                                "embedding": fact.object_embedding,
                                "alignment_score": score,
                                "alignment_action": action,
                            },
                            provenance=[fact.provenance],
                            reason="extracted object",
                            session_id=session_id,
                        )
                    )
            obj_id = seen_nodes[obj_key]

            # edge
            edge_id = str(uuid.uuid4())
            ops.append(
                DeltaOp(
                    op_id=str(uuid.uuid4()),
                    kind="add_edge",
                    payload={
                        "id": edge_id,
                        "source": subj_id,
                        "relation": fact.relation,
                        "target": obj_id,
                        "confidence": fact.confidence,
                    },
                    provenance=[fact.provenance],
                    reason="extracted relation",
                    session_id=session_id,
                )
            )

        delta = Delta(
            base_version=self.version,
            base_hash=self.hash,
            ops=ops,
            session_id=session_id,
        )
        delta.proposal_hash = delta.compute_proposal_hash()
        return delta

    # ----- validation -----
    def validate_delta(self, delta: Delta) -> List[str]:
        """Return list of error strings; empty list means valid."""
        errors: List[str] = []
        proposed_nodes = set(self.graph.nodes.keys())
        proposed_edges = set(self.graph.edges.keys())
        op_ids: Set[str] = set()

        for op in delta.ops:
            if op.op_id in op_ids:
                errors.append(f"duplicate op_id {op.op_id}")
            op_ids.add(op.op_id)

            if not op.provenance:
                errors.append(f"op {op.op_id}: missing provenance")
            if not op.reason:
                errors.append(f"op {op.op_id}: missing reason")

            if op.kind == "add_node":
                nid = op.payload.get("id")
                if not nid:
                    errors.append(f"op {op.op_id}: add_node missing id")
                elif nid in proposed_nodes:
                    errors.append(f"op {op.op_id}: node id {nid} already exists or duplicated in delta")
                else:
                    proposed_nodes.add(nid)
                if not op.payload.get("entity_type") or not op.payload.get("label"):
                    errors.append(f"op {op.op_id}: add_node missing type or label")

            elif op.kind == "add_edge":
                eid = op.payload.get("id")
                src = op.payload.get("source")
                tgt = op.payload.get("target")
                rel = op.payload.get("relation")
                if not all([eid, src, tgt, rel]):
                    errors.append(f"op {op.op_id}: add_edge missing required fields")
                else:
                    if eid in proposed_edges:
                        errors.append(f"op {op.op_id}: edge id {eid} already exists")
                    # endpoints must exist after proposed node additions
                    if src not in proposed_nodes:
                        errors.append(f"op {op.op_id}: source node {src} unknown")
                    if tgt not in proposed_nodes:
                        errors.append(f"op {op.op_id}: target node {tgt} unknown")
                    proposed_edges.add(eid)

            elif op.kind == "remove_node":
                nid = op.payload.get("id")
                if nid not in self.graph.nodes:
                    errors.append(f"op {op.op_id}: cannot remove unknown node {nid}")
                if not op.reason:
                    errors.append(f"op {op.op_id}: deletion requires documented reason")

            elif op.kind == "remove_edge":
                eid = op.payload.get("id")
                if eid not in self.graph.edges:
                    errors.append(f"op {op.op_id}: cannot remove unknown edge {eid}")
                if not op.reason:
                    errors.append(f"op {op.op_id}: deletion requires documented reason")
            else:
                errors.append(f"op {op.op_id}: unknown kind {op.kind}")

        return errors

    # ----- review + commit -----
    def apply_decision(
        self,
        delta: Delta,
        decision: Decision,
        rationale: str,
        reviewer_id: str,
        edited_delta: Optional[Delta] = None,
    ) -> AuditRecord:
        """
        Execute human decision.
        - REJECT: audit only, graph unchanged.
        - EDIT: require edited_delta; re-validate; then treat as approve.
        - APPROVE: stale check → atomic apply.
        """
        if decision == Decision.EDIT:
            if edited_delta is None:
                raise ValueError("EDIT requires an edited_delta")
            errors = self.validate_delta(edited_delta)
            if errors:
                raise ValueError(f"edited delta failed validation: {errors}")
            delta = edited_delta
            decision = Decision.APPROVE  # fall through after successful re-validation

        record_id = str(uuid.uuid4())
        source_ids = sorted(
            {p.source_id for op in delta.ops for p in op.provenance}
        )

        if decision == Decision.REJECT:
            audit = AuditRecord(
                record_id=record_id,
                timestamp=_now(),
                session_id=delta.session_id,
                base_version=delta.base_version,
                base_hash=delta.base_hash,
                resulting_version=None,
                resulting_hash=None,
                proposal_hash=delta.proposal_hash,
                decision=Decision.REJECT.value,
                rationale=rationale,
                reviewer_id=reviewer_id,
                software_version=self.SOFTWARE_VERSION,
                source_evidence_ids=source_ids,
            )
            self._write_audit(audit)
            return audit

        # APPROVE path
        # 1. Stale-version / optimistic concurrency check
        if delta.base_version != self.version or delta.base_hash != self.hash:
            audit = AuditRecord(
                record_id=record_id,
                timestamp=_now(),
                session_id=delta.session_id,
                base_version=delta.base_version,
                base_hash=delta.base_hash,
                resulting_version=None,
                resulting_hash=None,
                proposal_hash=delta.proposal_hash,
                decision="stale",
                rationale=f"stale proposal: current v{self.version}/{self.hash[:12]}…; {rationale}",
                reviewer_id=reviewer_id,
                software_version=self.SOFTWARE_VERSION,
                source_evidence_ids=source_ids,
            )
            self._write_audit(audit)
            return audit

        # 2. Re-validate
        errors = self.validate_delta(delta)
        if errors:
            raise ValueError(f"delta failed validation at commit: {errors}")

        # 3. Apply inside a logical transaction
        new_graph = self.graph.copy()
        for op in delta.ops:
            if op.kind == "add_node":
                n = Node(
                    id=op.payload["id"],
                    entity_type=op.payload["entity_type"],
                    label=op.payload["label"],
                    provenance=list(op.provenance),
                    embedding=op.payload.get("embedding"),
                )
                new_graph.nodes[n.id] = n
            elif op.kind == "add_edge":
                e = Edge(
                    id=op.payload["id"],
                    source=op.payload["source"],
                    relation=op.payload["relation"],
                    target=op.payload["target"],
                    provenance=list(op.provenance),
                )
                new_graph.edges[e.id] = e
            elif op.kind == "remove_node":
                nid = op.payload["id"]
                new_graph.nodes.pop(nid, None)
                # cascade: remove incident edges
                to_del = [eid for eid, e in new_graph.edges.items()
                          if e.source == nid or e.target == nid]
                for eid in to_del:
                    new_graph.edges.pop(eid, None)
            elif op.kind == "remove_edge":
                new_graph.edges.pop(op.payload["id"], None)

        # 4. Invariant check
        for e in new_graph.edges.values():
            if e.source not in new_graph.nodes or e.target not in new_graph.nodes:
                raise RuntimeError(f"invariant violation: dangling edge {e.id}")

        new_hash = new_graph.content_hash()
        new_version = self.version + 1

        audit = AuditRecord(
            record_id=record_id,
            timestamp=_now(),
            session_id=delta.session_id,
            base_version=delta.base_version,
            base_hash=delta.base_hash,
            resulting_version=new_version,
            resulting_hash=new_hash,
            proposal_hash=delta.proposal_hash,
            decision=Decision.APPROVE.value,
            rationale=rationale,
            reviewer_id=reviewer_id,
            software_version=self.SOFTWARE_VERSION,
            source_evidence_ids=source_ids,
        )
        self._write_audit(audit)

        # 5. Commit state
        self.graph = new_graph
        self.version = new_version
        self.hash = new_hash
        self._persist_version(new_version, new_hash, record_id)
        return audit

    def _write_audit(self, audit: AuditRecord) -> None:
        self.conn.execute(
            """
            INSERT INTO audit_log (
                record_id, timestamp, session_id, base_version, base_hash,
                resulting_version, resulting_hash, proposal_hash, decision,
                rationale, reviewer_id, software_version, source_evidence_ids
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                audit.record_id, audit.timestamp, audit.session_id,
                audit.base_version, audit.base_hash,
                audit.resulting_version, audit.resulting_hash,
                audit.proposal_hash, audit.decision, audit.rationale,
                audit.reviewer_id, audit.software_version,
                json.dumps(audit.source_evidence_ids),
            ),
        )
        self.conn.commit()

    # ----- drift -----
    def structural_drift(self, reference: Graph) -> float:
        """Normalised symmetric-difference proxy (not exact GED)."""
        v1, v2 = set(self.graph.nodes.keys()), set(reference.nodes.keys())
        e1 = {(e.source, e.relation, e.target) for e in self.graph.edges.values()}
        e2 = {(e.source, e.relation, e.target) for e in reference.edges.values()}
        num = len(v1 ^ v2) + len(e1 ^ e2)
        den = len(v1 | v2) + len(e1 | e2)
        return num / den if den else 0.0

    def semantic_drift(
        self,
        reference: Graph,
        aligned_pairs: List[Tuple[str, str]],
    ) -> Optional[float]:
        """
        Mean (1 - cosine) over explicitly aligned node pairs.
        Returns None when no valid pairs exist (do not silently assign 0).
        """
        if not aligned_pairs:
            return None
        dists = []
        for a, b in aligned_pairs:
            na, nb = self.graph.nodes.get(a), reference.nodes.get(b)
            if na is None or nb is None:
                continue
            if na.embedding is None or nb.embedding is None:
                continue
            dists.append(1.0 - cosine_similarity(na.embedding, nb.embedding))
        if not dists:
            return None
        return sum(dists) / len(dists)

    def cumulative_drift(
        self,
        reference: Graph,
        aligned_pairs: List[Tuple[str, str]],
        w_s: float = 0.5,
        w_e: float = 0.5,
    ) -> Dict[str, Optional[float]]:
        s = self.structural_drift(reference)
        e = self.semantic_drift(reference, aligned_pairs)
        if e is None:
            cum = None
        else:
            cum = w_s * s + w_e * (e / 2.0)
        return {"structural": s, "semantic": e, "cumulative": cum}

    # ----- convenience -----
    def close(self) -> None:
        self.conn.close()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()
