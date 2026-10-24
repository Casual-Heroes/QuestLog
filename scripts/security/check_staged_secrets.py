#!/usr/bin/env python3
"""Reject likely credentials without printing their values.

The default mode examines added lines in the staged Git diff. ``--git-range``
examines added lines in a commit range for CI. ``--all-files`` applies only
high-confidence signature rules to the current tracked tree.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path
from typing import NamedTuple


class Finding(NamedTuple):
    path: str
    line: int
    rule: str


RULES = (
    (
        "private-key",
        re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----"),
    ),
    (
        "discord-webhook",
        re.compile(
            r"https://(?:canary\.|ptb\.)?(?:discord(?:app)?\.com)/api/"
            r"webhooks/[0-9]{6,}/[A-Za-z0-9._-]{16,}",
            re.IGNORECASE,
        ),
    ),
    (
        "known-token-prefix",
        re.compile(
            r"(?:mct_[A-Za-z0-9_-]{16,}|github_pat_[A-Za-z0-9_]{20,}|"
            r"gh[pousr]_[A-Za-z0-9]{20,}|xox[baprs]-[A-Za-z0-9-]{10,}|"
            r"AKIA[0-9A-Z]{16}|sk_live_[A-Za-z0-9]{16,})"
        ),
    ),
    (
        "credential-in-url",
        re.compile(r"[A-Za-z][A-Za-z0-9+.-]*://[^\s/:]+:[^\s/@]+@"),
    ),
)

ASSIGNMENT_START = re.compile(
    r"(?ix)(?<![A-Za-z0-9_])(?:[\"']?)(?:"
    r"(?:[A-Za-z0-9]+[_-])*(?:pass(?:word)?|passwd|api[_-]?key|"
    r"client[_-]?secret|secret[_-]?key|webhook[_-]?url)"
    r"|(?:auth[_-]?|access[_-]?|refresh[_-]?|bearer[_-]?)?token"
    r")(?:[\"']?)"
    r"\s*[:=]\s*"
)

CREDENTIAL_URL = re.compile(
    r"[A-Za-z][A-Za-z0-9+.-]*://([^\s/:]+):([^\s/@]+)@"
)

SAFE_VALUE_MARKERS = (
    "{{",
    "}}",
    "${",
    "<redacted>",
    "<secret>",
    "<token>",
    "<password>",
    "{value}",
)

SAFE_VALUE_PREFIXES = (
    "os.getenv(", "os.environ", "environ.get(", "settings.",
    "get_secret(", "read_webhook_secret(", "secret(",
    "none", "null", "true", "false",
)


def _is_test_path(path: str) -> bool:
    parts = Path(path).parts
    return "tests" in parts or Path(path).name.startswith("test_")


def _is_unquoted_config_path(path: str) -> bool:
    candidate = Path(path)
    return (
        candidate.name.startswith(".env")
        or candidate.name.lower() in {"dockerfile", "containerfile"}
        or candidate.suffix.lower() in {
            ".env", ".yaml", ".yml", ".toml", ".ini", ".cfg",
            ".conf", ".properties",
        }
    )


def _assignment_is_safe(path: str, line: str) -> bool:
    match = ASSIGNMENT_START.search(line)
    if not match:
        return True
    # Test fixtures deliberately exercise password/token handling. Signature
    # rules above still detect realistic provider tokens, webhooks, and keys.
    if _is_test_path(path):
        return True
    remainder = line[match.end():].strip()
    if not remainder:
        return True
    quoted = remainder[0] in {'"', "'"}
    if quoted:
        quote = remainder[0]
        closing = remainder.find(quote, 1)
        value = remainder[1:closing if closing >= 0 else None].strip().lower()
        if closing >= 0:
            trailing = remainder[closing + 1:].lstrip()
            if trailing.startswith(("+", "%", ".format(")):
                return True
    else:
        # In dotenv syntax an unquoted # begins a comment only when whitespace
        # separates it from the value. A leading # can itself be the secret.
        value = re.split(r"\s+#", remainder, maxsplit=1)[0].strip().rstrip(',').lower()
    if not value:
        return True
    if any(marker in value for marker in SAFE_VALUE_MARKERS):
        return True
    if value.startswith(SAFE_VALUE_PREFIXES):
        return True
    # In normal source code, an unquoted right-hand side is an identifier,
    # function call, request field, or other runtime expression. Configuration
    # formats do permit literal unquoted credentials and remain strict.
    if not quoted and not _is_unquoted_config_path(path):
        return True
    return False


def scan_lines(items, *, include_assignments=True):
    findings = []
    for path, line_number, line in items:
        for rule, pattern in RULES:
            if pattern.search(line):
                if rule == "credential-in-url":
                    match = CREDENTIAL_URL.search(line)
                    if match and (
                        match.group(1).lower() in {"user", "admin", "username"}
                        and match.group(2).lower() in {"pass", "password"}
                    ):
                        continue
                findings.append(Finding(path, line_number, rule))
        if include_assignments and not _assignment_is_safe(path, line):
            findings.append(Finding(path, line_number, "hardcoded-credential"))
    return findings


def diff_lines(git_range=None):
    command = ["git", "diff"]
    if git_range:
        command.append(git_range)
    else:
        command.append("--cached")
    command.extend(["--no-color", "--unified=0", "--diff-filter=ACMR"])
    result = subprocess.run(command, check=True, capture_output=True, text=True)
    path = "unknown"
    new_line = 0
    for raw in result.stdout.splitlines():
        if raw.startswith("+++ b/"):
            path = raw[6:]
            continue
        if raw.startswith("@@"):
            match = re.search(r"\+(\d+)(?:,(\d+))?", raw)
            if match:
                new_line = int(match.group(1))
            continue
        if raw.startswith("+") and not raw.startswith("+++"):
            yield path, new_line, raw[1:]
            new_line += 1
        elif raw.startswith(" "):
            new_line += 1


def tracked_lines():
    result = subprocess.run(
        ["git", "ls-files", "-z"], check=True, capture_output=True
    )
    for encoded_path in result.stdout.split(b"\0"):
        if not encoded_path:
            continue
        path = encoded_path.decode("utf-8", "surrogateescape")
        try:
            data = Path(path).read_bytes()
        except (FileNotFoundError, PermissionError, IsADirectoryError):
            continue
        if b"\0" in data or len(data) > 2_000_000:
            continue
        text = data.decode("utf-8", "replace")
        for line_number, line in enumerate(text.splitlines(), 1):
            yield path, line_number, line


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--all-files", action="store_true")
    parser.add_argument("--git-range")
    args = parser.parse_args(argv)
    if args.all_files and args.git_range:
        parser.error("--all-files and --git-range are mutually exclusive")
    items = tracked_lines() if args.all_files else diff_lines(args.git_range)
    findings = scan_lines(items, include_assignments=not args.all_files)
    if findings:
        print("Potential credentials detected. Values are intentionally redacted:")
        for finding in findings:
            print(f"- {finding.path}:{finding.line} [{finding.rule}]")
        print("Move credentials to approved environment configuration before committing.")
        return 1
    print("QuestLog secret guard passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
