"""Small shared formatting helpers."""

from __future__ import annotations


def format_eta(seconds: float | int | None) -> str:
    """Format remaining seconds with floor-rounded units."""

    total = max(0, int(seconds or 0))
    if total < 60:
        return f"{total} s"
    minutes, secs = divmod(total, 60)
    if minutes < 60:
        return f"{minutes} min {secs} s" if secs else f"{minutes} min"
    hours, minutes = divmod(minutes, 60)
    if hours >= 24:
        days, hours = divmod(hours, 24)
        return f"{days} d {hours} h" if hours else f"{days} d"
    return f"{hours}h {minutes} min" if minutes else f"{hours}h"


def format_speed(pages_per_second: float | int | None) -> tuple[float, str]:
    """Pick pages/min for slow OCR so the number stays readable."""

    speed = max(0.0, float(pages_per_second or 0))
    if speed < 0.5:
        return speed * 60, "min"
    return speed, "s"
