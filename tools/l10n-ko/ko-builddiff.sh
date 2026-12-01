#!/bin/bash
# Compare a po with its build-merged copy (from ko-buildpot.sh): which live
# entries the build drops, and which template strings it has no translation for.
# usage: ko-builddiff.sh PO BUILD_PO
set -eu
po=$1 b=$2
ids() { grep -E '^(msgctxt|msgid) ' | sed 's/^msgctxt /C:/; s/^msgid /I:/'; }
echo "== live in the po, dropped by the build:"
comm -23 <(msgattrib --no-obsolete --no-wrap "$po" | grep '^msgid ' | LC_ALL=C sort -u) \
         <(msgattrib --no-obsolete --no-wrap "$b" | grep '^msgid ' | LC_ALL=C sort -u)
echo "== in the build template, without a translation (untranslated or fuzzy after the merge):"
{ msgattrib --untranslated --no-obsolete --no-wrap "$b"; msgattrib --only-fuzzy --no-obsolete --no-wrap "$b"; } \
    | grep '^msgid ' | LC_ALL=C sort -u > /tmp/ko-bd-b.$$
{ msgattrib --untranslated --no-obsolete --no-wrap "$po"; msgattrib --only-fuzzy --no-obsolete --no-wrap "$po"; } \
    | grep '^msgid ' | LC_ALL=C sort -u > /tmp/ko-bd-p.$$
comm -23 /tmp/ko-bd-b.$$ /tmp/ko-bd-p.$$
rm -f /tmp/ko-bd-b.$$ /tmp/ko-bd-p.$$
