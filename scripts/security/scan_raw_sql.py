#!/usr/bin/env python3
"""Inventory direct SQL in Git-tracked and unignored source files."""

from __future__ import annotations

import argparse
import ast
from collections import Counter, defaultdict
import csv
from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tokenize
import warnings


# Require a query-shaped phrase rather than reporting every occurrence of
# words such as "update", "insert", or "select" in prose and templates.
SQL = re.compile(
    r"\b(?:"
    r"SELECT\s+(?:(?!;).){1,6000}?\s+FROM(?:\s+[`\[\w(]|\s*$)"
    r"|SELECT\s+(?:[01]|DATABASE\(\)|VERSION\(\))(?:\s*[;,)]|\s*$)"
    r"|INSERT(?:\s+OR\s+\w+|\s+IGNORE)?\s+INTO\s+"
    r"|REPLACE\s+INTO\s+|MERGE\s+INTO\s+"
    r"|UPDATE(?:\s+IGNORE)?\s+(?:(?!;).){1,500}?\s+SET\s+"
    r"|DELETE\s+FROM\s+|TRUNCATE\s+TABLE\s+"
    r"|(?:CREATE|ALTER|DROP|RENAME)\s+(?:(?:OR\s+REPLACE|TEMP(?:ORARY)?|UNIQUE)\s+)?"
    r"(?:TABLE|VIEW|INDEX|DATABASE|SCHEMA|TRIGGER|PROCEDURE|FUNCTION)\s+"
    r"|SHOW\s+(?:TABLES|COLUMNS|INDEX(?:ES)?|CREATE\s+TABLE)\b"
    r"|PRAGMA\s+[a-z_]\w*\s*(?:[=(]|$)"
    r"|EXPLAIN\s+(?:QUERY\s+PLAN\s+)?SELECT\b"
    r"|SET\s+(?:SESSION\s+|GLOBAL\s+)?(?:@{1,2}\w+|[a-z_]\w*)\s*="
    r"|(?:GRANT|REVOKE)\s+[a-z_,\s]+\s+ON\s+"
    r")",
    re.IGNORECASE | re.DOTALL,
)


@dataclass(frozen=True, order=True)
class Location:
    path: str
    line: int
    scope: str
    kind: str


def scope_for(path: Path) -> str:
    if 'vendor' in path.parts or 'node_modules' in path.parts:
        return 'vendor'
    if (set(path.parts) & {'test', 'tests', 'fixtures'} or path.name.startswith('test_')
            or path.stem.endswith(('_test', '.test', '.spec'))):
        return 'test'
    if path.suffix.lower() in {'.md', '.rst', '.patch', '.diff'} or 'docs' in path.parts:
        return 'documentation'
    if set(path.parts) & {'migrations', 'deploy', 'scripts'}:
        return 'operations'
    return 'application'


def sql_lines(source: str, *, first_line: int = 1):
    for match in SQL.finditer(source):
        yield first_line + source.count('\n', 0, match.start())


def python_locations(source: str, path: str, scope: str) -> set[Location]:
    with warnings.catch_warnings():
        # Python's warning formatting can display the source line.
        warnings.simplefilter('ignore', SyntaxWarning)
        tree = ast.parse(source, filename=path)
    nodes = list(ast.walk(tree))
    parents = {child: node for node in nodes for child in ast.iter_child_nodes(node)}
    names = {'sqlalchemy': set(), 'sql_text': set(), 'raw_sql': set()}
    for node in nodes:
        if isinstance(node, ast.Import):
            for item in node.names:
                if item.name == 'sqlalchemy' or item.name.startswith('sqlalchemy.'):
                    names['sqlalchemy'].add(item.asname or 'sqlalchemy')
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ''
            for item in node.names:
                if module.startswith('sqlalchemy') and item.name in {'text', 'TextClause'}:
                    names['sql_text'].add(item.asname or item.name)
                elif module.startswith('django.db.models') and item.name == 'RawSQL':
                    names['raw_sql'].add(item.asname or item.name)

    matches: set[Location] = set()
    literal_nodes = set()
    source_lines = source.splitlines(keepends=True)
    for node in nodes:
        if not isinstance(node, (ast.Constant, ast.JoinedStr)):
            continue
        if isinstance(parents.get(node), ast.JoinedStr):
            continue
        if isinstance(node, ast.JoinedStr):
            # Keep placeholders visible so interpolated table names are detectable.
            value = ''.join(part.value if isinstance(part, ast.Constant) else 'dynamic_value'
                            for part in node.values)
        elif isinstance(node.value, str):
            value = node.value
        else:
            continue
        if not SQL.search(value):
            continue
        # Token text retains physical line breaks. Decoding the literal would
        # turn an escaped newline into a line that doesn't exist in the file.
        lines = [node.lineno]
        if node.end_lineno > node.lineno:
            physical = ''.join(source_lines[node.lineno - 1:node.end_lineno])
            lines = list(sql_lines(physical, first_line=node.lineno)) or lines
        literal_nodes.add(node)
        kind = ('formatted-sql' if isinstance(node, ast.JoinedStr) or
                isinstance(parents.get(node), (ast.BinOp, ast.AugAssign)) else 'sql-text')
        matches.update(Location(path, line, scope, kind) for line in lines)

    for call in nodes:
        if not isinstance(call, ast.Call):
            continue
        fn = call.func
        if isinstance(fn, ast.Name):
            direct = fn.id in (names['sql_text'] | names['raw_sql'])
        elif isinstance(fn, ast.Attribute):
            if fn.attr not in {'exec_driver_sql', 'executescript', 'execute', 'executemany',
                               'text', 'TextClause', 'RawSQL', 'raw'}:
                continue
            receiver = ast.unparse(fn.value)
            root = receiver.split('.', 1)[0]
            # Generic .execute() is shared by SQLAlchemy expressions and raw
            # driver cursors. List unresolved driver calls as review candidates.
            driver_receiver = receiver.rsplit('.', 1)[-1] in {'cursor', 'cur', 'connection', 'conn'}
            direct = (fn.attr in {'exec_driver_sql', 'executescript'} or
                      fn.attr in {'execute', 'executemany'} and driver_receiver or
                      fn.attr in {'text', 'TextClause'} and root in names['sqlalchemy'] or
                      fn.attr == 'RawSQL' or
                      fn.attr == 'raw' and (receiver.endswith('.objects') or receiver == 'objects'))
        else:
            continue
        if not direct:
            continue
        argument = call.args[0] if call.args else next(
            (keyword.value for keyword in call.keywords if keyword.arg in {'sql', 'text', 'statement'}), None,
        )
        if argument is None:
            continue
        if not any(node in literal_nodes for node in ast.walk(argument)):
            matches.add(Location(path, call.lineno, scope, 'raw-api-review'))
    return matches


