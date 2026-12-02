# Input for Android apps in Waydroid

How each kind of input reaches Android in Waydroid on the T70 Pro, where each
one is switched on, and what is still missing.

## Paths

| Input | Path to Android | State |
|---|---|---|
| Touchscreen | Lomiri (Wayland `wl_touch`) → Waydroid's hwcomposer → `/dev/input/wl_touch_events` | works |
| Mouse, touchpad | `wl_pointer` → `/dev/input/wl_pointer_events` | works |
| Keyboard | `wl_keyboard` → `/dev/input/wl_keyboard_events` | works |
| Pen (pressure, tilt, eraser, hover, buttons) | `zwp_tablet_v2` → `/dev/input/wl_tablet_events` | Android half ready; the host compositors do not pass the pen (below) |
| Game controllers (USB, Bluetooth on the host, Bluetooth paired in Android) | the kernel's event node, made in the container by Android's ueventd | `system-core-waydroid-ueventd-game-controllers.patch`; not yet in a built image |
| Vibration | none: the T70 Pro has no vibration motor | n/a |

## Game controllers

Gamepads, joysticks and wheels have no Wayland protocol, so Android reads
their event nodes directly, as on other Android devices.

Waydroid's own ueventd change (`ueventd: Ignore input/block/tty device uevent
by default`, `system/core/init/devices.cpp`) drops every input device unless
its node name is in `persist.waydroid.uevent.whitelist` (a `:`-separated list
such as `event7:event9`), or the hwcomposer is `drm_minigbm`. That property is
Waydroid's only switch for real input devices, and node names change with
every connection, so it cannot name a controller ahead of time.

`system-core-waydroid-ueventd-game-controllers.patch` adds to that filter:

- The event node of a game controller is made. A game controller is told from
  the kernel's capability bits (`/sys/.../inputN/capabilities/key`) the way
  udev's `input_id` tells a joystick: joystick or gamepad buttons (`BTN_JOYSTICK`
  to `BTN_DIGI - 1`, `BTN_TRIGGER_HAPPY1` to `40`) and none of the pen,
  touchscreen or touchpad tools (`BTN_TOOL_PEN` to `BTN_TOOL_QUADTAP`).
- Its removal removes the node.
- A controller connected before Waydroid started is handed over too (and so
  are whitelisted names): ueventd's cold boot reads the uevent file of every
  device under `/sys/devices` and handles it as the kernel's add uevent. It
  writes nothing, so the container's read-only `/sys` is enough and the host's
  udev sees no uevents from it.

The kernel sends uevents to every network namespace owned by the initial user
namespace (`lib/kobject_uevent.c`), which includes Waydroid's privileged
container, so later connections arrive as uevents. Android's EventHub finds
the new node with inotify and opens it (`/dev/input/*` is `0660 root input`
per `ueventd.rc`). Controllers paired in Android's own Bluetooth (through
`/dev/uhid`) come back from the kernel the same way.

By that rule an Xbox 360 pad, a DualShock 4, a flight stick and a pad with
only `BTN_TRIGGER_HAPPY` buttons are game controllers; keys, a headset jack,
a touchscreen, a pen, a hall sensor, a mouse, a DualShock 4's touchpad and a
pen tablet with pad buttons are not.

Limits:

- Android gets the controller while an Ubuntu window has the focus too, and
  an Ubuntu game reading the same controller gets it while Android does.
- The container's `/sys` is read-only: Android cannot set a controller's
  player LEDs.
- A DualShock-style pad's touchpad and motion sensors are separate input
  devices and stay with the host (the touchpad as a host pointer).

On the tablet, after an image with the patch, with a controller connected:

    sudo waydroid shell -- ls -l /dev/input
    sudo waydroid shell -- dumpsys input | grep -B2 -A12 -i "gamepad\|joystick"

## Pen

The T70 Pro's pen is the kernel device `himax-stylus` (`/dev/input/event4`):
position, pressure, hover (`ABS_DISTANCE`), tilt, pen and eraser tools,
touch and two side buttons. The Himax driver's own packet layout (stylus v2)
is being fixed in the kernel separately; the path below takes whatever the
kernel reports.

The path, each step from source:

1. lomiri-system-compositor's Mir 1.8.3 (t70-pro-multi-os/mir1-packaging,
   debian/patches/t70pro/0001): libinput's tablet tool events, which it
   dropped, become pointer events with the tool's state (type, proximity,
   tip, pressure, distance, tilt, rotation, slider, buttons). Positions map
   to the output as the touchscreen's do; tilt turns with the calibration.
2. Its Wayland frontend (0002) serves `zwp_tablet_manager_v2`; clients
   without it get the tip as a touch.
3. Lomiri's Mir 2 (t70-pro-multi-os/mir2-packaging 5002) takes those tools
   from the host and makes pointer events with the tool's state (5001).
4. qtmir gives the tip to Lomiri's scene as a touch of a pen device of its
   own and hovering as mouse moves (the shell's gestures work with the pen),
   and the surface under the pen gets the events back with the tool's state.
5. Mir 2's frontend (5003) serves `zwp_tablet_manager_v2` to every client:
   Qt (QtWaylandClient: QTabletEvent), GTK, and Waydroid's hwcomposer,
   which writes them to `/dev/input/wl_tablet_events`. Clients without the
   protocol get the tip as a touch.
6. Android: `frameworks-native-waydroid-tablet-axes.patch` gives the tablet
   pipe its tilt (-90..90) and distance (0..65535) ranges, which Waydroid's
   EventHub left at 0..0; without it Android saw no tilt and no hover.

Palm rejection: `90-t70pro-pen.rules` puts the pen and the touchscreen in
one libinput device group, so libinput ignores touches while the pen is
near the screen, and gives the pen the touchscreen's calibration.

Checked offline (no pen on the tablet yet): a virtual pen with the T70
Pro pen's axes (uinput) through this Mir 1 (evdev input), a nested Mir 2 on
it, and wev on that: the tablet and tools (pen, eraser) are announced; the
client gets proximity in and out, motion, pressure, tilt, distance, tip down
and up, and BTN_STYLUS. qtmir and Waydroid's Android side are built but not
tried; nothing has been tried on the tablet.
