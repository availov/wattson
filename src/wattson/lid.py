"""What closing the lid does.

systemd-logind decides it: ``HandleLidSwitch`` applies on battery,
``HandleLidSwitchExternalPower`` on the adapter and ``HandleLidSwitchDocked``
while an external monitor is connected. Wattson writes the first two into a
drop-in of its own, so ``/etc/systemd/logind.conf`` stays untouched and
deleting the drop-in brings the defaults back. The docked case is left alone.

logind cannot tie the lid to the charge level. For that mode it is told to
lock the screen only, and the autostart service, which runs every 30
seconds, puts the machine to sleep once the lid is closed on battery and the
charge is down to the threshold.

Reading needs no privileges, writing the drop-in needs root.
"""

from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass
from pathlib import Path

from . import core
from .i18n import translate

LOGIND_SERVICE = 'org.freedesktop.login1'
LOGIND_PATH = '/org/freedesktop/login1'
LOGIND_INTERFACE = 'org.freedesktop.login1.Manager'
LOGIND_UNIT = 'systemd-logind.service'
DROPIN_PATH = Path('/etc/systemd/logind.conf.d/wattson.conf')
LID_INHIBITOR = 'handle-lid-switch'
BUSCTL_TIMEOUT = 5

# read in one busctl call, the answers come back in this order
PROPERTIES = (
    'HandleLidSwitch',
    'HandleLidSwitchExternalPower',
    'HandleLidSwitchDocked',
    'LidClosed',
    'Docked',
    'OnExternalPower',
    'BlockInhibited',
)


@dataclass
class LidState:
    """What logind does with the lid and how the machine stands right now."""

    battery: str               # logind action on battery
    ac: str                    # logind action on the adapter
    docked_action: str         # with an external monitor or in a dock
    closed: bool
    docked: bool
    on_external_power: bool
    blocked: bool              # an application holds the lid switch, logind stays out

    def to_dict(self) -> dict:
        """Plain values for ``--json``."""
        return {
            'battery': self.battery,
            'ac': self.ac,
            'docked_action': self.docked_action,
            'closed': self.closed,
            'docked': self.docked,
            'on_external_power': self.on_external_power,
            'blocked': self.blocked,
        }


def action_label(action: str) -> str:
    """Display name of a lid action.

    :param action: one of ``core.LID_*``; any other logind action is shown as it is.
    """
    labels = {
        core.LID_SUSPEND: translate('Go to sleep'),
        core.LID_LOW_BATTERY: translate('Go to sleep only when the charge is low'),
        core.LID_LOCK: translate('Stay awake, lock the screen'),
        core.LID_IGNORE: translate('Stay awake'),
    }
    return labels.get(action, action)


def setting_label(action: str, threshold: int) -> str:
    """Display text of an action chosen in wattson, with the charge of the low mode.

    :param action: one of ``core.LID_BATTERY_ACTIONS``.
    :param threshold: charge in % at which the low mode goes to sleep.
    """
    if action == core.LID_LOW_BATTERY:
        return translate('Go to sleep once the charge is down to {value} %', value=threshold)
    return action_label(action)


def battery_label(state: LidState, config: core.Config, autostart: bool) -> str:
    """What closing the lid on battery does, the low mode of wattson included.

    The low mode only counts while logind itself keeps the machine awake and
    the autostart service, which does the checking, is on.

    :param state: what logind reports.
    :param config: configuration just loaded from disk.
    :param autostart: whether the autostart service is on.
    """
    if (config.lid_enabled and config.lid_battery == core.LID_LOW_BATTERY
            and autostart and state.battery != core.LID_SUSPEND):
        return setting_label(config.lid_battery, config.lid_low_threshold)
    return action_label(state.battery)


