"""Runtime pins must cover the whole dependency closure the DMG installs.

The DMG builds its brain from the exact direct pins in pyproject.toml and
scripts/brain-lock.txt with pip --no-deps, then runs pip check. A transitive
dependency that is not also a direct pin therefore fails only when packaging
the DMG. This offline check walks the installed metadata for the DMG target
(macOS arm64, Python 3.13) and fails before a tag is cut.
"""

from __future__ import annotations

import re
import tomllib
from importlib.metadata import PackageNotFoundError, distribution
from pathlib import Path

from packaging.markers import Marker, default_environment

ROOT = Path(__file__).resolve().parent.parent
DMG_TARGET = {
    "python_version": "3.13",
    "python_full_version": "3.13.0",
    "implementation_version": "3.13.0",
    "implementation_name": "cpython",
    "platform_python_implementation": "CPython",
    "sys_platform": "darwin",
    "platform_system": "Darwin",
    "platform_machine": "arm64",
    "os_name": "posix",
}


def _normalise(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _runtime_pins() -> dict[str, str]:
    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    pins: dict[str, str] = {}
    for raw in data["project"]["dependencies"]:
        spec = raw.split(";", 1)[0].strip()
        match = re.fullmatch(r"([A-Za-z0-9_.-]+)==([A-Za-z0-9_.+-]+)", spec)
        assert match, f"dependency is not pinned exactly: {raw!r}"
        pins[_normalise(match.group(1))] = match.group(2)
    return pins


def test_dmg_dependency_closure_is_fully_pinned():
    pins = _runtime_pins()
    environment = default_environment() | DMG_TARGET
    missing: dict[str, str] = {}
    walked: set[str] = set()

    def walk(name: str) -> None:
        if name in walked:
            return
        walked.add(name)
        try:
            dist = distribution(name)
        except PackageNotFoundError:
            # A direct pin for another platform (for example pyobjc on Linux).
            return
        for raw in dist.requires or []:
            if "extra ==" in raw:
                continue
            requirement, _, marker = raw.partition(";")
            if marker and not Marker(marker.strip()).evaluate(environment):
                continue
            match = re.match(r"([A-Za-z0-9_.-]+)", requirement.strip())
            if not match:
                continue
            dep = _normalise(match.group(1))
            if dep not in pins:
                missing[dep] = f"{dist.metadata['Name']} {dist.version} requires {requirement.strip()}"
            walk(dep)

    for name in pins:
        walk(name)

    assert not missing, (
        "runtime dependencies missing an exact pin in pyproject.toml; the DMG "
        "installs direct pins with --no-deps and would fail pip check: "
        + "; ".join(f"{name}: {why}" for name, why in sorted(missing.items()))
    )
