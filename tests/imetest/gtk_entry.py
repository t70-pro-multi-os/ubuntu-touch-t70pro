#!/usr/bin/python3
# A GTK 3 window with one entry; writes the entry's committed text to the
# file given as argument each time it changes.
import sys
import gi
gi.require_version("Gtk", "3.0")
from gi.repository import Gtk

out = sys.argv[1]
win = Gtk.Window(title="gtk-entry")
entry = Gtk.Entry()
win.add(entry)


def changed(e):
    with open(out, "w", encoding="utf-8") as f:
        f.write(e.get_text())


entry.connect("changed", changed)
win.connect("destroy", Gtk.main_quit)
win.set_default_size(400, 80)
win.show_all()
entry.grab_focus()
open(out, "w").close()
Gtk.main()
