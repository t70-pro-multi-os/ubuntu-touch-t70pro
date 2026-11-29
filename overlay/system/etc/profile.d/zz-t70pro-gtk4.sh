# GTK 4 apps draw with cairo on the T70 Pro until GTK's GPU renderers are
# shown to work in the session. ubuntu-touch-wayland-gles.sh forces
# GSK_RENDERER=opengl; with it GNOME Software ran with no window, and with
# cairo the window comes up. Runs after ubuntu-touch-wayland-gles.sh.
#
# Not the cause: "Unable to interpret GL_VERSION string: penGL ES 3.2 ..."
# and "cannot allocate memory in static TLS block", seen when testing from a
# plain adb shell. That shell lacked the session's GLIBC_TUNABLES (surplus
# static TLS for the libhybris linker) and LD_PRELOAD of libtls-padding.so.
# Without the padding, glibc keeps its ctype table pointer at thread
# pointer + 24, which is bionic's TLS_SLOT_OPENGL: the Mali driver stores its
# context there on eglMakeCurrent and isdigit() stops working. The Vulkan
# swapchain error (VK_ERROR_INVALID_DRM_FORMAT_MODIFIER_PLANE_LAYOUT) came
# from that same shell and is not explained yet.
#
# tests/gpu-probe.sh checks GTK's gl and vulkan renderers and the Vulkan
# swapchains in the session environment without opening a window.
export GSK_RENDERER=cairo
