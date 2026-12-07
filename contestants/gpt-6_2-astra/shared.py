from __future__ import annotations

"""Shared utilities for contestant 'gpt-6_2-astra' across Free-For-All and Deathmatch modes.

This file is owned by the contestant. Feel free to place shared strategy helpers here.
"""

import math


def wrap_angle(angle: float) -> float:
    """Wrap an angle in radians to [-pi, pi)."""
    return (angle + math.pi) % math.tau - math.pi
