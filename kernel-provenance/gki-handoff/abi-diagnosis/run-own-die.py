#!/usr/bin/env python3
"""Build and evaluate an isolated diagnostic gendwarfksyms own-DIE prototype."""
from __future__ import annotations

import copy
import difflib
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys

ROOT = Path("/home/builder/teclast-t70pro")
HOST = ROOT / "gki-handoff/host/abi-diagnosis"
OVERLAY = HOST / "own-die-overlay"
REPORT_DIR = ROOT / "analysis/abi-diagnosis"
PREVIOUS = ROOT / "analysis/slotless-boot/gki-preparation/abi-diagnosis"
OUT = ROOT / "gki-handoff/out/kexec"
COMMON = ROOT / "gki-handoff/common/scripts/gendwarfksyms"
TOOLS = ROOT / "Mu-Silicium/Platforms/Teclast/t70proPkg/Tools/GkiHandoff"
LOCK_SCRIPT = ROOT / "Mu-Silicium/Resources/Scripts/with-build-lock"
HOSTROOT = ROOT / "gki-handoff/host/root"
HOSTCOMPAT = TOOLS / "host-compat.h"
CORE = OUT / "rust/core.o"
MODVERS = OUT / "Module.symvers"
BASE_TOOL = OUT / "scripts/gendwarfksyms/gendwarfksyms"
PATCH_PATH = REPORT_DIR / "own-die.patch"
REPORT_PATH = REPORT_DIR / "own-die-diagnosis.json"
VERSIONS_PATH = HOST / "core-own-die.versions"
SYMTYPES_PATH = HOST / "core-own-die.symtypes"
NAMES_PATH = HOST / "core-stock-export-names.txt"
EXEC_PATH = HOST / "gendwarfksyms-own-die"

def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()

def replace_once(source: str, old: str, new: str, name: str) -> str:
    count = source.count(old)
    if count != 1:
        raise RuntimeError(f"{name}: expected one anchor, got {count}")
    return source.replace(old, new, 1)

