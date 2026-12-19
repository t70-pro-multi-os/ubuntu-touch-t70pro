#!/usr/bin/env python3
"""Exercise the Waydroid commands and full-UI and single-app XDG fullscreen transitions."""

import argparse
import os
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
FULL_UI = Path("hwcomposer/modes/full-ui.cpp")
SINGLE_APP = Path("hwcomposer/modes/single-window.cpp")
SHELL = Path("hwcomposer/wayland-hwc.cpp")
HEADER = Path("hwcomposer/wayland-hwc.h")
FLAG = "waydroid.full_ui_fullscreen"


def patched_sources(source, destination, files, *patches):
    for path in files:
        (destination / path).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source / path, destination / path)
    for patch in patches:
        subprocess.run(["git", "apply", "--whitespace=error-all", ROOT / patch], cwd=destination,
                       check=True)


def packaged_host(source, destination, last):
    """The Waydroid source as the package build has it once quilt reached `last`
    (the patch itself goes in with git apply, which also checks its whitespace)."""
    shutil.copytree(source, destination, symlinks=True, ignore=shutil.ignore_patterns(".git", ".pc"))
    series = (destination / "debian/patches/series").read_text().split()
    before = series[:series.index(last)]
    if before:
        subprocess.run(["quilt", "push", "-q", before[-1]], cwd=destination, check=True,
                       env=dict(os.environ, QUILT_PATCHES="debian/patches"), stdout=subprocess.DEVNULL)
    subprocess.run(["git", "apply", "--whitespace=error-all", f"debian/patches/{last}"],
                   cwd=destination, check=True)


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
    void request_fullscreen(bool enabled);
};
struct display;
struct waydroid_hwc_composer_device_1 { struct display *display; };
class windows : std::map<std::string, std::unique_ptr<window>> {
    using storage = std::map<std::string, std::unique_ptr<window>>;
public:
    using storage::begin;
    using storage::end;
    using storage::find;
    using storage::size;
    bool fail_create = false;
    window *add(waydroid_hwc_composer_device_1 *, const std::string &key,
                const std::string &app, const std::string &task) {
        assert((key == "Waydroid" && app == "Waydroid" && task == "0") ||
               (app != "Waydroid" && key == task));
        if (fail_create)
            return nullptr;
        return emplace(key, std::make_unique<window>()).first->second.get();
    }
};
struct display {
    class windows windows;
    bool isMaximized = true;
    void note_task_from_layer(const std::string &, const std::string &) {}
};
struct full_ui_mode_base {
    window *get_window(waydroid_hwc_composer_device_1 *pdev);
};
struct single_window_mode_base {
    std::string target_layer_tid = "42";
    std::string target_layer_aid = "org.example.app";
    bool should_show() const { return !target_layer_tid.empty(); }
    window *get_window(waydroid_hwc_composer_device_1 *pdev) const;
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

    single_window_mode_base single_app;
    display app_display;
    waydroid_hwc_composer_device_1 app_pdev{&app_display};
    app_display.windows.fail_create = true;
    assert(single_app.get_window(&app_pdev) == nullptr && enters == 2);
    app_display.windows.fail_create = false;
    auto *app_window = single_app.get_window(&app_pdev);
    app_window->conn = &conn;
    app_window->xdg_toplevel = &xdg;

    single_app.get_window(&app_pdev);
    assert(enters == 2);                      // A full-UI chooser is not an app launch.
    active = "org.example.previous";
    single_app.get_window(&app_pdev);
    assert(enters == 2);                      // A stale foreground task does not match.
    active = "org.example.app";
    app_display.isMaximized = false;
    single_app.get_window(&app_pdev);
    assert(enters == 2);                      // Honor fixed guest size for apps too.
    app_display.isMaximized = true;
    app_window->xdg_toplevel = nullptr;
    single_app.get_window(&app_pdev);
    assert(enters == 2);                      // Leave legacy app windows alone.
    app_window->xdg_toplevel = &xdg;
    single_app.get_window(&app_pdev);
    single_app.get_window(&app_pdev);
    assert(enters == 3 && flushes == 5);      // Selected app, regardless of full-UI flag.
    active = "org.example.next";
    single_app.get_window(&app_pdev);
    assert(exits == 3 && flushes == 6);       // Previous foreground app loses fullscreen.
}
"""


def check_composer(directory):
    methods = []
    for path, signature in ((SHELL, r"void window::request_fullscreen"),
                            (FULL_UI, r"window \*full_ui_mode_base::get_window"),
                            (SINGLE_APP, r"window \*single_window_mode_base::get_window")):
        source = (directory / path).read_text()
        methods.append(re.search(fr"^{signature}\([^\n]+\)(?: const)? \{{.*?^\}}", source,
                                 re.MULTILINE | re.DOTALL).group())
    source = directory / "fullscreen-test.cpp"
    source.write_text(MOCK_COMPOSER.replace("METHODS", "\n\n".join(methods)))
    binary = directory / "fullscreen-test"
    subprocess.run(["c++", "-std=c++17", "-Wall", "-Wextra", "-Werror", source, "-o", binary],
                   check=True)
    subprocess.run([binary], check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("waydroid_host", type=Path,
                        help="the Waydroid source with waydroid-packaging's debian/, patches not applied,"
                             " as host/build-debs.sh puts it together")
    parser.add_argument("waydroid_composer", type=Path)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="t70-full-ui-") as scratch:
        host = Path(scratch) / "host"
        composer = Path(scratch) / "composer"
        packaged_host(args.waydroid_host, host, "0037-show-full-ui-without-host-decoration.patch")
        patched_sources(args.waydroid_composer, composer, (FULL_UI, SINGLE_APP, SHELL, HEADER),
                        "waydroid/patches/hardware-waydroid-hwcomposer-full-ui-fullscreen.patch",
                        "waydroid/patches/hardware-waydroid-hwcomposer-single-app-fullscreen.patch")
        check_commands((host / HOST).read_text())
        check_composer(composer)
    print("Waydroid full-UI and selected single-app fullscreen checks passed")


if __name__ == "__main__":
    main()
