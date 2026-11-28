"""Deterministic checkers: one function per claim category.

Each checker returns a ClaimResult with file/line or HTTP evidence. These are
plain functions; ``tools.py`` wraps the same functions as OpenMinion tools so
the LLM agent and the deterministic runner share one source of truth.
"""

from __future__ import annotations

import os
import re
import ssl
import time
from pathlib import Path

import httpx

from .models import Claim, ClaimCategory, ClaimResult, ClaimStatus

SKIP_DIRS = {".git", ".venv", "venv", "node_modules", "__pycache__", ".buidlproof-memory", "dist", "build"}
TEXT_SUFFIXES = {
    ".py", ".js", ".ts", ".tsx", ".jsx", ".go", ".rs", ".md", ".txt", ".toml",
    ".json", ".yml", ".yaml", ".sh", ".rb", ".java", ".php", ".html", ".css",
}
MAX_FILE_BYTES = 512_000


class RepoView:
    """Read-only view over a local repository folder."""

    def __init__(self, root: str | Path):
        self.root = Path(root).resolve()

    def files(self) -> list[Path]:
        out: list[Path] = []
        for p in sorted(self.root.rglob("*")):
            if any(part in SKIP_DIRS for part in p.parts):
                continue
            if p.is_file():
                out.append(p)
        return out

    def rel(self, p: Path) -> str:
        return str(p.relative_to(self.root))

    def read(self, p: Path) -> str:
        try:
            if p.stat().st_size > MAX_FILE_BYTES:
                return ""
            return p.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            return ""

    def find_file(self, name: str) -> Path | None:
        for p in self.files():
            if p.name == name:
                return p
        direct = self.root / name
        return direct if direct.is_file() else None


# ---------------------------------------------------------------- tests

_PY_TEST_FILE = re.compile(r"(^test_.*|.*_test)\.py$")
_JS_TEST_FILE = re.compile(r".*\.(test|spec)\.[jt]sx?$")
_GO_TEST_FILE = re.compile(r".*_test\.go$")


def count_tests(repo: RepoView) -> tuple[int, int, list[str]]:
    """Return (test case count, test file count, sample evidence lines)."""
    cases = 0
    files = 0
    evidence: list[str] = []
    for p in repo.files():
        name = p.name
        is_test = (
            _PY_TEST_FILE.match(name)
            or _JS_TEST_FILE.match(name)
            or _GO_TEST_FILE.match(name)
            or ("tests" in p.parts and p.suffix == ".py")
        )
        if not is_test:
            continue
        text = repo.read(p)
        if p.suffix == ".py":
            n = len(re.findall(r"^\s*(?:async\s+)?def test_", text, re.MULTILINE))
        elif p.suffix == ".go":
            n = len(re.findall(r"^func Test\w*\(", text, re.MULTILINE))
        else:
            n = len(re.findall(r"\b(?:it|test)\s*\(", text))
        if n:
            files += 1
            cases += n
            if len(evidence) < 3:
                evidence.append(f"{repo.rel(p)}: {n} cases")
    return cases, files, evidence


def check_tests(repo: RepoView, claim: Claim) -> ClaimResult:
    cases, files, evidence = count_tests(repo)
    if files == 0:
        return ClaimResult(claim=claim, status=ClaimStatus.NOT_FOUND,
                           evidence="No test files found in the repository.")
    try:
        expected = int(claim.expected)
    except (TypeError, ValueError):
        expected = 0
    ev = "; ".join(evidence)
    noun = "file" if files == 1 else "files"
    if expected and cases < expected:
        return ClaimResult(claim=claim, status=ClaimStatus.FAIL,
                           evidence=f"Found {cases} test cases in {files} {noun}, claim says {expected}. {ev}")
    return ClaimResult(claim=claim, status=ClaimStatus.PASS,
                       evidence=f"Found {cases} test cases in {files} {noun}. {ev}")


# ---------------------------------------------------------------- links

_BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/126.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}


def _default_http_client() -> httpx.Client:
    """Build the link-check client explicitly.

    Three deliberate choices, each forced by a real failure:
    - ``trust_env`` off: httpx 0.29 crashes parsing bracketed IPv6 entries
      in NO_PROXY when it builds proxy mounts from the environment. A proxy
      from the standard env vars is still honoured, passed directly.
    - ``verify`` uses the OS trust store, not certifi: behind a TLS
      intercepting egress proxy, certifi rejects every certificate while
      the OS store (which browsers and git use) verifies fine.
    - Browser headers: some sites (e.g. DoraHacks) answer 405 to a bare
      library user agent and 200 to a browser one.
    """
    proxy = (
        os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy")
        or os.environ.get("HTTP_PROXY") or os.environ.get("http_proxy")
    )
    kwargs: dict = {
        "timeout": 15.0,
        "follow_redirects": True,
        "trust_env": False,
        "verify": ssl.create_default_context(),
        "headers": _BROWSER_HEADERS,
    }
    if proxy:
        kwargs["proxy"] = proxy
    return httpx.Client(**kwargs)


