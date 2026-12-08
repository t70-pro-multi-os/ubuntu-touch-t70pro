#!/usr/bin/env python3
"""Check the Waydroid task decoration rule against Android framework sources."""

import argparse
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory


FRAMEWORK = Path(
    "libs/WindowManager/Shell/src/com/android/wm/shell/windowdecor/"
    "DesktopModeWindowDecorViewModel.java"
)
PATCH = Path(__file__).resolve().parents[1] / "patches/frameworks-base-waydroid-hide-app-handle.patch"

JAVA = """
class AppHandleTest {
    static final int FULLSCREEN = 1;
    static final int FREEFORM = 5;
    static final int SPLIT_SCREEN = 6;

    record RunningTaskInfo(int mode, boolean displayAllowsDecor) {
        boolean isFreeform() { return mode == FREEFORM; }
    }

    static class VisibilityHelper {
        boolean shouldShowAppHandleOrHeader(RunningTaskInfo taskInfo) {
            return taskInfo.displayAllowsDecor();
        }
    }

    final VisibilityHelper mAppHandleAndHeaderVisibilityHelper = new VisibilityHelper();

    METHOD

    public static void main(String[] args) {
        AppHandleTest test = new AppHandleTest();
        assert !test.shouldShowWindowDecor(new RunningTaskInfo(FULLSCREEN, true)) : "fullscreen handle";
        assert !test.shouldShowWindowDecor(new RunningTaskInfo(SPLIT_SCREEN, true)) : "split handle";
        assert test.shouldShowWindowDecor(new RunningTaskInfo(FREEFORM, true)) : "missing freeform caption";
        assert !test.shouldShowWindowDecor(new RunningTaskInfo(FREEFORM, false)) : "ineligible display";
    }
}
"""


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("frameworks_base", type=Path)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="t70-app-handle-") as tmp:
        destination = Path(tmp) / FRAMEWORK
        destination.parent.mkdir(parents=True)
        shutil.copyfile(args.frameworks_base / FRAMEWORK, destination)
        subprocess.run(["git", "apply", "--whitespace=error-all", PATCH], cwd=tmp, check=True)
        match = re.search(
            r"    private boolean shouldShowWindowDecor\([^\n]+\) \{\n.*?\n    \}",
            destination.read_text(encoding="utf-8"),
            re.DOTALL,
        )
        if match is None:
            raise RuntimeError("Could not find the patched window decoration rule")
        test = Path(tmp) / "AppHandleTest.java"
        test.write_text(JAVA.replace("    METHOD", match.group(0)), encoding="utf-8")
        subprocess.run(["java", "-ea", test], check=True)
    print("Waydroid app handle and freeform caption checks passed")
