"""Claim extraction: turn README prose into checkable claims.

Extraction is deterministic regex and structure parsing, no LLM. Every claim
keeps the README line it came from so the report can cite it.
"""

from __future__ import annotations

import re

from .models import Claim, ClaimCategory

_TEST_COUNT_RE = re.compile(
    r"(\d+)\s+(?:unit\s+|integration\s+|end-to-end\s+|e2e\s+)?tests?\b", re.IGNORECASE
)
_LICENCE_RE = re.compile(
    r"\b(MIT|Apache(?:\s*(?:License\s*)?2\.0)?|GPL[\s-]?v?3(?:\.0)?|LGPL[\s-]?v?3|"
    r"BSD(?:\s*3-Clause|\s*2-Clause)?|ISC|MPL[\s-]?2\.0|Unlicense)\b[^\n]{0,40}?licen[cs]e",
    re.IGNORECASE,
)
_LICENCE_BADGE_RE = re.compile(r"license[-_/](MIT|Apache(?:-2\.0)?|GPL-3\.0|BSD-3-Clause|ISC)", re.IGNORECASE)
_MD_LINK_RE = re.compile(r"\[([^\]]*)\]\((https?://[^)\s]+)\)")
_BARE_URL_RE = re.compile(r"(?<![\w/])(https?://[^\s)>\]\"'`]+)")
_SETUP_HEADING_RE = re.compile(
    r"^#{1,4}\s*(setup|install\w*|getting started|quick\s?start|run\w*|usage|prereq\w*)\b",
    re.IGNORECASE,
)
_FEATURE_HEADING_RE = re.compile(r"^#{1,4}\s*(features?|what it does|highlights)\b", re.IGNORECASE)
_HEADING_RE = re.compile(r"^#{1,4}\s")
_BULLET_RE = re.compile(r"^\s*[-*]\s+(.*\S)\s*$")
_FILE_REF_RE = re.compile(
    r"`([\w./-]*(?:requirements[\w.-]*\.txt|pyproject\.toml|setup\.py|Pipfile|"
    r"package\.json|package-lock\.json|yarn\.lock|Makefile|Dockerfile|"
    r"docker-compose\.ya?ml|Cargo\.toml|go\.mod|composer\.json|Gemfile))`"
)
_INSTALL_CMD_RE = re.compile(
    r"^\s*(pip3?|python3?|npm|yarn|pnpm|make|docker|cargo|go|poetry|uv)\b.*$", re.MULTILINE
)


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:40] or "claim"


def extract_claims(readme_text: str) -> list[Claim]:
    """Extract every checkable claim from README markdown text."""
    lines = readme_text.splitlines()
    claims: list[Claim] = []
    seen: set[tuple[str, str]] = set()

    def add(category: ClaimCategory, text: str, line_no: int, expected: str = "") -> None:
        key = (category.value, text.lower())
        if key in seen:
            return
        seen.add(key)
        claims.append(
            Claim(
                id=f"{category.value}-{len(claims) + 1:02d}-{_slug(expected or text)}",
                category=category,
                text=text.strip(),
                source_line=line_no,
                expected=expected,
            )
        )

    in_setup = False
    in_features = False
    in_code = False

    for i, line in enumerate(lines, start=1):
        if line.strip().startswith("```"):
            in_code = not in_code
        if _HEADING_RE.match(line):
            in_setup = bool(_SETUP_HEADING_RE.match(line))
            in_features = bool(_FEATURE_HEADING_RE.match(line))

        # Test-count claims, e.g. "24 unit tests".
        for m in _TEST_COUNT_RE.finditer(line):
            add(ClaimCategory.TESTS, line.strip(), i, expected=m.group(1))

        # Licence claims, prose or badge.
        for m in _LICENCE_RE.finditer(line):
            add(ClaimCategory.LICENCE, line.strip(), i, expected=_normalise_licence(m.group(1)))
        for m in _LICENCE_BADGE_RE.finditer(line):
            add(ClaimCategory.LICENCE, f"Licence badge: {m.group(1)}", i, expected=_normalise_licence(m.group(1)))

        # Link claims: markdown links and bare URLs (deduplicated per URL).
        urls = [m.group(2).rstrip(".,;:") for m in _MD_LINK_RE.finditer(line)]
        urls += [m.group(1).rstrip(".,;:") for m in _BARE_URL_RE.finditer(line)]
        for url in urls:
            add(ClaimCategory.LINK, url, i, expected=url)

        # Setup claims: file references and install commands inside a setup section.
        if in_setup:
            for m in _FILE_REF_RE.finditer(line):
                add(ClaimCategory.SETUP, f"Setup references `{m.group(1)}`", i, expected=m.group(1))
            if in_code:
                cmd = line.strip()
                if cmd and _INSTALL_CMD_RE.match(cmd) and not cmd.startswith("#"):
                    add(ClaimCategory.SETUP, f"Setup step: `{cmd}`", i, expected=cmd)

        # Feature claims: bullets under a Features heading.
        if in_features and not in_code:
            b = _BULLET_RE.match(line)
            if b:
                text = re.sub(r"\*\*|`", "", b.group(1)).strip()
                if len(text) >= 4:
                    add(ClaimCategory.FEATURE, text, i, expected=text)

    return claims


def _normalise_licence(raw: str) -> str:
    r = re.sub(r"\s+", " ", raw.strip().upper())
    if r.startswith("MIT"):
        return "MIT"
    if r.startswith("APACHE"):
        return "Apache-2.0"
    if r.startswith("GPL"):
        return "GPL-3.0"
    if r.startswith("LGPL"):
        return "LGPL-3.0"
    if r.startswith("BSD"):
        return "BSD"
    if r.startswith("ISC"):
        return "ISC"
    if r.startswith("MPL"):
        return "MPL-2.0"
    if r.startswith("UNLICENSE"):
        return "Unlicense"
    return r