def tracked_paths(root: Path) -> list[str]:
    result = subprocess.run(
        ['git', '-C', str(root), 'ls-files', '-z', '--cached', '--others', '--exclude-standard'],
        check=True, capture_output=True,
    )
    return sorted({os.fsdecode(path) for path in result.stdout.split(b'\0') if path})


def scan(root: Path) -> dict[str, object]:
    files = tracked_paths(root)
    counts: Counter[str] = Counter()
    skipped: dict[str, list[str]] = defaultdict(list)
    matches: set[Location] = set()
    for path in files:
        file = root / path
        try:
            if not file.resolve().is_relative_to(root) or not stat.S_ISREG(file.lstat().st_mode):
                skipped['non_regular_or_outside'].append(path)
                continue
            scope = scope_for(file.relative_to(root))
            suffix = file.suffix.lower()
            if suffix == '.py':
                with tokenize.open(file) as handle:
                    source = handle.read()
                try:
                    matches.update(python_locations(source, path, scope))
                    counts['python_ast_files'] += 1
                except SyntaxError:
                    skipped['python_ast_unavailable_text_scanned'].append(path)
                    matches.update(Location(path, line, scope, 'sql-text') for line in sql_lines(source))
            else:
                data = file.read_bytes()
                if data.startswith((b'\xff\xfe', b'\xfe\xff')):
                    source = data.decode('utf-16')
                elif b'\0' in data:
                    skipped['binary_files'].append(path)
                    continue
                else:
                    source = data.decode('utf-8-sig')
                matches.update(Location(path, line, scope, 'sql-text') for line in sql_lines(source))
                if suffix == '.sql' and not SQL.search(source):
                    matches.add(Location(path, 1, scope, 'sql-file-review'))
                counts['other_text_files'] += 1
        except FileNotFoundError:
            skipped['missing_from_worktree'].append(path)
            continue
        except (OSError, UnicodeError, SyntaxError):
            skipped['unreadable_or_unsupported_encoding'].append(path)
            continue
        counts['text_files_scanned'] += 1

    locations = sorted(matches)
    return {
        'repository_paths': len(files),
        'coverage': dict(counts),
        'skipped_and_fallback_paths': dict(skipped),
        'locations_by_scope': dict(Counter(row.scope for row in locations)),
        'locations_by_kind': dict(Counter(row.kind for row in locations)),
        'locations': [asdict(row) for row in locations],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repo', type=Path, default=Path(__file__).resolve().parents[2])
    parser.add_argument('--format', choices=('json', 'csv'), default='json',
                        help='JSON includes coverage and skipped paths. CSV lists locations.')
    args = parser.parse_args()
    root = args.repo.resolve()
    if subprocess.run(['git', '-C', str(root), 'rev-parse', '--show-prefix'], check=True,
                      capture_output=True, text=True).stdout.strip():
        parser.error('--repo must be the Git repository root')
    report = scan(root)
    if args.format == 'csv':
        writer = csv.DictWriter(sys.stdout, fieldnames=('path', 'line', 'scope', 'kind'))
        writer.writeheader()
        writer.writerows(report['locations'])
    else:
        print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
