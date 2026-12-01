#!/bin/sh
# Read-only look at the sound setup (no sound played, nothing changed):
# PulseAudio's flat volumes, sinks and their volumes, the streams playing,
# module-stream-restore's entries, the Settings process confinement.
# Bluetooth addresses are masked.
export XDG_RUNTIME_DIR=/run/user/$(id -u)
export PULSE_SERVER=unix:$XDG_RUNTIME_DIR/pulse/native
export DBUS_SESSION_BUS_ADDRESS=unix:path=$XDG_RUNTIME_DIR/bus
mask() { sed -E 's/([0-9A-Fa-f]{2}[:_]){5}[0-9A-Fa-f]{2}/XX:XX:XX:XX:XX:XX/g'; }
echo "== server"
pactl info | grep -E "Server Version|Default Sink|Default Sample" | mask
echo "== flat-volumes in daemon.conf (unset means PulseAudio's default, no)"
grep -rhE "^[[:space:]]*flat-volumes" /etc/pulse/daemon.conf /etc/pulse/daemon.conf.d 2>/dev/null || echo "not set"
echo "== modules"
pactl list modules short | awk '{print $2, $3, $4, $5, $6}' | grep -E "stream-restore|droid|role|augment|filter" | mask
echo "== sinks"
pactl list sinks | grep -E "^Sink|Name:|Driver:|Volume:|Base Volume|Mute:|flat|device.class|Active Port" | mask
echo "== sink inputs"
pactl list sink-inputs | grep -E "^Sink Input|Sink:|Corked|Mute:|Volume:|media.role|media.name|application.name|application.id|application.process.binary|module-stream-restore" | mask
echo "== stream-restore entries"
python3 - <<'EOF' 2>&1 | sed -E 's/([0-9A-Fa-f]{2}[:_]){5}[0-9A-Fa-f]{2}/XX:XX:XX:XX:XX:XX/g'
import dbus
bus = dbus.SessionBus()
addr = bus.get_object("org.PulseAudio1", "/org/pulseaudio/server_lookup1").Get(
    "org.PulseAudio.ServerLookup1", "Address", dbus_interface="org.freedesktop.DBus.Properties")
conn = dbus.connection.Connection(addr)
sr = conn.get_object(object_path="/org/pulseaudio/stream_restore1")
entries = sr.Get("org.PulseAudio.Ext.StreamRestore1", "Entries", dbus_interface="org.freedesktop.DBus.Properties")
for path in entries:
    e = conn.get_object(object_path=path)
    props = e.GetAll("org.PulseAudio.Ext.StreamRestore1.RestoreEntry", dbus_interface="org.freedesktop.DBus.Properties")
    vols = [int(v[1]) for v in props["Volume"]]
    pct = ["%d%%" % round(v * 100 / 65536) for v in vols]
    print(str(props["Name"]), "volume=" + (",".join(pct) if pct else "none"), "device=" + str(props["Device"] or "-"))
EOF
echo "== Settings processes and confinement"
for p in $(pgrep -f lomiri-system-settings); do printf '%s %s\n' "$(cat /proc/$p/comm)" "$(cat /proc/$p/attr/current 2>/dev/null)"; done
echo "== sound indicator"
pgrep -af ayatana-indicator-sound | cut -c1-120
