# IME test in a chroot

Headless Mir (miral-shell with a virtual display), fcitx5 with the Korean
input defaults and Qt/GTK test clients; keys are typed through the
virtual-keyboard protocol (`vkinject.c`) and clicks through the virtual
pointer (`vpclick.c`). `install.sh` installs the packages under test into a
private chroot, `run.sh` runs the cases and prints PASS/FAIL lines.