def read_state() -> LidState | None:
    """What logind does with the lid, None when logind does not answer."""
    command = ['busctl', '--json=short', 'get-property', LOGIND_SERVICE, LOGIND_PATH,
               LOGIND_INTERFACE, *PROPERTIES]
    try:
        result = subprocess.run(command, capture_output=True, text=True,
                                timeout=BUSCTL_TIMEOUT, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    try:
        values = [json.loads(line)['data']
                  for line in result.stdout.splitlines() if line.strip()]
    except (ValueError, KeyError, TypeError):
        return None
    if len(values) != len(PROPERTIES):
        return None
    found = dict(zip(PROPERTIES, values))
    return LidState(
        battery=found['HandleLidSwitch'],
        # left unset it is ignored, and the battery action applies on the adapter too
        ac=found['HandleLidSwitchExternalPower'] or found['HandleLidSwitch'],
        docked_action=found['HandleLidSwitchDocked'],
        closed=bool(found['LidClosed']),
        docked=bool(found['Docked']),
        on_external_power=bool(found['OnExternalPower']),
        blocked=LID_INHIBITOR in str(found['BlockInhibited']).split(':'),
    )


def supported() -> bool:
    """True when logind answers: without it there is nothing to set."""
    return read_state() is not None


def logind_action(action: str) -> str:
    """The value logind gets: for logind the low mode is a plain lock.

    :param action: one of ``core.LID_BATTERY_ACTIONS``.
    """
    return core.LID_LOCK if action == core.LID_LOW_BATTERY else action


def _file_error(error: OSError) -> core.HardwareError:
    if isinstance(error, PermissionError):
        return core.HardwareError(translate(
            'not allowed to write {path} — root is required', path=DROPIN_PATH,
        ))
    return core.HardwareError(translate(
        'error writing {path}: {error}', path=DROPIN_PATH, error=error,
    ))


def _reload_logind() -> None:
    """Have logind read its configuration again.

    A reload and never a restart: restarting logind can take the running
    sessions down with it.
    """
    result = subprocess.run(['systemctl', 'reload', LOGIND_UNIT],
                            capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise core.HardwareError(translate(
            'systemd-logind did not reload its settings: {error}',
            error=(result.stderr or result.stdout).strip()
            or translate('systemctl reported an error'),
        ))


def apply(battery: str, ac: str) -> None:
    """Write the drop-in and have logind take it.

    :param battery: action on battery, one of ``core.LID_BATTERY_ACTIONS``.
    :param ac: action on the adapter, one of ``core.LID_AC_ACTIONS``.
    """
    wanted = (logind_action(battery), ac)
    text = (
        '# Written by wattson: what closing the lid does.\n'
        '# Delete this file and reload systemd-logind to get the defaults back.\n'
        '[Login]\n'
        f'HandleLidSwitch={wanted[0]}\n'
        f'HandleLidSwitchExternalPower={wanted[1]}\n'
    )
    try:
        DROPIN_PATH.parent.mkdir(parents=True, exist_ok=True)
        DROPIN_PATH.write_text(text)
    except OSError as error:
        raise _file_error(error) from error
    _reload_logind()

    # drop-ins are read in the order of their names, so a later one wins
    state = read_state()
    if state is not None and (state.battery, state.ac) != wanted:
        raise core.HardwareError(translate(
            'logind kept other values: a drop-in read after {path} overrides it, '
            'see systemd-analyze cat-config systemd/logind.conf',
            path=DROPIN_PATH,
        ))


def reset() -> bool:
    """Delete the drop-in, so the system defaults apply again.

    :returns: True when there was a drop-in to delete.
    """
    try:
        DROPIN_PATH.unlink()
    except FileNotFoundError:
        return False
    except OSError as error:
        raise _file_error(error) from error
    _reload_logind()
    return True


def sleep_if_low(threshold: int) -> bool:
    """Put the machine to sleep when the lid is closed on battery and the charge is low.

    Follows the rules logind has for the lid: an external monitor or an
    application holding the lid switch keeps the machine awake, while
    ordinary sleep inhibitors are overridden, as logind does by default.

    :param threshold: charge in % at which to go to sleep.
    :returns: True when sleep was requested.
    """
    state = read_state()
    if (state is None or not state.closed or state.on_external_power
            or state.docked or state.blocked):
        return False
    info = core.read_battery()
    if info is None or info.capacity is None or info.capacity > threshold:
        return False
    result = subprocess.run(['systemctl', 'suspend', '--check-inhibitors=no'],
                            capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise core.HardwareError(
            (result.stderr or result.stdout).strip()
            or translate('systemctl reported an error')
        )
    return True
