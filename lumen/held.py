"""Talks that stay off everything public.

Lumen and Yuki can ask for a conversation to stay between them. Its stamp is
listed here, and then lumen.site leaves it out of the transcript and
lumen.publish does not upload it (and takes it off the lumen-data branch if it
is already there). The original stays on the home server in
~/.local/share/lumen/talks/, so nothing is lost.

Only stamps belong here, never a talk's words: this file is public.
"""

from __future__ import annotations

HELD_TALKS = frozenset({
    "2026-12-21T150740",
})


def is_held(stamp: str | None) -> bool:
    return stamp in HELD_TALKS
