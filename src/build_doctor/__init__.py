"""The Build Doctor — a CI failure triage agent for GitHub PRs.

When a pull request's CI run fails, the agent re-runs the failed job once
on the same commit SHA. Pass -> flaky. Fail again -> real bug. Anything
ambiguous -> escalate to a human. It never edits code, never merges, and
its only write actions are adding a label (from a fixed enum) and posting
a comment.

Written during the Agentware Hackathon 2026 72-hour window (kickoff
28 Nov 2026 01:00 WIB). Track T5 — Developer Workflow.
"""

__version__ = "0.1.0"
