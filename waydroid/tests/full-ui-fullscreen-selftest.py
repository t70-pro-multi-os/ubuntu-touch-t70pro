#!/usr/bin/env python3
"""Exercise the Waydroid commands and XDG fullscreen transitions."""

import argparse
import ast
from contextlib import nullcontext
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory
from types import SimpleNamespace


ROOT = Path(__file__).resolve().parents[2]
HOST = Path("tools/actions/app_manager.py")
MODE = Path("hwcomposer/modes/full-ui.cpp")
SHELL = Path("hwcomposer/wayland-hwc.cpp")
HEADER = Path("hwcomposer/wayland-hwc.h")
FLAG = "waydroid.full_ui_fullscreen"


def patched_sources(source, destination, files, patch):
    for path in files:
        (destination / path).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source / path, destination / path)
    subprocess.run(["git", "apply", "--whitespace=error-all", ROOT / patch], cwd=destination,
                   check=True)


def check_commands(source):
    class Platform:
        intent = "android"

        def setprop(self, name, value):
            props[name] = value

        def launchApp(self, package):
            return True

        def launchIntent(self, action, uri):
            return self.intent

        def getprop(self, name, default):
            return default

        def settingsPutString(self, namespace, name, value):
            pass

    props = {}
    platform = Platform()
    args = SimpleNamespace(PACKAGE="org.example.app", ACTION="view", URI="example:")
    scope = {
        "IPlatform": SimpleNamespace(get_service=lambda args: platform),
        "IStatusBarService": SimpleNamespace(get_service=lambda args: None),
        "appLaunchOrder": nullcontext,
        "maybeLaunchLater": lambda args, action: action(),
    }
    for name in ("launch", "showFullUI", "intent"):
        function, = (node for node in ast.parse(source).body
                     if isinstance(node, ast.FunctionDef) and node.name == name)
        exec(compile(ast.Module(body=[function], type_ignores=[]), str(HOST), "exec"), scope)

    scope["showFullUI"](args)
    assert props == {"waydroid.active_apps": "Waydroid", FLAG: "true"}
    scope["launch"](args)
    assert props == {"waydroid.active_apps": args.PACKAGE, FLAG: "false"}
    scope["showFullUI"](args)
    scope["intent"](args)
    assert props == {"waydroid.active_apps": "Waydroid", FLAG: "false"}

    scope["showFullUI"](args)
    platform.intent = ""
    scope["intent"](args)
    assert props[FLAG] == "true"


MOCK_COMPOSER = r"""
#include <cassert>
#include <cstring>
#include <map>
#include <memory>
#include <string>

static std::string active;
static bool requested;
static unsigned enters, exits, flushes;
static constexpr int PROPERTY_VALUE_MAX = 92;

static void property_get(const char *key, char *value, const char *) {
    assert(std::strcmp(key, "waydroid.active_apps") == 0);
    std::strcpy(value, active.c_str());
}
static bool property_get_bool(const char *key, bool) {
    assert(std::strcmp(key, "waydroid.full_ui_fullscreen") == 0);
    return requested;
}
struct xdg_toplevel {};
struct connection { void *display; };
static void xdg_toplevel_set_fullscreen(xdg_toplevel *, const void *output) {
    assert(output == nullptr);
    ++enters;
}
static void xdg_toplevel_unset_fullscreen(xdg_toplevel *) { ++exits; }
static void wl_display_flush(void *) { ++flushes; }
struct window {
    struct xdg_toplevel *xdg_toplevel = nullptr;
    connection *conn = nullptr;
    bool fullscreen_requested = false;
};
struct display;
struct waydroid_hwc_composer_device_1 { struct display *display; };
class windows : std::map<std::string, std::unique_ptr<window>> {
    using storage = std::map<std::string, std::unique_ptr<window>>;
public:
    using storage::begin;
    using storage::size;
    bool fail_create = false;
    window *add(waydroid_hwc_composer_device_1 *, const std::string &key,
                const std::string &app, const std::string &task) {
        assert(key == "Waydroid" && app == "Waydroid" && task == "0");
        if (fail_create)
            return nullptr;
        return emplace(key, std::make_unique<window>()).first->second.get();
    }
};
struct display {
    class windows windows;
    bool isMaximized = true;
};
struct full_ui_mode_base {
    window *get_window(waydroid_hwc_composer_device_1 *pdev);
};

METHODS

int main() {
    full_ui_mode_base mode;
    display d;
    waydroid_hwc_composer_device_1 pdev{&d};
    connection conn{};
    xdg_toplevel xdg;
    d.windows.fail_create = true;
    assert(mode.get_window(&pdev) == nullptr && enters == 0);
    d.windows.fail_create = false;
    auto *window = mode.get_window(&pdev);
    window->conn = &conn;
    window->xdg_toplevel = &xdg;

    active = "Waydroid";
    mode.get_window(&pdev);
    assert(enters == 0);                      // Automatic Android UI at boot.
    requested = true;
    mode.get_window(&pdev);
    mode.get_window(&pdev);
    assert(enters == 1 && flushes == 1);      // Explicit show, only once.

    active = "org.example.app";
    mode.get_window(&pdev);
    assert(exits == 1 && flushes == 2);       // A request cannot cover another app.

    active = "Waydroid";
    d.isMaximized = false;
    mode.get_window(&pdev);
    assert(enters == 1);                      // Honor explicit width or height.
    d.isMaximized = true;
    window->xdg_toplevel = nullptr;
    mode.get_window(&pdev);
    assert(enters == 1);                      // A legacy shell stays unchanged.

    window->xdg_toplevel = &xdg;
    mode.get_window(&pdev);
    assert(enters == 2);
    requested = false;
    mode.get_window(&pdev);
    assert(exits == 2 && flushes == 4);
}
"""


def check_composer(directory):
    mode = (directory / MODE).read_text()
    patterns = (r"^static void request_fullscreen\([^\n]+\) \{.*?^\}",
                r"^window \*full_ui_mode_base::get_window\([^\n]+\) \{.*?^\}")
    methods = [re.search(pattern, mode, re.MULTILINE | re.DOTALL).group() for pattern in patterns]
    source = directory / "fullscreen-test.cpp"
    source.write_text(MOCK_COMPOSER.replace("METHODS", "\n\n".join(methods)))
    binary = directory / "fullscreen-test"
    subprocess.run(["c++", "-std=c++17", "-Wall", "-Wextra", "-Werror", source, "-o", binary],
                   check=True)
    subprocess.run([binary], check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("waydroid_host", type=Path)
    parser.add_argument("waydroid_composer", type=Path)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="t70-full-ui-") as scratch:
        host = Path(scratch) / "host"
        composer = Path(scratch) / "composer"
        patched_sources(args.waydroid_host, host, (HOST,),
                        "patches/waydroid/0037-show-full-ui-without-host-decoration.patch")
        patched_sources(args.waydroid_composer, composer, (MODE, SHELL, HEADER),
                        "waydroid/patches/hardware-waydroid-hwcomposer-full-ui-fullscreen.patch")
        check_commands((host / HOST).read_text())
        check_composer(composer)
    print("Waydroid explicit full-UI fullscreen checks passed")


if __name__ == "__main__":
    main()
