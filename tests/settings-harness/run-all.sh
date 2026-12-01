#!/bin/sh
# Runs each runner_<name>.qml offscreen, one process per page, and keeps the
# lines the checks print (T70TEST, T70ITEM, T70CHECK) and QML warnings.
#   run-all.sh <harness dir> <private module dir> <qml-plugins dir> [names...]
h=$1; priv=$2; plugins=$3; shift 3
cd "$h" || exit 1
[ -e qml-plugins ] || ln -s "$plugins" qml-plugins
export QT_QPA_PLATFORM=offscreen QT_QUICK_BACKEND=software GRID_UNIT_PX=14
export QML2_IMPORT_PATH="$priv:$plugins${QML2_IMPORT_PATH:+:$QML2_IMPORT_PATH}"
names=$*
[ -n "$names" ] || names=$(ls runner_*.qml | sed 's/runner_//; s/\.qml//')
for n in $names; do
    echo "=== $n"
    timeout 40 qmlscene "runner_$n.qml" 2>&1 | grep -E "T70|qml:|\.qml:[0-9]+|rror|Cannot|not defined|undefined|TypeError|ReferenceError" | grep -v "^$" | head -120
done
