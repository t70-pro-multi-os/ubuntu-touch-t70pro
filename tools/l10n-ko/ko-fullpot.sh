#!/bin/bash
# Template from every tracked source of a package (whatever its build lists),
# merged with its ko.po: prints what has no Korean (untranslated, fuzzy or
# missing from the po). usage: ko-fullpot.sh SRC_DIR PO OUT_DIR
set -eu
src=$1 po=$2 out=$3
mkdir -p "$out"
cd "$src"
rm -f "$out/full.pot"
kw=(--keyword=_ --keyword=N_ --keyword=tr --keyword=tr:1,2 --keyword=ctr:1c,2
    --keyword=dtr:2 --keyword=dtr:2,3 --keyword=dctr:2c,3 --keyword=tag --keyword=tag:1c,2
    --keyword=QT_TR_NOOP --keyword=gettext --keyword=ngettext:1,2 --keyword=dgettext:2
    --keyword=pgettext:1c,2 --keyword=dgettext_datetime --keyword=i18n.tr --keyword=qsTr)
git ls-files '*.qml' '*.cpp' '*.h' '*.c' | grep -vE '(^|/)(tests?|benchmark|unittests?)/' > "$out/cxx.txt" || true
git ls-files '*.js' | grep -vE '(^|/)(tests?|node_modules)/' > "$out/js.txt" || true
git ls-files '*.py' | grep -vE '(^|/)tests?/' > "$out/py.txt" || true
git ls-files '*.vala' > "$out/vala.txt" || true
j=
add() { xgettext -o "$out/full.pot" $j --from-code=UTF-8 --add-comments=TRANSLATORS "$@" 2>>"$out/xgettext.log" && j=--join-existing; }
[ -s "$out/cxx.txt" ] && add --c++ --qt "${kw[@]}" -f "$out/cxx.txt"
[ -s "$out/js.txt" ] && add --language=JavaScript "${kw[@]}" -f "$out/js.txt"
[ -s "$out/py.txt" ] && add --language=Python "${kw[@]}" -f "$out/py.txt"
[ -s "$out/vala.txt" ] && add --language=Vala "${kw[@]}" -f "$out/vala.txt"
st=$(git ls-files '*.settings')
if [ -n "$st" ]; then
    ext=$(git ls-files '*extractsettingsinfo' | head -1)
    [ -n "$ext" ] || ext=/home/builder/src/lss-ko/po/extractsettingsinfo
    python3 "$ext" $st -o "$out/settings.js"
    ( cd "$out" && xgettext -o full.pot $j --from-code=UTF-8 --add-comments=TRANSLATORS --c++ --keyword=tr settings.js ) && j=--join-existing
fi
for d in $(git ls-files '*.desktop.in' '*.desktop.in.in' '*.desktop'); do
    add --language=Desktop --keyword --keyword=Name --keyword=GenericName --keyword=Comment --keyword=Keywords "$d"
done
msgattrib --no-obsolete --no-wrap -o "$out/live.po" "$po"
msgmerge --quiet --no-fuzzy-matching --no-wrap -o "$out/merged.po" "$out/live.po" "$out/full.pot"
{ msgattrib --untranslated --no-obsolete --no-wrap "$out/merged.po" | sed 1,/^\$/d
  msgattrib --only-fuzzy --no-obsolete --no-wrap "$out/merged.po" | sed 1,/^\$/d; } > "$out/missing.po"
echo "template: $(grep -c '^msgid ' "$out/full.pot")  po: $(msgattrib --no-obsolete "$po" | grep -c '^msgid ')  no Korean: $(grep -c '^msgid ' "$out/missing.po")"
