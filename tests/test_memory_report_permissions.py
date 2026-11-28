import json

import pytest

from buidlproof.memory import AuditMemory, compute_delta
from buidlproof.models import Claim, ClaimCategory, ClaimResult, ClaimStatus, ProofReport
from buidlproof.permissions import ensure_write_allowed
from buidlproof.report import render_markdown


def _report(statuses, target="demo"):
    results = []
    for cid, status in statuses.items():
        claim = Claim(id=cid, category=ClaimCategory.TESTS, text=f"claim {cid}", source_line=1, expected="")
        results.append(ClaimResult(claim=claim, status=status, evidence="ev"))
    return ProofReport(target=target, target_name=target, results=results)


def test_delta_fixed_regressed_added_removed():
    before = _report({"a": ClaimStatus.FAIL, "b": ClaimStatus.PASS, "c": ClaimStatus.PASS, "d": ClaimStatus.FAIL})
    after = _report({"a": ClaimStatus.PASS, "b": ClaimStatus.FAIL, "c": ClaimStatus.PASS, "e": ClaimStatus.NOT_FOUND})
    delta = compute_delta(before, after)
    assert [c.claim_id for c in delta.fixed] == ["a"]
    assert [c.claim_id for c in delta.regressed] == ["b"]
    assert [c.claim_id for c in delta.added] == ["e"]
    assert [c.claim_id for c in delta.removed] == ["d"]
    assert delta.changed


def test_delta_still_failing():
    before = _report({"a": ClaimStatus.FAIL})
    after = _report({"a": ClaimStatus.FAIL})
    delta = compute_delta(before, after)
    assert [c.claim_id for c in delta.still_failing] == ["a"]
    assert not delta.changed


def test_memory_roundtrip_and_bundle(tmp_path):
    memory = AuditMemory(tmp_path / "mem")
    report = _report({"a": ClaimStatus.PASS})
    assert memory.load_previous("demo") is None
    memory.save(report)
    loaded = memory.load_previous("demo")
    assert loaded is not None and loaded.passed == 1
    bundles = list((tmp_path / "mem").glob("*.memory-bundle.json"))
    assert len(bundles) == 1
    bundle = json.loads(bundles[0].read_text())
    assert bundle["version"] == "memory_bundle.v1"
    assert bundle["items"][0]["claim_id"] == "a"
    assert bundle["metadata"]["target"] == "demo"


def test_render_markdown_shape():
    report = _report({"a": ClaimStatus.PASS, "b": ClaimStatus.FAIL})
    md = render_markdown(report)
    assert "# Proof Report — demo" in md
    assert "| 1 | 1 | 0 | 50% |" in md
    assert "✅ PASS" in md and "❌ FAIL" in md
    assert "### Tests" in md


def test_render_includes_delta_section():
    before = _report({"a": ClaimStatus.FAIL})
    after = _report({"a": ClaimStatus.PASS})
    after.delta = compute_delta(before, after)
    md = render_markdown(after)
    assert "## Delta since previous audit" in md
    assert "Fixed (1)" in md


def test_write_inside_workspace_allowed(tmp_path):
    out = ensure_write_allowed(tmp_path / "r.md", tmp_path)
    assert out == (tmp_path / "r.md").resolve()


def test_write_outside_workspace_needs_approval(tmp_path):
    outside = tmp_path.parent / "elsewhere.md"
    with pytest.raises(PermissionError):
        ensure_write_allowed(outside, tmp_path, approve=lambda prompt: False)
    assert ensure_write_allowed(outside, tmp_path, approve=lambda prompt: True) == outside.resolve()
