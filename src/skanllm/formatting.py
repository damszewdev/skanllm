"""Small shared formatting helpers."""

from __future__ import annotations

import math


def format_eta(seconds: float | int | None) -> str:
    """Format remaining seconds with floor-rounded units.

    50 s, 15 min 30 s, 1h 15 min.
    """

    total = max(0, math.floor(float(seconds or 0)))
    if total < 60:
        return f"{total} s"
    minutes, secs = divmod(total, 60)
    if minutes < 60:
        return f"{minutes} min {secs} s" if secs else f"{minutes} min"
    hours, minutes = divmod(minutes, 60)
    return f"{hours}h {minutes} min" if minutes else f"{hours}h"
