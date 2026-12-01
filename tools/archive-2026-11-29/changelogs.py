"""Prepends changelog entries to my worktrees' debian/changelog.
  changelogs.py <package> <changelog path>"""
import re
import sys

package, path = sys.argv[1], sys.argv[2]
s = open(path, encoding="utf-8").read()
first = s.splitlines()[0]
m = re.match(r"(\S+) \(([^)]+)\)", first)
source, version = m.group(1), m.group(2)

DATE = "Sun, 29 Nov 2026 13:00:00 +0900"
ME = "lexia lim <limlexia@gmail.com>"

if package == "lss":
    new_version = re.sub(r"\+t70pro(\d+)$", lambda x: "+t70pro%d" % (int(x.group(1)) + 1), version)
    body = """  * Sound: the volume of media, calls, ringtones and notifications, and
    alarms in Android's 15 steps, where media plays (speaker, headphones,
    USB or Bluetooth), and the apps playing sound with a volume and a mute
    button each (PulseAudio, libpulse with the GLib main loop); with the
    sound menu keeping apps' own volumes (org.ayatana.indicator.sound
    app-volumes), an app's volume is its share of its kind of sound and
    stays for its next sounds. In place of lomiri-system-settings-extras'
    Sound details page and of the ringer volume slider.
  * Developer options, a new page in the list once the build number in
    System information is tapped seven times, as on Android
    (developer-options-enabled): Developer Mode (USB debugging), Restart to
    Recovery in the power dialog (both from System information's Developer
    mode page, which is gone) and kernel messages in the system log
    (journald ReadKMsg, a drop-in a pkexec helper writes; polkit action
    com.lomiri.system-settings.kernel-messages).
"""
elif package == "extras":
    new_version = "0.7"
    body = """  * The Sound details page and T70.Sound are gone: System Settings' Sound
    page has them now, with the apps playing sound.
  * App permissions: an app's page has its notification settings (show
    notifications, sound, vibration, bubbles, list), which Lomiri's
    notification service follows for Ubuntu Touch apps, in place of a link
    that did not open; and everything the app can use: a click app's
    AppArmor policy groups and extra paths, a snap's plugs (each can be
    connected or disconnected), a Flatpak app's sandbox permissions.
"""
elif package == "phone":
    new_version = version + "+t70pro1"
    body = """  * Calls are a section of the Cellular page for each SIM (CallsSection.qml,
    which the Cellular page loads): call waiting, call forwarding and the
    carrier's services. The Phone page is no longer in the list; dialpad
    tones are on the Sound page.
"""
elif package == "cellular":
    new_version = version + "+t70pro1"
    body = """  * The Cellular page has the calls of each SIM (call waiting, call
    forwarding, the carrier's services) from the Phone settings plugin's
    CallsSection.qml, below the SIM's network settings.
"""
else:
    raise SystemExit("unknown package " + package)

entry = "%s (%s) unstable; urgency=medium\n\n%s\n -- %s  %s\n\n" % (source, new_version, body, ME, DATE)
open(path, "w", encoding="utf-8").write(entry + s)
print(source, new_version)
