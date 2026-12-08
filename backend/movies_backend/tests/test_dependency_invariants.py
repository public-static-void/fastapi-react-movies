#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
Summary       : Lock/export consistency invariant.

`poetry.lock` is the source of truth; the committed requirements files are
derived exports and are the surface CI and Docker install from. An edit that
lands on one side only leaves the pair self-contradictory, so this module
fails on any pin where an export and the lock disagree.

Parsing is standard-library only and offline: no network call, no Poetry
invocation, no resolver run.
"""

import re
import tomllib
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]

# Poetry's export writes `name==version ; marker \` and puts the hashes on
# indented `--hash` continuation lines, so the version must stop before the
# marker and the continuation.
_PIN = re.compile(
    r"^(?P<name>[A-Za-z0-9][A-Za-z0-9._-]*)==(?P<version>[^\s;\\]+)"
)


def parse_lock_versions(lock_text: str) -> dict[str, str]:
    """Return the name-to-version map `poetry.lock` pins."""
    packages = tomllib.loads(lock_text).get("package", [])
    return {package["name"]: package["version"] for package in packages}


def parse_export_pins(export_text: str) -> dict[str, str]:
    """Return the name-to-version map a hashed export pins."""
    pins: dict[str, str] = {}
    for line in export_text.splitlines():
        candidate = line.strip()
        if not candidate or candidate.startswith(("--", "#")):
            continue
        match = _PIN.match(candidate)
        if match is not None:
            pins[match.group("name")] = match.group("version")
    return pins


def find_mismatches(
    lock_text: str,
    export_text: str,
    *,
    require_complete_export: bool = True,
) -> list[str]:
    """Report every pin where the export and the lock disagree.

    Both directions are reported: an export behind the lock, an export ahead
    of the lock, an export pin the lock never resolved, and a lock package
    the export never carries. `require_complete_export` is on for the dev
    export, which covers every lock group; the main-only export is a
    legitimate subset and turns it off.
    """
    locked = parse_lock_versions(lock_text)
    pinned = parse_export_pins(export_text)
    problems: list[str] = []
    for name in sorted(pinned):
        version = pinned[name]
        if name not in locked:
            problems.append(
                f"{name}=={version} is exported but absent from the lock"
            )
        elif locked[name] != version:
            problems.append(
                f"{name}: lock pins {locked[name]}, export pins {version}"
            )
    if require_complete_export:
        for name in sorted(set(locked) - set(pinned)):
            problems.append(
                f"{name}: pinned in the lock but absent from the export"
            )
    return problems


def _lock_text(**versions: str) -> str:
    """Build a minimal poetry.lock carrying the given pins."""
    return "\n".join(
        f'[[package]]\nname = "{name}"\nversion = "{version}"\n'
        for name, version in versions.items()
    )


def _committed_text(name: str) -> str:
    """Read one committed backend dependency file."""
    return (BACKEND_ROOT / name).read_text(encoding="utf-8")


def test_lock_parser_reads_every_package_block():
    """Each package block contributes exactly one pin."""
    assert parse_lock_versions(
        _lock_text(filelock="4.3.3", anyio="4.16.0")
    ) == {"anyio": "4.16.0", "filelock": "4.3.3"}


def test_markers_and_hashes_do_not_leak_into_the_version():
    """A marker plus hash continuations still parses to the bare version."""
    export = (
        'filelock==4.3.3 ; python_version >= "3.12" \\\n'
        "    --hash=sha256:aaaa \\\n"
        "    --hash=sha256:bbbb\n"
    )
    assert parse_export_pins(export) == {"filelock": "4.3.3"}


def test_directive_and_blank_lines_carry_no_pin():
    """Index directives and blank lines are skipped, not parsed."""
    export = "--index-url https://pypi.org/simple\n\nanyio==4.16.0\n"
    assert parse_export_pins(export) == {"anyio": "4.16.0"}


def test_export_lagging_the_lock_is_reported():
    """An export behind the lock is drift."""
    problems = find_mismatches(
        _lock_text(filelock="4.3.3"), "filelock==4.2.10\n"
    )
    assert len(problems) == 1
    assert "filelock" in problems[0]
    assert "4.3.3" in problems[0] and "4.2.10" in problems[0]


def test_export_ahead_of_the_lock_is_reported():
    """An export ahead of the lock is drift too."""
    problems = find_mismatches(
        _lock_text(filelock="4.3.0"), "filelock==9.9.9\n"
    )
    assert len(problems) == 1
    assert "filelock" in problems[0]
    assert "4.3.0" in problems[0] and "9.9.9" in problems[0]


def test_pin_absent_from_lock_is_reported():
    """An export pin the lock never resolved is drift."""
    problems = find_mismatches(_lock_text(), "ghost==1.0.0\n")
    assert len(problems) == 1
    assert "ghost" in problems[0]


def test_lock_package_missing_from_export_is_reported():
    """A lock package the export never carries is drift."""
    problems = find_mismatches(
        _lock_text(filelock="4.3.3", anyio="4.16.0"), "anyio==4.16.0\n"
    )
    assert len(problems) == 1
    assert "filelock" in problems[0]


def test_matching_pair_reports_nothing():
    """A pair derived from the same lock is clean."""
    problems = find_mismatches(
        _lock_text(filelock="4.3.3", anyio="4.16.0"),
        "anyio==4.16.0\nfilelock==4.3.3\n",
    )
    assert not problems, problems


def test_drift_on_the_committed_export_is_caught():
    """Replaying an export-only edit on the committed pair trips it."""
    lock = _committed_text("poetry.lock")
    export = _committed_text("requirements-dev.txt")
    locked = parse_lock_versions(lock)
    assert "filelock" in locked
    drifted = export.replace(
        f"filelock=={locked['filelock']}", "filelock==9.9.9", 1
    )
    problems = find_mismatches(lock, drifted)
    assert len(problems) == 1
    assert "filelock" in problems[0]


def test_committed_dev_export_is_reconciled():
    """The committed dev export is derived from the committed lock."""
    problems = find_mismatches(
        _committed_text("poetry.lock"),
        _committed_text("requirements-dev.txt"),
    )
    assert not problems, problems


def test_committed_main_export_is_reconciled():
    """The committed main export is a clean subset of the lock."""
    problems = find_mismatches(
        _committed_text("poetry.lock"),
        _committed_text("requirements.txt"),
        require_complete_export=False,
    )
    assert not problems, problems
