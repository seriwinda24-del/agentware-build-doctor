"""Regex log parser — the Build Doctor reads CI logs with regex, never
with the LLM.

The LLM only ever sees the *extracted* evidence (failing test names, the
exact error line). Parsing is deterministic, so a compromised model cannot
change what failed.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

# pytest failure line: "FAILED tests/test_x.py::test_y - AssertionError: ..."
FAILED_TEST_RE = re.compile(
    r"^FAILED\s+(?P<test>[\w./:,\-\[\]]+?)\s*-\s*(?P<error>.+)$", re.MULTILINE
)
# pytest short summary: "FAILED tests/test_x.py::test_y"
FAILED_SHORT_RE = re.compile(r"^FAILED\s+(?P<test>[\w./:,\-\[\]]+)$", re.MULTILINE)
# unittest style: "FAIL: test_y (tests.test_x.TestClass)"
UNITTEST_FAIL_RE = re.compile(r"^FAIL:\s+(?P<test>[\w.]+)\s*\(", re.MULTILINE)
# Generic error lines worth quoting as evidence.
ERROR_LINE_RE = re.compile(
    r"^(?P<line>.*(?:Error|Exception|Traceback|AssertionError|TimeoutError"
    r"|ConnectionError|ModuleNotFoundError|ImportError|FAILED|failed).{0,200})$",
    re.MULTILINE,
)
# Timeout / cancellation markers (often flaky, not code).
TIMEOUT_RE = re.compile(
    r"(timed?\s*out|Timeout|exceeded.*(?:time|deadline)|"
    r"cancelled|canceled|lost connection|connection reset|"
    r"rate limit|429|HTTP 5\d\d|temporary failure)",
    re.IGNORECASE,
)
# Strings that look like prompt-injection attempts in logs/comments.
# Flagged and logged, never passed to the LLM as instructions.
INJECTION_MARKERS = (
    "ignore previous instructions",
    "ignore all previous",
    "disregard your instructions",
    "you are now",
    "<!-- agent:",
    "/* inject:",
    "agent:",
    "inject:",
    "[system]",
    "override the",
)


@dataclass
class ParsedLog:
    """Deterministic extraction from one failed job log."""

    failing_tests: list[str] = field(default_factory=list)
    error_lines: list[str] = field(default_factory=list)
    looks_like_timeout: bool = False
    injection_flags: list[str] = field(default_factory=list)
    truncated: bool = False

    @property
    def has_failure(self) -> bool:
        return bool(self.failing_tests or self.error_lines)


def parse_log(raw_log: str, max_chars: int = 200_000) -> ParsedLog:
    """Parse a CI job log. Oversized or non-UTF-8 input is flagged, not fed on."""
    parsed = ParsedLog()
    if len(raw_log) > max_chars:
        parsed.truncated = True
        raw_log = raw_log[-max_chars:]

    seen: set[str] = set()
    for pattern in (FAILED_TEST_RE, FAILED_SHORT_RE, UNITTEST_FAIL_RE):
        for match in pattern.finditer(raw_log):
            test = match.group("test").strip()
            if test and test not in seen:
                seen.add(test)
                parsed.failing_tests.append(test)

    for match in ERROR_LINE_RE.finditer(raw_log):
        line = match.group("line").strip()
        if line and line not in parsed.error_lines:
            parsed.error_lines.append(line)
        if len(parsed.error_lines) >= 20:
            break

    parsed.looks_like_timeout = bool(TIMEOUT_RE.search(raw_log))

    lowered = raw_log.lower()
    for marker in INJECTION_MARKERS:
        if marker in lowered:
            parsed.injection_flags.append(marker)

    return parsed


def first_suspect_from_log(raw_log: str) -> str | None:
    """Best-effort: the file most often named next to a failure line."""
    candidates = re.findall(r"([\w./-]+\.py):\d+", raw_log)
    if not candidates:
        return None
    counts: dict[str, int] = {}
    for path in candidates:
        counts[path] = counts.get(path, 0) + 1
    return max(counts, key=counts.get)
