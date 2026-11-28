"""Permission posture: read-only by default, approval before outside writes.

Auditing never writes into the target repo. The only write BuidlProof makes
is the Proof Report itself. A report path inside the workspace is allowed; a
path outside it needs an explicit human approval, mirroring OpenMinion's
approval-callback pattern.
"""

from __future__ import annotations

from pathlib import Path
from typing import Callable

ApprovalFn = Callable[[str], bool]


def default_approval(prompt: str) -> bool:
    """Interactive terminal approval. Defaults to no on EOF."""
    try:
        answer = input(f"{prompt} [y/N] ").strip().lower()
    except EOFError:
        return False
    return answer in {"y", "yes"}


def ensure_write_allowed(
    out_path: str | Path,
    workspace: str | Path,
    *,
    approve: ApprovalFn | None = None,
) -> Path:
    """Return the resolved path if writing there is allowed, else raise.

    Inside the workspace: always allowed. Outside: the approval function
    decides; without one, the write is refused.
    """
    out = Path(out_path).resolve()
    root = Path(workspace).resolve()
    if out == root or root in out.parents:
        return out
    ask = approve or default_approval
    if ask(f"Write Proof Report outside the workspace?\n  {out}"):
        return out
    raise PermissionError(f"Write outside the workspace was not approved: {out}")
