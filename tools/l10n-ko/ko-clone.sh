#!/bin/bash
# Clone the T70 forks to translate into ~/ko-work, and print each one's
# Korean po status. usage: ko-clone.sh
set -u
mkdir -p ~/ko-work
cd ~/ko-work
while read -r name br; do
    [ -d "$name" ] || git clone -q --filter=blob:none -b "$br" --single-branch \
        "https://github.com/t70-pro-multi-os/$name.git" "$name" || { echo "clone $name failed"; continue; }
    echo "== $name ($br $(git -C "$name" rev-parse --short HEAD))"
    find "$name" -name 'ko.po' -not -path '*/.git/*' | while read -r po; do
        printf '  %s: ' "$po"
        msgfmt -c --statistics -o /dev/null "$po" 2>&1 | tail -1
    done
    find "$name" -name '*.pot' -not -path '*/.git/*' | sed 's/^/  pot: /'
    ls "$name"/po 2>/dev/null | grep -E 'POTFILES|CMakeLists|meson|Makefile' | sed 's/^/  po\//'
done <<'EOF'
lomiri-system-settings-extras main
lomiri-system-settings-phone t70pro
lomiri-system-settings-cellular t70pro
lomiri-keyboard t70pro
lomiri-url-dispatcher t70pro
libertine t70pro
lomiri t70pro
ayatana-indicator-sound-packaging t70pro
EOF
