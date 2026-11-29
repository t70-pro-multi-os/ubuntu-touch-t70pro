# GTK 4 apps draw with cairo on the T70 Pro. ubuntu-touch-wayland-gles.sh
# forces GSK_RENDERER=opengl, and with GTK 4.22 every GPU renderer fails
# here: GL needs the libhybris linker, which a late dlopen cannot load
# ("cannot allocate memory in static TLS block"), and even with more static
# TLS GTK cannot parse the Mali driver GL_VERSION; Vulkan cannot create a
# swapchain (VK_ERROR_INVALID_DRM_FORMAT_MODIFIER_PLANE_LAYOUT). A forced GL
# renderer left GTK 4 apps such as GNOME Software running with no window;
# with cairo the window comes up. Runs after ubuntu-touch-wayland-gles.sh.
export GSK_RENDERER=cairo
