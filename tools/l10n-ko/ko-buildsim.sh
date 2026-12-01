#!/bin/bash
# What a gettext_process_pot_file build keeps of a po: template from
# po/POTFILES.in with the given xgettext options, msgmerge the po into it (as
# the build does) and list the template strings that end up without Korean.
# usage: ko-buildsim.sh SRC_DIR OUT_DIR XGETTEXT_OPTION...
set -eu
src=$1 out=$2; shift 2
mkdir -p "$out"
cd "$src"
grep -v '^#' po/POTFILES.in | grep -v '^$' | sed 's/^\[[^]]*\] *//' > "$out/potfiles.txt"
xgettext -o "$out/build.pot" -D "$src" --from-code=UTF-8 --add-comments=TRANSLATORS "$@" \
    -f "$out/potfiles.txt" 2>"$out/xg.log" || { cat "$out/xg.log"; exit 1; }
cp po/ko.po "$out/ko.build.po"
msgmerge --quiet --update --backup=none "$out/ko.build.po" "$out/build.pot"
echo "build template: $(grep -c '^msgid ' "$out/build.pot")"
msgfmt -c --statistics -o /dev/null "$out/ko.build.po"
{ msgattrib --untranslated --no-obsolete --no-wrap "$out/ko.build.po" | sed 1,/^\$/d
  msgattrib --only-fuzzy --no-obsolete --no-wrap "$out/ko.build.po" | sed 1,/^\$/d; } | grep -E '^(#:|msgid|")' || true
# sources with strings that POTFILES.in leaves out
comm -13 <(LC_ALL=C sort "$out/potfiles.txt") \
    <(git ls-files '*.qml' '*.js' '*.cpp' '*.h' '*.c' '*.py' '*.vala' | grep -vE '(^|/)(tests?|benchmark)/' \
      | xargs grep -lE '\b(tr|dtr|ctr|N_|_|gettext|i18n\.tr)\("' 2>/dev/null | LC_ALL=C sort) | sed 's/^/not in POTFILES.in: /'
