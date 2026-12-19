"""Compatibility facade for the modular ``wiki_desk.ingest`` package."""

from __future__ import annotations

from .ingest import execute_inbox_ingest, plan_inbox_ingest, resolve_default_wiki

__all__ = [
    "execute_inbox_ingest",
    "plan_inbox_ingest",
    "resolve_default_wiki",
]
