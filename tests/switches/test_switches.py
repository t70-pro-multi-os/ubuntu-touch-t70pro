# SPDX-License-Identifier: GPL-3.0-or-later
"""Offline tests of overlay/system/usr/bin/t70pro-switches.

  python3 -B -m unittest discover -s tests/switches -v

Each test builds a fake root that looks like the tablet in the kbase GPU mode
with stock values (a getprop that lists Android properties, processes with
their environment, a device tree, module parameters, sysfs, procfs and
debugfs files, vendor configuration files, a kernel configuration and a
compositor log), runs the tool on it with T70PRO_SWITCHES_ROOT and checks the
verdicts. Files that only root reads are made unreadable, so the tests run as
an ordinary user. tests/switches/table.json has one entry per reader and rule;
the shipped table is checked for its form, for the text rules of the
repository and against the same fake root.
"""
import gzip
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
TOOL = os.path.join(REPO, "overlay/system/usr/bin/t70pro-switches")
SHIPPED = os.path.join(REPO, "overlay/system/usr/share/t70pro/switches.json")
TEST_TABLE = os.path.join(HERE, "table.json")
README = os.path.join(REPO, "README.md")

SECRETS = (
    "T70SECRET1234",
    "T70P2312345678",
    "SECRETKEYVALUE",
    "02:00:00:aa:bb:cc",
    "020000aabbcc",
    "02.00.00.aa.bb.cc",
    "0200.00aa.bbcc",
    "860000000000001",
    "86-000000-000000-1",
)
VERDICTS = {"ON", "OFF", "ABSENT", "UNREADABLE", "UNKNOWN"}

PROPS = {
    "ro.vendor.mtk_sec_video_path_support": "1",
    "ro.vendor.pq.mtk_aal_support": "0",
    "ro.vendor.pq.mtk_dre30_support": "0",
    "ro.vendor.pq.mtk_backlight_smooth_support": "0",
    "ro.vendor.pq.mtk_ultra_dimming_support": "0",
    "ro.vendor.pq.mtk_pq_video_whitelist_support": "0",
    "ro.vendor.mtk_hdr_video_support": "7",
    "ro.vendor.mtk_ovl_bringup": "0",
    "ro.vendor.mtk_support_stylus": "1",
    "ro.vendor.mtk_backlight_hwc_support": "0",
    "ro.surface_flinger.has_HDR_display": "false",
    "debug.mediatek.disp_decompress": "0",
    "ro.hardware.egl": "mali",
    "ro.hardware.vulkan": "mali",
    "ro.vendor.mtk.gpu.sw3d": "0",
    "ro.vendor.arm.egl.configs.r8_g8_b8_a8_32bit_fixed.framebuffer_target": "false",
    "ro.build.type": "userdebug",
    "init.svc.vendor.mtkpower-service.mediatek": "running",
    "init.svc.vender.mediatek.hardware.pq_aidl-default": "running",
    "vendor.mtk.hwc.HWC_PLAT_SWITCH_0x100": "-1",
    "vendor.debug.hwc.plat_switch_x": "-1",
    "vendor.debug.hwc.mac_addr": "02:00:00:aa:bb:cc",
    "vendor.debug.hwc.dump_id": "02:00:00:aa:bb:cc",
    "ro.serialno": "T70SECRET1234",
    "ro.boot.serialno": "T70SECRET1234",
    "persist.radio.imei": "860000000000001",
}

CUST_PQ = """<?xml version="1.0" encoding="UTF-8"?>
<root>
    <PQ_modes PQID="0" Counts="1" Default="0">
        <Mode ModeID="0" FeatureCounts="1" Name="HAL_native">
            <Feature FeatureID="0x0100" Type="Normal" DataSize="4">4c060000</Feature>
        </Mode>
    </PQ_modes>
    <FeatureOptions>
        <Feature FeatureName="MTK_AAL_SUPPORT" Enable="1"/>
        <Feature FeatureName="MTK_BACKLIGHT_SMOOTH_SUPPORT" Enable="0"/>
        <Feature FeatureName="MTK_ULTRA_DIMMING_SUPPORT" Enable="1"/>
        <Feature FeatureName="MTK_DRE30_SUPPORT" Enable="0" Version="25" Value="0x0"/>
    </FeatureOptions>
</root>
"""

AUDIO_OPTIONS = """<?xml version="1.0" encoding="UTF-8"?>
<AudioParamOptions>
 <Param name="MTK_DUAL_MIC_SUPPORT" value="no" />
 <Param name="MTK_AUDIO_NUMBER_OF_MIC" value="1" />
</AudioParamOptions>
"""

HELPER_NAMES = ["MTK_DRM_OPT_STAGE", "MTK_DRM_OPT_RPO", "MTK_DRM_OPT_OVL_WCG", "MTK_DRM_OPT_LFR"]
HELPER_VALUES = [1, 1, 0, 1]


def cells(*values):
    return b"".join(v.to_bytes(4, "big") for v in values)


def strings(*values):
    return b"".join(v.encode() + b"\0" for v in values)


