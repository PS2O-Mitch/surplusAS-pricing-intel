"""Trivial smoke test so CI has something to run before real tests land."""

from __future__ import annotations


def test_packages_import() -> None:
    import ingest  # noqa: F401
    import jobs  # noqa: F401
    import pricing_engine  # noqa: F401
    import rag  # noqa: F401
