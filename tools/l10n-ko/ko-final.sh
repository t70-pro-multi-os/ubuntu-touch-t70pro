#!/bin/bash
# Checks that each fork's remote branch equals the local one, and that its
# ko.po passes msgfmt -c with no fuzzy or untranslated entries.
check() { # dir branch repo
    local d=$1 b=$2 r=$3 remote local
    remote=$(git ls-remote "https://github.com/t70-pro-multi-os/$r.git" "refs/heads/$b" | cut -c1-12)
    local=$(git -C "$d" rev-parse "$b" | cut -c1-12)
    printf '%-34s %-10s local %s remote %s %s | ' "$r" "$b" "$local" "$remote" "$([ "$local" = "$remote" ] && echo ok || echo DIFFERENT)"
    git -C "$d" show "$b:po/ko.po" > /tmp/ko-final.po
    msgfmt -c --statistics -o /dev/null /tmp/ko-final.po 2>&1 | grep -v warning | tail -1
}
check /home/builder/src/lss t70pro-ko lomiri-system-settings
for x in "lomiri-system-settings-extras main" "lomiri-system-settings-phone t70pro" \
         "lomiri-system-settings-cellular t70pro" "lomiri-keyboard t70pro" \
         "lomiri-url-dispatcher t70pro" "libertine t70pro" "lomiri t70pro"; do
    set -- $x
    check "/home/builder/ko-work/$1" "$2" "$1"
done
rm -f /tmp/ko-final.po
