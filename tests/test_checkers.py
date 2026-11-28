import httpx
import pytest

from buidlproof import checkers
from buidlproof.models import Claim, ClaimCategory, ClaimStatus

MIT_TEXT = """MIT License

Copyright (c) 2026 Demo

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction.
"""


@pytest.fixture()
def repo(tmp_path):
    (tmp_path / "LICENSE").write_text(MIT_TEXT)
    (tmp_path / "requirements.txt").write_text("httpx\n")
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "test_demo.py").write_text(
        "def test_one():\n    assert True\n\ndef test_two():\n    assert True\n\ndef test_three():\n    assert True\n"
    )
    src = tmp_path / "src"
    src.mkdir()
    (src / "engine.py").write_text("# claim extraction engine\nEXTRACTION = True\n")
    (tmp_path / "README.md").write_text("# Demo\n")
    return checkers.RepoView(tmp_path)


def _claim(cat, text, expected):
    return Claim(id="t", category=cat, text=text, source_line=1, expected=expected)


def test_count_tests(repo):
    cases, files, _ = checkers.count_tests(repo)
    assert cases == 3
    assert files == 1


def test_check_tests_pass_and_fail(repo):
    ok = checkers.check_tests(repo, _claim(ClaimCategory.TESTS, "3 tests", "3"))
    assert ok.status is ClaimStatus.PASS
    bad = checkers.check_tests(repo, _claim(ClaimCategory.TESTS, "9 tests", "9"))
    assert bad.status is ClaimStatus.FAIL
    assert "3 test cases" in bad.evidence


def test_check_tests_not_found(tmp_path):
    empty = checkers.RepoView(tmp_path)
    result = checkers.check_tests(empty, _claim(ClaimCategory.TESTS, "3 tests", "3"))
    assert result.status is ClaimStatus.NOT_FOUND


def test_check_licence_pass_and_mismatch(repo):
    ok = checkers.check_licence(repo, _claim(ClaimCategory.LICENCE, "MIT License", "MIT"))
    assert ok.status is ClaimStatus.PASS
    wrong = checkers.check_licence(repo, _claim(ClaimCategory.LICENCE, "Apache licence", "Apache-2.0"))
    assert wrong.status is ClaimStatus.FAIL


def test_check_licence_not_found(tmp_path):
    result = checkers.check_licence(
        checkers.RepoView(tmp_path), _claim(ClaimCategory.LICENCE, "MIT License", "MIT")
    )
    assert result.status is ClaimStatus.NOT_FOUND


def test_check_setup_file_and_command(repo):
    by_file = checkers.check_setup(repo, _claim(ClaimCategory.SETUP, "ref", "requirements.txt"))
    assert by_file.status is ClaimStatus.PASS
    by_cmd = checkers.check_setup(repo, _claim(ClaimCategory.SETUP, "step", "pip install -r requirements.txt"))
    assert by_cmd.status is ClaimStatus.PASS
    missing = checkers.check_setup(repo, _claim(ClaimCategory.SETUP, "step", "npm install"))
    assert missing.status is ClaimStatus.NOT_FOUND


def test_check_feature_found_and_missing(repo):
    found = checkers.check_feature(
        repo, _claim(ClaimCategory.FEATURE, "Fast claim extraction", "Fast claim extraction")
    )
    assert found.status is ClaimStatus.PASS
    assert "engine.py" in found.evidence
    missing = checkers.check_feature(
        repo, _claim(ClaimCategory.FEATURE, "Quantum teleportation sync", "Quantum teleportation sync")
    )
    assert missing.status is ClaimStatus.NOT_FOUND


def _mock_client(status):
    def handler(request):
        return httpx.Response(status, request=request)

    return httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True)


def test_check_link_pass_and_fail():
    claim = _claim(ClaimCategory.LINK, "https://example.com", "https://example.com")
    assert checkers.check_link(claim, client=_mock_client(200)).status is ClaimStatus.PASS
    assert checkers.check_link(claim, client=_mock_client(404)).status is ClaimStatus.FAIL


def test_check_link_retries_once_on_429(monkeypatch):
    monkeypatch.setattr(checkers.time, "sleep", lambda seconds: None)
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        return httpx.Response(429 if calls["n"] == 1 else 200, request=request)

    client = httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True)
    claim = _claim(ClaimCategory.LINK, "https://example.com", "https://example.com")
    result = checkers.check_link(claim, client=client)
    assert result.status is ClaimStatus.PASS
    assert calls["n"] == 2
    assert "after 1 retry" in result.evidence
