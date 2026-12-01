import sys

p = sys.argv[1]
s = open(p).read()
entry = """ayatana-indicator-sound (24.5.3-4ubports2+t70pro2) unstable; urgency=medium

  * d/patches: streams outside Ubuntu Touch's four roles follow their
    volumes (T70 Pro). Event sounds (a browser's notification sound through
    libcanberra) follow the ringtone and notification volume, the other
    freedesktop roles and streams with no role (Firefox's page audio, SDL
    games, X11 apps) follow the media volume, through module-stream-restore
    entries the indicator keeps; they played at full volume. An app's own
    volume (app-volumes, set in Settings > Sound) scales the volume its
    streams follow.

 -- lexia lim <limlexia@gmail.com>  Sun, 29 Nov 2026 12:30:00 +0900

"""
open(p, "w").write(entry + s)
