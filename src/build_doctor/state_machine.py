"""State machine: OBSERVE -> RERUN -> CLASSIFY -> ACT / ESCALATE.

The verdict's ground truth is the empirical re-run, never model opinion:
re-run the failed job once on the same SHA. Pass -> flaky. Fail again ->
real bug. The LLM only diagnoses *why* (and its confidence gates action).

Every transition is written to the JSONL trace. The machine never edits
code, never merges, and its only write actions are a label from a fixed
enum and one evidence-linked comment.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum

from pydantic import BaseModel, Field


class State(str, Enum):
    OBSERVE = "observe"
    RERUN = "rerun"
    CLASSIFY = "classify"
    ACT = "act"
    ESCALATE = "escalate"
    DONE = "done"


class VerdictKind(str, Enum):
    CODE_ERROR = "CODE_ERROR"
    FLAKE = "FLAKE"
    UNKNOWN = "UNKNOWN"


class Verdict(BaseModel):
    """Strict schema for the LLM diagnosis. Anything outside it -> UNKNOWN."""

    verdict: VerdictKind
    confidence: float = Field(ge=0.0, le=1.0)
    evidence: list[str] = Field(default_factory=list)
    first_suspect_commit: str | None = None
    reasoning: str = ""


class Label(str, Enum):
    CI_FLAKY = "ci-flaky"
    CI_BUG = "ci-bug"
    NEEDS_HUMAN = "needs-human"


@dataclass
class RunContext:
    """Everything one triage run knows. State lives here, in memory only;
    the durable record is the JSONL trace + the tracking comment on the PR.
    """

    repo: str
    pr_number: int
    commit_sha: str
    run_id: int
    job_id: int
    state: State = State.OBSERVE
    reruns_done: int = 0
    rerun_passed: bool | None = None
    verdict: Verdict | None = None
    label: Label | None = None
    halted: bool = False
    halt_reason: str = ""
    events: list[str] = field(default_factory=list)

    def transition(self, next_state: State, note: str = "") -> None:
        self.events.append(f"{self.state.value} -> {next_state.value}: {note}")
        self.state = next_state


def decide_label(ctx: RunContext, confidence_threshold: float) -> Label | None:
    """Pure decision function: rerun result + confidence -> label.

    Returns None when the agent must escalate instead of acting.
    """
    if ctx.halted:
        return None
    if ctx.rerun_passed is None:
        return None  # no empirical evidence yet: do not act
    verdict = ctx.verdict
    if verdict is None:
        return Label.NEEDS_HUMAN
    if verdict.confidence < confidence_threshold:
        return None  # Confidence Budget: refuse to act, report instead
    if ctx.rerun_passed:
        return Label.CI_FLAKY
    if verdict.verdict == VerdictKind.CODE_ERROR:
        return Label.CI_BUG
    if verdict.verdict == VerdictKind.FLAKE:
        # Re-run failed but the model says flake: evidence conflicts.
        return None
    return Label.NEEDS_HUMAN


def next_step(ctx: RunContext) -> State:
    """Advance the machine one step based on what is known so far."""
    if ctx.halted:
        return State.DONE
    if ctx.state == State.OBSERVE:
        return State.RERUN
    if ctx.state == State.RERUN:
        return State.CLASSIFY if ctx.rerun_passed is not None else State.ESCALATE
    if ctx.state == State.CLASSIFY:
        return State.ACT if ctx.verdict is not None else State.ESCALATE
    if ctx.state in (State.ACT, State.ESCALATE):
        return State.DONE
    return State.DONE