def write_overlay() -> tuple[dict[str, str], dict[str, str]]:
    OVERLAY.mkdir(parents=True, exist_ok=True)
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    originals = {
        "gendwarfksyms.h": COMMON / "gendwarfksyms.h",
        "symbols.c": COMMON / "symbols.c",
        "dwarf.c": COMMON / "dwarf.c",
    }
    before = {name: path.read_text() for name, path in originals.items()}
    patched = dict(before)

    patched["gendwarfksyms.h"] = replace_once(
        patched["gendwarfksyms.h"],
        "\tunsigned long crc;\n};\n\ntypedef void (*symbol_callback_t)",
        "\tunsigned long crc;\n\tbool has_own_die;\n};\n\ntypedef void (*symbol_callback_t)",
        "gendwarfksyms.h symbol ownership field",
    )
    patched["gendwarfksyms.h"] = replace_once(
        patched["gendwarfksyms.h"],
        "void symbol_set_die(struct symbol *sym, Dwarf_Die *die);",
        "void symbol_set_die(struct symbol *sym, Dwarf_Die *die, bool own);",
        "gendwarfksyms.h symbol_set_die prototype",
    )

    symbols = patched["symbols.c"]
    crc_start = symbols.index("static void set_crc(")
    crc_end = symbols.index("static void set_ptr(", crc_start)
    symbols = symbols[:crc_start] + """struct crc_update {
	struct symbol *owner;
	unsigned long crc;
};

static void set_crc(struct symbol *sym, void *data)
{
	struct crc_update *update = data;
	unsigned long crc = update->crc;

	/* A peer's own DIE always supplies its own CRC. */
	if (sym != update->owner && sym->has_own_die)
		return;

	if (sym->state == SYMBOL_PROCESSED && sym->crc != crc)
		warn("overriding version for symbol %s (crc %lx vs. %lx)",
		     sym->name, sym->crc, crc);

	sym->state = SYMBOL_PROCESSED;
	sym->crc = crc;
}

void symbol_set_crc(struct symbol *sym, unsigned long crc)
{
	struct crc_update update = {
		.owner = sym,
		.crc = crc,
	};

	if (for_each(sym->name, set_crc, &update) == 0)
		error("no matching symbols: '%s'", sym->name);
}

""" + symbols[crc_end:]

    die_start = symbols.index("static void set_die(")
    die_end = symbols.index("static bool is_exported(", die_start)
    symbols = symbols[:die_start] + """struct die_update {
	struct symbol *owner;
	Dwarf_Die *die;
	bool own;
};

static void set_die(struct symbol *sym, void *data)
{
	struct die_update *update = data;
	bool owns_die = sym == update->owner && update->own;

	/* Never replace a symbol's direct DWARF description with an alias. */
	if (sym->has_own_die && !owns_die)
		return;

	sym->die_addr = (uintptr_t)update->die->addr;
	sym->state = SYMBOL_MAPPED;
	if (owns_die)
		sym->has_own_die = true;
}

void symbol_set_die(struct symbol *sym, Dwarf_Die *die, bool own)
{
	struct die_update update = {
		.owner = sym,
		.die = die,
		.own = own,
	};

	if (for_each(sym->name, set_die, &update) == 0)
		error("no matching symbols: '%s'", sym->name);
}

""" + symbols[die_end:]
    patched["symbols.c"] = symbols

    dwarf = patched["dwarf.c"]
    dwarf = replace_once(
        dwarf,
        "static void process_symbol(struct state *state, Dwarf_Die *die,\n\t\t\t   die_callback_t process_func)\n",
        "static void process_symbol(struct state *state, Dwarf_Die *die,\n\t\t\t   die_callback_t process_func, bool own_die)\n",
        "dwarf.c process_symbol signature",
    )
    dwarf = replace_once(
        dwarf,
        "symbol_set_die(state->sym, die);",
        "symbol_set_die(state->sym, die, own_die);",
        "dwarf.c symbol_set_die call",
    )
    dwarf = replace_once(
        dwarf,
        "static void process_subprogram(struct state *state, Dwarf_Die *die)\n{\n\tprocess_symbol(state, die, __process_subprogram);\n}",
        "static void process_subprogram(struct state *state, Dwarf_Die *die,\n\t\t\t\tbool own_die)\n{\n\tprocess_symbol(state, die, __process_subprogram, own_die);\n}",
        "dwarf.c process_subprogram wrapper",
    )
    dwarf = replace_once(
        dwarf,
        "static void process_variable(struct state *state, Dwarf_Die *die)\n{\n\tprocess_symbol(state, die, __process_variable);\n}",
        "static void process_variable(struct state *state, Dwarf_Die *die,\n\t\t\t      bool own_die)\n{\n\tprocess_symbol(state, die, __process_variable, own_die);\n}",
        "dwarf.c process_variable wrapper",
    )
    for call, direct, name in (
        ("process_subprogram(&state, &state.die);", "process_subprogram(&state, &state.die, true);", "subprogram"),
        ("process_variable(&state, &state.die);", "process_variable(&state, &state.die, true);", "variable"),
    ):
        count = dwarf.count(call)
        if count != 2:
            raise RuntimeError(f"dwarf.c {name} calls: expected two, got {count}")
        dwarf = dwarf.replace(call, direct, 1)
        fallback = call.replace(");", ", false);")
        dwarf = dwarf.replace(call, fallback, 1)
    patched["dwarf.c"] = dwarf

    for name, text in patched.items():
        (OVERLAY / name).write_text(text)
    patch_lines: list[str] = []
    for name in ("gendwarfksyms.h", "symbols.c", "dwarf.c"):
        patch_lines.extend(difflib.unified_diff(
            before[name].splitlines(keepends=True),
            patched[name].splitlines(keepends=True),
            fromfile=f"a/gki-handoff/common/scripts/gendwarfksyms/{name}",
            tofile=f"b/gki-handoff/host/abi-diagnosis/own-die-overlay/{name}",
        ))
    PATCH_PATH.write_text("".join(patch_lines))
    return ({name: sha(path) for name, path in originals.items()},
            {name: sha(OVERLAY / name) for name in patched})

def command(argv: list[str]) -> dict:
    proc = subprocess.run(argv, text=True, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, check=False)
    record = {
        "argv": argv,
        "display": shlex.join(argv),
        "exit_code": proc.returncode,
        "stdout": proc.stdout[-4000:],
        "stderr": proc.stderr[-4000:],
    }
    if proc.returncode:
        raise RuntimeError(json.dumps(record, indent=2))
    return record

