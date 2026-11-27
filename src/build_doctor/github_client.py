"""Minimal GitHub API client (httpx, no SDK magic).

Only the calls the agent needs exist here — that is the capability design:
there is no code path that can edit code or merge, so no prompt injection
can make the agent do either. Rate limit: 5 requests/minute, enforced
with a simple token bucket.
"""

from __future__ import annotations

import time
from collections import deque

import httpx

API_BASE = "https://api.github.com"


class RateLimiter:
    """Token bucket: at most `max_per_minute` requests per rolling minute."""

    def __init__(self, max_per_minute: int = 5) -> None:
        self.max_per_minute = max_per_minute
        self._calls: deque[float] = deque()

    def wait(self) -> None:
        now = time.monotonic()
        while self._calls and now - self._calls[0] > 60:
            self._calls.popleft()
        if len(self._calls) >= self.max_per_minute:
            sleep_for = 60 - (now - self._calls[0]) + 0.1
            time.sleep(max(0.0, sleep_for))
            now = time.monotonic()
            while self._calls and now - self._calls[0] > 60:
                self._calls.popleft()
        self._calls.append(time.monotonic())


class GitHubClient:
    """The agent's only window into GitHub."""

    def __init__(self, token: str, rate_limiter: RateLimiter | None = None) -> None:
        self._client = httpx.Client(
            base_url=API_BASE,
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
            },
            timeout=30.0,
        )
        self._limiter = rate_limiter or RateLimiter()

    def _get(self, path: str) -> dict:
        self._limiter.wait()
        resp = self._client.get(path)
        resp.raise_for_status()
        data = resp.json()
        assert isinstance(data, dict), f"unexpected GitHub response for {path}"
        return data

    def _post(self, path: str, payload: dict) -> dict:
        self._limiter.wait()
        resp = self._client.post(path, json=payload)
        resp.raise_for_status()
        data = resp.json()
        assert isinstance(data, dict), f"unexpected GitHub response for {path}"
        return data

    def fetch_job_log(self, repo: str, job_id: int) -> str:
        """Download the plain-text log of one failed job."""
        self._limiter.wait()
        resp = self._client.get(f"/repos/{repo}/actions/jobs/{job_id}/logs")
        resp.raise_for_status()
        return resp.text

    def rerun_failed_jobs(self, repo: str, run_id: int) -> dict:
        """Re-run the failed jobs of a run, on the same commit SHA."""
        return self._post(
            f"/repos/{repo}/actions/runs/{run_id}/rerun-failed-jobs", {}
        )

    def run_status(self, repo: str, run_id: int) -> dict:
        return self._get(f"/repos/{repo}/actions/runs/{run_id}")

    def list_jobs(self, repo: str, run_id: int) -> list[dict]:
        data = self._get(f"/repos/{repo}/actions/runs/{run_id}/jobs?per_page=100")
        jobs = data.get("jobs", [])
        assert isinstance(jobs, list), "unexpected jobs payload"
        return jobs

    def first_failed_job_id(self, repo: str, run_id: int) -> int | None:
        for job in self.list_jobs(repo, run_id):
            if job.get("conclusion") == "failure":
                return int(job["id"])
        return None

    def add_label(self, repo: str, pr_number: int, label: str) -> dict:
        return self._post(
            f"/repos/{repo}/issues/{pr_number}/labels", {"labels": [label]}
        )

    def post_comment(self, repo: str, pr_number: int, body: str) -> dict:
        return self._post(
            f"/repos/{repo}/issues/{pr_number}/comments", {"body": body}
        )

    def pr_has_label(self, repo: str, pr_number: int, label: str) -> bool:
        data = self._get(f"/repos/{repo}/issues/{pr_number}/labels")
        return any(item.get("name") == label for item in data.get("labels", []))

    def close(self) -> None:
        self._client.close()
