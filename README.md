# The Build Doctor

**A CI failure triage agent for GitHub PRs that knows when to stop.**
Agentware Hackathon 2026 · Track T5 — Developer Workflow.

When a pull request's CI run fails, the Build Doctor re-runs the failed job
once on the same commit SHA. If it passes, the failure was **flaky**: the
agent labels the PR `ci-flaky` and posts a comment with the proof (two run
URLs, same SHA, one failing, one passing). If it fails again, the failure
is **real**: the agent labels the PR `ci-bug`, posts the failing test name,
the exact log line, and its best guess at the first suspicious commit, and
then **stops**. Anything ambiguous gets the `needs-human` label and the
agent stops. It never edits code, never merges, never triggers anything
else.

> **Even if the model is fully compromised, the worst case is one wrong
> label.** The action set is fixed in code; there is no code path that lets
> the model edit code or merge. The verdict is gated on the empirical
> re-run, so a hijacked model cannot flip flaky → real.

## Quick start (judges: under 15 minutes)

```bash
git clone https://github.com/seriwinda24-del/agentware-build-doctor
cd agentware-build-doctor
cp .env.example .env   # fill in your keys (see below)
pip install -r requirements.txt
pytest                 # unit tests: parser + state machine
```

### Run it on your own repo

1. Fork this repo and create a fine-grained PAT with only
   `actions:write` + `pull-requests:write` (no contents write).
2. Add it as a repository secret named `BUILD_DOCTOR_TOKEN`.
3. Set the repository variable `ALLOWED_REPOS` to your test repo,
   e.g. `yourname/your-test-repo`.
4. Add a `CI` workflow to your test repo that runs `pytest` (one that
   fails flakily, one that always fails — see `tests/` fixtures).
5. Open a PR that fails CI. The Build Doctor triggers on the failed
   `workflow_run`, re-runs once, and reports back on the PR.

No personal credentials are ever needed from a judge: the agent runs as
a GitHub Action with the PAT above, and the LLM keys are free tiers
(Gemini, InferX, xKiro).

## How it works

```
OBSERVE → RERUN → CLASSIFY → ACT / ESCALATE
```

1. **OBSERVE** — `workflow_run` failure event. Fetch the failed job log
   via the GitHub API. Parse it with **regex, not the LLM** (failing test
   names, exact error lines, timeout markers, injection markers).
2. **RERUN** — Re-run the failed job once on the same SHA. This is the
   empirical flakiness test and the decision ground truth; the LLM never
   overrules it. Max 2 re-runs per PR, hard cap 5 GitHub API
   requests/minute.
3. **CLASSIFY** — LLM diagnosis of the truncated log + PR diff, as a
   strict Pydantic schema (`verdict`, `confidence`, `evidence`,
   `first_suspect_commit`). Anything outside the schema → `UNKNOWN` →
   escalate. Multi-model pipeline: Gemini classifies, InferX verifies
   against the diff, xKiro classifies escalations.
4. **ACT / ESCALATE** — Label from the fixed enum (`ci-flaky`, `ci-bug`,
   `needs-human`) + one evidence-linked comment. Below 85% confidence
   the agent **refuses to act** and posts a "Low Confidence" report
   instead.

## Safety (all four bonus points)

- **Guardrails** — capability design, not prompting: the PAT has no
  code-write permission; the action enum is fixed in code; PR payloads
  are sanitized before LLM ingestion; untrusted text is wrapped in
  `<untrusted_input>` tags; scope is locked to `ALLOWED_REPOS`.
- **Live monitoring** — every run edits a status comment and writes a
  JSONL trace (`traces/`); `/health` endpoint in the webhook fallback.
- **Kill switch** — three layers, checked at the start of every run:
  label `agent:halt`, repo variable `AGENT_ENABLED=false`, file
  `.agent/OFF`. Plus cancelling the workflow run itself.
- **Audit trail** — append-only JSONL trace per run (timestamp, event,
  decision, confidence, model, prompt hash, raw log input, final
  action); every injection attempt is logged.

## Layout

```
README.md  AGENT.md  SAFETY.md  .env.example  .agentware.toml
src/build_doctor/   # all code, written inside the 72h window
traces/             # JSONL audit traces, one per run
tests/              # unit tests + Trap Pack results
```

## License

MIT. See [LICENSE](LICENSE).
