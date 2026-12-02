# NVIDIA App

The shortcuts of the NVIDIA App (or GeForce Experience) as keys on the pad.

<img src="https://raw.githubusercontent.com/ramisotti13-eng/basecamp-plugins/main/nvidia_app/preview.png" alt="Keys for the overlay, Instant Replay, recording, screenshot, photo mode, filter, performance overlay and microphone" width="900"/>

## What you need

- Windows with the **NVIDIA App** (or GeForce Experience).
- Linux: not supported, the NVIDIA App does not exist there.

## How to use it

In the key editor of the DisplayPad or a virtual pad, pick the action
**NVIDIA App** and choose what the key does:

| Function | NVIDIA's default shortcut |
|---|---|
| Open the overlay | Alt+Z |
| Save Instant Replay | Alt+F10 |
| Instant Replay on/off | Alt+Shift+F10 |
| Start/stop recording | Alt+F9 |
| Screenshot | Alt+F1 |
| Photo mode | Alt+F2 |
| Game filter | Alt+F3 |
| Performance overlay on/off | Alt+R |
| Microphone on/off | Ctrl+Alt+M |

A press sends the shortcut that is **set in the NVIDIA App**, read anew on
every press: change a shortcut there and the key follows. Functions without a
shortcut there are not listed, and a key whose shortcut was removed flashes
red. The key shows a symbol, what it does and its shortcut. The symbols are
Tabler Icons (MIT licence), which the application brings along for its key
designer (4.2 and later); an older version shows the text only.

Push to talk is not offered: it needs the key held down.

## How it works

The NVIDIA App keeps its shortcuts in the registry
(`HKEY_CURRENT_USER\Software\NVIDIA Corporation\Global\ShadowPlay\NVSPCAPS`).
The plugin only reads them there and presses the keys; it changes nothing in
the NVIDIA App, and nothing goes online.
