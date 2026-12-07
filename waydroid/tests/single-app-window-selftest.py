#!/usr/bin/env python3
"""Check the single-app patches against Waydroid-patched Android sources using Java 17+."""

import argparse
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory


PATCHES = Path(__file__).resolve().parents[1] / "patches"
SHELL = Path("libs/WindowManager/Shell/src/com/android/wm/shell")
MODE = SHELL / "common/WaydroidMode.java"
VIEW_MODEL = SHELL / "windowdecor/DesktopModeWindowDecorViewModel.java"
SERVICE = Path("lineage/lib/main/java/org/lineageos/platform/internal/WayDroidService.java")


def apply_to_copy(source, destination, files, patch):
    for file in files:
        copy = destination / file
        copy.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source / file, copy)
    subprocess.run(["git", "apply", "--check", "--whitespace=error-all", PATCHES / patch],
                   cwd=destination, check=True)
    subprocess.run(["git", "apply", PATCHES / patch], cwd=destination, check=True)


def method(source, name):
    start = re.search(r"^    (?:private|public) [^\n]+\b" + re.escape(name) + r"\(",
                      source, re.MULTILINE)
    if start is None:
        raise ValueError(f"Missing method {name}")
    end = source.index("\n    }", start.start()) + len("\n    }")
    return source[start.start():end]


