#!/usr/bin/env bash
# Scan a T70 fork before it goes public:
#   scan.sh <mirror.git> <branch> <upstream-url|-> <upstream-branch|->
# Prints: commits on top of upstream, their authors/committers, and any hit
# of personal paths, keys or device identifiers in the diff and messages.
set -uo pipefail
mirror=$1 branch=$2 up=$3 upbr=$4
work=$(mktemp -d "${TMPDIR:-/tmp}/t70scan.XXXXXX")
trap 'rm -rf "$work"' EXIT
git init -q --bare "$work/r.git"
g() { git -C "$work/r.git" "$@"; }
g fetch -q "$mirror" "refs/heads/$branch:refs/heads/t70" || { echo "fetch mirror failed"; exit 1; }
base=
if [ "$up" != "-" ]; then
    g fetch -q --filter=blob:none "$up" "refs/heads/$upbr:refs/heads/up" 2>/dev/null \
        || g fetch -q "$up" "refs/heads/$upbr:refs/heads/up" || { echo "fetch upstream failed"; exit 1; }
    base=$(g merge-base t70 up) || base=
fi
range=${base:+$base..}t70
echo "base: ${base:-<none>}  commits: $(g rev-list --count $range)"
echo "-- authors / committers"
g log --format='A %an <%ae>%nC %cn <%ce>' $range | sort | uniq -c
echo "-- hits in diff and messages"
pat='/Users/|imseunghun|OrbStack|hanast|BEGIN [A-Z ]*PRIVATE KEY|\b[0-9]{15}\b|\b89[0-9]{17,18}\b|ghp_|gho_|glpat-|password *[:=]'
if [ -n "$base" ]; then g diff "$base" t70; else g log -p t70 --format=; fi | grep -nE "^\+.*($pat)" | cut -c1-200 | head -20
g log --format='%h %B' $range | grep -nE "$pat" | cut -c1-200 | head -10
echo "-- big or binary files added"
if [ -n "$base" ]; then g diff --numstat "$base" t70; else g log --numstat --format= t70; fi | awk '$1=="-"{print "binary: "$3}' | head -10
g ls-tree -r -l t70 | awk '$4>2000000{print "large: "$4" "$5}' | head
echo "-- .gitmodules"
g show t70:.gitmodules 2>/dev/null | grep -E 'url'
