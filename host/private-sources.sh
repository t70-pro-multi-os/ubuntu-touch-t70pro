#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
#
# The sources that only a private repository has, each pinned to a commit,
# and a mirror of them on the build machine:
#   host/private-sources.sh fetch [mirror directory]
#   host/private-sources.sh check [mirror directory]
#   host/private-sources.sh path <name>
#   host/private-sources.sh rev <name>
#
# The build scripts take every other source from a public URL. These are on
# Gitea alone, which the build machine may not reach (RECOVERY.md,
# "Remotes"), so a build reads them from a mirror directory with one bare
# repository per source, <mirror>/<name>.git, in place of the URL ("path",
# with "rev" for the commit to fetch or check out), and this script fills
# it:
#
#   fetch   run where Gitea answers, with the build machine's mirror
#           directory (on the Mac that hosts an OrbStack machine:
#           /Users/<you>/OrbStack/<machine>/home/<user>/work/t70pro-ut/private-sources).
#           Makes the mirror's branches those of each source's repository
#           and fails unless the pinned commit is on one of them. Its first
#           line names the mirror directory it fills; without the argument
#           that is the directory below, which has to exist then: the
#           default of the machine that runs the fetch is not the build
#           machine's when the two differ.
#   check   the same test of the pinned commits without the network.
#   path    prints <mirror>/<name>.git, a URL for git on the build machine;
#           fails with the fetch command to run when the mirror does not
#           have the pinned commit, and with git's own message when git
#           cannot read the mirror (files of another owner, a damaged
#           repository).
#   rev     prints the pinned commit.
#
# The mirror directory is the argument, else T70_PRIVATE_SOURCES, else
# host/paths.sh's default, ~/work/t70pro-ut/private-sources. It only holds what Gitea has: its
# branches are Gitea's as of the last fetch, and the pinned commit is
# content-addressed, so a build from the mirror is the build from Gitea at
# that commit.
#
#   secure-video-blit   lexia/secure-video-blit: the client library, the
#                       protected buffer converter module for Mir's KMS
#                       display and svb-tool (host/build-debs.sh), and
#                       securevideoblitd, the blitter service in the
#                       Android container (host/build-halium.sh). Both
#                       sides speak one protocol version, so both builds
#                       take this one commit.
#   va-v4l2             lexia/va-v4l2: Halhadus/va-v4l2, the V4L2 VA-API
#                       driver, with the MT6789 decoder's profiles
#                       (host/build-debs.sh libva-v4l2).
set -euo pipefail
# host/paths.sh's default; whether T70_PRIVATE_SOURCES was set matters below.
default_mirror=$(unset T70_PRIVATE_SOURCES; . "$(dirname -- "$0")/paths.sh"; echo "$T70_PRIVATE_SOURCES")
gitea=ssh://git@git.hanast.dev:32222

# name, repository, commit
sources() {
    cat <<EOF
secure-video-blit $gitea/lexia/secure-video-blit.git a2c0bee76692ba996bacbdef38b906330508911f
va-v4l2 $gitea/lexia/va-v4l2.git 3e2beff051dd6cf21e71a84ba706f00c282c7145
EOF
}

usage() { sed -n '4,9p' "$0" | sed 's/^# \{0,1\}//' >&2; exit 2; }

# lookup <name>: sets url and rev
lookup() {
    local n u r
    while read -r n u r; do
        if [ "$n" = "$1" ]; then url=$u; rev=$r; return 0; fi
    done < <(sources)
    echo "private-sources: no source named $1" >&2
    exit 2
}

# has_pin <mirror repository> <commit>: a branch there contains the commit.
# The object alone is not enough: the mirror keeps the objects of a branch
# that its repository has since dropped or rewritten, and a build from those
# is not a build from Gitea. Says which of three things is wrong otherwise:
# no mirror, a mirror git refuses (with git's message, since a fetch does
# not mend that), or a mirror without the commit.
has_pin() {
    if [ ! -d "$1" ]; then
        echo "private-sources: no mirror $1; $fill" >&2
        return 1
    fi
    if ! git -C "$1" rev-parse --git-dir > /dev/null; then
        echo "private-sources: git cannot read the mirror $1" >&2
        return 1
    fi
    if [ -z "$(git -C "$1" for-each-ref --contains "$2" refs/heads 2> /dev/null)" ]; then
        echo "private-sources: $1 has no commit $2 on a branch; $fill" >&2
        return 1
    fi
}

command=${1:-}
case "$command" in
fetch|check)
    default=$default_mirror
    mirror=${2:-${T70_PRIVATE_SOURCES:-$default}}
    fill="where Gitea answers, run: host/private-sources.sh fetch <this machine's $mirror>"
    if [ "$command" = fetch ]; then
        if [ -z "${2:-}" ] && [ -z "${T70_PRIVATE_SOURCES:-}" ] && [ ! -d "$default" ]; then
            echo "private-sources: fetch needs the build machine's mirror directory" \
                "(this machine has no $default)" >&2
            exit 2
        fi
        echo "mirror directory: $mirror"
    fi
    status=0
    while read -r name url rev; do
        dir=$mirror/$name.git
        if [ "$command" = fetch ]; then
            mkdir -p "$mirror"
            [ -d "$dir" ] || git init -q --bare -b main "$dir"
            # The builds fetch the pinned commit by its hash.
            git -C "$dir" config uploadpack.allowAnySHA1InWant true
            git -C "$dir" fetch -q --prune "$url" '+refs/heads/*:refs/heads/*'
            fill="$url has it on no branch"
        fi
        if has_pin "$dir" "$rev"; then
            echo "$name $rev $dir"
        else
            status=1
        fi
    done < <(sources)
    exit "$status" ;;
path)
    mirror=${T70_PRIVATE_SOURCES:-$default_mirror}
    fill="where Gitea answers, run: host/private-sources.sh fetch <this machine's $mirror>"
    lookup "${2:-}"
    dir=$mirror/$2.git
    has_pin "$dir" "$rev" || exit 1
    echo "$dir" ;;
rev)
    lookup "${2:-}"
    echo "$rev" ;;
*) usage ;;
esac
