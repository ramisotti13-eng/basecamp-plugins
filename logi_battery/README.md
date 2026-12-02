# Logitech Battery

The battery of a Logitech device on a key, as Logitech G HUB reports it: a
headset such as the A50, a wireless mouse or keyboard.

<img src="https://raw.githubusercontent.com/ramisotti13-eng/basecamp-plugins/main/logi_battery/preview.png" alt="Keys showing 100 % while charging, 90 % with 22 h left, 35 %, 12 %, off and G HUB?" width="660"/>

## Tested with

So far only with the **A50 headset**. Other Logitech devices that G HUB shows
with a battery (wireless G mice, keyboards and headsets) should work the same
way, since the plugin reads exactly what G HUB shows. Please tell us how yours
does, working or not, in the [issues](https://github.com/ramisotti13-eng/basecamp-plugins/issues).
Devices that run with Logi Options+ instead of G HUB (the MX series) are not
seen.

## What you need

- Windows with **Logitech G HUB** running. The plugin reads what G HUB knows
  through G HUB's own connection on this PC (`127.0.0.1`, port 9010).
- Linux: not supported, G HUB does not exist there.

## How to use it

1. Install the plugin under Settings > Plugins.
2. In the key editor of the DisplayPad or a virtual pad, pick the action
   **Logitech battery** and choose the device. The list shows the devices with
   a battery that G HUB reports; with one device it is already chosen.

The key shows a battery filled to the level, the percent and the device's
name, and while the device runs on battery the time left that G HUB estimates
("A50 · 22 h", "4.5 h", "40 min"): green from 50 %, yellow from 20 %, red
below, a yellow lightning bolt while it charges. It updates by itself when G
HUB reports a change and asks again every minute. A press asks at once.

| The key says | Meaning |
|---|---|
| **off** | G HUB knows the device, but it is switched off or out of reach |
| **G HUB?** | G HUB is not running (the plugin tries again by itself) |
| **?** | G HUB no longer lists the chosen device |

## Privacy

The plugin only asks G HUB and listens for its changes, on this PC. It changes
nothing in G HUB or on a device, and nothing goes online.
