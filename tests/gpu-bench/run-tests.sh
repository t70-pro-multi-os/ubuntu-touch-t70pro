#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
#
# The GPU bench kit's tests (t70pro-gpu-bench), on any Linux machine with
# Python 3; nothing of the tablet is needed:
#
#   sh tests/gpu-bench/run-tests.sh
#
# 1. the unit and end-to-end tests (fake roots of both stacks, fake programs
#    in tests/gpu-bench/fakebin);
# 2. a syntax check of every Python and shell file of the kit;
# 3. the plans: the default plan and the test plans load and validate;
# 4. the kit's package names no program outside its allow-list (nothing that
#    restarts or powers off, no container, input, modem or USB tool) and
#    opens no system path without the fake-root prefix;
# 5. no file of the kit carries a date, a work note or a reference to notes
#    outside the repository.
#
# Exit status 1 when any of them fails.
set -u
top=$(cd "$(dirname "$0")/../.." && pwd) || exit 1
cd "$top" || exit 1
export PYTHONDONTWRITEBYTECODE=1
export T70_BENCH_LIB="$top/overlay/system/usr/lib/t70pro/gpu-bench"
export T70_BENCH_SHARE="$top/overlay/system/usr/share/t70pro/gpu-bench"
PATH="$top/tests/gpu-bench/fakebin:$PATH"
export PATH
unset T70_BENCH_ROOT T70_BENCH_LOG T70_BENCH_STACK

pkg=overlay/system/usr/lib/t70pro/gpu-bench/gpubench
share=overlay/system/usr/share/t70pro/gpu-bench
tests=tests/gpu-bench
entry=overlay/system/usr/bin/t70pro-gpu-bench
failed=0
fail() { echo "FAIL: $*"; failed=1; }

echo "== tests"
python3 -B -m unittest discover -s "$tests" -p 'test_*.py' -v || fail "unit tests"

echo "== syntax"
python_files=$( { find "$pkg" "$tests" -name '*.py'; echo "$entry"
    for f in "$tests"/fakebin/*; do
        head -n 1 "$f" | grep -q python && echo "$f"
    done; } | sort -u)
python3 -B - $python_files << 'END' || fail "Python syntax"
import ast, sys
bad = 0
for path in sys.argv[1:]:
    try:
        with open(path, encoding="utf-8") as f:
            ast.parse(f.read(), path)
    except (OSError, SyntaxError, ValueError) as err:
        print("%s: %s" % (path, err))
        bad = 1
sys.exit(bad)
END
shell=sh
command -v dash > /dev/null && shell=dash
for f in "$tests"/run-tests.sh "$tests"/vm-check.sh "$tests"/fakebin/*; do
    [ -f "$f" ] || continue
    head -n 1 "$f" | grep -q '^#!/bin/sh' || continue
    "$shell" -n "$f" || fail "shell syntax of $f"
done

echo "== plans"
python3 -B - "$share/plan.json" "$tests"/plan-*.json << 'END' || fail "plans"
import os, sys
sys.path.insert(0, os.environ["T70_BENCH_LIB"])
from gpubench import plan, workloads
from gpubench import trend  # noqa: F401  (registers its kinds)
kinds = set(workloads.kinds()) if hasattr(workloads, "kinds") else None
bad = 0
for path in sys.argv[1:]:
    try:
        plan.load(path, kinds)
        print("%s: valid" % path)
    except plan.PlanError as err:
        print("%s: %s" % (path, err.detail))
        bad = 1
sys.exit(bad)
END

echo "== allow-list and system paths"
words='reboot|poweroff|lxc-|uinput|panfrost-once|mmcli|ofono|gadget'
if grep -rnE --include='*.py' "$words" "$pkg"; then
    fail "the package names a program outside the allow-list"
fi
if grep -rnE --include='*.py' "(^|[^A-Za-z_.])(os\.)?open\(\s*[rbuf]*['\"]/(sys|proc|etc|run|dev|var)(/|['\"])" "$pkg"; then
    fail "the package opens a system path without paths.root()"
fi

echo "== text"
notes='TO''DO|FIX''ME|[Pp]hase [12]|PLAN''\.md|REVIEW''S|\b20[0-9][0-9]-[0-9][0-9]\b'
if grep -rnE --exclude-dir=__pycache__ "$notes" "$pkg" "$share" "$tests" "$entry"; then
    fail "a file of the kit carries a date or a work note"
fi
if find "$pkg" "$tests" -name __pycache__ | grep -q .; then
    fail "__pycache__ in the tree"
fi

[ "$failed" = 0 ] && echo "== all passed"
exit "$failed"
