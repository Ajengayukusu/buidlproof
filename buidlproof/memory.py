"""Session memory: keep the last audit per repo and diff the next one.

Snapshots live as JSON in a memory directory. Each snapshot is also exported
as a real OpenMinion ``MemoryBundle`` (memory_bundle.v1) so the audit history
can move through OpenMinion's own memory portability format.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from openminion import MemoryBundle

from .models import AuditDelta, ClaimChange, ClaimStatus, ProofReport

_RANK = {ClaimStatus.PASS: 2, ClaimStatus.NOT_FOUND: 1, ClaimStatus.FAIL: 0}


def repo_key(target: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", target.lower()).strip("-")[-48:] or "repo"
    digest = hashlib.sha256(target.encode()).hexdigest()[:8]
    return f"{slug}-{digest}"


class AuditMemory:
    """File-backed memory of past audits, one snapshot per target."""

    def __init__(self, memory_dir: str | Path):
        self.dir = Path(memory_dir)
        self.dir.mkdir(parents=True, exist_ok=True)

    def _path(self, target: str) -> Path:
        return self.dir / f"{repo_key(target)}.json"

    def _bundle_path(self, target: str) -> Path:
        return self.dir / f"{repo_key(target)}.memory-bundle.json"

    def load_previous(self, target: str) -> ProofReport | None:
        path = self._path(target)
        if not path.is_file():
            return None
        try:
            return ProofReport.model_validate_json(path.read_text(encoding="utf-8"))
        except Exception:
            return None

    def save(self, report: ProofReport) -> None:
        self._path(report.target).write_text(report.model_dump_json(indent=2), encoding="utf-8")
        bundle = MemoryBundle(
            items=[
                {
                    "claim_id": r.claim.id,
                    "category": r.claim.category.value,
                    "text": r.claim.text,
                    "status": r.status.value,
                    "evidence": r.evidence,
                }
                for r in report.results
            ],
            metadata={
                "target": report.target,
                "audited_at": report.audited_at.isoformat(),
                "auditor": report.auditor,
                "passed": report.passed,
                "failed": report.failed,
                "not_found": report.not_found,
            },
        )
        self._bundle_path(report.target).write_text(
            json.dumps({"version": bundle.version, "items": bundle.items, "metadata": bundle.metadata}, indent=2),
            encoding="utf-8",
        )


def compute_delta(previous: ProofReport, current: ProofReport) -> AuditDelta:
    """Diff two audits claim by claim, matched on claim id."""
    before = {r.claim.id: r for r in previous.results}
    after = {r.claim.id: r for r in current.results}
    delta = AuditDelta(previous_at=previous.audited_at)
    for cid, cur in after.items():
        prev = before.get(cid)
        if prev is None:
            delta.added.append(ClaimChange(claim_id=cid, text=cur.claim.text, after=cur.status))
            continue
        change = ClaimChange(claim_id=cid, text=cur.claim.text, before=prev.status, after=cur.status)
        if _RANK[cur.status] > _RANK[prev.status]:
            delta.fixed.append(change)
        elif _RANK[cur.status] < _RANK[prev.status]:
            delta.regressed.append(change)
        elif cur.status is not ClaimStatus.PASS:
            delta.still_failing.append(change)
    for cid, prev in before.items():
        if cid not in after:
            delta.removed.append(ClaimChange(claim_id=cid, text=prev.claim.text, before=prev.status))
    return delta
