#!/usr/bin/env python3
"""Exercise Lomiri's device removal with real Qt map and string types."""

import argparse
from pathlib import Path
import re
import shlex
import subprocess
from tempfile import TemporaryDirectory


SOURCE = Path("plugins/Lomiri/InputInfo/linux/qinputdeviceinfo_linux.cpp")
PATCH = Path(__file__).resolve().parents[1] / "patches/lomiri/0001-input-info-remove-only-the-matching-device.patch"

FIXTURE = r"""
#include <QDebug>
#include <QMap>
#include <QStringList>
#include <cassert>

struct QInputDevice {
    QString name() const { return QStringLiteral("fixture"); }
    int type() const { return 0; }
};

struct QInputDeviceManagerPrivate {
    void removeDevice(const QString &path);
    void deviceRemoved(const QString &path) { removals.append(path); }
    QMap<QString, QInputDevice *> deviceMap;
    QStringList removals;
};
"""

CASES = r"""
int main() {
    const auto first = QStringLiteral("/dev/input/event1");
    const auto second = QStringLiteral("/dev/input/event10");
    QInputDevice button;
    QInputDevice keyboard;
    QInputDeviceManagerPrivate manager;
    manager.deviceMap.insert(first, &button);
    manager.deviceMap.insert(second, &keyboard);
    manager.removeDevice(first);
    assert(!manager.deviceMap.contains(first));
    assert(manager.deviceMap.value(second) == &keyboard);
    assert(manager.removals == QStringList{first});
    manager.removeDevice(first);
    assert(manager.removals == QStringList{first});
    manager.removeDevice(second);
    assert(manager.deviceMap.isEmpty());
    assert((manager.removals == QStringList{first, second}));
}
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inputinfo", type=Path, help="unpatched Lomiri qinputdeviceinfo_linux.cpp")
    parser.add_argument("--qt", default="Qt6Core", help="pkg-config module for Qt Core")
    args = parser.parse_args()
    with TemporaryDirectory() as scratch:
        directory = Path(scratch)
        source = directory / SOURCE
        source.parent.mkdir(parents=True)
        source.write_bytes(args.inputinfo.read_bytes())
        subprocess.run(["git", "apply", PATCH], cwd=directory, check=True)
        function = re.search(r"^void QInputDeviceManagerPrivate::removeDevice\(.*?^\}",
                             source.read_text(), re.MULTILINE | re.DOTALL)
        if function is None:
            raise RuntimeError("Lomiri input device removal function missing")
        program = directory / "verify.cpp"
        program.write_text(FIXTURE + "\n" + function.group(0) + "\n" + CASES)
        binary = directory / "verify"
        flags = subprocess.check_output(["pkg-config", "--cflags", "--libs", args.qt], text=True)
        subprocess.run(["c++", "-std=c++17", "-fPIC", program, "-o", binary, *shlex.split(flags)],
                       check=True)
        subprocess.run([binary], check=True)
    print("Lomiri device removal kept event10 registered when event1 was removed")


if __name__ == "__main__":
    main()
