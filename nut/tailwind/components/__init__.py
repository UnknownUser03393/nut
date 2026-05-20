from __future__ import annotations

from typing import Callable, TypeVar


T = TypeVar("T", bound=Callable)


def component(func: T) -> T:
    """Marker decorator for reusable DSL component functions."""
    return func

