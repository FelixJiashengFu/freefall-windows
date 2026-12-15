"""Native Windows 10/11 desktop companion application for Freefall."""

from __future__ import annotations

__all__ = ["main"]


def main() -> int:
    from .app import main as _main

    return _main()
