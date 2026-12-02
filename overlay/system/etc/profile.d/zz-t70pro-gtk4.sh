# GTK 4 apps draw with GTK's Vulkan renderer on the T70 Pro, on the Mali
# through the hybris-vulkan wrapper ICD: in graphics mode H, the only one
# that has it (gfx-mode). Mode K picks GTK's renderer in
# /usr/share/t70pro/gfx-mode-kms-vulkan.env (t70pro-kms-vulkan.sh, which runs
# before this file). Runs after ubuntu-touch-wayland-gles.sh, which forces
# GSK_RENDERER=opengl: with that, GNOME Software shows no window.
#
# tests/gpu-probe.sh probes GTK's gl, vulkan and cairo renderers offscreen
# in the session environment. hybris-vulkan's Wayland swapchain copies
# frames into wl_shm when the Mali driver refuses to import the shared
# pages. If the Vulkan renderer cannot start, GTK falls back to its other
# renderers by itself.
#
# A shell without the session's GLIBC_TUNABLES (surplus static TLS for the
# libhybris linker) and LD_PRELOAD of libtls-padding.so, a plain adb shell
# for one, fails before any renderer runs ("Unable to interpret GL_VERSION
# string: penGL ES 3.2 ...", "cannot allocate memory in static TLS block"):
# without the padding, glibc keeps its ctype table pointer at thread pointer
# + 24, bionic's TLS_SLOT_OPENGL, which the Mali driver overwrites on
# eglMakeCurrent.
if /usr/libexec/t70pro/gfx-mode is hwc; then
    export GSK_RENDERER=vulkan
fi
