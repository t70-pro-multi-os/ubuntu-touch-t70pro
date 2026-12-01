#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""The second stage modules, from the Kleaf dist, laid out as on the stock
system_dlkm and vendor_dlkm partitions, in the rootfs's Halium overlay store.

  tools/dlkm-modules.py <Kleaf dist> <overlay store> [<panfrost directory>]

For each partition, modules/<partition>.modules.load (the stock order) and
modules/<partition>.modules (what it carries besides) name the modules. They
go to <overlay store>/<partition>/lib/modules with modules.load, modules.dep
(absolute /<partition>/lib/modules paths), modules.alias and modules.softdep,
as on stock, and .halium-override-dir: mount-halium-overlay binds the
directory over the stock one before the Android container starts, whose
init.insmod.sh then loads these instead. Unsigned modules lose their debug
info, as Kleaf strips them for the stock partitions; signed (GKI) modules
are kept as they are.

Checks that every listed module is in the dist, that the dependencies of a
partition's modules are in it or loaded by an earlier stage (vendor_boot's
first stage lists, then system_dlkm), that the whole set resolves its
symbols against the kernel's System.map, and that unsigned modules use only
kernel symbols of the KMI symbol list (abi_symbollist.raw, when the dist has
it): the GKI kernel refuses them the others as protected symbols.

With a third argument, also the panfrost GPU mode's modules
(modules/panfrost.modules.load: gpu-sched, panfrost) go there with only
their modules.load, which /usr/libexec/t70pro/gpu-panfrost reads: no
modules.dep or modules.alias, so neither udev nor Android's ueventd ever
loads them by device match (the kbase mode). They must be the GKI
kernel's signed builds, as their imports are outside the KMI list.

With the third argument, also the panfrost mode's lists for the Android
container go to <panfrost directory>/vendor_dlkm: modules.load,
modules.dep, modules.alias and modules.softdep of the vendor_dlkm store
without the modules of modules/panfrost.vendor_dlkm.exclude (the MediaTek
GPU stack and what needs it), and "blocked", those modules' file names.
/usr/libexec/t70pro/gpu-panfrost-android binds them over the container's.
Every other vendor_dlkm module must load without the excluded ones; when one
needs them (thermal_interface and mtk_peak_power_budget link the GPU-DVFS
wrapper in a kernel_device_modules before 6c9eaa1 and 3ac5d42) the lists
are not written, with a warning, and a panfrost boot keeps the container off
as before.

