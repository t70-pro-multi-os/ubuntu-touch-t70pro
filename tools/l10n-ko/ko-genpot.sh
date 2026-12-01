#!/bin/bash
# Make a fresh lomiri-system-settings template from every source file (not only
# POTFILES.in), then list the strings po/ko.po does not translate.
# usage: ko-genpot.sh SRC_DIR OUT_DIR
set -eu
src=$1 out=$2
mkdir -p "$out"
cd "$src"
python3 po/extractsettingsinfo plugins/*/*.settings -o "$out/plugin-strings.generated.js"
# All sources with translatable calls, including files missing from POTFILES.in.
grep -rlE '\b(i18n\.)?(tr|dtr|ctr|dctr|tag)\(|_\(|QT_TR_NOOP' \
    --include='*.qml' --include='*.js' --include='*.cpp' --include='*.h' \
    plugins src lib 2>/dev/null | grep -v '/tests\?/' | sort > "$out/files.txt"
comm -13 <(sed 's/^\[type: [^]]*\] //' po/POTFILES.in | grep -v '^#' | grep -v '^$' | sort) \
    "$out/files.txt" > "$out/not-in-potfiles.txt" || true
desk=$(ls *.desktop.in* 2>/dev/null | head -1 || true)
rm -f "$out/full.pot"
if [ -n "$desk" ]; then
    xgettext -o "$out/full.pot" --from-code=UTF-8 --language=Desktop \
        --keyword --keyword=Name --keyword=Keywords "$desk"
    join=--join-existing
else
    join=
fi
xgettext -o "$out/full.pot" $join -D "$src" -D "$out" --from-code=UTF-8 --c++ --qt \
    --add-comments=TRANSLATORS --keyword=_ --keyword=tr --keyword=tr:1,2 \
    --keyword=ctr:1c,2 --keyword=dtr:2 --keyword=dtr:2,3 --keyword=dctr:2c,3 \
    --keyword=QT_TR_NOOP --files-from="$out/files.txt" plugin-strings.generated.js
msgmerge --quiet --no-fuzzy-matching --no-wrap -o "$out/ko-merged.po" po/ko.po "$out/full.pot"
msgattrib --untranslated --no-obsolete --no-wrap "$out/ko-merged.po" > "$out/ko-missing.po"
echo "files not in POTFILES.in: $(wc -l < "$out/not-in-potfiles.txt")"
echo "untranslated against the full template: $(grep -c '^msgid ' "$out/ko-missing.po")"
