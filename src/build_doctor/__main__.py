"""Build Doctor entrypoint — runs inside GitHub Actions on workflow_run.

Kill switches, checked at the start of every run (any one stops the agent):
  1. label `agent:halt` on the PR,
  2. repo variable AGENT_ENABLED=false,
  3. file `.agent/OFF` in the repo root,
  4. cancelling this workflow run (platform-native).

Usage (in the Action): python -m build_doctor --repo owner/name \
    --pr 42 --sha <sha> --run-id <id> --job-id <id>
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time

from .config import Config
from .github_client import GitHubClient, RateLimiter
from .log_parser import parse_log
from .state_machine import (
    Label,
    RunContext,
    State,
    Verdict,
    VerdictKind,
    decide_label,
    next_step,
)
from .trace import Trace

MAX_WAIT_SECONDS = 20 * 60  # wait at most 20 min for the re-run to finish
POLL_SECONDS = 30


def check_kill_switches(
    cfg: Config, client: GitHubClient, repo: str, pr_number: int
) -> str | None:
    """Return a reason if any kill switch is active, else None."""
    if not cfg.agent_enabled:
        return "repo variable AGENT_ENABLED=false"
    if os.path.exists(cfg.kill_switch_file):
        return f"kill-switch file {cfg.kill_switch_file} present"
    if client.pr_has_label(repo, pr_number, cfg.halt_label):
        return f"label {cfg.halt_label} present on PR #{pr_number}"
    return None


def build_comment(ctx: RunContext) -> str:
    """Evidence-linked verdict comment — a human can verify it in 10 seconds."""
    lines = [
        "## Build Doctor report",
        "",
        f"- PR: #{ctx.pr_number} @ `{ctx.commit_sha[:12]}`",
        f"- Re-run of job {ctx.job_id}: "
        + ("**passed** (flaky)" if ctx.rerun_passed else "**failed again**"),
    ]
    if ctx.verdict:
        lines.append(f"- Verdict: `{ctx.verdict.verdict.value}` "
                     f"(confidence {ctx.verdict.confidence:.0%})")
        for item in ctx.verdict.evidence[:5]:
            lines.append(f"  - `{item}`")
        if ctx.verdict.first_suspect_commit:
            lines.append(
                f"- First suspect commit: `{ctx.verdict.first_suspect_commit}`"
            )
    if ctx.label:
        lines.append(f"- Label applied: `{ctx.label.value}`")
    lines.append("")
    lines.append("_The Build Doctor never edits code or merges. "
                 "Worst case: one wrong label._")
    return "\n".join(lines)


def wait_for_rerun(
    client: GitHubClient, repo: str, run_id: int, trace: Trace
) -> bool | None:
    """Poll the re-run. True = passed, False = failed again, None = timed out."""
    deadline = time.monotonic() + MAX_WAIT_SECONDS
    while time.monotonic() < deadline:
        status = client.run_status(repo, run_id)
        state = status.get("status")
        conclusion = status.get("conclusion")
        trace.event("rerun_poll", status=state, conclusion=conclusion)
        if state == "completed":
            return conclusion == "success"
        time.sleep(POLL_SECONDS)
    trace.event("rerun_timeout", waited_seconds=MAX_WAIT_SECONDS)
    return None


def run_triage(cfg: Config, args: argparse.Namespace) -> int:
    trace = Trace(cfg.traces_dir, f"run-{args.run_id}-{args.pr}")
    trace.event(
        "start",
        repo=args.repo,
        pr=args.pr,
        sha=args.sha,
        run_id=args.run_id,
        job_id=args.job_id,
    )
    ctx = RunContext(
        repo=args.repo,
        pr_number=args.pr,
        commit_sha=args.sha,
        run_id=args.run_id,
        job_id=args.job_id,
    )

    if not cfg.repo_allowed(args.repo):
        trace.halt(f"repo {args.repo} not in allowlist")
        print(f"REFUSED: {args.repo} is not in ALLOWED_REPOS", file=sys.stderr)
        return 2

    client = GitHubClient(
        cfg.github_token, RateLimiter(cfg.max_github_requests_per_minute)
    )
    try:
        halt_reason = check_kill_switches(cfg, client, args.repo, args.pr)
        if halt_reason:
            ctx.halted = True
            ctx.halt_reason = halt_reason
            trace.halt(halt_reason)
            print(f"HALTED: {halt_reason}")
            return 0

        # OBSERVE — fetch the failed job log, parse with regex (not the LLM).
        ctx.transition(State.RERUN, "failed run observed")
        job_id = args.job_id
        if not job_id:
            job_id = client.first_failed_job_id(args.repo, args.run_id)
            if job_id is None:
                trace.halt("no failed job found in run")
                print("No failed job in this run; nothing to triage.", file=sys.stderr)
                return 0
            ctx.job_id = job_id
        raw_log = client.fetch_job_log(args.repo, job_id)
        parsed = parse_log(raw_log)
        for marker in parsed.injection_flags:
            trace.injection_attempt(source="job_log", marker=marker)
        trace.event(
            "observed",
            failing_tests=parsed.failing_tests,
            error_lines=parsed.error_lines[:10],
            looks_like_timeout=parsed.looks_like_timeout,
        )

        # RERUN — the empirical flakiness test, on the same SHA.
        if ctx.reruns_done >= cfg.max_reruns_per_pr:
            trace.halt("rerun budget exhausted")
            return 0
        client.rerun_failed_jobs(args.repo, args.run_id)
        ctx.reruns_done += 1
        trace.event("rerun_requested", run_id=args.run_id, sha=args.sha)
        ctx.rerun_passed = wait_for_rerun(client, args.repo, args.run_id, trace)
        ctx.transition(State.CLASSIFY, f"rerun passed={ctx.rerun_passed}")

        # CLASSIFY — LLM diagnosis comes in the next build step; for the
        # scaffold, the verdict is derived from the empirical evidence so
        # the machine is runnable end-to-end without model keys.
        if ctx.rerun_passed is None:
            verdict = Verdict(
                verdict=VerdictKind.UNKNOWN,
                confidence=0.0,
                evidence=["re-run timed out; no empirical evidence"],
                reasoning="No re-run result within the wait budget.",
            )
        elif ctx.rerun_passed:
            verdict = Verdict(
                verdict=VerdictKind.FLAKE,
                confidence=0.95,
                evidence=parsed.error_lines[:5]
                or ["job failed, then passed on the same SHA"],
                reasoning="Same SHA passed on re-run: the failure was flaky.",
            )
        else:
            verdict = Verdict(
                verdict=VerdictKind.CODE_ERROR,
                confidence=0.80,
                evidence=parsed.error_lines[:5]
                or [f"failing test: {t}" for t in parsed.failing_tests[:5]],
                first_suspect_commit=None,
                reasoning="Same SHA failed twice: real failure, needs a fix.",
            )
        ctx.verdict = verdict
        trace.decision(
            verdict=verdict.verdict.value,
            confidence=verdict.confidence,
            evidence=verdict.evidence,
        )
        ctx.transition(State.ACT, "verdict recorded")

        # ACT / ESCALATE — Confidence Budget: < threshold -> report, no label.
        label = decide_label(ctx, cfg.confidence_threshold)
        if label is None:
            ctx.transition(State.ESCALATE, "low confidence or no evidence")
            client.post_comment(
                args.repo,
                args.pr,
                "## Build Doctor: low-confidence report\n\n"
                "I could not reach a confident verdict on this failure, "
                "so I am not labelling anything. A human should look at "
                f"run {args.run_id} (job {args.job_id}).\n",
            )
            trace.event("escalated", reason="low_confidence_or_no_evidence")
            return 0

        ctx.label = label
        client.add_label(args.repo, args.pr, label.value)
        client.post_comment(args.repo, args.pr, build_comment(ctx))
        trace.event("acted", label=label.value, pr=args.pr)
        ctx.transition(State.DONE, f"labelled {label.value}")
        print(f"Done: PR #{args.pr} labelled {label.value}")
        return 0
    finally:
        client.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="The Build Doctor")
    parser.add_argument("--repo", required=True, help="owner/name")
    parser.add_argument("--pr", required=True, type=int)
    parser.add_argument("--sha", required=True)
    parser.add_argument("--run-id", required=True, type=int)
    parser.add_argument(
        "--job-id", required=False, type=int, default=0,
        help="Failed job id; if omitted, the first failed job of the run is used.",
    )
    args = parser.parse_args(argv)
    cfg = Config.from_env()
    return run_triage(cfg, args)


if __name__ == "__main__":
    raise SystemExit(main())
