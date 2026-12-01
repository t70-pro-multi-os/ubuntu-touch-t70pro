# GTK 4 apps draw with GTK's Vulkan renderer on the T70 Pro, on the Mali
# through the hybris-vulkan wrapper ICD: in graphics mode H, the only one
# that has it (gfx-mode). Mode K picks GTK's renderer in
# /usr/share/t70pro/gfx-mode-kms-vulkan.env (t70pro-kms-vulkan.sh, which runs
# before this file). Runs after
# ubuntu-touch-wayland-gles.sh, which forces GSK_RENDERER=opengl: with that,
# GNOME Software ran with no window (RC6), so cairo was forced until a GPU
# renderer was shown to work.
#
# Measured on the tablet on RC8 (2026-11-30):
# - tests/gpu-probe.sh in the session environment: GTK's gl, vulkan and
#   cairo renderers all draw (offscreen); the Vulkan Wayland swapchain works
#   since hybris-vulkan (t70pro-vulkan t70pro3) (it copies frames into wl_shm when the Mali
#   driver refuses to import the shared pages).
# - GSK_RENDERER=vulkan gnome-software: the window came up (Lomiri created
#   its surface and launcher icon), popups opened, and the process had
#   libvulkan_wrapper.so and libGLES_mali.so loaded with /dev/mali0 open.
# The gl renderer was not tried in a window. If the Vulkan renderer cannot
# start, GTK falls back to its other renderers by itself.
#
# Not a renderer problem: "Unable to interpret GL_VERSION string: penGL ES
# 3.2 ..." and "cannot allocate memory in static TLS block", seen when
# testing from a plain adb shell. That shell lacked the session's
# GLIBC_TUNABLES (surplus static TLS for the libhybris linker) and LD_PRELOAD
# of libtls-padding.so: without the padding, glibc keeps its ctype table
# pointer at thread pointer + 24, bionic's TLS_SLOT_OPENGL, which the Mali
# driver overwrites on eglMakeCurrent.
if /usr/libexec/t70pro/gfx-mode is hwc; then
    export GSK_RENDERER=vulkan
fi