modules/panfrost.vendor_dlkm.add names modules only that mode loads, each
with the excluded module whose place in modules.load it takes (ged_ge.ko for
ged.ko: /proc/ged with the buffer data of Android's allocator and nothing of
the GPU engine). Such a module goes to the vendor_dlkm store as a file no
list of the store names, and into the panfrost lists only; "added" there
has their file names. It must load with what that mode loads, and no module
outside this list may need it. One the dist does not have is left out with a
warning (gpu-panfrost-android then keeps the allocator off). The store's
lists and its other files (the kbase mode) are the same either way.
"""
import os
import platform
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

PORT = Path(__file__).resolve().parent.parent
PARTITIONS = ("system_dlkm", "vendor_dlkm")
SIGNATURE = b"~Module signature appended~\n"


def names(path):
    if not path.exists():
        return []
    return [line.strip() for line in path.read_text().splitlines()
            if line.strip() and not line.startswith("#")]


def module_name(filename):
    """The name modules.alias and modules.softdep give the module in a file."""
    return filename.removesuffix(".ko").replace("-", "_")


def strip_tool():
    if os.environ.get("STRIP"):
        return os.environ["STRIP"]
    if shutil.which("llvm-strip"):
        return "llvm-strip"
    return "strip" if platform.machine() == "aarch64" else "aarch64-linux-gnu-strip"


def depmod(modules, dist, system_map=None):
    """Index copies of the given modules; returns (dir, deps by name, warnings)."""
    root = Path(tempfile.mkdtemp())
    flat = root / "lib/modules/0.0"
    flat.mkdir(parents=True)
    for name in modules:
        data = (dist / name).read_bytes()
        (flat / name).write_bytes(data)
        if not data.endswith(SIGNATURE):
            subprocess.run([strip_tool(), "--strip-debug", str(flat / name)], check=True)
    args = [shutil.which("depmod") or "/sbin/depmod", "-b", str(root)]
    if system_map:
        args += ["-e", "-F", str(system_map)]
    result = subprocess.run(args + ["0.0"], check=True, capture_output=True, text=True)
    warnings = [line for line in result.stderr.splitlines() if "modules.order" not in line]
    deps = {}
    for line in (flat / "modules.dep").read_text().splitlines():
        module, _, rest = line.partition(":")
        deps[Path(module).name] = [Path(d).name for d in rest.split()]
    return root, deps, warnings


def kmi_violations(modules, dist):
    """Kernel symbols outside the KMI list that unsigned modules use."""
    kmi = set((dist / "abi_symbollist.raw").read_text().split())
    kernel = {fields[2] for fields in map(str.split, (dist / "System.map").read_text().splitlines())
              if len(fields) == 3}
    nm = shutil.which("llvm-nm") or "nm"
    exported, used = set(), {}
    for name in modules:
        for fields in map(str.split, subprocess.run([nm, str(dist / name)], check=True,
                                                    capture_output=True, text=True).stdout.splitlines()):
            if len(fields) == 2 and fields[0] == "U":
                used.setdefault(name, set()).add(fields[1])
            elif len(fields) == 3 and fields[2].startswith("__ksymtab_"):
                exported.add(fields[2].removeprefix("__ksymtab_"))
    return [f"{name}: {symbol}" for name in modules
            if not (dist / name).read_bytes().endswith(SIGNATURE)
            for symbol in sorted(used.get(name, ()))
            if symbol in kernel and symbol not in exported and symbol not in kmi]


def panfrost_added():
    """modules/panfrost.vendor_dlkm.add: {module: the excluded module it stands in for}."""
    added = {}
    for line in names(PORT / "modules/panfrost.vendor_dlkm.add"):
        fields = line.split()
        if len(fields) != 2 or fields[0] in added:
            sys.exit(f"dlkm-modules: modules/panfrost.vendor_dlkm.add: {line}")
        added[fields[0]] = fields[1]
    return added


def panfrost_android(gpu_dir, store, vendor, deps, dist, added, absent, loaded):
    """The panfrost mode's vendor_dlkm lists for the Android container."""
    exclude = names(PORT / "modules/panfrost.vendor_dlkm.exclude")
    stray = [m for m in exclude if m not in vendor]
    if stray:
        sys.exit("dlkm-modules: panfrost: excluded but not in the vendor_dlkm set: "
                 + " ".join(stray))
    blocked = set(exclude)
    needs = [f"{m} needs {d}" for m in sorted(vendor - blocked) for d in deps.get(m, [])
             if d in blocked]
    if needs:
        print("T70_DLKM panfrost: WARNING: no vendor_dlkm lists for the Android container;"
              " a panfrost boot keeps the container off. These modules need excluded ones"
              " (thermal_interface and mtk_peak_power_budget still linking the GPU-DVFS"
              " wrapper: kernel_device_modules before 6c9eaa1 and 3ac5d42?):\n  "
              + "\n  ".join(needs))
        return
    for m in absent:
        print(f"T70_DLKM panfrost: WARNING: {m} of modules/panfrost.vendor_dlkm.add is not in"
              " the dist (an older kernel_device_modules?); the Android container's lists go"
              " without it" + ("; a panfrost boot then keeps Android's buffer allocator off"
                               if m == "ged_ge.ko" else ""))
    blocked_names = {module_name(m) for m in blocked}
    src = store / "vendor_dlkm/lib/modules"
    prefix = "/vendor_dlkm/lib/modules/"
    stock_load = names(PORT / "modules/vendor_dlkm.modules.load")

    # The modules of this mode only, by the excluded module each replaces.
    place = {}
    for m, old in added.items():
        if old not in blocked or old not in stock_load or old in place:
            sys.exit(f"dlkm-modules: panfrost: {m} is to load in place of {old}, which is"
                     " not an excluded module of vendor_dlkm's modules.load of its own")
        bad = [d for d in deps.get(m, [])
               if d in blocked or (d not in loaded and d not in added)]
        if bad:
            sys.exit(f"dlkm-modules: panfrost: {m} needs {' '.join(bad)}, which this mode"
                     " does not load")
        place[old] = m

    dep_lines = []
    for line in (src / "modules.dep").read_text().splitlines():
        module, _, rest = line.partition(":")
        if Path(module).name in blocked:
            continue
        if any(Path(d).name in blocked for d in rest.split()):
            sys.exit(f"dlkm-modules: panfrost: modules.dep: {line}")
        dep_lines.append(line)
    alias_lines = [line for line in (src / "modules.alias").read_text().splitlines()
                   if not (line.startswith("alias ") and line.split()[-1] in blocked_names)]
    softdep_lines = []

    def softdeps(lines, every):
        for line in lines:
            fields = line.split()
            if fields[:1] == ["softdep"]:
                if module_name(fields[1]) in blocked_names:
                    continue
                if any(module_name(f) in blocked_names for f in fields[2:]
                       if not f.endswith(":")):
                    sys.exit(f"dlkm-modules: panfrost: modules.softdep: {line}")
            elif not every:
                continue
            softdep_lines.append(line)

    softdeps((src / "modules.softdep").read_text().splitlines(), True)
    if added:
        # As the store's modules: stripped copies, their aliases and soft
        # dependencies; modules.dep lines with the partition's own modules.
        root, _, _ = depmod(sorted(added), dist)
        flat = root / "lib/modules/0.0"
        for m in sorted(added):
            shutil.copyfile(flat / m, src / m)
            (src / m).chmod(0o644)
            dep_lines.append(prefix + m + ":" + "".join(
                " " + prefix + d for d in deps.get(m, [])
                if d in added or (d in vendor and d not in blocked)))
        alias_lines += [line for line in (flat / "modules.alias").read_text().splitlines()
                        if line.startswith("alias ")]
        softdeps((flat / "modules.softdep").read_text().splitlines(), False)
        shutil.rmtree(root)
    load = [place.get(m, m) for m in stock_load if m in place or m not in blocked]

    out = gpu_dir / "vendor_dlkm"
    out.mkdir(parents=True)
    for name, lines in (("modules.load", load), ("modules.dep", dep_lines),
                        ("modules.alias", alias_lines), ("modules.softdep", softdep_lines),
                        ("blocked", exclude), ("added", sorted(added))):
        (out / name).write_text("".join(line + "\n" for line in lines))
        (out / name).chmod(0o644)
    print(f"T70_DLKM panfrost: Android container vendor_dlkm: {len(load)} in modules.load,"
          f" {len(exclude)} blocked, {len(added)} of this mode only"
          + (f" ({' '.join(sorted(added))})" if added else ""))