class FakeRoot:
    """A tablet in the kbase mode with stock values, under a temporary directory."""

    def __init__(self, mode="kbase", props=None):
        self.path = tempfile.mkdtemp(prefix="t70pro-switches-")
        self.locked = []
        self.put("run/t70pro/gpu-mode", mode + "\n")
        self.set_props(PROPS if props is None else props)
        getprop_sh = (
            "#!/bin/sh\n"
            f"f='{self.path}/fake/getprop.txt'\n"
            "if [ $# -eq 0 ]; then\n"
            "    exec cat \"$f\"\n"
            "fi\n"
            "exec awk -v k=\"[$1]: [\" "
            "'index($0, k) == 1 { v = substr($0, length(k) + 1); sub(/\\]$/, \"\", v); print v; exit }' \"$f\"\n"
        )
        self.put("usr/bin/getprop", getprop_sh, 0o755)
        # processes: Android container init, system compositor (root's, so its
        # environment is unreadable), the shell, a kernel thread
        self.put("proc/100/cmdline", b"/system/bin/init\0")
        self.put("proc/100/comm", "init\n")
        self.put("proc/120/cmdline", b"/usr/sbin/lomiri-system-compositor\0--disable-overlays=false\0")
        self.put("proc/120/comm", "lomiri-system-c\n")
        self.put("proc/120/environ", b"MIR_ANDROID_FORCE_HWC2=1\0")
        self.lock("proc/120/environ")
        self.put("proc/240/cmdline", b"/usr/bin/lomiri\0--mode=full-shell\0")
        self.put("proc/240/comm", "lomiri\n")
        self.put("proc/240/environ",
                 b"HOME=/home/phablet\0MALI_DFC_ALLOW_PILOTS=0\0MALI_DEVICE_KEY=SECRETKEYVALUE\0")
        self.put("proc/31/cmdline", b"")
        self.put("proc/31/comm", "kworker/u16:0\n")
        self.put("proc/cmdline",
                 "console=tty0 8250.nr_uarts=3 androidboot.serialno=T70P2312345678 androidboot.hardware=mt6789\n")
        self.put("proc/config.gz", gzip.compress(
            b"CONFIG_SYNC_FILE=y\nCONFIG_DEBUG_FS=y\n# CONFIG_MALI_DEVFREQ is not set\n"))
        self.put("proc/gpufreqv2/fix_target_opp_index", "[GPUFREQ-DEBUG] fixed OPP index is disabled\n")
        self.mkdir("proc/android_touch")
        # device tree (the stock tree: no himax,stylus-func)
        dt = "proc/device-tree/"
        self.put(dt + "compatible", strings("mediatek,MT6789"))
        self.put(dt + "soc/disp_aal0@1400c000/mtk-aal-support", cells(1))
        self.put(dt + "soc/disp_aal0@1400c000/mtk-dre30-support", cells(0))
        self.put(dt + "soc/disp_ccorr0@1400b000/ccorr-linear", cells(1))
        self.put(dt + "soc/dispsys_config@14000000/helper-name", strings(*HELPER_NAMES))
        self.put(dt + "soc/dispsys_config@14000000/helper-value", cells(*HELPER_VALUES))
        self.put(dt + "soc/mtk-leds/backlight/max-brightness", cells(255))
        self.put(dt + "soc/mtk-leds/backlight/max-hw-brightness", cells(2047))
        self.put(dt + "soc/mali@13000000/compatible", strings("mediatek,mali", "arm,mali-valhall"))
        self.put(dt + "soc/gpufreq/compatible", strings("mediatek,gpufreq"))
        for node in ("pe", "pe2", "pe45"):
            self.put(dt + f"{node}/status", strings("disabled"))
        self.put(dt + "pe/ta-12v-support", b"")
        self.put(dt + "charger/compatible", strings("mediatek,charger"))
        sc = dt + "soc/i2c@1101a000/sc8989x@6A/"
        for name in ("hvdcp-en", "ico-en", "auto-dpdm-en", "en-timer"):
            self.put(sc + "sc,sc8989x," + name, cells(0))
        self.put(dt + "soc/i2c@11e00000/himax_ts@48/compatible", strings("himax,hxcommon"))
        self.put(dt + "soc/i2c@11e01000/aw882xx@34/compatible", strings("awinic,aw882xx_smartpa"))
        self.put(dt + "soc/i2c@11e01000/aw882xx@35/compatible", strings("awinic,aw882xx_smartpa"))
        self.put(dt + "soc/i2c@1101a000/husb311@4e/dpm_caps/attempt_enter_dp_mode", b"")
        self.put(dt + "soc/wifi@18000000/local-mac-address", bytes.fromhex("020000aabbcc"))
        # modules, sysfs, debugfs, dev nodes
        kb = "sys/module/mali_kbase_mt6789_a16w_jm/parameters/"
        for name, value in (("large_page_conf", "off"), ("kbase_page_migration_enabled", "0"),
                            ("fully_backed_gpf_memory", "N"), ("corestack_driver_control", "N"),
                            ("kbase_unprivileged_global_profiling", "0")):
            self.put(kb + name, value + "\n")
        for name, value in (("gpu_dvfs_enable", "1"), ("is_GED_KPI_enabled", "1"),
                            ("boost_gpu_enable", "0"), ("ged_smart_boost", "0"),
                            ("g_gpu_timer_based_emu", "0")):
            self.put("sys/module/ged/parameters/" + name, value + "\n")
        self.mkdir("sys/module/mali_mgm")
        mali = "sys/class/misc/mali0/device/"
        self.put(mali + "power_policy", "[coarse_demand] always_on\n")
        self.put(mali + "scheduling/serialize_jobs", "[none]intra-slot inter-slot full full-reset \n")
        self.lock(mali + "scheduling/serialize_jobs")
        self.mkdir("sys/class/devfreq/10012000.dvfsrc")
        self.put("sys/kernel/ged/hal/frame_base_optimize", "1\n")
        self.put("sys/kernel/fpsgo/common/fpsgo_enable", "1\n")
        self.put("sys/devices/system/cpu/perf/gpu_pmu_enable", "gpu_pmu_enable = 0 is_working = 0\n")
        self.put("sys/devices/platform/charger/sw_jeita", "0\n")
        self.put("sys/kernel/debug/mali0/regs_history_enabled", "N\n")
        self.lock("sys/kernel/debug")
        for heap in ("system", "mtk_mm", "mtk_mm-uncached", "mtk_prot_region", "mtk_svp_region-aligned"):
            self.put("dev/dma_heap/" + heap, "")
        self.put("dev/dri/card0", "")
        # vendor and system files
        self.put("vendor/etc/cust_pq.xml", CUST_PQ)
        self.put("vendor/etc/mali_platform.config",
                 "PLATFORM_AGT_FREQUENCY_KHZ=13000\nOSU_PROTECTED_MEMORY_HEAP_NAME=mtk_svp_region-aligned\n")
        self.put("vendor/etc/public.libraries.txt", "libOpenCL.so\n")
        self.put("vendor/etc/audio_param/AudioParamOptions_vext.xml", AUDIO_OPTIONS)
        self.put("vendor/firmware/WMT_SOC.cfg", "coex_wmt_ant_mode=1\n\nwmt_gps_lna_pin=0\nwmt_gps_lna_enable=0\n")
        self.put("system/lib64/libEGL.so", b"\x7fELF\0EGL_KHR_image EGL_KHR_image_base \0")
        self.put("etc/deviceinfo/devices/T70Pro.yaml",
                 "T70Pro:\n  Vendor: Teclast\n  MirAndroidPlatformHwc2DeviceComposition: true # overlay planes\n")
        self.put("etc/default/lsc-wrapper.d/10-force-hwc2.conf", "export MIR_ANDROID_FORCE_HWC2=1\n")
        self.mkdir("var/lib/lomiri-system-compositor")
        self.put("var/log/lightdm/lomiri-system-compositor.log",
                 "[mir] HWC2 compat layer: z-order not available, changed composition types available\n")
        self.mkdir("var/log/t70pro")

    def set_props(self, props):
        listing = "".join(f"[{k}]: [{v}]\n" for k, v in sorted(props.items()))
        self.put("fake/getprop.txt", listing)

    def put(self, rel, data, mode=0o644):
        path = os.path.join(self.path, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(data.encode() if isinstance(data, str) else data)
        os.chmod(path, mode)

    def mkdir(self, rel):
        os.makedirs(os.path.join(self.path, rel), exist_ok=True)

    def lock(self, rel):
        """Readable by root only, as on the tablet."""
        path = os.path.join(self.path, rel)
        os.chmod(path, 0)
        self.locked.append(path)

    def snapshot(self):
        state = {}
        for here, dirs, files in os.walk(self.path):
            for name in dirs + files:
                path = os.path.join(here, name)
                st = os.lstat(path)
                state[path] = (st.st_mode, st.st_size, st.st_mtime_ns)
        return state

    def remove(self):
        for path in self.locked:
            if os.path.exists(path):
                os.chmod(path, 0o755 if os.path.isdir(path) else 0o644)
        shutil.rmtree(self.path)


def run(root, *args, table=None, cwd=None):
    env = dict(os.environ, T70PRO_SWITCHES_ROOT=root.path)
    cmd = [sys.executable, "-B", TOOL] + (["--table", table] if table else []) + list(args)
    return subprocess.run(cmd, capture_output=True, text=True, env=env, cwd=cwd, timeout=60)


@unittest.skipIf(os.geteuid() == 0, "runs as an ordinary user: root reads every file")
class Readers(unittest.TestCase):
    """tests/switches/table.json on the fake root."""

    @classmethod
    def setUpClass(cls):
        cls.root = FakeRoot()
        cls.before = cls.root.snapshot()
        cls.done = run(cls.root, "--json", table=TEST_TABLE)
        cls.report = json.loads(cls.done.stdout)
        cls.by_id = {r["id"]: r for r in cls.report["entries"]}
        cls.text = run(cls.root, table=TEST_TABLE)

    @classmethod
    def tearDownClass(cls):
        cls.root.remove()

    def verdict(self, id):
        return self.by_id[id]["verdict"]

    def test_runs(self):
        self.assertEqual(self.done.returncode, 0, self.done.stderr)
        self.assertEqual(self.report["mode"], "kbase")
        self.assertFalse(self.report["root"])

    def test_on(self):
        for id in ("prop-on", "prop-unset-on", "prop-nonzero", "xml-on", "assign-nonzero", "line-present",
                   "dt-boolean", "dt-helper-on", "dt-compatible-on", "kconfig-on",
                   "devnode-on", "env-any", "chain-second", "prop-any-set", "cmdline-param"):
            self.assertEqual(self.verdict(id), "ON", self.by_id[id])

    def test_off(self):
        for id in ("prop-off", "prop-boot-any", "env-value", "xml-off", "contains-off",
                   "log-regex", "dt-off-absent", "dt-cells", "dt-status", "dt-helper-off",
                   "dt-compatible-off", "param-yn", "sysfs-bracket", "sysfs-extract", "procfs-regex",
                   "kconfig-not-set", "kthread-off", "build-time-off"):
            self.assertEqual(self.verdict(id), "OFF", self.by_id[id])

    def test_absent(self):
        for id in ("dt-node-missing", "param-module-missing", "file-missing", "env-no-process",
                   "sysfs-exists", "procfs-compiled-out", "module-absent",
                   "sysfs-file-missing", "param-file-missing"):
            self.assertEqual(self.verdict(id), "ABSENT", self.by_id[id])
        self.assertEqual(self.by_id["dt-node-missing"]["why"], "no device tree node /soc/not-there@0")
        self.assertEqual(self.by_id["procfs-compiled-out"]["why"], "built without HX_SMART_WAKEUP")
        self.assertIn("no no-such-program process", self.by_id["env-no-process"]["why"])

    def test_unreadable(self):
        for id in ("sysfs-root-only", "debugfs-root-only", "chain-first-unreadable"):
            self.assertEqual(self.verdict(id), "UNREADABLE", self.by_id[id])
            self.assertIn("needs root", self.by_id[id]["why"])
        self.assertIn("comes first", self.by_id["chain-first-unreadable"]["why"])
        self.assertEqual(self.verdict("mode-panfrost"), "UNREADABLE")
        self.assertIn("panfrost mode only", self.by_id["mode-panfrost"]["why"])
        self.assertEqual(self.report["need_root"], 3)

    def test_unknown(self):
        self.assertEqual(self.verdict("prop-unknown"), "UNKNOWN")
        self.assertEqual(self.by_id["prop-unknown"]["value"], "7")

    def test_values(self):
        self.assertEqual(self.by_id["dt-cells"]["value"], "255")
        self.assertEqual(self.by_id["dt-boolean"]["value"], "present")
        self.assertEqual(self.by_id["dt-status"]["value"], "disabled")
        self.assertEqual(self.by_id["sysfs-bracket"]["value"], "[coarse_demand] always_on")
        self.assertEqual(self.by_id["sysfs-extract"]["value"], "0")
        self.assertEqual(self.by_id["env-value"]["value"], "0")
        self.assertEqual(self.by_id["env-value"]["why"], "in lomiri")
        self.assertEqual(self.by_id["log-regex"]["value"], "z-order not available")
        self.assertEqual(self.by_id["cmdline-param"]["value"], "3")
        self.assertEqual(self.by_id["chain-second"]["value"],
                         "true (MirAndroidPlatformHwc2DeviceComposition in T70Pro.yaml)")
        self.assertEqual(self.by_id["dt-compatible-on"]["why"], "node /soc/mali@13000000")
        self.assertEqual(self.by_id["env-any"]["value"], "MALI_DFC_ALLOW_PILOTS=0")

    def test_refused(self):
        self.assertEqual(sorted(self.report["refused"]), ["device-serial", "wifi-address"])
        self.assertNotIn("device-serial", self.by_id)
        self.assertIn("refused (names of device-unique values): device-serial, wifi-address",
                      self.text.stdout)

    def test_no_device_unique_values(self):
        for out in (self.done.stdout, self.text.stdout, self.done.stderr, self.text.stderr):
            for secret in SECRETS:
                self.assertNotIn(secret, out)
            self.assertNotIn("mac_addr", out)
            self.assertNotIn("MALI_DEVICE_KEY", out)
        self.assertIn("vendor.debug.hwc.dump_id=(withheld)", self.by_id["prop-any-set"]["value"])

    def test_text_lines(self):
        lines = self.text.stdout.splitlines()
        self.assertTrue(lines[0].startswith(f"t70pro-switches: {len(self.by_id)} entries, GPU mode kbase, ordinary user"))
        entry_lines = [l for l in lines if l.split(" ", 1)[0] in VERDICTS]
        self.assertEqual(len(entry_lines), len(self.by_id))
        off = [l for l in entry_lines if l.startswith("OFF ")]
        self.assertTrue(all(" | " in l for l in entry_lines))
        line = next(l for l in off if l.startswith("OFF        prop-off:"))
        self.assertEqual(line, "OFF        prop-off: a property that is off | ro.vendor.pq.mtk_aal_support = 0"
                               " | to turn on: set it to 1 (risk: brightness changes)")
        self.assertIn("3 entries need root: sudo t70pro-switches", lines)

    def test_off_only(self):
        done = run(self.root, "--off", table=TEST_TABLE)
        entry_lines = [l for l in done.stdout.splitlines() if l.split(" ", 1)[0] in VERDICTS]
        self.assertTrue(entry_lines)
        self.assertTrue(all(l.startswith("OFF ") for l in entry_lines))
        self.assertEqual(len(entry_lines), sum(1 for r in self.by_id.values() if r["verdict"] == "OFF"))

    def test_one_area_and_one_entry(self):
        done = run(self.root, "--json", "procs", table=TEST_TABLE)
        ids = {r["id"] for r in json.loads(done.stdout)["entries"]}
        self.assertEqual(ids, {"chain-first-unreadable", "env-value", "env-any", "env-no-process"})
        done = run(self.root, "--json", "dt-status", table=TEST_TABLE)
        self.assertEqual([r["id"] for r in json.loads(done.stdout)["entries"]], ["dt-status"])
        done = run(self.root, "no-such-area", table=TEST_TABLE)
        self.assertEqual(done.returncode, 2)

    def test_areas(self):
        done = run(self.root, "--areas", table=TEST_TABLE)
        self.assertEqual(done.returncode, 0)
        self.assertRegex(done.stdout, r"(?m)^kernel\s+\d+\s+Device tree")

    def test_reads_only(self):
        run(self.root, table=TEST_TABLE)
        run(self.root, table=SHIPPED)
        self.assertEqual(self.root.snapshot(), self.before)


@unittest.skipIf(os.geteuid() == 0, "runs as an ordinary user: root reads every file")
class Save(unittest.TestCase):

    def setUp(self):
        self.root = FakeRoot()

    def tearDown(self):
        self.root.remove()

    def test_default_path(self):
        done = run(self.root, "--save", table=TEST_TABLE)
        self.assertEqual(done.returncode, 0, done.stderr)
        logs = os.listdir(os.path.join(self.root.path, "var/log/t70pro"))
        self.assertEqual(len(logs), 1)
        self.assertRegex(logs[0], r"^switches-\d{8}-\d{6}\.txt$")
        with open(os.path.join(self.root.path, "var/log/t70pro", logs[0])) as f:
            self.assertEqual(f.read(), done.stdout)
        self.assertIn("saved: /var/log/t70pro/" + logs[0], done.stderr)

    def test_save_flag_does_not_swallow_area(self):
        workdir = tempfile.mkdtemp(prefix="t70pro-cwd-")
        try:
            done = run(self.root, "--save", "procs", table=TEST_TABLE, cwd=workdir)
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertFalse(os.path.exists(os.path.join(workdir, "procs")))
            logs = os.listdir(os.path.join(self.root.path, "var/log/t70pro"))
            self.assertEqual(len(logs), 1)
            self.assertIn("in procs,", done.stdout)
        finally:
            shutil.rmtree(workdir)

    def test_json_to_output_file(self):
        target = os.path.join(self.root.path, "report.json")
        done = run(self.root, "--json", "--output", target, table=TEST_TABLE)
        self.assertEqual(done.returncode, 0, done.stderr)
        with open(target) as f:
            self.assertEqual(json.load(f)["mode"], "kbase")
        self.assertIn("saved: " + target, done.stderr)

    def test_output_does_not_create_missing_parent(self):
        target = os.path.join(self.root.path, "new/dir/deep/report.txt")
        done = run(self.root, "--output", target, table=TEST_TABLE)
        self.assertEqual(done.returncode, 1)
        self.assertFalse(os.path.exists(os.path.join(self.root.path, "new")))

    def test_unwritable(self):
        self.root.lock("var/log/t70pro")
        done = run(self.root, "--save", table=TEST_TABLE)
        self.assertEqual(done.returncode, 1)
        self.assertIn("run it with sudo or give --output FILE", done.stderr)
        self.assertEqual(done.stdout, "")


@unittest.skipIf(os.geteuid() == 0, "runs as an ordinary user: root reads every file")
class EdgeCases(unittest.TestCase):
    """Boundary conditions, reader semantics, and safety rules."""

    def setUp(self):
        self.root = FakeRoot()

    def tearDown(self):
        self.root.remove()

    def run_shipped(self, *args):
        done = run(self.root, "--json", *args)
        self.assertEqual(done.returncode, 0, done.stderr)
        report = json.loads(done.stdout)
        return report, {r["id"]: r for r in report["entries"]}

    def test_missing_switch_file_is_absent(self):
        os.remove(os.path.join(self.root.path, "sys/class/misc/mali0/device/power_policy"))
        os.remove(os.path.join(self.root.path, "sys/module/ged/parameters/gpu_dvfs_enable"))
        os.remove(os.path.join(self.root.path, "proc/gpufreqv2/fix_target_opp_index"))
        os.remove(os.path.join(self.root.path, "sys/devices/platform/charger/sw_jeita"))
        _, by_id = self.run_shipped()
        for eid in ("kbase-power-policy", "ged-dvfs", "gpufreq-fixed-opp", "charger-sw-jeita"):
            self.assertEqual(by_id[eid]["verdict"], "ABSENT", by_id[eid])

    def test_stopped_container_marks_properties_and_traced_unreadable(self):
        # Remove Android's /system/bin/init while leaving stale getprop output.
        shutil.rmtree(os.path.join(self.root.path, "proc/100"))
        _, by_id = self.run_shipped()
        for eid in ("pq-service", "power-hal", "allocator-afbc-veto", "profiling-traced-socket"):
            self.assertEqual(by_id[eid]["verdict"], "UNREADABLE", by_id[eid])
            self.assertIn("Android container not running", by_id[eid]["why"])

    def test_display_lfr_split_and_owner(self):
        _, by_id = self.run_shipped("display")
        self.assertEqual(by_id["display-lfr-option"]["verdict"], "ON")
        self.assertEqual(by_id["display-lfr-panel"]["verdict"], "OFF")
        self.assertIn("lfr_enable = 1", by_id["display-lfr-panel"]["turn_on"])
        os.remove(os.path.join(self.root.path, "dev/dri/card0"))
        _, by_id = self.run_shipped("display")
        self.assertEqual(by_id["display-lfr-panel"]["verdict"], "ABSENT")
        self.assertEqual(by_id["display-esd"]["verdict"], "ABSENT")

    def test_ged_core_scaling_reads_dcs_policy_support_ignoring_status(self):
        dcs = "proc/device-tree/soc/gpu_dcs/"
        self.root.put(dcs + "compatible", strings("mediatek,gpu_dcs"))
        self.root.put(dcs + "status", strings("okay"))
        self.root.put(dcs + "dcs-policy-support", cells(0))
        _, by_id = self.run_shipped("ged-core-scaling")
        self.assertEqual(by_id["ged-core-scaling"]["verdict"], "OFF", by_id["ged-core-scaling"])

        self.root.put(dcs + "status", strings("disabled"))
        self.root.put(dcs + "dcs-policy-support", cells(1))
        _, by_id = self.run_shipped("ged-core-scaling")
        self.assertEqual(by_id["ged-core-scaling"]["verdict"], "ON", by_id["ged-core-scaling"])

        os.remove(os.path.join(self.root.path, dcs + "dcs-policy-support"))
        _, by_id = self.run_shipped("ged-core-scaling")
        self.assertEqual(by_id["ged-core-scaling"]["verdict"], "OFF", by_id["ged-core-scaling"])

    def test_gpud_combine_any_and_requires_and_exclude(self):
        props = dict(PROPS)
        props["vendor.debug.gpud.init"] = "x"
        props["persist.vendor.debug.gpud.init"] = "--enabled"
        props["vendor.debug.gpud.misc.crc.disable"] = "1"
        self.root.set_props(props)
        _, by_id = self.run_shipped("gpud")
        self.assertEqual(by_id["gpud-enabled"]["verdict"], "ON", by_id["gpud-enabled"])
        self.assertEqual(by_id["gpud-crc"]["verdict"], "OFF", by_id["gpud-crc"])
        # gpud-workarounds excludes the six individual .disable properties.
        self.assertEqual(by_id["gpud-workarounds"]["verdict"], "OFF", by_id["gpud-workarounds"])

        # With gpud off, crc.disable=1 is ignored so CRC stays ON.
        props.pop("persist.vendor.debug.gpud.init")
        props["vendor.debug.gpud.misc.finish"] = "1"
        self.root.set_props(props)
        _, by_id = self.run_shipped("gpud")
        self.assertEqual(by_id["gpud-enabled"]["verdict"], "OFF")
        self.assertEqual(by_id["gpud-crc"]["verdict"], "ON", by_id["gpud-crc"])
        self.assertIn("ignored while gpud is off", by_id["gpud-crc"]["why"])
        self.assertEqual(by_id["gpud-workarounds"]["verdict"], "OFF", by_id["gpud-workarounds"])
        self.assertIn("ignored while gpud is off", by_id["gpud-workarounds"]["why"])

        # Single-entry selection still checks gpud-enabled.
        _, one = self.run_shipped("gpud-crc")
        self.assertEqual(one["gpud-crc"]["verdict"], "ON")
        self.assertIn("ignored while gpud is off", one["gpud-crc"]["why"])

    def test_dual_amplifiers_combine_all_and_runtime_phase_sync(self):
        amp34 = "proc/device-tree/soc/i2c@11e01000/aw882xx@34/"
        amp35 = "proc/device-tree/soc/i2c@11e01000/aw882xx@35/"
        self.root.put(amp34 + "dc-flag", cells(0))
        self.root.put(amp35 + "dc-flag", cells(1))
        _, by_id = self.run_shipped("amp-dc-protection")
        self.assertEqual(by_id["amp-dc-protection"]["verdict"], "UNKNOWN", by_id["amp-dc-protection"])
        self.assertIn("sources differ", by_id["amp-dc-protection"]["why"])

        self.root.put(amp34 + "dc-flag", cells(1))
        _, by_id = self.run_shipped("amp-dc-protection")
        self.assertEqual(by_id["amp-dc-protection"]["verdict"], "ON", by_id["amp-dc-protection"])

        # Runtime sysfs overrides DT for amp-phase-sync.
        self.root.put(amp34 + "sync-flag", cells(0))
        self.root.put(amp35 + "sync-flag", cells(0))
        self.root.put("sys/bus/i2c/devices/6-0034/phase_sync", "sync flag : 1\n")
        self.root.put("sys/bus/i2c/devices/6-0035/phase_sync", "sync flag : 1\n")
        _, by_id = self.run_shipped("amp-phase-sync")
        self.assertEqual(by_id["amp-phase-sync"]["verdict"], "ON", by_id["amp-phase-sync"])

    def test_charger_ic_timer_runtime_override(self):
        _, by_id = self.run_shipped("charger-ic-timer")
        self.assertEqual(by_id["charger-ic-timer"]["verdict"], "OFF")
        self.root.put("proc/mtk_battery_cmd/en_safety_timer", "1\n")
        _, by_id = self.run_shipped("charger-ic-timer")
        self.assertEqual(by_id["charger-ic-timer"]["verdict"], "ON", by_id["charger-ic-timer"])

    def test_absent_reasons_and_missing_log(self):
        # Touch owner present -> entry['absent']; touch owner absent -> 'no /proc/android_touch'.
        _, by_id = self.run_shipped("touch-wake-gesture")
        self.assertEqual(by_id["touch-wake-gesture"]["verdict"], "ABSENT")
        self.assertIn("HX_SMART_WAKEUP", by_id["touch-wake-gesture"]["why"])
        shutil.rmtree(os.path.join(self.root.path, "proc/android_touch"))
        _, by_id = self.run_shipped("touch-wake-gesture")
        self.assertEqual(by_id["touch-wake-gesture"]["verdict"], "ABSENT")
        self.assertEqual(by_id["touch-wake-gesture"]["why"], "no /proc/android_touch")

        # usb-displayport has absent reason even when property is present.
        _, by_id = self.run_shipped("usb-displayport")
        self.assertEqual(by_id["usb-displayport"]["verdict"], "ABSENT")
        self.assertIn("USB 2.0", by_id["usb-displayport"]["why"])

        # Log kind with no log files gives UNKNOWN rather than ABSENT.
        os.remove(os.path.join(self.root.path, "var/log/lightdm/lomiri-system-compositor.log"))
        done = run(self.root, "--json", "log-regex", table=TEST_TABLE)
        entry = json.loads(done.stdout)["entries"][0]
        self.assertEqual(entry["verdict"], "UNKNOWN", entry)

    def test_dfc_default_falls_through_to_mali_configs(self):
        # Remove root-locked compositor so lomiri env + config files are read.
        shutil.rmtree(os.path.join(self.root.path, "proc/120"))
        self.root.put("proc/240/environ", b"MALI_DFC_ALLOW_PILOTS=DEFAULT\0")
        self.root.put("data/data/com.mali.testjava/mali_debug.config", "DFC_ALLOW_PILOTS=OFF\n")
        _, by_id = self.run_shipped("dfc-pilots")
        self.assertEqual(by_id["dfc-pilots"]["verdict"], "OFF", by_id["dfc-pilots"])
        self.assertIn("mali_debug.config", by_id["dfc-pilots"]["value"])

        # mali_app.config takes precedence over mali_debug.config.
        self.root.put("data/user/0/lomiri/mali_app.config", "DFC_ALLOW_PILOTS=ON\n")
        _, by_id = self.run_shipped("dfc-pilots")
        self.assertEqual(by_id["dfc-pilots"]["verdict"], "ON", by_id["dfc-pilots"])

    def test_dt_helper_proj_override_and_missing_values(self):
        disp = "proc/device-tree/soc/dispsys_config@14000000/"
        self.root.put(disp + "helper-name-proj", strings("MTK_DRM_OPT_OVL_WCG"))
        self.root.put(disp + "helper-value-proj", cells(1))
        _, by_id = self.run_shipped("display-ovl-wcg")
        self.assertEqual(by_id["display-ovl-wcg"]["verdict"], "ON", by_id["display-ovl-wcg"])

        # Short helper-value gives UNKNOWN rather than OFF.
        os.remove(os.path.join(self.root.path, disp + "helper-name-proj"))
        os.remove(os.path.join(self.root.path, disp + "helper-value-proj"))
        self.root.put(disp + "helper-value", cells(1))
        _, by_id = self.run_shipped("display-ovl-wcg")
        self.assertEqual(by_id["display-ovl-wcg"]["verdict"], "UNKNOWN", by_id["display-ovl-wcg"])

    def test_rule_details(self):
        # display-color-matrix unset -> ON
        os.remove(os.path.join(self.root.path, "proc/device-tree/soc/disp_ccorr0@1400b000/ccorr-linear"))
        # kbase-large-pages auto -> OFF with reason
        self.root.put("sys/module/mali_kbase_mt6789_a16w_jm/parameters/large_page_conf", "auto\n")
        # profiling-renderstages 't' -> ON
        props = dict(PROPS)
        props["debug.graphics.gpu.profiler.perfetto"] = "t"
        self.root.set_props(props)
        _, by_id = self.run_shipped()
        self.assertEqual(by_id["display-color-matrix"]["verdict"], "ON")
        self.assertEqual(by_id["kbase-large-pages"]["verdict"], "OFF")
        self.assertIn("LARGE_PAGE_ALLOC", by_id["kbase-large-pages"]["why"])
        self.assertEqual(by_id["profiling-renderstages"]["verdict"], "ON")
        self.assertEqual(by_id["pen-packet-v2"]["verdict"], "UNKNOWN")
        self.assertIn("follows the firmware", by_id["pen-packet-v2"]["why"])
        self.assertEqual(by_id["audio-second-mic"]["verdict"], "UNKNOWN")
        self.assertEqual(by_id["gnss-lna"]["verdict"], "UNKNOWN")

    def test_getprop_truncated_line_and_long_value(self):
        long_val = "A" * 150
        # Simulate libhybris 140-byte truncated listing while 'getprop NAME' returns full value.
        self.root.put("fake/getprop.txt",
                      f"[ro.hardware.egl]: [mali]\n"
                      f"[vendor.debug.gpud.gl.long_override]: [{'X' * 100}\n"
                      f"[ro.vendor.mtk_sec_video_path_support]: [{long_val}]\n")
        _, by_id = self.run_shipped("gpud-overrides")
        # Even without closing ']', gpud-overrides parses the line (and ignores it while gpud is off).
        self.assertIn("vendor.debug.gpud.gl.long_override=", by_id["gpud-overrides"]["value"])

    def test_safety_control_chars_and_redaction(self):
        props = dict(PROPS)
        props["vendor.debug.hwc.ctrl"] = "\x1b]0;owned\x07\x1b[2J"
        props["vendor.debug.hwc.mac1"] = "020000aabbcc"
        props["vendor.debug.hwc.mac2"] = "02.00.00.aa.bb.cc"
        props["vendor.debug.hwc.mac3"] = "0200.00aa.bbcc"
        props["vendor.debug.hwc.imei_dash"] = "86-000000-000000-1"
        self.root.set_props(props)
        self.root.put("run/t70pro/gpu-mode", "kbase\x00\x1b[31m\n")
        done = run(self.root, "--json", table=TEST_TABLE)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertNotIn("\x1b", done.stdout)
        self.assertNotIn("\x07", done.stdout)
        self.assertNotIn("\x00", done.stdout)
        for secret in SECRETS:
            self.assertNotIn(secret, done.stdout)

    def test_safety_identifying_names_and_non_identifying_allowed(self):
        bad_names = [
            "ro.boot.cpuid", "ro.boot.chipid", "ro.boot.hrid", "ro.vendor.efuse.hrid",
            "ro.boot.hwid", "ro.boot.deviceid", "ro.boot.uid", "ro.boot.sn",
            "persist.sys.sn", "ro.boot.psn", "ro.boot.did", "ro.vendor.barcode",
            "gsm.sim.msisdn", "persist.vendor.wifi.ssid", "XDG_SESSION_COOKIE",
            "AUTH_TOKEN", "USER_PASSWORD", "API_SECRET", "keybox", "keystore",
        ]
        entries = [
            {"id": f"bad-{i}", "area": "a", "function": "f", "mode": "any", "root": False,
             "switch": {"kind": "android-property", "name": name}, "test": "any-set", "stock": "x"}
            for i, name in enumerate(bad_names)
        ]
        entries += [
            {"id": "bad-chosen", "area": "a", "function": "f", "mode": "any", "root": False,
             "switch": {"kind": "dt-property", "path": "/proc/device-tree/chosen/bootargs"},
             "test": "present", "stock": "x"},
            {"id": "bad-cmdline-raw", "area": "a", "function": "f", "mode": "any", "root": False,
             "switch": {"kind": "procfs", "path": "/proc/cmdline"},
             "test": "regex", "on": ["8250"], "stock": "x"},
            {"id": "bad-machine-id", "area": "a", "function": "f", "mode": "any", "root": False,
             "switch": {"kind": "file", "path": "/etc/machine-id"}, "test": "present", "stock": "x"},
            {"id": "bad-boot-id", "area": "a", "function": "f", "mode": "any", "root": False,
             "switch": {"kind": "procfs", "path": "/proc/sys/kernel/random/boot_id"},
             "test": "present", "stock": "x"},
            {"id": "bad-nvram", "area": "a", "function": "f", "mode": "any", "root": False,
             "switch": {"kind": "file", "path": "/data/nvram/APCFG/APRDEB/WIFI"},
             "test": "present", "stock": "x"},
            {"id": "bad-devinfo", "area": "a", "function": "f", "mode": "any", "root": False,
             "switch": {"kind": "dt-property", "path": "/proc/device-tree/soc/atag,devinfo"},
             "test": "present", "stock": "x"},
            {"id": "bad-extract", "area": "a", "function": "f", "mode": "any", "root": False,
             "switch": {"kind": "sysfs", "path": "/sys/devices/platform/charger/sw_jeita",
                        "extract": "serialno=(\\S+)"},
             "on": ["1"], "stock": "x"},
        ]
        good_names = ["keyboard", "keypad", "hotkey", "dmac"]
        for name in good_names:
            entries.append({
                "id": f"good-{name}", "area": "a", "function": "f", "mode": "any", "root": False,
                "switch": {"kind": "android-property", "name": f"ro.vendor.{name}.enable"},
                "on": ["1"], "off": ["0"], "unset": "OFF", "stock": "0",
            })
        tpath = os.path.join(self.root.path, "ident.json")
        with open(tpath, "w") as f:
            json.dump({"areas": {"a": "a"}, "entries": entries}, f)
        done = run(self.root, "--json", table=tpath)
        self.assertEqual(done.returncode, 0, done.stderr)
        report = json.loads(done.stdout)
        refused = set(report["refused"])
        for i in range(len(bad_names)):
            self.assertIn(f"bad-{i}", refused, bad_names[i])
        for eid in ("bad-chosen", "bad-cmdline-raw", "bad-machine-id", "bad-boot-id",
                    "bad-nvram", "bad-devinfo", "bad-extract"):
            self.assertIn(eid, refused)
        kept_ids = {r["id"] for r in report["entries"]}
        for name in good_names:
            self.assertIn(f"good-{name}", kept_ids)

    def test_safety_root_escape_and_fifo_and_corrupt_inputs(self):
        # Path traversal rejected by load_table.
        tpath = os.path.join(self.root.path, "escape.json")
        with open(tpath, "w") as f:
            json.dump({"entries": [{"id": "x", "area": "a", "function": "f",
                                    "switch": {"kind": "file", "path": "/sys/../../etc/shells"}}]}, f)
        self.assertEqual(run(self.root, table=tpath).returncode, 1)

        # Symlink inside fake root escaping to host /etc is refused.
        os.symlink("/etc", os.path.join(self.root.path, "proc/device-tree/escape_link"))
        with open(tpath, "w") as f:
            json.dump({"entries": [{"id": "x", "area": "a", "function": "f", "mode": "any", "root": False,
                                    "switch": {"kind": "dt-property",
                                               "path": "/proc/device-tree/escape_link/shells"},
                                    "test": "present", "stock": "x"}]}, f)
        done = run(self.root, "--json", table=tpath)
        self.assertEqual(done.returncode, 0, done.stderr)
        entry = json.loads(done.stdout)["entries"][0]
        self.assertEqual(entry["verdict"], "UNREADABLE", entry)

        # FIFO in place of a sysfs file returns UNREADABLE without hanging.
        fifo = os.path.join(self.root.path, "sys/devices/platform/charger/sw_jeita")
        os.remove(fifo)
        os.mkfifo(fifo)
        _, by_id = self.run_shipped("charger-sw-jeita")
        self.assertEqual(by_id["charger-sw-jeita"]["verdict"], "UNREADABLE", by_id["charger-sw-jeita"])
        self.assertIn("not a regular file", by_id["charger-sw-jeita"]["why"])

        # Corrupt config.gz returns UNREADABLE and leaves no empty report on --save.
        self.root.put("proc/config.gz", b"not-gzip-data")
        done = run(self.root, "--json", "--save", "kernel-sync-file")
        self.assertEqual(done.returncode, 0, done.stderr)
        entry = json.loads(done.stdout)["entries"][0]
        self.assertEqual(entry["verdict"], "UNREADABLE", entry)


@unittest.skipIf(os.geteuid() == 0, "runs as an ordinary user: root reads every file")
class Other(unittest.TestCase):

    def setUp(self):
        self.root = FakeRoot()

    def tearDown(self):
        self.root.remove()

    def test_no_getprop(self):
        os.remove(os.path.join(self.root.path, "usr/bin/getprop"))
        by_id = {r["id"]: r for r in json.loads(run(self.root, "--json", table=TEST_TABLE).stdout)["entries"]}
        self.assertEqual(by_id["prop-on"]["verdict"], "UNREADABLE")
        self.assertIn("no /usr/bin/getprop", by_id["prop-on"]["why"])

    def test_empty_property_list(self):
        self.root.put("fake/getprop.txt", "")
        by_id = {r["id"]: r for r in json.loads(run(self.root, "--json", table=TEST_TABLE).stdout)["entries"]}
        self.assertEqual(by_id["prop-off"]["verdict"], "UNREADABLE")
        self.assertIn("lists no Android properties", by_id["prop-off"]["why"])

    def test_bad_tables(self):
        cases = [
            ({"entries": [{"id": "x", "area": "a", "function": "f",
                           "switch": {"kind": "ioctl", "path": "/dev/mali0"}}]}, "unknown kind ioctl"),
            (["not", "an", "object"], "top level"),
            ({"entries": [{"id": "x", "area": "a", "function": "f",
                           "switch": {"kind": "file-key", "path": "/etc/a"}}]}, "requires string key"),
            ({"entries": [{"id": "x", "area": "a", "function": "f", "test": "regex", "on": ["("],
                           "switch": {"kind": "procfs", "path": "/proc/a"}}]}, "invalid on regex"),
            ({"entries": [{"id": "x", "area": "a", "function": "f",
                           "switch": {"kind": "sysfs", "path": "/sys/a", "extract": "no_group"}}]},
             "no matching group"),
            ({"entries": [{"id": "x", "area": "a", "function": "f", "on": "1",
                           "switch": {"kind": "android-property", "name": "ro.a"}}]},
             "must be a list"),
        ]
        bad = os.path.join(self.root.path, "bad.json")
        for payload, needle in cases:
            with self.subTest(needle):
                with open(bad, "w") as f:
                    json.dump(payload, f)
                done = run(self.root, table=bad)
                self.assertEqual(done.returncode, 1)
                self.assertIn(needle, done.stderr)
                self.assertNotIn("Traceback", done.stderr)

    def test_help(self):
        done = run(self.root, "--help")
        self.assertEqual(done.returncode, 0)
        self.assertIn("UNREADABLE  reading it needs root", done.stdout)


@unittest.skipIf(os.geteuid() == 0, "runs as an ordinary user: root reads every file")
class Panfrost(unittest.TestCase):

    def test_kbase_entries_not_read(self):
        root = FakeRoot(mode="panfrost")
        try:
            report = json.loads(run(root, "--json", table=TEST_TABLE).stdout)
        finally:
            root.remove()
        by_id = {r["id"]: r for r in report["entries"]}
        self.assertEqual(report["mode"], "panfrost")
        self.assertEqual(by_id["prop-on"]["verdict"], "UNREADABLE")
        self.assertIn("kbase mode only; this boot runs panfrost", by_id["prop-on"]["why"])
        self.assertEqual(by_id["mode-panfrost"]["verdict"], "ON")
        self.assertEqual(by_id["dt-status"]["verdict"], "OFF")

    def test_allocator_and_power_hal_readable_in_panfrost_mode(self):
        props = dict(PROPS)
        props["ro.vendor.debug.gpud.gralloc.fbc.disable"] = "1"
        root = FakeRoot(mode="panfrost", props=props)
        try:
            done = run(root, "--json")
        finally:
            root.remove()
        self.assertEqual(done.returncode, 0, done.stderr)
        by_id = {r["id"]: r for r in json.loads(done.stdout)["entries"]}
        self.assertEqual(by_id["allocator-afbc-veto"]["verdict"], "OFF", by_id["allocator-afbc-veto"])
        self.assertEqual(by_id["allocator-afbc-veto"]["value"], "1")
        self.assertEqual(by_id["power-hal"]["verdict"], "ON", by_id["power-hal"])
        self.assertEqual(by_id["protected-video"]["verdict"], "ON", by_id["protected-video"])
        self.assertEqual(by_id["kbase-power-policy"]["verdict"], "UNREADABLE")


class ShippedTable(unittest.TestCase):
    """overlay/system/usr/share/t70pro/switches.json."""

    @classmethod
    def setUpClass(cls):
        with open(SHIPPED, encoding="utf-8") as f:
            cls.table = json.load(f)
        cls.entries = cls.table["entries"]

    def test_form(self):
        kinds = set(self.table["kinds"])
        ids = [e["id"] for e in self.entries]
        self.assertEqual(len(ids), len(set(ids)))

        def check_spec(spec):
            if "sources" in spec:
                for child in spec["sources"]:
                    check_spec(child)
            else:
                self.assertIn(spec["kind"], kinds)

        for e in self.entries:
            with self.subTest(e["id"]):
                self.assertRegex(e["id"], r"^[a-z0-9][a-z0-9-]*$")
                self.assertIn(e["area"], self.table["areas"])
                self.assertIn(e["mode"], ("kbase", "panfrost", "any"))
                self.assertIsInstance(e["root"], bool)
                self.assertTrue(e["function"] and e["stock"])
                self.assertNotEqual("switch" in e, "sources" in e)
                for spec in e.get("sources") or [e["switch"]]:
                    check_spec(spec)
                for field in ("unset", "other"):
                    if field in e:
                        self.assertIn(e[field], VERDICTS)
                if "test" in e:
                    self.assertIn(e["test"], ("present", "nonzero", "any-set", "bracket", "regex"))
                if (not e.get("hazard")
                        and (e.get("unset", "OFF") == "OFF" or e.get("other") == "OFF" or e.get("off"))):
                    self.assertTrue(e.get("turn_on"), "an entry that can be OFF says how to turn it on")

    def test_text_rules(self):
        """Descriptions say what a thing is and does, in the present tense:
        no dates, no history, no account of how something came to be known."""
        banned = re.compile(
            r"\b(19|20)\d\d[-/.]\d\d\b|\b(0?[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])\b|"
            r"\[(guess|binary|config|source|capture)\]|"
            r"\b(tested|untested|test run|not yet|yet|audits?|audited|reviews?|reviewed|found|findings?|"
            r"discover(ed|y)|verif(y|ied|ication)|confirm(s|ed|ation)?|guess(es|ed)?|"
            r"captur(e|ed|es|ing)|todo|fixme|today|yesterday|earlier|was|were|had been|no longer)\b", re.I)
        json_banned = re.compile(r"(?i:\b(?:is known|decision|new code|first check)\b)|\b[uU]nknown\b")

        json_texts = [self.table["about"]] + list(self.table["fields"].values()) + \
            list(self.table["kinds"].values()) + list(self.table["areas"].values())
        for e in self.entries:
            json_texts += [e.get(k, "") for k in ("function", "stock", "turn_on", "risk", "absent",
                                                  "unset_why", "other_why", "requires_why")]
            if isinstance(e.get("value_why"), dict):
                json_texts += list(e["value_why"].values())

        with open(TEST_TABLE, encoding="utf-8") as f:
            test_table = json.load(f)
        json_texts += [test_table["about"]] + list(test_table["areas"].values())
        for e in test_table["entries"]:
            json_texts += [e.get(k, "") for k in ("function", "stock", "turn_on", "risk", "absent")]

        texts = list(json_texts)
        with open(TOOL, encoding="utf-8") as f:
            texts.append(f.read())
        with open(__file__, encoding="utf-8") as f:
            texts.append(f.read().split("class ShippedTable", 1)[0])
        with open(README, encoding="utf-8") as f:
            readme = f.read()
        for para in readme.split("\n\n"):
            if "t70pro-switches" in para:
                texts.append(para)

        for text in texts:
            m = banned.search(text)
            self.assertIsNone(m, m and f"{m.group(0)!r} in {text[max(0, m.start() - 60):m.end() + 20]!r}")
        for text in json_texts:
            m = json_banned.search(text)
            self.assertIsNone(m, m and f"{m.group(0)!r} in {text[max(0, m.start() - 60):m.end() + 20]!r}")

    @unittest.skipIf(os.geteuid() == 0, "runs as an ordinary user")
    def test_on_fake_root(self):
        root = FakeRoot()
        try:
            done = run(root, "--json")
            text = run(root)
        finally:
            root.remove()
        self.assertEqual(done.returncode, 0, done.stderr)
        report = json.loads(done.stdout)
        self.assertEqual(report["refused"], [])
        by_id = {r["id"]: r for r in report["entries"]}
        self.assertEqual(len(by_id), len(self.entries))
        self.assertTrue(all(r["verdict"] in VERDICTS for r in by_id.values()))
        expect = {
            "pen": "OFF", "pq-aal": "OFF", "pq-aal-xml": "ON", "display-aal-dt": "ON",
            "display-ovl-wcg": "OFF", "display-rpo": "ON",
            "display-lfr-option": "ON", "display-lfr-panel": "OFF",
            "protected-video": "ON", "protected-heap-name": "ON",
            "mali-timer-query": "ON", "kbase-power-policy": "OFF",
            "kbase-serialize-jobs": "UNREADABLE", "kbase-register-history": "UNREADABLE",
            "compositor-device-composition": "UNREADABLE", "compositor-z-order": "OFF",
            "compositor-flip-width-height": "ON", "egl-dmabuf-import": "OFF",
            "fpsgo-addon": "ABSENT", "touch-wake-gesture": "ABSENT", "usb-displayport": "ABSENT",
            "kbase-devfreq": "ABSENT", "kernel-sync-file": "ON", "hwc-hdr-video": "UNKNOWN",
            "dfc-pilots": "OFF", "charger-pe": "OFF", "charger-pe-12v": "ON", "brightness-range": "OFF",
            "audio-second-mic": "UNKNOWN", "gnss-lna": "UNKNOWN", "ged-core-scaling": "OFF",
            "kbase-large-pages": "OFF", "gpufreq-fixed-opp": "OFF", "display-esd": "OFF",
            "heap-protected-video": "ON", "heap-2d-fr": "ABSENT", "egl-driver": "ON",
            "gpud-enabled": "OFF",
        }
        for id, verdict in expect.items():
            with self.subTest(id):
                self.assertEqual(by_id[id]["verdict"], verdict, by_id[id])
        for secret in SECRETS:
            self.assertNotIn(secret, done.stdout + text.stdout)
        pen = next(l for l in text.stdout.splitlines() if l.startswith("OFF        pen:"))
        self.assertIn("to turn on: himax,stylus-func = <1>", pen)


if __name__ == "__main__":
    unittest.main()
