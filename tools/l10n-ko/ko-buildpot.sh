#!/bin/bash
# Reproduce what the CMake build does with a po file: make the template from
# POTFILES.in only, msgmerge the po into it (as gettext_process_pot_file does),
# and report the translations the build drops (obsolete) or turns fuzzy.
# usage: ko-buildpot.sh SRC_DIR OUT_DIR [LANG]
set -eu
src=$1 out=$2 lang=${3:-ko}
mkdir -p "$out"
cd "$src"
python3 po/extractsettingsinfo plugins/*/*.settings -o "$out/plugin-strings.generated.js"
: > "$out/build.pot.tmp"
desk=$(ls *.desktop.in* 2>/dev/null | head -1 || true)
join=
if [ -n "$desk" ]; then
    xgettext -o "$out/build.pot" --from-code=UTF-8 --language=Desktop \
        --keyword --keyword=Name --keyword=Keywords "$desk"
    join=--join-existing
fi
xgettext -o "$out/build.pot" $join -D "$src" -D "$src/po" -D "$out" --from-code=UTF-8 --c++ --qt \
    --add-comments=TRANSLATORS --keyword=_ --keyword=tr --keyword=tr:1,2 \
    --keyword=ctr:1c,2 --keyword=QT_TR_NOOP \
    --files-from=po/POTFILES.in plugin-strings.generated.js
cp "po/$lang.po" "$out/$lang.build.po"
msgmerge --quiet --update --backup=none -s "$out/$lang.build.po" "$out/build.pot"
echo "build template msgids: $(grep -c '^msgid ' "$out/build.pot")"
echo "dropped at build (obsolete after merge, non-fuzzy before):"
msgattrib --only-obsolete --no-wrap "$out/$lang.build.po" | grep -c '^#~ msgid' || true
msgfmt -c --statistics -o /dev/null "$out/$lang.build.po"