def main():
    dist, store = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()
    gpu_dir = Path(sys.argv[3]).resolve() if len(sys.argv) > 3 else None
    panfrost = names(PORT / "modules/panfrost.modules.load") if gpu_dir else []
    first = (set(names(PORT / "vendor-ramdisk-overlay/lib/modules/modules.load"))
             | set(names(PORT / "vendor-ramdisk-overlay/lib/modules/modules.load.recovery")))
    sets = {p: names(PORT / f"modules/{p}.modules.load") + names(PORT / f"modules/{p}.modules")
            for p in PARTITIONS}
    known = first.union(*sets.values(), panfrost)
    missing = sorted(m for m in known if not (dist / m).is_file())
    if missing:
        sys.exit(f"dlkm-modules: not in {dist}: {' '.join(missing)}")
    # Modules the panfrost mode's Android container loads and nothing else.
    added = panfrost_added() if gpu_dir else {}
    clash = sorted(m for m in added if m in known)
    if clash:
        sys.exit("dlkm-modules: modules/panfrost.vendor_dlkm.add: in another list too: "
                 + " ".join(clash))
    absent = sorted(m for m in added if not (dist / m).is_file())
    added = {m: old for m, old in added.items() if m not in absent}
    everything = sorted(known | set(added))

    # The device's whole module set: dependencies and unresolved symbols.
    root, deps, warnings = depmod(everything, dist, dist / "System.map")
    shutil.rmtree(root)
    unknown = [w for w in warnings if "unknown symbol" in w]
    if unknown:
        sys.exit("dlkm-modules: unresolved symbols:\n" + "\n".join(unknown))
    if (dist / "abi_symbollist.raw").exists():
        protected = kmi_violations(everything, dist)
        if protected:
            sys.exit("dlkm-modules: unsigned modules use kernel symbols outside the KMI list:\n"
                     + "\n".join(protected))
    else:
        print("dlkm-modules: no abi_symbollist.raw in the dist, KMI symbols not checked")
    users = [f"{m} needs {d}" for m in everything if m not in added
             for d in deps.get(m, []) if d in added]
    if users:
        sys.exit("dlkm-modules: modules/panfrost.vendor_dlkm.add: modules of the other"
                 " lists would load a module of the panfrost mode:\n" + "\n".join(users))
    loaded = set(first)
    for m in first:
        loaded.update(deps.get(m, []))

    for partition in PARTITIONS:
        modules = sets[partition]
        own = set(modules)
        bad = [f"{m} needs {d}" for m in modules for d in deps.get(m, [])
               if d not in own and d not in loaded]
        if bad:
            sys.exit(f"dlkm-modules: {partition}: no earlier stage loads these dependencies:\n"
                     + "\n".join(bad))
        root, _, _ = depmod(sorted(own), dist)
        flat = root / "lib/modules/0.0"
        out = store / partition / "lib/modules"
        if out.exists():
            shutil.rmtree(out)
        out.mkdir(parents=True)
        prefix = f"/{partition}/lib/modules/"
        for name in sorted(own):
            shutil.copyfile(flat / name, out / name)
        dep_lines = []
        for line in (flat / "modules.dep").read_text().splitlines():
            module, _, rest = line.partition(":")
            dep_lines.append(prefix + Path(module).name + ":"
                             + "".join(" " + prefix + Path(d).name for d in rest.split()))
        (out / "modules.dep").write_text("".join(line + "\n" for line in dep_lines))
        for name in ("modules.alias", "modules.softdep"):
            shutil.copyfile(flat / name, out / name)
        (out / "modules.load").write_text("".join(m + "\n" for m in names(
            PORT / f"modules/{partition}.modules.load")))
        (out / ".halium-override-dir").touch()
        for path in out.iterdir():
            path.chmod(0o644)
        shutil.rmtree(root)
        loaded |= own
        print(f"T70_DLKM {partition}: {len(own)} modules, "
              f"{len(names(PORT / f'modules/{partition}.modules.load'))} in modules.load")

    if gpu_dir:
        own = set(panfrost)
        bad = [f"{m} needs {d}" for m in panfrost for d in deps.get(m, [])
               if d not in own and d not in loaded]
        if bad:
            sys.exit("dlkm-modules: panfrost: no earlier stage loads these dependencies:\n"
                     + "\n".join(bad))
        unsigned = [m for m in panfrost if not (dist / m).read_bytes().endswith(SIGNATURE)]
        if unsigned:
            sys.exit("dlkm-modules: panfrost: not signed by the GKI build: " + " ".join(unsigned))
        if gpu_dir.exists():
            shutil.rmtree(gpu_dir)
        gpu_dir.mkdir(parents=True)
        for name in panfrost:
            shutil.copyfile(dist / name, gpu_dir / name)
            (gpu_dir / name).chmod(0o644)
        (gpu_dir / "modules.load").write_text("".join(m + "\n" for m in panfrost))
        (gpu_dir / "modules.load").chmod(0o644)
        print(f"T70_DLKM panfrost: {' '.join(panfrost)} in {gpu_dir}")
        panfrost_android(gpu_dir, store, set(sets["vendor_dlkm"]), deps, dist, added, absent,
                         loaded)


if __name__ == "__main__":
    main()
