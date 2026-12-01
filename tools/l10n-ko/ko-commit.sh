#!/bin/bash
# Commit named paths as lexia lim with a message file, then scan the commits
# on top of the public branch.  usage: ko-commit.sh DIR BRANCH MSGFILE PATH...
set -eu
dir=$1 br=$2 msg=$3; shift 3
cd "$dir"
other=$(git status --porcelain | awk '{print $2}' | grep -vxF -f <(printf '%s\n' "$@") || true)
[ -z "$other" ] || echo "note: other changes left out: $other"
git add -- "$@"
git -c user.name="lexia lim" -c user.email="limlexia@gmail.com" commit -q -F "$msg"
git log --format='%h %an <%ae> %s' -1
name=$(basename "$dir")
bash /home/builder/ko-scan.sh "$dir" "$br" "https://github.com/t70-pro-multi-os/$name.git" "$br" || true
