# gpubench.workloads: the kinds of program a step can run
# SPDX-License-Identifier: GPL-3.0-or-later
"""The registry of workload kinds.

A workload is an object with two functions:

    command(spec, step_dir, mode, plan) -> base.Command
    parse(spec, step_dir, mode, plan)   -> base.Parsed

spec is the workload's entry in the plan; its "kind" names the workload.
glmark2 and vkmark register themselves here; further kinds (the trend
programs, programs of the kit's own) call register() when their module is
imported. A workload may also have

    inventory_commands(mode, plan) -> [dict]

for short untimed runs whose output belongs in a boot's inventory, and

    probe_result(command, rc, text) -> dict

which reads such a run's output into the record the inventory keeps.
"""
import importlib

from gpubench.workloads import base, glmark2, vkmark

_REGISTRY = {}
# Modules that register kinds of their own when imported. get() imports
# them on the first unknown kind, so a caller need not know where a kind
# lives.
_PROVIDERS = ("gpubench.trend",)
_providers_loaded = False


def register(kind, workload):
    """Makes 'workload' the one for plan entries of this kind."""
    for name in ("command", "parse"):
        if not callable(getattr(workload, name, None)):
            raise TypeError("workload %r has no %s()" % (kind, name))
    _REGISTRY[kind] = workload


def _load_providers():
    global _providers_loaded
    if _providers_loaded:
        return
    _providers_loaded = True
    for name in _PROVIDERS:
        try:
            importlib.import_module(name)
        except ImportError:
            pass


def get(kind):
    """The workload of a kind; KeyError for a kind nothing registered."""
    if kind not in _REGISTRY:
        _load_providers()
    return _REGISTRY[kind]


def kinds():
    _load_providers()
    return sorted(_REGISTRY)


def inventory_commands(mode, plan):
    """Every untimed probe the registered kinds want in this boot's
    inventory: [{"name", "argv", "env", "context", "timeout_s", ...}].
    Entries may carry further keys of their kind (a vkmark probe names the
    format it expects); probe_result() reads their output."""
    _load_providers()
    commands = []
    for kind in sorted(_REGISTRY):
        fn = getattr(_REGISTRY[kind], "inventory_commands", None)
        if callable(fn):
            for entry in fn(mode, plan):
                entry.setdefault("kind", kind)
                commands.append(entry)
    return commands


def probe_result(command, rc, text):
    """The inventory's record of one probe of inventory_commands(): at
    least {"name", "rc"}; the probe's kind adds what its output says."""
    workload = _REGISTRY.get(command.get("kind"))
    fn = getattr(workload, "probe_result", None)
    if callable(fn):
        return fn(command, rc, text)
    return {"name": command.get("name"), "rc": rc}


register("glmark2", glmark2)
register("vkmark", vkmark)
