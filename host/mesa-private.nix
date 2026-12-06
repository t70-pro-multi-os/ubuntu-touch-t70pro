# SPDX-License-Identifier: GPL-3.0-or-later
{
  archive,
  sha256,
  pkgs ? import <nixpkgs> { },
}:

let
  inherit (pkgs) lib;
  checksum = lib.toLower sha256;
in
assert lib.assertMsg (builtins.isPath archive) "Pass the Mesa archive as a Nix path.";
assert lib.assertMsg
  (builtins.isString sha256 && builtins.match "[0-9A-Fa-f]{64}" sha256 != null)
  "Pass the archive's 64-digit hexadecimal SHA-256.";
assert lib.assertMsg
  (pkgs.stdenv.hostPlatform.system == "aarch64-linux" && pkgs.stdenv.hostPlatform.isGnu)
  "This Mesa archive recipe targets glibc on AArch64 Linux.";
pkgs.stdenvNoCC.mkDerivation {
  pname = "t70-mesa-private";
  version = "archive-${builtins.substring 0 12 checksum}";
  src = archive;

  nativeBuildInputs = with pkgs; [
    autoPatchelfHook
    jq
    makeWrapper
    patchelf
  ];
  buildInputs = with pkgs; [
    glibc
    stdenv.cc.cc.lib
    libdrm
    libglvnd
    libx11
    libxext
    libxxf86vm
    libxcb
    libxshmfence
    wayland
    expat
    zlib
    zstd
    (lib.getLib systemdMinimal)
  ];
  dontStrip = true;
  dontAutoPatchelf = true;

  unpackPhase = ''
    runHook preUnpack
    printf '%s  %s\n' ${lib.escapeShellArg checksum} "$src" | sha256sum -c -
    tar -xf "$src"
    runHook postUnpack
  '';

  installPhase = ''
    runHook preInstall
    mkdir -p "$out/bin" "$out/libexec"
    cp -a opt/t70-mesa/. "$out/"
    mv "$out/lib64" "$out/lib"

    icd="$out/share/vulkan/icd.d/panfrost_icd.aarch64.json"
    egl="$out/share/glvnd/egl_vendor.d/50_mesa.json"
    if ! [[ -r "$icd" && -r "$egl" &&
            -r "$out/lib/libvulkan_panfrost.so" &&
            -r "$out/lib/libEGL_mesa.so.0" &&
            -r "$out/lib/libGLX_mesa.so.0" ]]; then
      echo "Expected an AArch64 PanVK and GLVND archive under opt/t70-mesa." >&2
      exit 1
    fi
    jq --arg library "$out/lib/libvulkan_panfrost.so" \
      '.ICD.library_path = $library' "$icd" > "$icd.new"
    mv "$icd.new" "$icd"
    jq --arg library "$out/lib/libEGL_mesa.so.0" \
      '.ICD.library_path = $library' "$egl" > "$egl.new"
    mv "$egl.new" "$egl"

    for file in "$out/lib/pkgconfig/"*.pc; do
      [ -f "$file" ] || continue
      substituteInPlace "$file" --replace-fail /opt/t70-mesa "$out"
      if grep -Fq /lib64 "$file"; then
        substituteInPlace "$file" --replace-fail /lib64 /lib
      fi
    done

    install -m 0755 ${./mesa-run} "$out/libexec/mesa-run"
    patchShebangs "$out/libexec"
    makeWrapper "$out/libexec/mesa-run" "$out/bin/mesa-run" \
      --add-flags "--prefix $out" \
      --set DRIRC_CONFIGDIR "$out/share/drirc.d" \
      --unset LD_LIBRARY_PATH \
      --prefix PATH : ${lib.makeBinPath [ pkgs.coreutils pkgs.gnused ]}
    runHook postInstall
  '';

  postFixup = ''
    autoPatchelf -- "$out"
    gallium=("$out/lib"/libgallium-*.so)
    if [[ "''${#gallium[@]}" -ne 1 || ! -f "''${gallium[0]}" ]]; then
      echo "Expected one versioned Gallium library in $out/lib." >&2
      exit 1
    fi
    # Zink loads the Vulkan loader dynamically from Gallium.
    patchelf --add-rpath ${lib.getLib pkgs.vulkan-loader}/lib "''${gallium[0]}"
  '';

  meta.platforms = [ "aarch64-linux" ];
}
