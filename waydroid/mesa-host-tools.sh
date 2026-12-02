#!/usr/bin/env bash
# Mesa's build-time compilers for an arm64 build host:
#   waydroid/mesa-host-tools.sh <mesa source> <out dir>
# Waydroid's Mesa build (external/mesa3d, BOARD_MESA3D_MESON_ARGS
# -Dmesa-clc=system -Dprecomp-compiler=system) runs mesa_clc, vtn_bindgen2 and
# panfrost_compile from the build's PATH, where Waydroid's build-tools patch
# links them from prebuilts/mesa-tools. Those are x86-64 programs. This builds
# the same three from the tree's own Mesa source (so they match the Mesa they
# compile shaders for) with the host's LLVM, Clang, libclc, SPIR-V tools and
# SPIR-V LLVM translator (Ubuntu: llvm-21-dev libclang-21-dev libclc-21-dev
# libllvmspirvlib-21-dev spirv-tools-dev, plus meson, ninja, python3-mako,
# python3-yaml, glslang-tools, bison, flex). They land in <out dir>/bin;
# build-images.sh links them into prebuilts/build-tools/path/linux-arm64.
# A second run with the same Mesa commit does nothing.
set -euo pipefail
src=$(realpath "${1:?Mesa source}")
out=$(realpath -m "${2:?out dir}")
rev=$(git -C "$src" rev-parse HEAD)
tools="mesa_clc vtn_bindgen2 panfrost_compile"

if [ "$(cat "$out/source-rev" 2>/dev/null)" = "$rev" ]; then
    ok=1
    for t in $tools; do [ -x "$out/bin/$t" ] || ok=0; done
    [ $ok = 0 ] || { echo "Mesa host tools: up to date ($rev)"; exit 0; }
fi

llvm_config=$(command -v llvm-config-21 || command -v llvm-config) \
    || { echo "llvm-config (llvm-21-dev) is needed" >&2; exit 1; }
rm -rf "$out"
mkdir -p "$out/bin"
# Only what the three programs need: the panfrost driver (for its precompiled
# shader compiler) without its Rust compiler, no window systems, no API
# libraries. The OpenCL headers go into mesa_clc, which then runs without the
# host's Clang resource dir.
cat > "$out/native.ini" <<EOF
[binaries]
llvm-config = '$llvm_config'
EOF
meson setup "$out/build" "$src" --native-file "$out/native.ini" \
    --buildtype=release \
    -Dplatforms= -Dgallium-drivers=panfrost -Dvulkan-drivers= -Dpanfrost-rust=false \
    -Dglx=disabled -Degl=disabled -Dgbm=disabled -Dopengl=false \
    -Dgles1=disabled -Dgles2=disabled -Dllvm=enabled -Dshared-llvm=enabled \
    -Dmesa-clc=enabled -Dinstall-mesa-clc=true -Dmesa-clc-bundle-headers=enabled \
    -Dprecomp-compiler=enabled -Dinstall-precomp-compiler=true \
    -Dvalgrind=disabled -Dlibunwind=disabled -Dlmsensors=disabled \
    -Dbuild-tests=false -Dtools=
ninja -C "$out/build" src/compiler/clc/mesa_clc src/compiler/spirv/vtn_bindgen2 \
    src/panfrost/clc/panfrost_compile
install -m 0755 "$out/build/src/compiler/clc/mesa_clc" \
    "$out/build/src/compiler/spirv/vtn_bindgen2" \
    "$out/build/src/panfrost/clc/panfrost_compile" "$out/bin/"
echo "$rev" > "$out/source-rev"
# Another Mesa commit builds everything anew, so the objects are of no use.
rm -rf "$out/build"
for t in $tools; do "$out/bin/$t" --help > /dev/null 2>&1 || true; done
ls -l "$out/bin"
