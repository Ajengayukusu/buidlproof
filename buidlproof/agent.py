"""OpenMinion agent layer (optional, pluggable).

The deterministic engine in ``checkers.py`` is the source of truth and needs
no API key. This module adds the OpenMinion 0.1.22 agent on top when a key is
present:

- OpenRouter (``OPENROUTER_API_KEY``): the tool loop. The orchestrator Agent
  holds every checker tool and delegates per category to bounded ``subagent``
  children, with ``Handoff`` peers as the transfer alternative.
- Cortensor Portal (``CORTENSOR_API_KEY``): a no-tool test turn only. The
  hosted Portal route does not expose tool/function calling, so it can
  summarise a finished report but cannot run the audit loop.
- Echo provider: credential-free wiring check of the real SDK facade.

Keys are read from the environment only, never from source.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

from openminion import Agent, Handoff, ProviderError, TurnTimeoutError, subagent

from .models import ClaimCategory, ProofReport
from .report import render_markdown
from .tools import ALL_TOOLS, TOOLS_BY_CATEGORY

PORTAL_GATEWAY = "https://api.cortensor.app/v1"
PORTAL_MODEL = "oss-20b"
DEFAULT_OPENROUTER_MODEL = "nvidia/nemotron-3-ultra-550b-a55b:free"

ORCHESTRATOR_INSTRUCTIONS = (
    "You are BuidlProof, an auditor of hackathon submission claims. "
    "Extract the claims from the README with extract_readme_claims, then verify "
    "every claim with the matching check tool. Never invent a verdict: a claim "
    "is PASS, FAIL, or NOT FOUND only when a tool result says so. Finish with a "
    "short summary of the counts per verdict."
)


@dataclass
class ProviderChoice:
    name: str  # "openrouter" | "cortensor-portal" | "none"
    model: str = ""
    tool_loop: bool = False
    reason: str = ""


def select_provider(env: dict | None = None) -> ProviderChoice:
    """Pick the provider from the environment. Portal never gets the tool loop."""
    env = env if env is not None else os.environ
    if env.get("OPENROUTER_API_KEY"):
        model = env.get("BUIDLPROOF_OPENROUTER_MODEL", DEFAULT_OPENROUTER_MODEL)
        return ProviderChoice("openrouter", model=model, tool_loop=True,
                              reason="OPENROUTER_API_KEY is set; tool loop runs here.")
    if env.get("CORTENSOR_API_KEY"):
        return ProviderChoice("cortensor-portal", model=PORTAL_MODEL, tool_loop=False,
                              reason="Only CORTENSOR_API_KEY is set; Portal has no tool calling, "
                                     "so it is used for a no-tool summary turn only.")
    return ProviderChoice("none", reason="No provider key set; deterministic audit only.")


def build_category_subagents(parent: Agent, model: str | None = None) -> dict[ClaimCategory, Agent]:
    """Create one bounded child agent per claim category via ``subagent()``.

    The model must be passed explicitly: a child built without one falls
    back to the runtime's default provider (echo), so it would parrot the
    prompt instead of calling its check tool.
    """
    children: dict[ClaimCategory, Agent] = {}
    for category, tools in TOOLS_BY_CATEGORY.items():
        children[category] = subagent(
            parent,
            name=f"buidlproof-{category.value}-checker",
            instructions=(
                f"You verify only {category.value} claims for BuidlProof. "
                "Use your check tool for every claim and report the tool verdict verbatim."
            ),
            tools=tools,
            model=model,
            timeout_seconds=180,
        )
    return children


def build_category_agents(model: str) -> dict[ClaimCategory, Agent]:
    """Standalone per-category agents, used as ``Handoff`` targets."""
    return {
        category: Agent(
            name=f"buidlproof-{category.value}-checker",
            instructions=(
                f"You verify only {category.value} claims for BuidlProof. "
                "Use your check tool for every claim and report the tool verdict verbatim."
            ),
            tools=tools,
            model=model,
        )
        for category, tools in TOOLS_BY_CATEGORY.items()
    }


def build_orchestrator(session_id: str = "buidlproof-audit") -> tuple[Agent, dict[ClaimCategory, Agent]]:
    """Build the orchestrator plus its two delegation paths.

    Returns (orchestrator, subagents): the orchestrator holds every checker
    tool and one ``Handoff`` per category; ``subagents`` are bounded children
    created from the orchestrator itself via ``subagent()`` for isolated
    per-category runs on the parent's runtime.
    """
    choice = select_provider()
    if choice.name != "openrouter":
        raise RuntimeError(f"Tool-loop agent needs OpenRouter; selected provider: {choice.name}. {choice.reason}")
    model = choice.model
    peers = build_category_agents(model)
    orchestrator = Agent(
        name="buidlproof-orchestrator",
        instructions=ORCHESTRATOR_INSTRUCTIONS,
        tools=ALL_TOOLS,
        handoffs=[Handoff(target=peer, name=f"handoff-{cat.value}") for cat, peer in peers.items()],
        model=model,
        session_id=session_id,
    )
    children = build_category_subagents(orchestrator, model=model)
    return orchestrator, children


def run_llm_audit(readme_path: str, repo_path: str, *, timeout_seconds: int = 300) -> str:
    """Run the OpenMinion tool-loop audit and return the agent's summary text.

    The deterministic ProofReport stays the source of truth; this narrative
    summary is the LLM layer explaining the same tool verdicts.
    """
    agent, _children = build_orchestrator()
    prompt = (
        f"Audit this submission. README: {readme_path}. Repository folder: {repo_path}. "
        "Extract its claims, verify each one with your tools, and summarise the verdict counts."
    )
    try:
        with agent:
            result = agent.run(prompt, timeout_seconds=timeout_seconds)
            return result.text
    except ProviderError as exc:
        return f"Provider error ({exc.code}): {exc.message}"
    except TurnTimeoutError:
        return "The audit turn timed out."


def run_portal_summary_turn(report: ProofReport, *, timeout_seconds: int = 300) -> str:
    """No-tool Portal turn: ask oss-20b to summarise a finished Proof Report."""
    choice = select_provider()
    if choice.name != "cortensor-portal":
        raise RuntimeError("Portal summary turn needs CORTENSOR_API_KEY.")
    markdown = render_markdown(report)
    agent = Agent(
        name="buidlproof-portal-summary",
        instructions="Summarise the Proof Report in three sentences. Do not change any verdict.",
        model=PORTAL_MODEL,
        session_id="buidlproof-portal",
    )
    try:
        with agent:
            return agent.run(f"Proof Report:\n\n{markdown[:6000]}", timeout_seconds=timeout_seconds).text
    except ProviderError as exc:
        return f"Provider error ({exc.code}): {exc.message}"
    except TurnTimeoutError:
        return "The Portal turn timed out."


_ECHO_CHILD = '''
import os
from openminion import Agent, tool

@tool(min_scope="READ_ONLY", idempotent=True)
def count_words(text: str) -> str:
    """Count the words in a text."""
    return f"{len(text.split())} words"

with Agent(
    instructions="Use count_words and answer in one sentence.",
    tools=[count_words],
    forced_tools=["count_words"],
    session_id="buidlproof-sdk-check",
) as agent:
    result = agent.run("How many words in 'proof beats promises'?", timeout_seconds=60)
    print("TEXT:", result.text)
    print("SESSION:", result.session_id, "| STATE:", result.run_state)
'''


def sdk_echo_check() -> str:
    """Prove the real SDK facade runs, using the credential-free echo provider.

    Runs in an isolated temporary HOME so it never touches the operator's own
    OpenMinion config. Echo proves wiring (config, session, run lifecycle);
    it does not call a model and does not prove model-selected tool use.
    """
    tmp = tempfile.mkdtemp(prefix="buidlproof-sdk-check-")
    env = dict(os.environ, HOME=tmp)
    python = sys.executable
    openminion_cli = str(Path(python).with_name("openminion"))
    init = subprocess.run(
        [openminion_cli, "config", "init", "--provider", "echo", "--force"],
        env=env, capture_output=True, text=True, timeout=120,
    )
    if init.returncode != 0:
        return f"config init failed:\n{init.stdout}\n{init.stderr}"
    child = Path(tmp) / "sdk_check_child.py"
    child.write_text(_ECHO_CHILD, encoding="utf-8")
    run = subprocess.run([python, str(child)], env=env, capture_output=True, text=True, timeout=180)
    transcript = (run.stdout + run.stderr).strip()
    return f"openminion config init --provider echo: OK\n{transcript}"
