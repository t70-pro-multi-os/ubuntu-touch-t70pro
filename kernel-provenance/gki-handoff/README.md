# gki-handoff: inputs of the GKI kernel workspace

Files of the workspace that built the Android common kernel
`android16-6.12-2025-08` at `3c4da6410` (from
https://android.googlesource.com/kernel/common, superproject branch
`common-android16-6.12-2025-08`) so that it loads the stock vendor modules.
That commit is the base of Gitea `lexia/t70pro-kernel`. No build uses this
workspace: the kernel is built with Kleaf from the t70pro-kleaf-manifest (see
RECOVERY.md); the stock module signer certificate is
`certs/t70pro-stock-module-signers.pem` in that kernel.

Kept here because they exist nowhere else:

- `inputs/protected_module_names_list`: the stock GKI's protected module names
  (101), which the kernel refuses unsigned
- `inputs/stock-vmlinux-symbols`: the symbols the stock kernel exports (8973),
  used to compare the KMI
- `abi-diagnosis/`: the gendwarfksyms comparison of the own kernel's types
  against the stock exports (`run-own-die.py` and its outputs)
- `host-receipt.json`: the host packages the workspace installed

Everything else of that workspace (the kernel clone, toolchains, apt packages,
outputs) can be fetched or rebuilt.
