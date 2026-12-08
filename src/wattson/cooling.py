"""Cooling check: does the heat still get away from the CPU.

Every core is loaded for a minute while the power of the CPU is measured.
A CPU at its temperature limit slows down until it makes only as much heat
as the cooling takes away, so the watts measured there show how good the
cooling is.

The moment the watts get low tells what is wrong. Dried out thermal paste
holds the heat back at once, while the heatsink is still cold. Dust and
blocked vents show up later, when the heatsink has warmed up.
"""

from __future__ import annotations

import hashlib
import os
import threading
import time
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from typing import Iterator

from . import core, power
from .i18n import translate

SAMPLE_SECONDS = 5
SAMPLE_COUNT = 12
TEST_SECONDS = SAMPLE_SECONDS * SAMPLE_COUNT
STEADY_SAMPLES = 4          # the last 20 seconds, the heatsink is warm by then
THROTTLED_SHARE = 0.1       # part of a sample spent slowed down by the heat
# A rule of thumb: the part of the allowed power a healthy laptop keeps up
ENOUGH_SHARE = 0.75
# hashlib releases the GIL on large blocks only, otherwise one core would be busy
HASH_BLOCK = bytes(256 * 1024)

VERDICT_GOOD = 'good'
VERDICT_PASTE = 'paste'
VERDICT_HEATSINK = 'heatsink'
VERDICT_UNKNOWN = 'unknown'


@dataclass
class Sample:
    """Readings over one interval of the test."""

    second: int             # end of the interval, counted from the start
    watts: float            # average over the interval
    temp: int | None
    rpm: int | None         # the fastest fan
    throttled: bool         # the CPU was slowed down by the heat

    def cells(self) -> tuple[str, ...]:
        """Row of the table, in the order of :func:`column_titles`."""
        return (
            translate('{value} s', value=self.second),
            translate('{value:.1f} W', value=self.watts),
            '-' if self.temp is None else translate('{value} °C', value=self.temp),
            '-' if self.rpm is None else translate('{rpm} rpm', rpm=self.rpm),
        )


@dataclass
class Report:
    """Result of the test."""

    limit_watts: float      # what the laptop allows the CPU to draw
    samples: list[Sample] = field(default_factory=list)

    @property
    def start_watts(self) -> float:
        """Power while the heatsink is still cold."""
        return self.samples[0].watts

    @property
    def steady_watts(self) -> float:
        """Power once the heatsink has warmed up."""
        tail = self.samples[-STEADY_SAMPLES:]
        return sum(sample.watts for sample in tail) / len(tail)

    @property
    def verdict(self) -> str:
        """One of the ``VERDICT_*`` identifiers."""
        enough = self.limit_watts * ENOUGH_SHARE
        if self.samples[0].throttled and self.start_watts < enough:
            return VERDICT_PASTE
        if self.steady_watts >= enough:
            return VERDICT_GOOD
        if any(sample.throttled for sample in self.samples[-STEADY_SAMPLES:]):
            return VERDICT_HEATSINK
        return VERDICT_UNKNOWN

    def summary(self) -> str:
        """The verdict in one line."""
        return {
            VERDICT_GOOD: translate('The cooling is fine'),
            VERDICT_PASTE: translate('The thermal paste has probably dried out'),
            VERDICT_HEATSINK: translate('The heatsink does not get rid of the heat'),
            VERDICT_UNKNOWN: translate('No verdict: the CPU did not get hot enough'),
        }[self.verdict]

    def advice(self) -> str:
        """What to do about the verdict."""
        return {
            VERDICT_GOOD: translate('There is no need to replace the thermal paste or to '
                                    'clean out the dust.'),
            VERDICT_PASTE: translate('The CPU overheats in the first seconds, while the '
                                     'heatsink is still cold, so the heat does not get '
                                     'through to it. Replace the thermal paste.'),
            VERDICT_HEATSINK: translate('The start is fine, then the heatsink warms up and '
                                        'stays hot. Clean the dust out of the fans and the '
                                        'heatsink, and keep the vents clear.'),
            VERDICT_UNKNOWN: translate('Something else limited its power. Plug in the '
                                       'adapter, switch to the performance profile and '
                                       'try again.'),
        }[self.verdict]

    def numbers(self) -> str:
        """The measured power next to the allowed one."""
        return translate(
            'CPU power: {start:.0f} W at the start, {steady:.0f} W at the end, '
            'the laptop allows {limit:.0f} W.',
            start=self.start_watts, steady=self.steady_watts, limit=self.limit_watts,
        )

    def to_dict(self) -> dict:
        """Payload for JSON, :func:`report_from_dict` reads it back."""
        return {'verdict': self.verdict, **asdict(self)}


def report_from_dict(data: dict) -> Report:
    """Back from JSON - this is how the GUI takes a report from a root run.

    :param data: payload produced by :meth:`Report.to_dict`.
    """
    return Report(limit_watts=data['limit_watts'],
                  samples=[Sample(**raw) for raw in data['samples']])


def column_titles() -> tuple[str, ...]:
    """Titles of the table with the samples."""
    return (translate('Time'), translate('CPU power'), translate('Temperature'),
            translate('Fan'))


def supported() -> bool:
    """Does the CPU report what the test needs? Only Intel does."""
    return core.read_power_limit() is not None and core.read_throttle_ms() is not None


def _burn(stop: threading.Event) -> None:
    while not stop.is_set():
        hashlib.sha512(HASH_BLOCK)


@contextmanager
def _full_load() -> Iterator[None]:
    """Keep every core busy inside the ``with`` block."""
    stop = threading.Event()
    for _ in range(os.cpu_count() or 1):
        threading.Thread(target=_burn, args=(stop,), daemon=True).start()
    try:
        yield
    finally:
        stop.set()


def _counters() -> tuple[float, int | None, int | None]:
    return time.monotonic(), power.rapl_snapshot(), core.read_throttle_ms()


def measure() -> Report:
    """Run the test as root. Blocks for ``TEST_SECONDS``."""
    if not supported():
        raise core.HardwareError(translate(
            'the cooling check needs an Intel CPU that reports its power limit'))

    report = Report(limit_watts=core.read_power_limit())
    with _full_load():
        time_before, energy_before, throttle_before = _counters()
        for number in range(1, SAMPLE_COUNT + 1):
            time.sleep(SAMPLE_SECONDS)
            time_after, energy_after, throttle_after = _counters()
            elapsed = time_after - time_before
            throttled_seconds = (throttle_after - throttle_before) / 1000
            report.samples.append(Sample(
                second=number * SAMPLE_SECONDS,
                watts=power.rapl_watts(energy_before, energy_after, elapsed),
                temp=core.read_cpu_temp(),
                rpm=max((rpm for _label, rpm in core.read_fans()), default=None),
                throttled=throttled_seconds / elapsed >= THROTTLED_SHARE,
            ))
            time_before, energy_before, throttle_before = (
                time_after, energy_after, throttle_after)
    return report
