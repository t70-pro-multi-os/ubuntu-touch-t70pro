#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Sourced by the signed image exporter and the OTA packager.

verify_waydroid_release_build() {
    local partition=$1 properties=$2
    awk -v prefix="ro.$partition.build" '
        function trim(value) {
            sub(/^[[:space:]]+/, "", value)
            sub(/[[:space:]]+$/, "", value)
            return value
        }
        function release_tags(value) {
            if (value !~ /^[[:alnum:]_.+-]+(,[[:alnum:]_.+-]+)*$/) return 0
            value = "," value ","
            return value ~ /,release-keys,/ && value !~ /,(test-keys|dev-keys),/
        }
        {
            separator = index($0, "=")
            if (!separator) next
            name = trim(substr($0, 1, separator - 1))
            if (name == prefix ".type" || name == prefix ".tags" ||
                name == "ro.build.type" || name == "ro.build.tags") {
                count[name]++
                value[name] = trim(substr($0, separator + 1))
            }
        }
        END {
            type = prefix ".type"
            tags = prefix ".tags"
            if (count[type] != 1 || value[type] != "user" ||
                count[tags] != 1 || !release_tags(value[tags])) exit 1
            if (count["ro.build.type"] &&
                (count["ro.build.type"] != 1 || value["ro.build.type"] != "user")) exit 1
            if (count["ro.build.tags"] &&
                (count["ro.build.tags"] != 1 || !release_tags(value["ro.build.tags"]))) exit 1
        }
    ' <<< "$properties"
}
