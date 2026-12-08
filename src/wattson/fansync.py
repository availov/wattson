"""Synchronous speed: both fans follow the hotter of the CPU and the GPU.

The firmware drives each fan by the temperature of its own chip, so a hot
CPU leaves the GPU fan slow even though their heatsinks are connected. Here
the speed the curve gives for the hotter chip becomes the minimum for both
fans. The curve itself stays in force, so a fan never gets slower than it.

At the same % the two fans may turn at different rpm. Where the difference
is known, the GPU fan gets its own % to turn as fast as the CPU fan.
"""

from __future__ import annotations

import math
import time
from collections import deque
from itertools import count
from statistics import median
from typing import NoReturn

from . import core, power

TICK_SECONDS = 3
MEDIAN_TICKS = 5        # 15 seconds: a short peak must not rev the fans up
GPU_TICKS = 10          # 30 seconds: asked more often, the card may never fall asleep
STEP_PCT = 10           # coarse steps keep the curve from being rewritten all the time
HYSTERESIS = 4          # °C to cool down by before the fans slow down

# Board -> (share, shift): the GPU fan at N * share + shift % turns as fast as
# the CPU fan at N %. Comes from the rpm of both fans measured at 20-100 %.
GPU_MATCH = {'FX707VV4': (0.857, -6.3)}
RELEASE_PCT = 95        # from here on each fan runs as fast as it can
GPU_STOP_PCT = 10       # the GPU fan of FX707VV4 stands still at this speed
GPU_START_TICKS = 5     # 15 seconds: a fan that is able to start has done it by then


def curve_speed(points: list[tuple[int, int]], temp: float) -> int:
    """Speed the curve gives at a temperature, in %, rounded up to ``STEP_PCT``.

    :param points: the curve, (°C, %) in rising order.
    :param temp: temperature in °C.
    """
    below = [point for point in points if point[0] <= temp]
    above = [point for point in points if point[0] > temp]
    if not below:
        speed = points[0][1]
    elif not above:
        speed = points[-1][1]
    else:
        (low_temp, low_speed), (high_temp, high_speed) = below[-1], above[0]
        share = (temp - low_temp) / (high_temp - low_temp)
        speed = low_speed + (high_speed - low_speed) * share
    return math.ceil(speed / STEP_PCT) * STEP_PCT


def next_speed(current: int, points: list[tuple[int, int]], temp: float) -> int:
    """Minimum speed of both fans: rises at once, falls after ``HYSTERESIS``.

    :param current: minimum speed in force, in %.
    :param points: the curve, (°C, %) in rising order.
    :param temp: temperature of the hotter chip in °C.
    """
    return max(curve_speed(points, temp),
               min(current, curve_speed(points, temp + HYSTERESIS)))


class GpuFan:
    """Picks the % at which the GPU fan turns as fast as the CPU fan."""

    def __init__(self, match: tuple[float, float] | None) -> None:
        """Start with the slowest speed the fan may be able to turn at.

        :param match: value from ``GPU_MATCH``, None to run both fans at the same %.
        """
        self._match = match
        self._slowest = GPU_STOP_PCT
        self._stopped_ticks = 0

    def speed(self, cpu_speed: int) -> int:
        """Speed of the GPU fan in %.

        :param cpu_speed: speed of the CPU fan in %.
        """
        if self._match is None or cpu_speed >= RELEASE_PCT:
            return cpu_speed
        share, shift = self._match
        return min(cpu_speed, max(self._slowest, round(cpu_speed * share + shift)))

    def keep_turning(self, cpu_speed: int, rpm: int | None) -> None:
        """Raise the slowest speed when the fan has stopped at it.

        :param cpu_speed: speed of the CPU fan in %.
        :param rpm: current speed of the GPU fan, None when not reported.
        """
        stopped = rpm == 0 and cpu_speed > GPU_STOP_PCT
        self._stopped_ticks = self._stopped_ticks + 1 if stopped else 0
        if self._stopped_ticks == GPU_START_TICKS:
            self._slowest = min(100, self._slowest + 2)
            self._stopped_ticks = 0


def _gpu_temp() -> float | None:
    """Temperature of the discrete card, None while it sleeps.

    A sleeping card is cold, and asking for its temperature would wake it up.
    """
    discrete = power.discrete_gpu()
    if discrete is None or discrete[1] != 'active':
        return None
    return power.nvidia_query('temperature.gpu')


def run() -> NoReturn:
    """Keep both fans in step until the service is stopped. Needs root."""
    cpu_temps: deque[int] = deque(maxlen=MEDIAN_TICKS)
    gpu_temp = None
    speed = 0
    gpu_fan = GpuFan(GPU_MATCH.get(core.board_name()))
    for tick in count():
        config = core.load_config()
        cpu_temps.append(core.read_cpu_temp())
        if tick % GPU_TICKS == 0:
            gpu_temp = _gpu_temp()
        hottest = max(median(cpu_temps), gpu_temp or 0)
        speed = next_speed(speed, config.points, hottest)
        floor = max(config.floor_pct, speed)
        gpu_fan.keep_turning(floor, dict(core.read_fans()).get('gpu_fan'))
        gpu_points = [(temp, gpu_fan.speed(pct)) for temp, pct in config.points]
        core.apply_curve(floor, config.points, fans=(core.CPU_FAN,))
        core.apply_curve(gpu_fan.speed(floor), gpu_points, fans=(core.GPU_FAN,))
        time.sleep(TICK_SECONDS)
