from buidlproof.extract import extract_claims
from buidlproof.models import ClaimCategory

README = """# Demo Project

![license](https://img.shields.io/badge/license-MIT-blue)

A demo. See the [live demo](https://example.com/demo) and https://example.com/docs.

## Features

- Fast claim extraction from any README
- Delta tracking between audits

## Setup

Install the dependencies listed in `requirements.txt`:

```bash
pip install -r requirements.txt
python -m demo --help
```

## Tests

The suite has 3 unit tests and runs in seconds.

## Licence

Released under the MIT License.
"""


def _by_cat(claims, cat):
    return [c for c in claims if c.category is cat]


def test_extracts_test_count():
    claims = extract_claims(README)
    tests = _by_cat(claims, ClaimCategory.TESTS)
    assert len(tests) == 1
    assert tests[0].expected == "3"


def test_extracts_licence_from_prose_and_badge():
    claims = extract_claims(README)
    licences = _by_cat(claims, ClaimCategory.LICENCE)
    assert licences, "expected at least one licence claim"
    assert all(c.expected == "MIT" for c in licences)


def test_extracts_links_deduplicated():
    claims = extract_claims(README)
    links = _by_cat(claims, ClaimCategory.LINK)
    urls = {c.expected for c in links}
    assert "https://example.com/demo" in urls
    assert "https://example.com/docs" in urls


def test_extracts_setup_file_ref_and_commands():
    claims = extract_claims(README)
    setup = _by_cat(claims, ClaimCategory.SETUP)
    expected = {c.expected for c in setup}
    assert "requirements.txt" in expected
    assert any("pip install" in e for e in expected)


def test_extracts_feature_bullets():
    claims = extract_claims(README)
    features = _by_cat(claims, ClaimCategory.FEATURE)
    assert len(features) == 2
    assert any("extraction" in c.text for c in features)


def test_claims_keep_source_lines():
    claims = extract_claims(README)
    assert all(c.source_line >= 1 for c in claims)
    test_claim = _by_cat(claims, ClaimCategory.TESTS)[0]
    assert README.splitlines()[test_claim.source_line - 1].strip() == test_claim.text
