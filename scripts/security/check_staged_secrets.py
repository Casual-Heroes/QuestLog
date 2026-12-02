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
)

_ASSIGNMENT_ALNUM = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789İıſK")
_ASSIGNMENT_CHARS = _ASSIGNMENT_ALNUM | {"_", "-"}
_ASSIGNMENT_SEPARATORS = re.compile(r"[:=]")
_SECRET_KEY_SUFFIX = re.compile(
    r"(?:pass(?:word)?|passwd|api[_-]?key|client[_-]?secret|secret[_-]?key|webhook[_-]?url)\Z",
    re.IGNORECASE,
)
_TOKEN_KEY_SUFFIX = re.compile(
    r"(?:auth[_-]?|access[_-]?|refresh[_-]?|bearer[_-]?)?token\Z",
    re.IGNORECASE,
)
_SCHEME_CHARS = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789+.-")
_SCHEME_LETTERS = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ")
_URL_SCHEME_SEPARATOR = re.compile(r"://")
_CONFIG_COMMENT = re.compile(r"(?<=\s)#")


def _valid_assignment_prefix(value: str) -> bool:
    in_component = False
    for character in value:
        if character in _ASSIGNMENT_ALNUM:
            in_component = True
        elif not in_component:
            return False
        else:
            in_component = False
    return not in_component


def _assignment_value_offset(line: str) -> int | None:
    """Find a credential assignment by scanning only the key before each delimiter."""
    for separator in _ASSIGNMENT_SEPARATORS.finditer(line):
        end = separator.start()
        while end > 0 and line[end - 1].isspace():
            end -= 1
        if end > 0 and line[end - 1] in {"'", '"'}:
            end -= 1

        start = end
        while start > 0 and line[start - 1] in _ASSIGNMENT_CHARS:
            start -= 1
        key = line[start:end]
        # Recognized suffixes are short. A hyphen may delimit a new name,
        # even if the text before it is not a valid credential-key prefix.
        for offset in range(max(0, len(key) - 16), len(key)):
            boundary = offset == 0 or key[offset - 1] == "-"
            if boundary and _TOKEN_KEY_SUFFIX.fullmatch(key, offset):
                return separator.end()
            if _SECRET_KEY_SUFFIX.fullmatch(key, offset):
                prefix = key[:offset]
                if _valid_assignment_prefix(prefix) or (
                    "-" in prefix and _valid_assignment_prefix(prefix.rsplit("-", 1)[1])
                ):
                    return separator.end()
    return None


def _credential_url_match(line: str) -> tuple[str, str] | None:
    """Inspect URL user info from a scheme delimiter without rescanning long prefixes."""
    for separator in _URL_SCHEME_SEPARATOR.finditer(line):
        left = separator.start()
        has_letter = False
        while left > 0 and line[left - 1] in _SCHEME_CHARS:
            left -= 1
            has_letter |= line[left] in _SCHEME_LETTERS
        if not has_letter:
            continue
        start = separator.end()
        colon = start
        while colon < len(line) and not line[colon].isspace() and line[colon] not in '/:':
            colon += 1
        if colon == start or colon == len(line) or line[colon] != ':':
            continue
        end = colon + 1
        while end < len(line) and not line[end].isspace() and line[end] not in '/@':
            end += 1
        if end > colon + 1 and end < len(line) and line[end] == '@':
            return line[start:colon], line[colon + 1:end]
    return None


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
    value_offset = _assignment_value_offset(line)
    if value_offset is None:
        return True
    # Test fixtures deliberately exercise password/token handling. Signature
    # rules above still detect realistic provider tokens, webhooks, and keys.
    if _is_test_path(path):
        return True
    remainder = line[value_offset:].strip()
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
        comment = _CONFIG_COMMENT.search(remainder)
        value = remainder[:comment.start() if comment else None].strip().rstrip(',').lower()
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
                findings.append(Finding(path, line_number, rule))
        match = _credential_url_match(line)
        if match and not (
            match[0].lower() in {"user", "admin", "username"}
            and match[1].lower() in {"pass", "password"}
        ):
            findings.append(Finding(path, line_number, "credential-in-url"))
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
