#!/bin/bash
# Build the Teclast T70 Pro boot images and device tarball with
# halium-generic-adaptation-build-tools:
#   ./build.sh [-b workdir] [output directory]
set -e
BUILD_TOOLS="${BUILD_TOOLS:-https://gitlab.com/ubports/porting/community-ports/halium-generic-adaptation-build-tools.git}"
BUILD_TOOLS_BRANCH="${BUILD_TOOLS_BRANCH:-main}"
[ -d build ] || git clone -b "$BUILD_TOOLS_BRANCH" "$BUILD_TOOLS" build
./build/build.sh "$@"
