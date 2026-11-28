"""OpenMinion tool wrappers around the deterministic checkers.

Each checker is exposed twice: as a plain function (used by the deterministic
runner and the tests) and as an OpenMinion ``@tool`` (used by the LLM agent).
All tools are READ_ONLY and idempotent; BuidlProof never writes into the
audited repository.
"""

from __future__ import annotations

import json
from pathlib import Path

from openminion import tool

from . import checkers
from .extract import extract_claims
from .models import Claim, ClaimCategory


def _result_json(result) -> str:
    return json.dumps(
        {"status": result.status.value, "evidence": result.evidence, "claim": result.claim.text},
        ensure_ascii=False,
    )


def _claim(category: ClaimCategory, text: str, expected: str) -> Claim:
    return Claim(id=f"tool-{category.value}", category=category, text=text, source_line=0, expected=expected)


@tool(min_scope="READ_ONLY", idempotent=True)
def extract_readme_claims(readme_path: str) -> str:
    """Extract checkable claims (tests, features, links, licence, setup) from a README file. Returns JSON."""
    text = Path(readme_path).read_text(encoding="utf-8", errors="ignore")
    claims = extract_claims(text)
    return json.dumps(
        [{"id": c.id, "category": c.category.value, "text": c.text, "expected": c.expected} for c in claims],
        ensure_ascii=False,
    )


@tool(min_scope="READ_ONLY", idempotent=True)
def check_test_claim(repo_path: str, claimed_count: str) -> str:
    """Verify a README test-count claim by counting real test cases in the repo. Returns JSON verdict."""
    claim = _claim(ClaimCategory.TESTS, f"{claimed_count} tests", claimed_count)
    return _result_json(checkers.check_tests(checkers.RepoView(repo_path), claim))


@tool(min_scope="READ_ONLY", idempotent=True)
def check_link_claim(url: str) -> str:
    """Verify a README link or demo URL with a live HTTP request. Returns JSON verdict."""
    claim = _claim(ClaimCategory.LINK, url, url)
    return _result_json(checkers.check_link(claim))


@tool(min_scope="READ_ONLY", idempotent=True)
def check_licence_claim(repo_path: str, claimed_licence: str) -> str:
    """Verify a README licence claim against the actual LICENSE file. Returns JSON verdict."""
    claim = _claim(ClaimCategory.LICENCE, f"{claimed_licence} licence", claimed_licence)
    return _result_json(checkers.check_licence(checkers.RepoView(repo_path), claim))


@tool(min_scope="READ_ONLY", idempotent=True)
def check_setup_claim(repo_path: str, setup_step: str) -> str:
    """Verify a README setup step or referenced file exists in the repo. Returns JSON verdict."""
    claim = _claim(ClaimCategory.SETUP, setup_step, setup_step)
    return _result_json(checkers.check_setup(checkers.RepoView(repo_path), claim))


@tool(min_scope="READ_ONLY", idempotent=True)
def check_feature_claim(repo_path: str, feature_text: str) -> str:
    """Verify a README feature claim by searching for its keywords outside the README. Returns JSON verdict."""
    claim = _claim(ClaimCategory.FEATURE, feature_text, feature_text)
    return _result_json(checkers.check_feature(checkers.RepoView(repo_path), claim))


ALL_TOOLS = [
    extract_readme_claims,
    check_test_claim,
    check_link_claim,
    check_licence_claim,
    check_setup_claim,
    check_feature_claim,
]

TOOLS_BY_CATEGORY: dict[ClaimCategory, list] = {
    ClaimCategory.TESTS: [check_test_claim],
    ClaimCategory.LINK: [check_link_claim],
    ClaimCategory.LICENCE: [check_licence_claim],
    ClaimCategory.SETUP: [check_setup_claim],
    ClaimCategory.FEATURE: [check_feature_claim],
}
