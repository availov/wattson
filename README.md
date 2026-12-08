# Wattson

Fan curve, battery charge limit, power-drain audit, network traffic per
application, what closing the lid does and a cooling check — for Linux
laptops. One GTK4 window plus a command line.

**Fan control works on ASUS only** — it is built on the
`asus_custom_fan_curve` driver, and no other vendor exposes a fan curve
this way. Everything else works on any laptop, and on a non-ASUS machine
the Fans tab is simply greyed out.

## Install

```
curl -fsSL https://raw.githubusercontent.com/availov/wattson/main/install.sh | sudo bash
```

Or from a clone:

```
git clone https://github.com/availov/wattson.git
cd wattson
sudo ./install.sh
```

Needs `python3` and `python3-gi` with GTK 4 — both are already there on
Ubuntu 24.04. Nothing is pulled from PyPI. Re-run `sudo ./install.sh` after
changing the sources; it rebuilds the binary every time.

## Use

Run `wattson`, or find Wattson in the application menu. Six tabs:

| Tab | What you get | Works on |
|---|---|---|
| **Fans** | minimum fan speed, all 8 curve points and synchronous speed of both fans, live temperature and rpm | ASUS only (`asus_custom_fan_curve` driver) |
| **Battery** | stop charging at 80 %, plus charge, wear, watts, volts | any laptop with `charge_control_end_threshold` |
| **Power draw** | what drains the battery right now, and what to do about it | any machine |
| **Network** | speed per interface, and how much each application moves right now and since start | any machine |
| **Lid** | what closing the lid does on battery and on the adapter: sleep, stay awake, or sleep only once the charge is low | any machine with systemd-logind |
| **Cooling** | whether the thermal paste has dried out or the heatsink is clogged, by a one-minute full load | Intel CPUs |

A tab whose hardware is missing is greyed out with an explanation, the rest
keeps working. To check the charge limit on your laptop:

```
ls /sys/class/power_supply/BAT*/charge_control_end_threshold
```

The **Autostart** switch at the bottom of the window re-applies your
settings after a reboot, after resume and after a power-profile switch —
the kernel drops them at every one of those. It is also what puts a laptop
with its lid closed to sleep at low charge, so that mode needs it on.

## Command line

```
wattson                   the window
wattson status            mode, temperature, rpm, battery, curve
wattson power             what eats the battery (with sudo: exact CPU watts)
wattson cooling           check the thermal paste and the heatsink
wattson net               network speed and traffic per application
wattson battery set 80    stop charging at 80 %
wattson battery off       charge up to 100 % again
wattson lid               what closing the lid does now
wattson lid set --battery low-battery --low 15 --ac lock
                          on battery sleep only at 15 %, on the adapter stay awake
wattson lid off           the lid back to the system defaults
wattson apply --floor 10  never let the fan drop below 10 %
wattson apply --sync on   both fans follow the hotter of the CPU and the GPU
wattson reset             back to the factory curve
wattson autostart on|off|status
wattson config show|init
```

`status`, `battery`, `lid`, `power`, `cooling` and `net` also take `--json`
for scripts.
Anything that needs root raises its privileges through pkexec on its own.
Settings live in `/etc/wattson.json`; the lid actions go to logind through
`/etc/systemd/logind.conf.d/wattson.conf`.

## Uninstall

```
curl -fsSL https://raw.githubusercontent.com/availov/wattson/main/uninstall.sh | sudo bash
```

It removes everything and puts back the factory fan curve, charging to
100 % and the system defaults for the lid.

## Good to know

- The fan floor is there to stop the pulsing: the factory curve keeps the
  fan off until about 60 °C and then spins it up hard, so at idle it starts
  and stops all the time.
- Synchronous speed is a background service, `wattson-sync`. It reads the
  GPU temperature through `nvidia-smi`, and only while the card is awake.
  Without `nvidia-smi` both fans follow the CPU. On the FX707VV4 the faster
  GPU fan is slowed down to the rpm of the CPU fan, up to 95 % of speed.
- 80 % is the point of the charge limit: a lithium cell ages fastest while
  sitting full, even without charge cycles.
- Once the threshold is reached the battery state turns into
  `Not charging` — that is normal behaviour, not a fault.
- The power tab lists problems only, so an empty table means there is
  nothing to fix.
- The cooling check needs root for the CPU power counter. A CPU at its
  temperature limit draws only as much power as the cooling takes away. The
  check compares that with the power the laptop allows, and 75 % is enough.
  Low watts from the start point at the paste, low watts later at the dust.
- Traffic per application is counted from TCP sockets, so QUIC (HTTP/3)
  does not show up next to a program, and other users' programs need
  `sudo wattson net`. Interface speed is exact either way.
- logind cannot tie the lid to the charge level. In the “sleep only when
  the charge is low” mode it only locks the screen, and the Autostart
  service checks every 30 seconds whether the lid is closed on battery and
  the charge is down to the threshold.
- With an external monitor connected the lid settings do not apply: the
  laptop counts as docked, and GNOME holds the lid switch as well.
- Coming from `asus-fan-control`: the installer migrates the settings and
  removes the old version by itself.