_TRANSIENT_STATUSES = {429, 503}


def check_link(claim: Claim, client: httpx.Client | None = None) -> ClaimResult:
    """Check one URL live. Transient 429/503 answers get exactly one retry
    after a short pause: a rate limit is not a dead link, but a link that is
    still throttled after the retry is reported as FAIL with both codes."""
    url = claim.expected or claim.text
    own_client = client is None
    client = client or _default_http_client()
    try:
        resp = client.get(url)
        suffix = ""
        if resp.status_code in _TRANSIENT_STATUSES:
            first_code = resp.status_code
            time.sleep(2.0)
            resp = client.get(url)
            suffix = f" (after 1 retry; first answer HTTP {first_code})"
        if resp.status_code < 400:
            return ClaimResult(claim=claim, status=ClaimStatus.PASS,
                               evidence=f"GET {url} -> HTTP {resp.status_code}{suffix}")
        return ClaimResult(claim=claim, status=ClaimStatus.FAIL,
                           evidence=f"GET {url} -> HTTP {resp.status_code}{suffix}")
    except httpx.HTTPError as exc:
        return ClaimResult(claim=claim, status=ClaimStatus.FAIL,
                           evidence=f"GET {url} -> {type(exc).__name__}: {exc}")
    finally:
        if own_client:
            client.close()


# ---------------------------------------------------------------- licence

_LICENCE_NAMES = {"LICENSE", "LICENSE.md", "LICENSE.txt", "LICENCE", "LICENCE.md", "COPYING", "COPYING.md"}


def detect_licence(text: str) -> str:
    head = text[:3000]
    if "GNU LESSER GENERAL PUBLIC LICENSE" in head:
        return "LGPL-3.0"
    if "GNU GENERAL PUBLIC LICENSE" in head:
        return "GPL-3.0"
    if "Apache License" in head:
        return "Apache-2.0"
    if "MIT License" in head or "Permission is hereby granted, free of charge" in head:
        return "MIT"
    if "Redistribution and use in source and binary forms" in head:
        return "BSD"
    if "ISC License" in head or ("Permission to use, copy, modify" in head and "MIT" not in head):
        return "ISC"
    if "Mozilla Public License" in head:
        return "MPL-2.0"
    return "unknown"


def check_licence(repo: RepoView, claim: Claim) -> ClaimResult:
    licence_file = next((p for p in repo.files() if p.name in _LICENCE_NAMES), None)
    if licence_file is None:
        return ClaimResult(claim=claim, status=ClaimStatus.NOT_FOUND,
                           evidence="No LICENSE/LICENCE/COPYING file found.")
    detected = detect_licence(repo.read(licence_file))
    rel = repo.rel(licence_file)
    if detected == "unknown":
        return ClaimResult(claim=claim, status=ClaimStatus.FAIL,
                           evidence=f"{rel} exists but its licence type could not be identified.")
    if detected == claim.expected or detected.startswith(claim.expected) or claim.expected.startswith(detected):
        return ClaimResult(claim=claim, status=ClaimStatus.PASS,
                           evidence=f"{rel}: detected {detected}, claim says {claim.expected}.")
    return ClaimResult(claim=claim, status=ClaimStatus.FAIL,
                       evidence=f"{rel}: detected {detected}, claim says {claim.expected}.")


# ---------------------------------------------------------------- setup

_CMD_MANIFEST = {
    "pip": ["requirements.txt", "pyproject.toml", "setup.py", "Pipfile"],
    "pip3": ["requirements.txt", "pyproject.toml", "setup.py", "Pipfile"],
    "poetry": ["pyproject.toml"],
    "uv": ["pyproject.toml"],
    "npm": ["package.json"],
    "yarn": ["package.json"],
    "pnpm": ["package.json"],
    "cargo": ["Cargo.toml"],
    "go": ["go.mod"],
    "make": ["Makefile"],
    "docker": ["docker-compose.yml", "docker-compose.yaml", "Dockerfile"],
}


