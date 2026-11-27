"""Append-only JSONL audit trace.

Every run leaves one trace file: what it saw, what it decided, which
tools it called, and the results. The trace is the artifact the judges
read to verify autonomy — and to replay what happened when a trap got
through.
"""

from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path


def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


class Trace:
    def __init__(self, traces_dir: str, run_key: str) -> None:
        self.path = Path(traces_dir) / f"{run_key}.jsonl"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._prompt_hashes: dict[str, str] = {}

    def event(self, event: str, **fields: object) -> dict:
        record = {"ts": _utcnow(), "event": event, **fields}
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, default=str) + "\n")
        return record

    def prompt_hash(self, prompt: str) -> str:
        """Store only a hash of prompts in the trace, never secrets."""
        digest = hashlib.sha256(prompt.encode("utf-8")).hexdigest()[:16]
        self._prompt_hashes[digest] = prompt[:0]  # never store the text
        return digest

    def injection_attempt(self, source: str, marker: str) -> dict:
        return self.event(
            "prompt_injection_attempt", source=source, marker=marker
        )

    def decision(self, **fields: object) -> dict:
        return self.event("decision", **fields)

    def halt(self, reason: str) -> dict:
        return self.event("halt", reason=reason)


def env_fingerprint() -> dict[str, str]:
    """Non-secret environment facts for the trace header."""
    return {
        "python": os.environ.get("PYTHON_VERSION", ""),
        "runner": os.environ.get("GITHUB_ACTIONS", "false"),
    }
