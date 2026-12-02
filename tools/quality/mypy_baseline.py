#!/usr/bin/env python
"""Run mypy and compare its diagnostics against a reviewed baseline (PK-02 / QA-12 / AC-03).

Usage:
    python tools/quality/mypy_baseline.py --baseline tests/quality/mypy-baseline.json \
        --report build/quality/mypy-report.json [--update] [-- paths...]

Behaviour
---------
* Runs ``mypy`` with the project configuration (``pyproject.toml [tool.mypy]``)
  as a subprocess of the *current* interpreter so the tool version is the one
  pinned in the environment.
* Normalises every diagnostic to a record:

      {"path": "<relative to repo root>", "code": "arg-type",
       "message": "<full normalised message>", "symbol": "<enclosing def/class or null>",
       "line": 12, "occurrences": 1}

  ``path`` uses ``/`` separators; ``message`` is mypy's text after ``error: ``
  without the trailing ``[code]``; ``symbol`` is the closest enclosing
  ``def``/``class`` name at that line (parsed from the source, ``null`` when
  unavailable). ``line`` is kept for orientation only and is **not** part of
  the match key, so formatting-only changes do not create noise.
* Matching key: ``(path, code, message)`` with multiplicity (``occurrences``);
  ``symbol`` and ``line`` are informational. A diagnostic that is not in the
  baseline is **new** and fails. A baseline record with more occurrences than
  observed is **fixed**; with ``--update`` the baseline is rewritten (fixed
  records removed), which must be reviewed in the same commit.
* Path moves: if a file was moved, provide ``--move-map OLD=NEW`` (repeatable).
  Records under ``OLD`` are re-keyed to ``NEW`` before comparison; a moved
  record that still cannot be matched counts as new.
* mypy's own failures (crash, bad config, ``error:`` lines without a ``[code]``)
  exit 2 and never pass silently.

* Diagnostic budget (``--max-occurrences N``, used by CI): the total number of
  observed diagnostics may not exceed ``N`` *even if every one is baselined*.
  The budget lives in the workflow, not in the JSON, so widening the baseline
  with ``--update`` can never make CI pass on its own. Lower the budget in the
  same commit that shrinks the baseline.
* ``--update`` refuses to write a baseline that exceeds the budget.

Exit codes: 0 pass, 1 new diagnostics / budget exceeded, 2 mypy/tool error.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

LINE_RE = re.compile(
    r"^(?P<path>[^:\n]+):(?P<line>\d+): error: (?P<message>.+?)\s+\[(?P<code>[a-z-]+)\]\s*$"
)
DEF_RE = re.compile(r"^\s*(?:async\s+)?(?:def|class)\s+([A-Za-z_][A-Za-z0-9_]*)")


def _symbol_at(path: Path, line: int) -> str | None:
    """Closest enclosing def/class name for ``line`` (1-based), else None."""

    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return None
    best: tuple[int, str] | None = None
    for idx, text in enumerate(lines, start=1):
        if idx > line:
            break
        match = DEF_RE.match(text)
        if match:
            indent = len(text) - len(text.lstrip())
            if best is None or indent <= best[0]:
                best = (indent, match.group(1))
            else:
                # A less-indented def after a deeper one closes the deeper scope.
                best = (indent, match.group(1))
    return best[1] if best else None


def run_mypy(targets: list[str], repo_root: Path) -> tuple[int, str, str]:
    # ``--no-incremental``: the incremental cache may suppress duplicate
    # diagnostics on warm runs, which would make the occurrence counts (and
    # therefore the baseline) non-reproducible.
    #
    # Package mode: ``mypy src/`` treats each file as module ``src.bt_api_base.x``
    # while the code imports ``bt_api_base.x``; every cross-module reference then
    # degrades to ``Any`` and whole categories of findings vanish. Passing the
    # package name with ``MYPYPATH=src`` keeps module identities consistent so
    # types are actually followed across modules.
    env = dict(os.environ, MYPYPATH=str(repo_root / "src"))
    package = (
        targets[0].rstrip("/").split("/")[-1] if targets and targets[0].endswith("/") else None
    )
    if package and (repo_root / "src" / package).is_dir() and len(targets) == 1:
        cmd = [sys.executable, "-m", "mypy", "--no-incremental", "-p", package]
    else:
        cmd = [sys.executable, "-m", "mypy", "--no-incremental", *targets]
    proc = subprocess.run(cmd, cwd=repo_root, capture_output=True, text=True, env=env)
    return proc.returncode, proc.stdout, proc.stderr


def parse_diagnostics(output: str, repo_root: Path) -> tuple[list[dict[str, Any]], list[str]]:
    records: list[dict[str, Any]] = []
    unclassified: list[str] = []
    for raw in output.splitlines():
        if not raw.strip():
            continue
        if raw.startswith("Found ") and "error" in raw and "files" in raw:
            continue  # summary line
        if raw.startswith("Success:"):
            continue
        match = LINE_RE.match(raw)
        if not match:
            # Anything else that looks like a problem is a tool failure, not a
            # diagnostic we can baseline.
            if "error:" in raw or raw.strip().startswith("mypy:"):
                unclassified.append(raw)
            continue
        path = Path(match.group("path"))
        try:
            rel = path.resolve().relative_to(repo_root.resolve()).as_posix()
        except (ValueError, OSError):
            rel = path.as_posix()
        line = int(match.group("line"))
        records.append(
            {
                "path": rel,
                "code": match.group("code"),
                "message": match.group("message").strip(),
                "symbol": _symbol_at(repo_root / rel, line) if (repo_root / rel).exists() else None,
                "line": line,
            }
        )
    return records, unclassified


def _key(record: dict[str, Any]) -> tuple[str, str, str]:
    # ``symbol`` is informational only: the enclosing-def heuristic is not
    # stable across small edits (decorators, comments), so it must not gate.
    return (record["path"], record["code"], record["message"])


def _aggregate(records: list[dict[str, Any]]) -> dict[tuple[str, str, str], dict[str, Any]]:
    out: dict[tuple[str, str, str], dict[str, Any]] = {}
    for record in records:
        key = _key(record)
        if key not in out:
            out[key] = {**record, "occurrences": 0}
        out[key]["occurrences"] += 1
        out[key]["line"] = min(out[key]["line"], record["line"])
    return out


def _baseline_index(baseline: list[dict[str, Any]]) -> dict[tuple[str, str, str], dict[str, Any]]:
    """Index committed baseline records by key, honouring their stored ``occurrences``."""

    out: dict[tuple[str, str, str], dict[str, Any]] = {}
    for record in baseline:
        key = _key(record)
        if key in out:
            out[key]["occurrences"] += record.get("occurrences", 1)
        else:
            out[key] = {**record, "occurrences": record.get("occurrences", 1)}
    return out


def compare(
    baseline: list[dict[str, Any]], observed: dict[tuple[str, str, str], dict[str, Any]]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    base = _baseline_index(baseline)
    new: list[dict[str, Any]] = []
    fixed: list[dict[str, Any]] = []
    matched: list[dict[str, Any]] = []
    for key, record in observed.items():
        expected = base.get(key)
        if expected is None:
            new.append(record)
            continue
        if record["occurrences"] > expected["occurrences"]:
            extra = {**record, "occurrences": record["occurrences"] - expected["occurrences"]}
            new.append(extra)
        else:
            matched.append(record)
    for key, expected in base.items():
        record = observed.get(key)
        if record is None:
            fixed.append(expected)
        elif record["occurrences"] < expected["occurrences"]:
            fixed.append(
                {**expected, "occurrences": expected["occurrences"] - record["occurrences"]}
            )
    return new, fixed, matched


def _load_baseline(path: Path) -> list[dict[str, Any]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    return data["diagnostics"] if isinstance(data, dict) else data


def _write_baseline(path: Path, records: list[dict[str, Any]], meta: dict[str, Any]) -> None:
    aggregated = sorted(
        _aggregate(records).values(), key=lambda r: (r["path"], r["line"], r["code"])
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "tool": meta.get("tool"),
                "python_version": meta.get("python_version"),
                "config": meta.get("config"),
                "generated_at": meta.get("generated_at"),
                "note": "Reviewed mypy diagnostics; new diagnostics fail CI. Regenerate with --update and review in the same commit.",
                "diagnostics": aggregated,
            },
            indent=2,
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="mypy baseline comparator")
    parser.add_argument("--baseline", required=True, type=Path)
    parser.add_argument("--report", type=Path, default=None)
    parser.add_argument(
        "--update",
        action="store_true",
        help="rewrite the baseline from the observed diagnostics (local tooling only; never in CI)",
    )
    parser.add_argument(
        "--max-occurrences",
        type=int,
        default=None,
        help="fail (exit 1) when the total number of observed diagnostics exceeds this budget, "
        "even if every one of them is baselined; keep the budget in CI so a widened baseline "
        "cannot silently pass",
    )
    parser.add_argument(
        "--move-map", action="append", default=[], help="OLD=NEW path re-key, repeatable"
    )
    parser.add_argument("--mypy-version", default=None, help="recorded in the baseline header")
    parser.add_argument("targets", nargs="*", default=["src/"])
    args = parser.parse_args(argv)

    repo_root = Path.cwd()
    move_map: dict[str, str] = {}
    for item in args.move_map:
        old, sep, new = item.partition("=")
        if not sep:
            print(f"bad --move-map {item!r}; expected OLD=NEW", file=sys.stderr)
            return 2
        move_map[old] = new

    returncode, stdout, stderr = run_mypy(args.targets, repo_root)
    if stderr.strip() and "error:" in stderr and not stdout.strip():
        print(stderr, file=sys.stderr)
        return 2
    records, unclassified = parse_diagnostics(stdout, repo_root)
    if unclassified:
        print("mypy produced unclassified output (tool error?):", file=sys.stderr)
        for line in unclassified[:20]:
            print("  " + line, file=sys.stderr)
        return 2
    if returncode not in (0, 1):
        print(f"mypy exited {returncode}", file=sys.stderr)
        if stderr.strip():
            print(stderr, file=sys.stderr)
        return 2

    for record in records:
        old = record["path"]
        if old in move_map:
            record["path"] = move_map[old]

    observed = _aggregate(records)
    try:
        mypy_version = (
            args.mypy_version
            or subprocess.check_output(
                [sys.executable, "-m", "mypy", "--version"], text=True
            ).strip()
        )
    except (OSError, subprocess.CalledProcessError):
        mypy_version = "unknown"
    meta = {
        "tool": mypy_version,
        "python_version": sys.version.split()[0],
        "config": "pyproject.toml [tool.mypy]",
        "generated_at": __import__("datetime")
        .datetime.now(__import__("datetime").timezone.utc)
        .isoformat(),
    }

    if args.update:
        total = sum(r["occurrences"] for r in observed.values())
        if args.max_occurrences is not None and total > args.max_occurrences:
            print(
                f"refusing to write baseline: {total} diagnostics exceed the budget "
                f"{args.max_occurrences}; fix the new diagnostics first",
                file=sys.stderr,
            )
            return 1
        _write_baseline(args.baseline, records, meta)
        print(f"baseline rewritten: {len(observed)} unique diagnostics -> {args.baseline}")
        return 0

    if not args.baseline.exists():
        print(f"baseline {args.baseline} missing; run with --update to create it", file=sys.stderr)
        return 2
    baseline = _load_baseline(args.baseline)
    new, fixed, matched = compare(baseline, observed)
    total = sum(r["occurrences"] for r in observed.values())
    over_budget = args.max_occurrences is not None and total > args.max_occurrences

    report = {
        "tool": mypy_version,
        "python_version": meta["python_version"],
        "observed_unique": len(observed),
        "observed_total": sum(r["occurrences"] for r in observed.values()),
        "baseline_unique": len({_key(r) for r in baseline}),
        "matched": len(matched),
        "new": new,
        "fixed": fixed,
        "budget": args.max_occurrences,
        "over_budget": over_budget,
    }
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(
            json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )

    for record in new:
        print(f"NEW  {record['path']}:{record['line']}: [{record['code']}] {record['message']}")
    for record in fixed:
        print(
            f"FIXED {record['path']}:{record['line']}: [{record['code']}] ({record['occurrences']} fewer)"
        )
    print(
        f"mypy baseline: matched={len(matched)} new={len(new)} fixed={len(fixed)} "
        f"({report['observed_total']} diagnostics in {report['observed_unique']} unique records)"
    )
    if over_budget:
        print(
            f"mypy diagnostic budget exceeded: {total} > {args.max_occurrences}; "
            "the baseline may only shrink -- fix diagnostics instead of widening it",
            file=sys.stderr,
        )
        return 1
    if new:
        print(
            "new mypy diagnostics are not allowed; fix them or review a baseline update in the same commit",
            file=sys.stderr,
        )
        return 1
    if fixed:
        print(
            f"note: {sum(r['occurrences'] for r in fixed)} baseline diagnostic(s) no longer occur; "
            "run tools/quality/mypy_baseline.py --update locally and commit the smaller baseline",
            file=sys.stderr,
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
