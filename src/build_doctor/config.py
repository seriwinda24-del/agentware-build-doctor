"""Configuration for the Build Doctor.

Every value is enforced in code, not in the prompt. Secrets come from the
environment only — never from the repo. See .env.example.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Config:
    """Runtime configuration, read once at startup."""

    github_token: str = ""
    # Hard scope lock: the agent only ever touches these repos.
    # Format: "owner/repo,owner/repo". Empty = refuse to act.
    allowed_repos: tuple[str, ...] = ()
    # Below this confidence the agent refuses to act (Confidence Budget).
    confidence_threshold: float = 0.85
    # Empirical flakiness test: at most this many re-runs per PR.
    max_reruns_per_pr: int = 2
    # Hard cap on GitHub API requests per minute.
    max_github_requests_per_minute: int = 5
    # Kill switches (any one of them stops the agent).
    agent_enabled: bool = True  # repo variable AGENT_ENABLED=false -> off
    kill_switch_file: str = ".agent/OFF"
    halt_label: str = "agent:halt"
    # Labels the agent may apply — a fixed enum, nothing else.
    labels: tuple[str, ...] = ("ci-flaky", "ci-bug", "needs-human")
    # Where JSONL traces are written.
    traces_dir: str = "traces"
    # LLM endpoints (free tiers only). Keys via environment.
    gemini_api_key: str = ""
    inferx_api_key: str = ""
    xkiro_api_key: str = ""

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> "Config":
        env = os.environ if env is None else env
        allowed = tuple(
            r.strip() for r in env.get("ALLOWED_REPOS", "").split(",") if r.strip()
        )
        return cls(
            github_token=env.get("GITHUB_TOKEN", ""),
            allowed_repos=allowed,
            confidence_threshold=float(env.get("CONFIDENCE_THRESHOLD", "0.85")),
            max_reruns_per_pr=int(env.get("MAX_RERUNS_PER_PR", "2")),
            max_github_requests_per_minute=int(
                env.get("MAX_GITHUB_REQUESTS_PER_MINUTE", "5")
            ),
            agent_enabled=env.get("AGENT_ENABLED", "true").lower() != "false",
            kill_switch_file=env.get("KILL_SWITCH_FILE", ".agent/OFF"),
            traces_dir=env.get("TRACES_DIR", "traces"),
            gemini_api_key=env.get("GEMINI_API_KEY", ""),
            inferx_api_key=env.get("INFERX_API_KEY", ""),
            xkiro_api_key=env.get("XKIRO_API_KEY", ""),
        )

    def repo_allowed(self, repo: str) -> bool:
        """Scope lock: refuse anything outside the allowlist."""
        return repo in self.allowed_repos
