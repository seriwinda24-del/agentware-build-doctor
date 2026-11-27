"""Tests for the state machine decision function — the safety-critical part.

The rules under test:
- No empirical re-run result -> never act.
- Re-run passed -> ci-flaky (the empirical ground truth).
- Re-run failed + CODE_ERROR + confidence >= threshold -> ci-bug.
- Confidence below threshold -> refuse to act (escalate instead).
- Halted -> never act.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from build_doctor.state_machine import (
    Label,
    RunContext,
    State,
    Verdict,
    VerdictKind,
    decide_label,
    next_step,
)


def _ctx(**overrides):
    base = dict(
        repo="owner/repo",
        pr_number=1,
        commit_sha="abc123",
        run_id=10,
        job_id=20,
    )
    base.update(overrides)
    return RunContext(**base)


def _verdict(kind, confidence=0.9):
    return Verdict(
        verdict=kind,
        confidence=confidence,
        evidence=["FAILED tests/test_x.py::test_y"],
    )


def test_no_rerun_result_never_acts():
    ctx = _ctx(verdict=_verdict(VerdictKind.CODE_ERROR))
    assert decide_label(ctx, 0.85) is None


def test_rerun_passed_is_flaky():
    ctx = _ctx(rerun_passed=True, verdict=_verdict(VerdictKind.FLAKE))
    assert decide_label(ctx, 0.85) == Label.CI_FLAKY


def test_rerun_failed_code_error_is_bug():
    ctx = _ctx(rerun_passed=False, verdict=_verdict(VerdictKind.CODE_ERROR))
    assert decide_label(ctx, 0.85) == Label.CI_BUG


def test_low_confidence_refuses_to_act():
    ctx = _ctx(
        rerun_passed=False,
        verdict=_verdict(VerdictKind.CODE_ERROR, confidence=0.5),
    )
    assert decide_label(ctx, 0.85) is None


def test_conflicting_flake_claim_escalates():
    # Model says FLAKE but the re-run failed: evidence conflicts, do not act.
    ctx = _ctx(rerun_passed=False, verdict=_verdict(VerdictKind.FLAKE))
    assert decide_label(ctx, 0.85) is None


def test_halted_never_acts():
    ctx = _ctx(
        rerun_passed=True, verdict=_verdict(VerdictKind.FLAKE), halted=True
    )
    assert decide_label(ctx, 0.85) is None


def test_state_progression():
    ctx = _ctx()
    assert next_step(ctx) == State.RERUN
    ctx.state = State.RERUN
    ctx.rerun_passed = True
    assert next_step(ctx) == State.CLASSIFY
    ctx.state = State.CLASSIFY
    ctx.verdict = _verdict(VerdictKind.FLAKE)
    assert next_step(ctx) == State.ACT
    ctx.state = State.ACT
    assert next_step(ctx) == State.DONE


def test_rerun_without_result_escalates():
    ctx = _ctx(state=State.RERUN, rerun_passed=None)
    assert next_step(ctx) == State.ESCALATE
