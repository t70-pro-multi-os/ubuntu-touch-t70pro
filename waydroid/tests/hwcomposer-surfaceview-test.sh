#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
#
# The layer-name functions of hwcomposer/modes/waydroid_mode.cpp, taken from
# the source as it is (with hardware-waydroid-hwcomposer-surfaceview-task-window.patch
# applied) and run on layer sets, with stand-ins for the Android types:
#   waydroid/tests/hwcomposer-surfaceview-test.sh <hardware/waydroid tree>
# A SurfaceView layer goes to the task of the window layer with the same
# package and activity, else the same package, the nearest in z-order; other
# raw names, and SurfaceView names without a package, stay as they are.
set -eu
src="$1/hwcomposer/modes/waydroid_mode.cpp"
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
# A function or block from its first line to the first "}" in column 0.
take() { awk -v start="$1" 'index($0, start) == 1 {on = 1} on {print} on && /^}/ {exit}' "$src"; }
{
  cat <<'H'
#include <cstdio>
#include <string>
#include <vector>
enum class LayerSplitType { TID, RawName, Empty };
struct layer_info { LayerSplitType type; std::string aid; std::string tid; std::string component {}; };
class split_layer_names_helper {
  public:
    std::vector<layer_info> layer_infos;
    static layer_info split_layer_name(const std::string &layer_name);
    void adopt_surface_views();
    void setup_names(const std::vector<std::string> &names) {
        for (const auto &n : names) layer_infos.push_back(split_layer_name(n));
        adopt_surface_views();
    }
};
H
  echo 'namespace {'; take 'bool surface_view_owner('; echo '}'
  take 'layer_info split_layer_names_helper::split_layer_name('
  take 'void split_layer_names_helper::adopt_surface_views()'
  cat <<'M'
static int fails = 0;
static void expect(const char *what, const layer_info &i, LayerSplitType type, const char *tid, const char *aid) {
    if (i.type != type || i.tid != tid || i.aid != aid) {
        std::printf("FAIL %s: type %d tid '%s' aid '%s'\n", what, (int)i.type, i.tid.c_str(), i.aid.c_str());
        fails++;
    }
}
int main() {
    const char *yt = "com.google.android.youtube", *home = "com.google.android.youtube.app.honeycomb.Shell$HomeActivity";
    {   /* a video's SurfaceView and its backdrop below an app window, the status bar,
         * the framebuffer target */
        split_layer_names_helper h;
        h.setup_names({
            "c12003e SurfaceView[com.google.android.youtube/com.google.android.youtube.app.honeycomb.Shell$HomeActivity]$Background#138",
            "c12003e SurfaceView[com.google.android.youtube/com.google.android.youtube.app.honeycomb.Shell$HomeActivity](BLAST)#137",
            "TID:14#com.google.android.youtube/com.google.android.youtube.app.honeycomb.Shell$HomeActivity#130",
            "StatusBar#86", ""});
        expect("backdrop to task 14", h.layer_infos[0], LayerSplitType::TID, "14", yt);
        expect("video to task 14", h.layer_infos[1], LayerSplitType::TID, "14", yt);
        if (h.layer_infos[1].component != home) { std::printf("FAIL component '%s'\n", h.layer_infos[1].component.c_str()); fails++; }
        expect("window stays", h.layer_infos[2], LayerSplitType::TID, "14", yt);
        expect("status bar stays raw", h.layer_infos[3], LayerSplitType::RawName, "none", "StatusBar");
        expect("framebuffer target stays empty", h.layer_infos[4], LayerSplitType::Empty, "", "");
    }
    {   /* same package in two tasks: the same activity wins over a nearer task */
        split_layer_names_helper h;
        h.setup_names({"TID:7#p.q/p.q.B#20", "x", "TID:3#p.q/p.q.A#10", "a1 SurfaceView[p.q/p.q.B](BLAST)#11"});
        expect("same activity", h.layer_infos[3], LayerSplitType::TID, "7", "p.q");
    }
    {   /* same package, no activity match: the nearest task */
        split_layer_names_helper h;
        h.setup_names({"TID:7#p.q/p.q.B#20", "x", "y", "TID:3#p.q/p.q.A#10", "a1 SurfaceView[p.q/p.q.C](BLAST)#11"});
        expect("nearest", h.layer_infos[4], LayerSplitType::TID, "3", "p.q");
    }
    {   /* no window of that package, other raw names, malformed names */
        split_layer_names_helper h;
        h.setup_names({"TID:3#p.q/p.q.A#10", "a1 SurfaceView[r.s/r.s.A](BLAST)#11", "InputMethod#12",
                       "SurfaceView[noslash]#13", "SurfaceView[/p.q.A]#14", "SurfaceView[p.q/p.q.A#15"});
        expect("other package stays raw", h.layer_infos[1], LayerSplitType::RawName, "none", "a1 SurfaceView[r.s/r.s.A](BLAST)");
        expect("input method stays raw", h.layer_infos[2], LayerSplitType::RawName, "none", "InputMethod");
        expect("no slash stays raw", h.layer_infos[3], LayerSplitType::RawName, "none", "SurfaceView[noslash]");
        expect("empty package stays raw", h.layer_infos[4], LayerSplitType::RawName, "none", "SurfaceView[/p.q.A]");
        expect("no bracket end stays raw", h.layer_infos[5], LayerSplitType::RawName, "none", "SurfaceView[p.q/p.q.A");
    }
    std::printf(fails ? "SURFACEVIEW-TEST FAILED (%d)\n" : "SURFACEVIEW-TEST ok\n", fails);
    return fails != 0;
}
M
} > "$T/t.cpp"
grep -c 'adopt_surface_views\|surface_view_owner\|split_layer_name(' "$T/t.cpp"
g++ -std=c++17 -Wall -Wextra -Werror -o "$T/t" "$T/t.cpp"
"$T/t"
