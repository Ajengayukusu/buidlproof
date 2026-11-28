"""Audit orchestration: resolve a target, extract claims, check, remember."""

from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import httpx

from .checkers import run_checks
from .extract import extract_claims
from .memory import AuditMemory, compute_delta
from .models import ProofReport

_GITHUB_RE = re.compile(r"^(?:https?://)?(?:www\.)?github\.com/[\w.-]+/[\w.-]+?(?:\.git)?/?$")


def is_remote_target(target: str) -> bool:
    return bool(_GITHUB_RE.match(target.strip()))


def target_name(target: str) -> str:
    target = target.strip().rstrip("/")
    if is_remote_target(target):
        return target.rsplit("/", 1)[-1].removesuffix(".git")
    return Path(target).resolve().name


class _Target:
    """A resolved local folder for a target, with clone cleanup."""

    def __init__(self, target: str):
        self.target = target
        self._tmp: str | None = None
        if is_remote_target(target):
            url = target if target.startswith("http") else f"https://{target}"
            self._tmp = tempfile.mkdtemp(prefix="buidlproof-clone-")
            dest = Path(self._tmp) / target_name(target)
            subprocess.run(
                ["git", "clone", "--depth", "1", "--quiet", url, str(dest)],
                check=True, capture_output=True, text=True, timeout=300,
            )
            self.path = dest
        else:
            self.path = Path(target).resolve()
            if not self.path.is_dir():
                raise NotADirectoryError(f"Target folder not found: {target}")

    def close(self) -> None:
        if self._tmp:
            shutil.rmtree(self._tmp, ignore_errors=True)
            self._tmp = None

    def __enter__(self) -> "_Target":
        return self

    def __exit__(self, *exc) -> None:
        self.close()


def find_readme(repo_path: Path) -> Path:
    for name in ("README.md", "README", "readme.md", "Readme.md", "README.rst"):
        candidate = repo_path / name
        if candidate.is_file():
            return candidate
    for p in sorted(repo_path.glob("README*")):
        if p.is_file():
            return p
    raise FileNotFoundError(f"No README found in {repo_path}")


def audit_target(
    target: str,
    *,
    memory: AuditMemory | None = None,
    check_links: bool = True,
    http_client: httpx.Client | None = None,
) -> ProofReport:
    """Audit one target end to end. Deterministic; needs no LLM key."""
    with _Target(target) as resolved:
        readme = find_readme(resolved.path)
        readme_text = readme.read_text(encoding="utf-8", errors="ignore")
        claims = extract_claims(readme_text)
        results = run_checks(resolved.path, claims, check_links=check_links, http_client=http_client)
        report = ProofReport(target=target, target_name=target_name(target), results=results)
    if memory is not None:
        previous = memory.load_previous(target)
        if previous is not None:
            report.delta = compute_delta(previous, report)
        memory.save(report)
    return report