def load_compare():
    path = TOOLS / "compare-abi.py"
    spec = importlib.util.spec_from_file_location("teclast_compare_abi", path)
    if spec is None or spec.loader is None:
        raise RuntimeError("could not load compare-abi.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

def parse_symver(text: str) -> dict[str, int]:
    result: dict[str, int] = {}
    for line in text.splitlines():
        fields = line.split()
        if not fields:
            continue
        if fields[0] != "#SYMVER" or len(fields) != 3:
            continue
        name, crc = fields[1], fields[2]
        if name in result:
            raise RuntimeError(f"duplicate output CRC for {name}")
        if not crc.startswith("0x"):
            raise RuntimeError(f"malformed output CRC for {name}: {crc}")
        result[name] = int(crc, 16)
    return result

def summary(comparison: dict) -> dict:
    return {
        "static_import_compatible": comparison["static_import_compatible"],
        "counts": comparison["counts"],
        "error_count": comparison["error_count"],
        "errors_by_reason": comparison["errors_by_reason"],
        "errors": comparison["errors"],
        "warning_count": len(comparison["warnings"]),
    }

def main() -> int:
    original_hashes, overlay_hashes = write_overlay()
    clang_version = subprocess.run(["/usr/bin/clang", "--version"], text=True,
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                   check=False).stdout.splitlines()
    compile_common = [
        "/usr/bin/clang", "-Wall", "-Wmissing-prototypes", "-Wstrict-prototypes",
        "-O2", "-fomit-frame-pointer", "-std=gnu11", "-O2",
        "-I" + str(HOSTROOT / "usr/include"),
        "-include", str(HOSTCOMPAT),
        "-I", str(ROOT / "gki-handoff/common/scripts/include"),
        "-I", str(OUT / "scripts/gendwarfksyms"),
        "-c",
    ]
    commands = []
    for name in ("symbols.c", "dwarf.c"):
        obj = OVERLAY / (Path(name).stem + ".o")
        commands.append(command(compile_common + [str(OVERLAY / name), "-o", str(obj)]))

    old_obj = OUT / "scripts/gendwarfksyms"
    host_lib = HOSTROOT / "usr/lib/aarch64-linux-gnu"
    link_argv = [
        "/usr/bin/clang", "-L" + str(host_lib), "-Wl,-rpath," + str(host_lib),
        "-o", str(EXEC_PATH),
        str(old_obj / "gendwarfksyms.o"),
        str(old_obj / "cache.o"),
        str(old_obj / "die.o"),
        str(OVERLAY / "dwarf.o"),
        str(old_obj / "kabi.o"),
        str(OVERLAY / "symbols.o"),
        str(old_obj / "types.o"),
        "-ldw", "-lelf", "-lz",
    ]
    commands.append(command(link_argv))

    baseline_versions = (PREVIOUS / "core-exports-only.versions").read_text()
    names = []
    baseline_crc = {}
    for line in baseline_versions.splitlines():
        fields = line.split()
        if fields and fields[0] == "#SYMVER" and len(fields) == 3:
            names.append(fields[1])
            baseline_crc[fields[1]] = int(fields[2], 16)
    if len(names) != 28 or len(set(names)) != 28:
        raise RuntimeError(f"expected 28 distinct original core exports, got {len(set(names))}")
    NAMES_PATH.write_text("".join(name + "\n" for name in names))

    core_before = sha(CORE)
    symvers_before = sha(MODVERS)
    proc = subprocess.run(
        [str(EXEC_PATH), "--symtypes", str(SYMTYPES_PATH), str(CORE)],
        input="".join(name + "\n" for name in names),
        text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False,
    )
    if proc.returncode:
        raise RuntimeError(json.dumps({
            "argv": [str(EXEC_PATH), "--symtypes", str(SYMTYPES_PATH), str(CORE)],
            "exit_code": proc.returncode, "stdout": proc.stdout[-5000:],
            "stderr": proc.stderr[-5000:],
        }, indent=2))
    VERSIONS_PATH.write_text(proc.stdout)
    actual_crc = parse_symver(proc.stdout)
    if set(actual_crc) != set(names):
        raise RuntimeError(json.dumps({
            "missing": sorted(set(names) - set(actual_crc)),
            "extra": sorted(set(actual_crc) - set(names)),
            "stderr": proc.stderr[-3000:],
        }, indent=2))
    if core_before != sha(CORE) or symvers_before != sha(MODVERS):
        raise RuntimeError("prototype changed shared core.o or Module.symvers")

    compare = load_compare()
    modules, stock, identities = compare.stock_inputs()
    candidate_before = compare.symvers(MODVERS.read_text())
    comparison_before = compare.compare(modules, stock, candidate_before)
    candidate_after = copy.deepcopy(candidate_before)
    missing_candidate = []
    for name, crc in actual_crc.items():
        if name not in stock:
            raise RuntimeError(f"original core export is absent from stock export catalog: {name}")
        if name not in candidate_after:
            missing_candidate.append(name)
        else:
            candidate_after[name]["crc"] = crc
    if missing_candidate:
        raise RuntimeError("core exports missing from candidate symvers: " +
                           ", ".join(missing_candidate))
    comparison_after = compare.compare(modules, stock, candidate_after)

    baseline_mismatches = []
    for name in names:
        if stock[name]["crc"] != baseline_crc[name]:
            baseline_mismatches.append({
                "symbol": name,
                "stock": f"0x{stock[name]['crc']:08x}",
                "baseline_core_output": f"0x{baseline_crc[name]:08x}",
            })
    patched_mismatches = []
    symbol_rows = []
    for name in names:
        row = {
            "symbol": name,
            "stock": f"0x{stock[name]['crc']:08x}",
            "candidate_module_symvers_before": f"0x{candidate_before[name]['crc']:08x}",
            "baseline_core_output": f"0x{baseline_crc[name]:08x}",
            "prototype_core_output": f"0x{actual_crc[name]:08x}",
        }
        if actual_crc[name] != stock[name]["crc"]:
            patched_mismatches.append({
                "symbol": name,
                "stock": row["stock"],
                "prototype": row["prototype_core_output"],
            })
        symbol_rows.append(row)

    report = {
        "schema": 1,
        "purpose": "Diagnostic-only prototype of per-symbol own-DIE ownership in gendwarfksyms.",
        "authority": "offline local source and artifacts",
        "scope": {
            "source_commit": "3c4da6410bcbca1c8cb12e7e65d8b531f7873152",
            "core_exports_compared": len(names),
            "stock_modules_compared": len(modules),
            "device_access": False,
            "shared_build_source_modified": False,
            "shared_build_output_modified": False,
            "candidate_symvers_updated_only_in_memory": True,
        },
        "files": {
            "core_object": {"path": str(CORE), "sha256": core_before},
            "base_gendwarfksyms": {"path": str(BASE_TOOL), "sha256": sha(BASE_TOOL)},
            "candidate_module_symvers": {"path": str(MODVERS), "sha256": symvers_before},
            "patch": {"path": str(PATCH_PATH), "sha256": sha(PATCH_PATH)},
            "overlay_executable": {"path": str(EXEC_PATH), "sha256": sha(EXEC_PATH)},
            "prototype_symtypes": {"path": str(SYMTYPES_PATH), "sha256": sha(SYMTYPES_PATH)},
            "prototype_versions": {"path": str(VERSIONS_PATH), "sha256": sha(VERSIONS_PATH)},
        },
        "source_hashes_before": original_hashes,
        "source_hashes_overlay": overlay_hashes,
        "build": {
            "clang_version": clang_version,
            "commands": commands,
            "compiler_stderr": proc.stderr[-3000:],
        },
        "per_core_export": symbol_rows,
        "baseline_core_crc_mismatch_count": len(baseline_mismatches),
        "baseline_core_crc_mismatches": baseline_mismatches,
        "prototype_core_crc_mismatch_count": len(patched_mismatches),
        "prototype_core_crc_mismatches": patched_mismatches,
        "full_stock_module_comparison_before_overlay": summary(comparison_before),
        "full_stock_module_comparison_after_overlay": summary(comparison_after),
        "stock_input_identities": identities,
        "installable": False,
        "limitations": [
            "This recompiles only the host DWARF symbol tool in an isolated overlay.",
            "The prototype updates only the 28 core export CRCs in memory for the 429-module comparison.",
            "No full kernel or module rebuild, device load, boot, or install was performed.",
            "Other compilation units were not regenerated with the prototype.",
            "REA's verified ELF inspection provider rejected the AArch64 object because it supports x86_64 only.",
        ],
    }
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({
        "core_exports_compared": len(names),
        "baseline_core_crc_mismatch_count": len(baseline_mismatches),
        "prototype_core_crc_mismatch_count": len(patched_mismatches),
        "modules": comparison_after["counts"].get("module_binaries"),
        "imports": comparison_after["counts"].get("import_records"),
        "before_error_count": comparison_before["error_count"],
        "after_error_count": comparison_after["error_count"],
        "after_errors_by_reason": comparison_after["errors_by_reason"],
        "static_import_compatible_after_overlay": comparison_after["static_import_compatible"],
        "patch_sha256": sha(PATCH_PATH),
        "report": str(REPORT_PATH),
    }, indent=2))
    return 0 if not patched_mismatches and comparison_after["static_import_compatible"] else 1

if __name__ == "__main__":
    raise SystemExit(main())

