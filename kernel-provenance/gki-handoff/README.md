# gki-handoff: the first GKI kernel workspace (November 2026)

The builder's `~/teclast-t70pro/gki-handoff` was the first workspace for a
T70 kernel from source that loads the stock vendor modules (2026-11-16):

- the Android common kernel `android16-6.12-2025-08` at `3c4da6410`, from
  https://android.googlesource.com/kernel/common (superproject branch
  `common-android16-6.12-2025-08`)
- toolchains and host packages (`receipt.json` here lists them)
- build outputs (`out/kexec`)

That commit became Gitea `lexia/t70pro-kernel`. Today's kernel is built with
Kleaf from the t70pro-kleaf-manifest (see RECOVERY.md). The stock module signer
certificate it used is `certs/t70pro-stock-module-signers.pem` in that kernel.

Kept here because they existed nowhere else:

- `inputs/protected_module_names_list`: the stock GKI's protected module names
  (101), which the kernel refuses unsigned
- `inputs/stock-vmlinux-symbols`: the symbols the stock kernel exports (8973),
  used to compare the KMI
- `abi-diagnosis/`: the gendwarfksyms comparison of the own kernel's types
  against the stock exports (`run-own-die.py` and its outputs)
- `host-receipt.json`: the host packages the workspace installed

Everything else in that workspace (the kernel clone, toolchains, apt packages,
outputs) can be fetched or rebuilt.
