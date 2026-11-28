"""Typed models for BuidlProof.

The Proof Report is a Pydantic model end to end: claim extraction produces
``Claim`` objects, checkers produce ``ClaimResult`` objects, and the Markdown
renderer only ever reads a validated ``ProofReport``.
"""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum

from pydantic import BaseModel, Field


class ClaimCategory(str, Enum):
    TESTS = "tests"
    FEATURE = "feature"
    LINK = "link"
    LICENCE = "licence"
    SETUP = "setup"


class ClaimStatus(str, Enum):
    PASS = "PASS"
    FAIL = "FAIL"
    NOT_FOUND = "NOT FOUND"


class Claim(BaseModel):
    """One verifiable statement extracted from a README."""

    id: str
    category: ClaimCategory
    text: str = Field(description="The claim as written in the README, trimmed.")
    source_line: int = Field(description="1-based line number in the README.")
    expected: str = Field(default="", description="Machine-checkable expectation, e.g. '24' tests.")


class ClaimResult(BaseModel):
    """The verdict for one claim, with the evidence that decided it."""

    claim: Claim
    status: ClaimStatus
    evidence: str = Field(description="File/line or HTTP evidence behind the verdict.")
    detail: str = ""


class CategorySummary(BaseModel):
    category: ClaimCategory
    passed: int = 0
    failed: int = 0
    not_found: int = 0


class ProofReport(BaseModel):
    """A complete audit of one repository at one point in time."""

    target: str
    target_name: str
    audited_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    auditor: str = "BuidlProof (OpenMinion 0.1.22)"
    results: list[ClaimResult] = Field(default_factory=list)
    delta: "AuditDelta | None" = None

    @property
    def passed(self) -> int:
        return sum(1 for r in self.results if r.status is ClaimStatus.PASS)

    @property
    def failed(self) -> int:
        return sum(1 for r in self.results if r.status is ClaimStatus.FAIL)

    @property
    def not_found(self) -> int:
        return sum(1 for r in self.results if r.status is ClaimStatus.NOT_FOUND)

    @property
    def total(self) -> int:
        return len(self.results)

    @property
    def score(self) -> float:
        """Share of claims that passed, 0.0 to 1.0."""
        return self.passed / self.total if self.total else 0.0

    def category_summaries(self) -> list[CategorySummary]:
        out: dict[ClaimCategory, CategorySummary] = {}
        for r in self.results:
            s = out.setdefault(r.claim.category, CategorySummary(category=r.claim.category))
            if r.status is ClaimStatus.PASS:
                s.passed += 1
            elif r.status is ClaimStatus.FAIL:
                s.failed += 1
            else:
                s.not_found += 1
        return [out[c] for c in ClaimCategory if c in out]


class ClaimChange(BaseModel):
    claim_id: str
    text: str
    before: ClaimStatus | None = None
    after: ClaimStatus | None = None


class AuditDelta(BaseModel):
    """Difference between this audit and the previous audit of the same repo."""

    previous_at: datetime
    fixed: list[ClaimChange] = Field(default_factory=list)
    regressed: list[ClaimChange] = Field(default_factory=list)
    still_failing: list[ClaimChange] = Field(default_factory=list)
    added: list[ClaimChange] = Field(default_factory=list)
    removed: list[ClaimChange] = Field(default_factory=list)

    @property
    def changed(self) -> bool:
        return bool(self.fixed or self.regressed or self.added or self.removed)


ProofReport.model_rebuild()
