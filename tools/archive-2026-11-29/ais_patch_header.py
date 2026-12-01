import sys

p = sys.argv[1]
body = open(p).read()
if body.startswith("Description:"):
    body = body[body.index("\n\n") + 2:]
hdr = """Description: streams outside the four roles follow their volumes (T70 Pro)
 Ubuntu Touch keeps the default sink at full volume and sets the volume of
 each of four stream roles (multimedia, alert, alarm, phone) through
 module-stream-restore. A stream of another role, or with none, played at
 full volume: a notification sound from Firefox (libcanberra, role event)
 or its page audio (cubeb, no role) was far louder than the volume set.
 Now, as Android maps every audio usage to one of its volume streams,
 event sounds follow alert and the other freedesktop roles (music, video,
 game, animation, production, a11y) follow multimedia through their own
 stream-restore entries, kept equal to the base role, and streams without
 a role follow multimedia: the indicator sets them when they appear, and
 keeps the stream-restore entries of their apps at the multimedia volume
 so the next stream starts there. An app's own volume (app-volumes, a
 fraction set in Settings > Sound) scales the volume its streams follow.
Author: lexia lim <limlexia@gmail.com>
Forwarded: no
Last-Update: 2026-11-29

"""
open(p, "w").write(hdr + body)
