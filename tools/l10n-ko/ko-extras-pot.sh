#!/bin/bash
# Template of the lomiri-system-settings-extras domain: its own QML/JS (tr()
# wraps i18n.dtr(domain, …)), its .settings keywords, and the strings other
# T70 packages look up in this domain with i18n.dtr("lomiri-system-settings-extras", …).
# usage: ko-extras-pot.sh EXTRAS_DIR OUT_DIR OTHER_SRC_DIR...
set -eu
src=$1 out=$2; shift 2
mkdir -p "$out"
cd "$src"
python3 /home/builder/src/lss-ko/po/extractsettingsinfo plugins/*/*.settings -o "$out/settings.js"
git ls-files '*.qml' > "$out/qml.txt"
git ls-files '*.js' > "$out/js.txt"
xgettext -o "$out/a.pot" --from-code=UTF-8 --c++ --qt --keyword=tr --keyword=tr:1,2 \
    --add-comments=TRANSLATORS -f "$out/qml.txt"
xgettext -o "$out/a.pot" --join-existing --from-code=UTF-8 --language=JavaScript \
    --keyword=tr --keyword=tr:2 -f "$out/js.txt"
( cd "$out" && xgettext -o a.pot --join-existing --from-code=UTF-8 --c++ --qt --keyword=tr \
    --add-comments=TRANSLATORS settings.js )
# Other packages' calls into this domain.
for o in "$@"; do
    ( cd "$o" && grep -rlE 'dtr\("lomiri-system-settings-extras"' --include='*.qml' --include='*.js' . ) \
        | sed 's|^\./||' > "$out/other.txt" || true
    [ -s "$out/other.txt" ] || continue
    ( cd "$o" && xgettext -o "$out/b.pot" --from-code=UTF-8 --c++ --qt --keyword=dtr:2 \
        -f "$out/other.txt" )
    # keep only the dtr calls whose domain is extras
    msgcat --use-first -o "$out/a.pot" "$out/a.pot" "$out/b.pot" 2>/dev/null
    rm -f "$out/b.pot"
    sed "s|^|$o: |" "$out/other.txt"
done
msgmerge --quiet --no-fuzzy-matching --no-wrap -o "$out/ko-merged.po" po/ko.po "$out/a.pot"
{ msgattrib --untranslated --no-obsolete --no-wrap "$out/ko-merged.po"; } > "$out/ko-missing.po"
echo "template: $(grep -c '^msgid ' "$out/a.pot")  missing: $(grep -c '^msgid ' "$out/ko-missing.po")"
