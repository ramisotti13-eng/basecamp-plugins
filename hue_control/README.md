# Philips Hue

Your Philips Hue lights, rooms and scenes on keys and on a page of their own,
picked from what your Hue Bridge knows. Nothing is typed.

<img src="https://raw.githubusercontent.com/ramisotti13-eng/basecamp-plugins/main/hue_control/preview.png" alt="Keys for a lamp that is on, a room that is on, a room that is off, a coloured light strip, a room at 60 % brightness, a colour key and a scene" width="770"/>

## What you need

- A **Philips Hue Bridge** in your network.
- Linux or Windows.

## Pair the bridge

1. Open **Settings > Plugins > Philips Hue**.
2. Enter the bridge's IP address (your router or the Hue app shows it).
3. Press the round button on top of the bridge, then **Pair**.

The page then lists your rooms, scenes and lights: switch them, dim them and
start scenes right there, or all lights on and off at once.

## Keys

In the key editor of the DisplayPad or a virtual pad, pick the action
**Hue**, then the light, room or **All lights** from the list, then what
the key does:

| The key | What a press does |
|---|---|
| **Toggle** | on when it is off, off when it is on |
| **On** / **Off** | switches on or off |
| **Brighter** / **Darker** | 10 % more or less, made for "repeat while held"; never switches off |
| **Brightness** | a fixed level you set with a slider |
| **Colour** | a colour you pick |
| **Scene** | starts a scene of the room |
| **Scene on/off** | starts the scene, the next press switches the room off |

The key shows the light or room as it is now: its colour while on, grey while
off, a bar for a brightness key, the scene's name for a scene key. It follows
changes made in the Hue app too.

A new light or scene shows up after **Reload list** in the key editor. With the
bridge off, the last known lights are listed. A key whose light or scene was
removed from the bridge does nothing and flashes red. Entertainment areas are
not listed: they belong to the sync software and do not appear in the Hue app
either.

The older actions (Toggle light, Activate scene, Brightness) keep working on
keys that use them; on BaseCamp versions before 4.2 they are offered with a list.

## Privacy

The plugin talks only to your Hue Bridge in your own network. Nothing goes
online, and the key it gets from the bridge when you pair stays on this PC.