def check_setup(repo: RepoView, claim: Claim) -> ClaimResult:
    expected = claim.expected
    # File reference claim, e.g. `requirements.txt` (a single token, not a command).
    if " " not in expected and (
        re.search(r"\.(txt|toml|json|yml|yaml|lock)$", expected) or expected in {"Makefile", "Dockerfile", "Pipfile"}
    ):
        found = repo.find_file(Path(expected).name)
        if found is not None:
            return ClaimResult(claim=claim, status=ClaimStatus.PASS,
                               evidence=f"{repo.rel(found)} exists.")
        return ClaimResult(claim=claim, status=ClaimStatus.NOT_FOUND,
                           evidence=f"{expected} not found in the repository.")
    # Command claim, e.g. `pip install -r requirements.txt`.
    tokens = expected.split()
    if not tokens:
        return ClaimResult(claim=claim, status=ClaimStatus.NOT_FOUND, evidence="Empty setup step.")
    # A referenced file inside the command, e.g. -r requirements.txt or python app.py.
    for tok in tokens:
        if re.search(r"\.(txt|toml|json|py|yml|yaml)$", tok):
            found = repo.find_file(Path(tok).name)
            if found is not None:
                return ClaimResult(claim=claim, status=ClaimStatus.PASS,
                                   evidence=f"Command references {tok}, found at {repo.rel(found)}.")
            return ClaimResult(claim=claim, status=ClaimStatus.FAIL,
                               evidence=f"Command references {tok}, which does not exist.")
    manifests = _CMD_MANIFEST.get(tokens[0], [])
    for name in manifests:
        found = repo.find_file(name)
        if found is not None:
            return ClaimResult(claim=claim, status=ClaimStatus.PASS,
                               evidence=f"`{tokens[0]}` step backed by {repo.rel(found)}.")
    if manifests:
        return ClaimResult(claim=claim, status=ClaimStatus.NOT_FOUND,
                           evidence=f"`{tokens[0]}` step has no backing manifest ({', '.join(manifests)}).")
    return ClaimResult(claim=claim, status=ClaimStatus.PASS,
                       evidence=f"Setup step `{expected}` recorded; no file dependency to verify.")


# ---------------------------------------------------------------- features

_STOPWORDS = {
    "with", "that", "this", "from", "into", "using", "used", "support", "supports",
    "feature", "features", "includes", "including", "allows", "provides", "built",
    "your", "their", "them", "then", "than", "over", "under", "each", "every",
}


def _keywords(text: str) -> list[str]:
    words = [w for w in re.findall(r"[A-Za-z][A-Za-z0-9_-]{3,}", text.lower()) if w not in _STOPWORDS]
    return sorted(set(words), key=len, reverse=True)[:3]


def check_feature(repo: RepoView, claim: Claim) -> ClaimResult:
    keywords = _keywords(claim.expected or claim.text)
    if not keywords:
        return ClaimResult(claim=claim, status=ClaimStatus.NOT_FOUND,
                           evidence="No searchable keyword in the feature text.")
    for p in repo.files():
        if p.name.lower().startswith("readme"):
            continue  # the README cannot be its own evidence
        if p.suffix.lower() not in TEXT_SUFFIXES:
            continue
        text = repo.read(p)
        lowered = text.lower()
        for kw in keywords:
            idx = lowered.find(kw)
            if idx >= 0:
                line_no = lowered[:idx].count("\n") + 1
                return ClaimResult(claim=claim, status=ClaimStatus.PASS,
                                   evidence=f"'{kw}' found at {repo.rel(p)}:{line_no}.")
    return ClaimResult(claim=claim, status=ClaimStatus.NOT_FOUND,
                       evidence=f"None of {keywords} found outside the README.")


# ---------------------------------------------------------------- engine

def run_checks(
    repo_path: str | Path,
    claims: list[Claim],
    *,
    check_links: bool = True,
    http_client: httpx.Client | None = None,
) -> list[ClaimResult]:
    """Run every claim through its category checker. Deterministic, no LLM."""
    repo = RepoView(repo_path)
    results: list[ClaimResult] = []
    for claim in claims:
        if claim.category is ClaimCategory.TESTS:
            results.append(check_tests(repo, claim))
        elif claim.category is ClaimCategory.LICENCE:
            results.append(check_licence(repo, claim))
        elif claim.category is ClaimCategory.SETUP:
            results.append(check_setup(repo, claim))
        elif claim.category is ClaimCategory.FEATURE:
            results.append(check_feature(repo, claim))
        elif claim.category is ClaimCategory.LINK:
            if check_links:
                results.append(check_link(claim, client=http_client))
            else:
                results.append(ClaimResult(claim=claim, status=ClaimStatus.NOT_FOUND,
                                           evidence="Link checks disabled for this run."))
    return results
