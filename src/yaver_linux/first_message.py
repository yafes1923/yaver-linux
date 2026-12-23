"""Loads what the first message needs while the user is still looking at the window.

The first message loaded 34 modules and compiled about 340 patterns on the UI thread: the window stood still for 0.4 s
on a two-core laptop. Nothing is decided or done here: the modules only define things, and the functions only sort a text.
"""
from __future__ import annotations

from collections.abc import Callable
from importlib import import_module
import logging
import time

MODULES = (
    "command_text", "local_router", "local_system", "local_answers", "path_intent", "request_shape", "memory_policy",
    "agent.continuation", "agent.local_fast_path", "agent.tab_ownership", "learning.local_skill_router",
    "network.ready_agenda", "network.latest_lookup", "motor.pilot",
)
SAMPLE = "Bilgisayarımın durumunu özetle ve bugünkü hava nasıl söyle"


def prepare(closed: Callable[[], bool], pause: float = 0.02) -> None:
    """For a background thread. The pauses leave the interpreter to the UI thread between two modules."""
    try:
        for name in MODULES:
            if closed():
                return
            import_module(f"yaver_linux.{name}")
            time.sleep(pause)
        from .actions.catalog import recognize
        from .intents import network_intent
        from .local_router import classify_local_capability
        from .local_system import classify_local_query
        for sort in (network_intent, recognize, classify_local_query, classify_local_capability):
            if closed():
                return
            sort(SAMPLE)
            time.sleep(pause)
    except Exception:  # the first message loads it itself, as before
        logging.getLogger(__name__).warning("İlk ileti hazırlığı tamamlanamadı", exc_info=True)