JAVA = r"""
import java.util.*;
import java.util.function.*;

public class AppWindowTest {
    static final String PER_APP = "per_app_host_windows";
    static final String SINGLE = "waydroid_single_app_host_window";
    static final String APP = "com.netflix.mediaclient";
    static final int DEFAULT_DISPLAY = 0;

    @interface NonNull {}
    static class Looper { static Looper getMainLooper() { return new Looper(); } }
    record Handler(Looper looper) {}
    static class ContentObserver {
        ContentObserver(Handler handler) {}
        public void onChange(boolean selfChange) {}
    }

    static class ContentResolver {
        final Map<String, Integer> values = new HashMap<>();
        final Map<String, ContentObserver> observers = new HashMap<>();

        void registerContentObserver(String name, boolean descendants, ContentObserver observer) {
            observers.put(name, observer);
        }
    }

    static class Context {
        final ContentResolver resolver = new ContentResolver();
        Context getApplicationContext() { return this; }
        ContentResolver getContentResolver() { return resolver; }
    }

    static class Settings {
        static class Global {
            static String getUriFor(String key) { return key; }
            static int getInt(ContentResolver resolver, String key, int fallback) {
                return resolver.values.getOrDefault(key, fallback);
            }
            static void putInt(ContentResolver resolver, String key, int value) {
                resolver.values.put(key, value);
                ContentObserver observer = resolver.observers.get(key);
                if (observer != null) observer.onChange(false);
            }
        }
    }

    static class SystemProperties {
        static String activeApps;
        static Boolean multiWindows;
        static String get(String key, String fallback) {
            check(key.equals("waydroid.active_apps"), key);
            return activeApps == null || activeApps.isEmpty() ? fallback : activeApps;
        }
        static boolean getBoolean(String key, boolean fallback) {
            check(key.equals("persist.waydroid.multi_windows"), key);
            return multiWindows == null ? fallback : multiWindows;
        }
    }

    static class Log {
        static void w(String tag, String message, Exception error) {
            throw new AssertionError(message, error);
        }
    }

    static class Service {
        static final String TAG = "WayDroidService";
        final Context mContext = new Context();
        int navigationUpdates;
        void applyNavigationMode() { navigationUpdates++; }

        /* SERVICE */
    }

    /* WAYDROID_MODE */

    static class ArraySet<T> extends LinkedHashSet<T> {
        T valueAt(int i) { return new ArrayList<>(this).get(i); }
        void removeAt(int i) { remove(valueAt(i)); }
    }

    record TaskAppearedInfo(RunningTaskInfo getTaskInfo, SurfaceControl getLeash) {}
    static class RunningTaskInfo {
        final int taskId;
        final int displayId;
        final boolean freeform;
        boolean isVisible = true;
        boolean isVisibleRequested = true;

        RunningTaskInfo(int taskId, int displayId, boolean freeform) {
            this.taskId = taskId;
            this.displayId = displayId;
            this.freeform = freeform;
        }
        boolean isFreeform() { return freeform; }
    }
    static class SurfaceControl {
        boolean isValid() { return true; }
        static class Transaction implements AutoCloseable {
            void apply() {}
            public void close() {}
        }
    }
    static class TaskOrganizer extends HashMap<Integer, TaskAppearedInfo> {
        TaskAppearedInfo getTaskAppearedInfo(int id) { return get(id); }
    }
    static class AppHandleAndHeaderVisibilityHelper {
        boolean shouldShowAppHandleOrHeader(RunningTaskInfo info) {
            return WaydroidMode.isFullUi();
        }
    }

    static class ViewModel {
        final TaskOrganizer mTaskOrganizer = new TaskOrganizer();
        final ArraySet<Integer> mWaydroidSuppressedHandles = new ArraySet<>();
        final AppHandleAndHeaderVisibilityHelper mAppHandleAndHeaderVisibilityHelper =
                new AppHandleAndHeaderVisibilityHelper();
        final Supplier<SurfaceControl.Transaction> mTransactionFactory =
                SurfaceControl.Transaction::new;
        final Map<Integer, RunningTaskInfo> decorations = new HashMap<>();

        void forAllWindowDecorations(Consumer<TaskAppearedInfo> consumer) {
            decorations.keySet().forEach(id -> consumer.accept(mTaskOrganizer.get(id)));
        }
        void destroyWindowDecoration(RunningTaskInfo info) { decorations.remove(info.taskId); }

        void createWindowDecoration(RunningTaskInfo info, SurfaceControl leash,
                SurfaceControl.Transaction start, SurfaceControl.Transaction finish,
                boolean inSyncWithTransition) {
            check(leash == mTaskOrganizer.get(info.taskId).getLeash(), "organizer leash");
            mWaydroidSuppressedHandles.remove(info.taskId);
            check(decorations.putIfAbsent(info.taskId, info) == null, "duplicate decoration");
        }

        boolean open(int id, int display, boolean freeform) {
            final var info = new RunningTaskInfo(id, display, freeform);
            final var leash = new SurfaceControl();
            mTaskOrganizer.put(id, new TaskAppearedInfo(info, leash));
            return onTaskOpening(info, leash, new SurfaceControl.Transaction(),
                    new SurfaceControl.Transaction());
        }

        /* VIEW_MODEL */
    }

    static void check(boolean condition, String message) {
        if (!condition) throw new AssertionError(message);
    }

    static void select(Service service, Boolean multi, String active) {
        SystemProperties.multiWindows = multi;
        SystemProperties.activeApps = active;
        service.refreshWindowMode();
    }

    static void checkModeMatrix() {
        for (Boolean multi : new Boolean[]{null, false, true}) {
            for (String app : new String[]{null, "", "none", "Waydroid", APP}) {
                final var service = new Service();
                final var resolver = service.mContext.resolver;
                resolver.values.put(PER_APP, 1);
                resolver.values.put(SINGLE, 1);
                select(service, multi, app);
                final boolean perApp = APP.equals(app) && Boolean.TRUE.equals(multi);
                final boolean single = APP.equals(app) && !perApp;
                check(resolver.values.get(PER_APP) == (perApp ? 1 : 0), "per-app " + multi + app);
                check(resolver.values.get(SINGLE) == (single ? 1 : 0), "single " + multi + app);
            }
        }
    }

    static void checkRunningTasks() {
        final var service = new Service();
        final var model = new ViewModel();
        final int[] barChanges = {0};
        select(service, false, "Waydroid");
        WaydroidMode.addChangeCallback(service.mContext, () -> barChanges[0]++);
        WaydroidMode.addDecorationChangeCallback(service.mContext, model::onWaydroidModeChanged);
        check(model.open(1, 0, false), "full UI handle");
        check(model.open(2, 0, true), "freeform caption");
        check(model.open(3, 1, false), "other display handle");

        select(service, false, APP);
        check(model.decorations.keySet().equals(Set.of(2, 3)), "suppress an existing app handle");
        check(!model.open(4, 0, false), "suppress a newly launched app handle");
        check(!model.open(5, 0, false), "suppress an app handle before task closes");
        model.mTaskOrganizer.remove(5);
        model.mTaskOrganizer.get(4).getTaskInfo().isVisibleRequested = false;
        select(service, false, "com.android.settings");
        check(WaydroidMode.isSingleAppWindow(), "stay in single-app mode while navigating");

        select(service, false, "Waydroid");
        check(model.decorations.keySet().equals(Set.of(1, 2, 3)), "restore the same live task only");
        check(service.navigationUpdates == 1 && barChanges[0] == 0,
                "single-app/full UI transitions leave bar and navigation policy in place");

        select(service, true, APP);
        check(!WaydroidMode.isFullUi() && model.decorations.isEmpty(), "existing per-app behavior");
        select(service, true, "Waydroid");
        check(WaydroidMode.isFullUi() && barChanges[0] == 2, "existing bar callbacks");
    }

    public static void main(String[] args) {
        checkModeMatrix();
        checkRunningTasks();
        System.out.println("PASS 15 mode cases and live app-handle suppression/restoration");
    }
}
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("frameworks_base", type=Path, help="frameworks/base after upstream patches")
    parser.add_argument("lineage_sdk", type=Path, help="lineage-sdk after upstream patches")
    args = parser.parse_args()

    with TemporaryDirectory() as directory:
        scratch = Path(directory)
        base, sdk = scratch / "frameworks-base", scratch / "lineage-sdk"
        apply_to_copy(args.frameworks_base, base,
                      [MODE, VIEW_MODEL, SHELL / "ShellTaskOrganizer.java"],
                      "frameworks-base-waydroid-single-app-handle.patch")
        apply_to_copy(args.lineage_sdk, sdk, [SERVICE], "lineage-sdk-waydroid-single-app-window.patch")
        service = (sdk / SERVICE).read_text()
        if method(service, "applyNavigationMode") != method(
                (args.lineage_sdk / SERVICE).read_text(), "applyNavigationMode"):
            raise AssertionError("Navigation overlay policy changed")

        fields_start = service.index("    private static final String SETTING_PER_APP_WINDOWS")
        fields_end = service.index("    private int readWindowMode()")
        mode_fields = service[fields_start:fields_end]
        service_code = mode_fields + "\n".join(method(service, name) for name in (
            "readWindowMode", "publishWindowMode", "modeForSystemBars", "refreshWindowMode"))
        mode = (base / MODE).read_text().split("public final class WaydroidMode", 1)[1]
        view_model = (base / VIEW_MODEL).read_text()
        model_code = "\n".join(method(view_model, name) for name in (
            "shouldShowWindowDecor", "onTaskOpening", "onWaydroidModeChanged",
            "restoreWaydroidAppHandles"))
        model_code = (model_code.replace("ActivityManager.RunningTaskInfo", "RunningTaskInfo")
                      .replace("try (Transaction ", "try (SurfaceControl.Transaction "))
        test = scratch / "AppWindowTest.java"
        test.write_text(JAVA.replace("/* SERVICE */", service_code)
                        .replace("/* WAYDROID_MODE */", "static final class WaydroidMode" + mode)
                        .replace("/* VIEW_MODEL */", model_code))
        subprocess.run(["java", "--source", "17", test], check=True)


if __name__ == "__main__":
    main()
